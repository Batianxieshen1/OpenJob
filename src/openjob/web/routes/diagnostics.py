"""Health, contracts, diagnostics, browser launch, and task log (tail + SSE) routes."""

from __future__ import annotations

import json
import time

from bottle import request, response

from openjob import __version__
from openjob.contracts import (
	FACT_SOURCE_TYPES_ALLOWED,
	FACT_SOURCE_TYPES_FORBIDDEN,
	JOB_STATUS_LABELS,
	JOB_STATUS_TRANSITIONS,
	MANUAL_EXTERNAL_SEND_SOURCES,
	PLATFORM_CAPABILITIES,
	PLATFORM_LABELS,
	TASK_LIFECYCLE_TRANSITIONS,
	TASK_STATUS_LABELS,
)


def _read_task_log_lines(srv, task_id: str) -> tuple[list[str], str]:
	log_path = srv.DATA_DIR / "logs" / f"{task_id}.log"
	lines: list[str] = []
	source = "file"
	if log_path.exists():
		try:
			content = log_path.read_text(encoding="utf-8", errors="replace")
			lines = content.splitlines()
		except OSError:
			lines = []
	if not lines:
		snapshot = srv.task_runner.get(task_id)
		if snapshot:
			lines = list(snapshot.get("logs") or [])
			source = "memory"
	return lines, source


def _format_sse(event: str, payload: dict) -> bytes:
	return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


