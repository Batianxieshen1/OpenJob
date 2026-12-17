"""Local web server request security guards (Host / Origin / Referer validation)."""

from __future__ import annotations

from urllib.parse import urlparse

DEFAULT_ALLOWED_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
WRITE_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})

_extra_allowed_hosts: set[str] = set()


def register_allowed_host(host: str | None) -> None:
	"""Allow an explicit bind host (e.g. a LAN IP passed via --host) during this process."""
	normalized = extract_hostname(host or "")
	if normalized and normalized not in {"0.0.0.0", "::"}:
		_extra_allowed_hosts.add(normalized)


def allowed_hosts() -> frozenset[str]:
	return DEFAULT_ALLOWED_HOSTS | _extra_allowed_hosts


def extract_hostname(host_header: str) -> str:
	"""Parse hostname (without port or brackets) from an HTTP Host header."""
	raw = (host_header or "").strip()
	if not raw:
		return ""
	# Reject control chars, spaces, slashes, or userinfo injection in Host
	if any(ch in raw for ch in (" ", "\t", "\r", "\n", "/", "@", "\\")):
		return ""
	try:
		parsed = urlparse(f"http://{raw}")
	except ValueError:
		return ""
	return (parsed.hostname or "").strip().lower()


def is_local_host_header(host_header: str | None, *, extra_allowed: set[str] | None = None) -> bool:
	"""Return True if Host header is empty (WSGI in-process test) or points to a local host."""
	if not host_header or not host_header.strip():
		return True
	hostname = extract_hostname(host_header)
	if not hostname:
		return False
	allowed = allowed_hosts() | ({h.lower() for h in extra_allowed} if extra_allowed else set())
	return hostname in allowed


def is_local_origin_url(origin_or_referer: str | None, *, extra_allowed: set[str] | None = None) -> bool:
	"""Return True if an Origin or Referer URL uses http(s) and points to a local host."""
	raw = (origin_or_referer or "").strip()
	if not raw or raw.lower() == "null":
		return False
	try:
		parsed = urlparse(raw)
	except ValueError:
		return False
	if parsed.scheme.lower() not in {"http", "https"}:
		return False
	hostname = (parsed.hostname or "").strip().lower()
	if not hostname:
		return False
	allowed = allowed_hosts() | ({h.lower() for h in extra_allowed} if extra_allowed else set())
	return hostname in allowed


def validate_local_request(
	method: str,
	host_header: str | None,
	origin_header: str | None,
	referer_header: str | None,
) -> tuple[bool, str]:
	"""Validate Host for all requests and Origin/Referer for browser write requests.

	Non-browser local clients (CLI, curl, in-process WSGI tests) do not send Origin/Referer
	and remain allowed as long as Host is local or absent.
	"""
	if not is_local_host_header(host_header):
		return False, "拒绝非本机 Host 访问"

	if (method or "").upper() in WRITE_METHODS:
		origin = (origin_header or "").strip()
		referer = (referer_header or "").strip()
		if origin:
			if not is_local_origin_url(origin):
				return False, "拒绝跨站写请求（Origin 非本机来源）"
		elif referer:
			if not is_local_origin_url(referer):
				return False, "拒绝跨站写请求（Referer 非本机来源）"

	return True, ""