def register(app, srv) -> dict:
	@app.route("/api/health")
	def health():
		return srv._json_response({
			"status": "ok",
			"version": __version__,
			"demo_mode": bool(getattr(srv, "DEMO_MODE", False)),
		})

	@app.route("/api/contracts")
	def api_contracts():
		"""WP-S0：契约单一来源查询接口（状态/迁移/能力/事实来源类型）。"""
		return srv._api_envelope({
			"job_status_labels": dict(JOB_STATUS_LABELS),
			"job_status_transitions": {key: sorted(values) for key, values in JOB_STATUS_TRANSITIONS.items()},
			"manual_external_send_sources": sorted(MANUAL_EXTERNAL_SEND_SOURCES),
			"task_status_labels": dict(TASK_STATUS_LABELS),
			"task_lifecycle_transitions": {key: sorted(values) for key, values in TASK_LIFECYCLE_TRANSITIONS.items()},
			"platform_capabilities": {key: sorted(values) for key, values in PLATFORM_CAPABILITIES.items()},
			"platform_labels": dict(PLATFORM_LABELS),
			"fact_source_types": {
				"allowed": sorted(FACT_SOURCE_TYPES_ALLOWED),
				"forbidden": sorted(FACT_SOURCE_TYPES_FORBIDDEN),
			},
		})

	@app.route("/api/logs/<task_id>/tail")
	def api_task_log_tail(task_id):
		"""C2：任务日志尾部（默认 200 行）；文件不存在回退内存快照。"""
		task_id = str(task_id).strip()
		if not task_id or "/" in task_id or "\\" in task_id or ".." in task_id:
			return srv._api_error("INVALID_REQUEST", "非法任务 ID", status_code=400)
		try:
			limit = max(1, min(int(request.query.get("lines", "200")), 1000))
		except (TypeError, ValueError):
			limit = 200
		lines, source = _read_task_log_lines(srv, task_id)
		return srv._api_envelope({
			"task_id": task_id,
			"source": source,
			"total_lines": len(lines),
			"lines": lines[-limit:],
		})

	@app.route("/api/logs/<task_id>/stream")
	def api_task_log_stream(task_id):
		"""SSE 实时任务日志流：初始推送尾部，若任务仍在运行则按增量流式推送。"""
		task_id = str(task_id).strip()
		if not task_id or "/" in task_id or "\\" in task_id or ".." in task_id:
			return srv._api_error("INVALID_REQUEST", "非法任务 ID", status_code=400)
		try:
			limit = max(1, min(int(request.query.get("lines", "200")), 1000))
		except (TypeError, ValueError):
			limit = 200
		try:
			max_seconds = max(0.2, min(float(request.query.get("max_seconds", "300")), 600.0))
		except (TypeError, ValueError):
			max_seconds = 300.0

		response.content_type = "text/event-stream; charset=utf-8"
		response.set_header("Cache-Control", "no-cache")
		response.set_header("Connection", "keep-alive")
		response.set_header("X-Accel-Buffering", "no")

		def _stream():
			lines, source = _read_task_log_lines(srv, task_id)
			snapshot = srv.task_runner.get(task_id)
			task_status = str((snapshot or {}).get("status") or "finished")
			running = task_status in {"running", "stopping"}
			sent_count = len(lines)
			yield _format_sse("init", {
				"task_id": task_id,
				"source": source,
				"total_lines": sent_count,
				"lines": lines[-limit:],
				"status": task_status,
				"running": running,
			})
			if not running:
				yield _format_sse("done", {"task_id": task_id, "status": task_status, "total_lines": sent_count})
				return

			deadline = time.monotonic() + max_seconds
			last_emit = time.monotonic()
			while time.monotonic() < deadline:
				time.sleep(0.4)
				latest_lines, _ = _read_task_log_lines(srv, task_id)
				if len(latest_lines) > sent_count:
					delta = latest_lines[sent_count:]
					sent_count = len(latest_lines)
					last_emit = time.monotonic()
					yield _format_sse("append", {
						"task_id": task_id,
						"lines": delta,
						"total_lines": sent_count,
					})
				current = srv.task_runner.get(task_id)
				current_status = str((current or {}).get("status") or "finished")
				if current_status not in {"running", "stopping"}:
					yield _format_sse("done", {
						"task_id": task_id,
						"status": current_status,
						"total_lines": sent_count,
					})
					return
				if time.monotonic() - last_emit >= 15.0:
					last_emit = time.monotonic()
					yield b": keepalive\n\n"

			yield _format_sse("timeout", {"task_id": task_id, "total_lines": sent_count})

		return _stream()

	@app.route("/api/workbench/preflight", method=["GET", "POST"])
	def api_workbench_preflight():
		try:
			body = srv._parse_json_object() if request.method == "POST" else {}
		except ValueError as exc:
			return srv._json_response({"ok": False, "messages": [str(exc)], "error": str(exc)}, 400)
		mode = str(body.get("mode") or request.params.get("mode", ""))
		options = body.get("options") if isinstance(body.get("options"), dict) else None
		try:
			config = srv.load_config(srv.CONFIG_PATH)
			checks = srv.collect_preflight_checks(mode, config, options)
			messages = srv.error_messages(checks)
			return srv._json_response({"ok": not messages, "messages": messages, "checks": checks})
		except Exception as e:
			return srv._json_response({"ok": False, "messages": [str(e)]}, 500)

	@app.route("/api/diagnostics/ai")
	def api_ai_diagnostics():
		try:
			checks = srv.check_ai_connection(srv.load_config(srv.CONFIG_PATH), required=True)
			messages = srv.error_messages(checks)
			return srv._json_response({"ok": not messages, "messages": messages, "checks": checks})
		except Exception as e:
			return srv._json_response({"ok": False, "messages": [str(e)]}, 500)

	@app.route("/api/diagnostics/browser")
	def api_browser_diagnostics():
		try:
			return srv._json_response(srv.browser_connection_state(srv.load_config(srv.CONFIG_PATH)))
		except Exception as e:
			return srv._json_response({"ok": False, "error": str(e)}, 500)

	@app.route("/api/browser/launch", method="POST")
	def api_browser_launch():
		try:
			body = srv._parse_json_object()
			engine = str(body.get("engine") or "auto")
			config = srv.load_config(srv.CONFIG_PATH)
			ports = (config.get("browser") or {}).get("chrome_ports") or [9222]
			port = int(ports[0]) if isinstance(ports, list) and ports else 9222
			result = srv.launch_browser(engine, srv.DATA_DIR, port=port)
			return srv._json_response(result)
		except ValueError as e:
			return srv._json_response({"ok": False, "error": str(e)}, 400)
		except Exception as e:
			return srv._json_response({"ok": False, "error": str(e)}, 500)

	@app.route("/api/diagnostics/doctor")
	def api_diagnostics_doctor():
		"""Web 端一键系统体检（复用 openjob doctor 全部检查项，只读零写入）。"""
		from datetime import datetime

		from openjob.diagnostics import FAIL, PASS, WARN, run_doctor

		try:
			try:
				config = srv.load_config(srv.CONFIG_PATH)
			except Exception:
				config = {}
			items = run_doctor(srv.BASE_DIR, config if isinstance(config, dict) else {})
			summary = {
				"total": len(items),
				"pass": sum(1 for item in items if item.get("status") == PASS),
				"warn": sum(1 for item in items if item.get("status") == WARN),
				"fail": sum(1 for item in items if item.get("status") == FAIL),
			}
			return srv._api_envelope({
				"checked_at": datetime.now().isoformat(timespec="seconds"),
				"summary": summary,
				"items": items,
			})
		except Exception as e:
			return srv._api_error("DOCTOR_FAILED", str(e), status_code=500)

	@app.route("/api/diagnostics/package", method="POST")
	def api_diagnostics_package():
		"""导出脱敏诊断包（zip，默认不含简历/密钥/Cookie/日志）。"""
		from datetime import datetime

		from openjob.diagnostics import build_diagnostic_package

		try:
			body = srv._parse_json_object()
		except ValueError as exc:
			return srv._api_error("INVALID_REQUEST", str(exc), status_code=400)
		include_logs = bool(body.get("include_logs", False))
		try:
			try:
				config = srv.load_config(srv.CONFIG_PATH)
			except Exception:
				config = {}
			payload = build_diagnostic_package(
				srv.BASE_DIR,
				config if isinstance(config, dict) else {},
				include_logs=include_logs,
			)
			filename = f"openjob-diagnostic-{datetime.now().strftime('%Y%m%d')}.zip"
			response.content_type = "application/zip"
			response.set_header("Content-Disposition", f'attachment; filename="{filename}"')
			response.set_header("Cache-Control", "no-store")
			return payload
		except Exception as e:
			return srv._api_error("DIAGNOSTIC_PACKAGE_FAILED", str(e), status_code=500)

	return {"health": health}
