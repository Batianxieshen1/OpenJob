"""OpenJob Web Server - Bottle HTTP service + API routes.

Serves:
- /api/* → JSON data endpoints
- /* → Frontend static files (dist/)
"""

import errno
import json
import math
import mimetypes
import os
import random
import re
import socket
import sqlite3
import sys
import tempfile
import time
from copy import deepcopy
from pathlib import Path
from socketserver import ThreadingMixIn
from threading import Event, Lock, RLock
from uuid import uuid4
from wsgiref.simple_server import WSGIServer, make_server

import yaml
from bottle import Bottle, request, response, static_file, abort

from openjob import __version__
from openjob.ai.credentials import get_ai_api_key
from openjob.cancellation import OperationCancelled
from openjob.cities import CityRefreshError, get_city_map, load_city_snapshot, refresh_city_cache
from openjob.config import AI_SERVICE_PRESETS, load_config, remove_retired_collection_settings
from openjob.ai.resume_engine.materials import MAX_MATERIAL_BACKED_CHANGES, MAX_SELECTED_MATERIALS
from openjob.db import (
	JobDeletionConflictError,
	JobManualSentConflictError,
	add_history,
	count_unresolved_monitor_items,
	get_active_platform_safety_lock,
	get_daily_activity,
	get_db,
	get_funnel_stats,
	get_jobs_needing_resume,
	get_jobs_pending_confirmation,
	get_jobs_ready_to_send,
	get_jobs_with_delivery_backlog,
	get_jobs_with_send_errors,
	get_recent_history,
	get_unresolved_resume_failures,
	get_stats,
	get_top_companies,
	mark_external_jobs_sent,
	permanent_delete_jobs,
	query_jobs,
	record_job_reply,
	restore_jobs,
	delete_base_resume,
	insert_base_resume,
	list_base_resumes,
	list_conversations,
	get_conversation,
	link_conversation,
	set_conversation_handle_status,
	set_job_resume_pointer,
	soft_delete_jobs,
	update_base_resume,
	transition_job_status,
	update_job_greeting,
	update_resume_version,
)
from openjob.collection.capabilities import platform_supports
from openjob.contracts import (
	FACT_SOURCE_TYPES_ALLOWED,
	FACT_SOURCE_TYPES_FORBIDDEN,
	IllegalJobStatusTransition,
	JOB_STATUS_LABELS,
	JOB_STATUS_TRANSITIONS,
	MANUAL_EXTERNAL_SEND_SOURCES,
	PLATFORM_CAPABILITIES,
	PLATFORM_LABELS,
	TASK_LIFECYCLE_TRANSITIONS,
	TASK_STATUS_LABELS,
)
from openjob.collection.orchestrator import (
	CollectionOrchestrator,
	normalize_collection_options,
	persist_collection_preferences,
)
from openjob.collection.platforms.zhilian import load_zhilian_city_snapshot
from openjob.collection.platforms.job51 import load_51job_city_snapshot
from openjob.collection_run_store import (
	get_collection_run,
	list_collection_runs,
	mark_orphaned_collection_runs_stopped,
)
from openjob.job_filters import parse_monthly_salary_k
from openjob.job_export import InvalidJobSelectionError, export_jobs, export_row_count
from openjob.scoring_run_store import (
	create_scoring_run,
	get_scoring_run,
	list_scoring_runs,
	mark_orphaned_scoring_runs_paused,
	update_scoring_run,
)
from openjob.scoring_selection import preview_scoring, select_scoring_jobs, validate_options
from openjob.web.preflight import (
	browser_connection_state,
	check_ai_connection,
	collect_preflight_checks,
	error_messages,
)
from openjob.web.browser_launch import launch_browser
from openjob.web.scheduled_collection import ScheduledCollectionScheduler, normalize_schedule_config
from openjob.web.resume_upload import ResumeUploadError, prepare_resume_content
from openjob.web.city_lookup import CityLookupError, lookup_city
from openjob.web.security import register_allowed_host, validate_local_request
from openjob.web.tasks import (
	TaskAlreadyRunningError,
	WorkbenchTask,
	WorkbenchTaskRunner,
	wait_for_initial_monitor_cooldown,
)

mimetypes.add_type("application/javascript", ".js", strict=True)
mimetypes.add_type("application/javascript", ".mjs", strict=True)
mimetypes.add_type("text/javascript", ".cjs", strict=True)
mimetypes.add_type("text/css", ".css", strict=True)

app = Bottle()


_DEMO_BLOCKED_POST_PATHS = {
	"/api/workbench/task",
	"/api/workbench/deliver",
	"/api/scoring/start",
	"/api/browser/launch",
	"/api/cities/refresh",
}


@app.hook("before_request")
def _enforce_local_request_security():
	ok, reason = validate_local_request(
		request.method,
		request.headers.get("Host"),
		request.headers.get("Origin"),
		request.headers.get("Referer"),
	)
	if not ok:
		response.status = 403
		response.content_type = "application/json; charset=utf-8"
		abort(403, json.dumps({"error": reason}, ensure_ascii=False))
	if DEMO_MODE and request.method.upper() == "POST" and request.path in _DEMO_BLOCKED_POST_PATHS:
		response.status = 400
		response.content_type = "application/json; charset=utf-8"
		abort(
			400,
			json.dumps(
				{
					"error": "当前为离线演示模式，已拦截真实浏览器与对外发送操作；其余确认分拣、简历微调、回复关联、约面准备卡、周报与体检均可自由体验。",
					"demo_mode": True,
				},
				ensure_ascii=False,
			),
		)


@app.error(400)
def _error_400(error):
	response.content_type = "application/json; charset=utf-8"
	body = str(getattr(error, "body", "") or "").strip()
	if body.startswith("{"):
		return body
	return json.dumps({"error": body or "请求参数无效"}, ensure_ascii=False)


@app.error(403)
def _error_403(error):
	response.content_type = "application/json; charset=utf-8"
	body = str(getattr(error, "body", "") or "").strip()
	if body.startswith("{"):
		return body
	return json.dumps({"error": body or "禁止访问"}, ensure_ascii=False)


task_runner = WorkbenchTaskRunner()
job_mutation_lock = Lock()
config_lock = RLock()
task_log_lock = Lock()
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
	"""Handle Chrome preconnect sockets without blocking other requests."""

	daemon_threads = True
	# Windows 上 SO_REUSEADDR 会允许第二个进程静默重复绑定已被占用的监听端口，
	# 导致浏览器请求全被系统发给旧进程；仅在非 Windows 平台启用。
	allow_reuse_address = sys.platform != "win32"

	def server_bind(self):
		if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
			try:
				self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
			except OSError:
				pass
		super().server_bind()

# Paths
FRONTEND_DIR = Path(__file__).parent / "frontend" / "dist"
SCHEMA_PATH = Path(__file__).parent / "config_schema.json"


def _default_base_dir() -> Path:
	"""Resolve the runtime project directory even when launched outside repo root."""
	source_root = Path(__file__).resolve().parents[3]
	if (source_root / "config.yaml").exists():
		return source_root

	cwd = Path.cwd()
	if (cwd / "config.yaml").exists():
		return cwd

	return cwd


BASE_DIR = _default_base_dir()
DATA_DIR = BASE_DIR / "data"
RESUME_DIR = DATA_DIR / "resumes"
CONFIG_PATH = BASE_DIR / "config.yaml"
DEMO_MODE = False


def set_demo_mode(enabled: bool) -> None:
	"""Toggle offline demo mode (blocks real browser launch / external sends)."""
	global DEMO_MODE
	DEMO_MODE = bool(enabled)


def set_base_dir(base_dir: Path | str) -> None:
	"""Set the runtime directory used for config.yaml, data, and uploads."""
	global BASE_DIR, DATA_DIR, RESUME_DIR, CONFIG_PATH
	BASE_DIR = Path(base_dir).resolve()
	DATA_DIR = BASE_DIR / "data"
	RESUME_DIR = DATA_DIR / "resumes"
	CONFIG_PATH = BASE_DIR / "config.yaml"
	from openjob import db as db_module
	from openjob.ai import greeter as greeter_module
	from openjob.ai.resume_engine import engine as resume_engine

	db_module.DB_PATH = DATA_DIR / "openjob.db"
	greeter_module.RUNTIME_DB_PATH = DATA_DIR / "openjob.db"
	greeter_module.RUNTIME_DATA_DIR = DATA_DIR
	resume_engine.RUNTIME_DB_PATH = DATA_DIR / "openjob.db"
	resume_engine.RUNTIME_DATA_DIR = DATA_DIR
	mark_orphaned_scoring_runs_paused(DATA_DIR / "openjob.db")
	mark_orphaned_collection_runs_stopped(DATA_DIR / "openjob.db")
	# A server restart must not leave an old scheduled slot looking active.
	from openjob.scheduled_collection_store import mark_orphaned_scheduled_runs_interrupted
	mark_orphaned_scheduled_runs_interrupted(DATA_DIR / "openjob.db")


def _has_manual_approval(db, job_id: str) -> bool:
	"""该岗位是否被人工放行过（人工判断优先于 AI 评分，不受确认页阈值限制）。"""
	row = db.execute(
		"SELECT 1 FROM history WHERE job_id = ? AND action = 'approved' AND detail LIKE '%人工放行%' LIMIT 1",
		(job_id,),
	).fetchone()
	return row is not None


def _get_confirmable_jobs(db, threshold: int) -> list[dict]:
	"""共享确认队列口径：供 /api/workbench 与全流程等待确认共用，避免两边不一致。"""
	return [
		job for job in get_jobs_pending_confirmation(db)
		if (int(job.get("score") or 0) >= threshold or _has_manual_approval(db, str(job["id"])))
		and platform_supports(str(job.get("source_platform") or "boss"), "deliver")
	]


def _parse_json_object(*, allow_empty: bool = True) -> dict:
	"""Parse request JSON as a dict; raise ValueError on malformed or non-object payloads."""
	try:
		body = request.json
	except Exception as exc:
		raise ValueError("请求体必须是合法 JSON") from exc
	if body is None:
		if allow_empty:
			return {}
		raise ValueError("请求体不能为空")
	if not isinstance(body, dict):
		raise ValueError("请求体必须是 JSON 对象")
	return body


def _parse_positive_int_id(raw_id: object, label: str = "ID") -> int:
	try:
		value = int(str(raw_id).strip())
	except (TypeError, ValueError) as exc:
		raise ValueError(f"{label} 必须是正整数") from exc
	if value <= 0:
		raise ValueError(f"{label} 必须是正整数")
	return value


def _upload_filename(upload) -> str:
	"""Preserve non-ASCII/Chinese filenames stripped by Bottle's FileUpload.filename."""
	return str(getattr(upload, "raw_filename", None) or getattr(upload, "filename", None) or "").strip()


def _read_upload_bytes(upload, *, max_bytes: int = MAX_UPLOAD_BYTES) -> bytes:
	"""Read bounded upload bytes so oversized requests cannot exhaust RAM."""
	data = upload.file.read(max_bytes + 1)
	if len(data) > max_bytes:
		raise ValueError(f"文件大小超过 {max_bytes // (1024 * 1024)}MB 限制")
	return data


def _is_path_within(path: Path, root: Path) -> bool:
	try:
		path.resolve().relative_to(root.resolve())
		return True
	except (OSError, ValueError):
		return False


def _get_web_db():
	"""Open the dashboard database from the resolved runtime data directory."""
	return get_db(DATA_DIR / "openjob.db")


def _json_response(data, status_code=200):
	"""Return JSON response with proper headers."""
	response.content_type = "application/json; charset=utf-8"
	response.status = status_code
	return json.dumps(data, ensure_ascii=False, default=str)


def _api_envelope(data=None, *, error=None, status_code=200):
	"""WP-S0 标准响应封套 {success, data, error, request_id}：新增接口强制使用。"""
	from uuid import uuid4

	return _json_response(
		{
			"success": error is None,
			"data": data,
			"error": error,
			"request_id": str(uuid4()),
		},
		status_code,
	)


def _api_error(code, message, *, retryable=False, status_code=400, details=None):
	"""WP-S0 标准错误封套。"""
	return _api_envelope(
		None,
		error={
			"code": code,
			"message": message,
			"retryable": retryable,
			"details": details or {},
		},
		status_code=status_code,
	)


def _serialize_history_items(items):
	"""Expose structured history details while retaining the legacy detail field."""
	serialized = []
	for item in items:
		record = dict(item)
		detail = record.get("detail")
		if isinstance(detail, str) and detail.lstrip().startswith("{"):
			try:
				payload = json.loads(detail)
			except (json.JSONDecodeError, TypeError):
				payload = None
			if isinstance(payload, dict):
				record["detail_payload"] = payload
		record["resolved"] = bool(record.get("resolved"))
		serialized.append(record)
	return serialized


def _mask_api_key(key):
	"""Return a display-safe API key marker."""
	if not key:
		return ""
	if len(key) > 8:
		return key[:4] + "***" + key[-4:]
	return "***"


def _redact_config_for_response(config):
	"""Hide secrets before returning config to the browser."""
	redacted = deepcopy(config)
	ai_cfg = redacted.get("ai")
	if isinstance(ai_cfg, dict):
		key = ai_cfg.pop("api_key", None)
		if key:
			ai_cfg["api_key_masked"] = _mask_api_key(str(key))
		auth_token = ai_cfg.pop("auth_token", None)
		if auth_token:
			ai_cfg["auth_token_masked"] = _mask_api_key(str(auth_token))
	return redacted


def _config_download_payload(config: dict) -> str:
	"""Serialize a shareable config backup without credentials."""
	redacted = _redact_config_for_response(config)
	ai_cfg = redacted.get("ai")
	if isinstance(ai_cfg, dict):
		ai_cfg.pop("api_key_masked", None)
		ai_cfg.pop("auth_token_masked", None)
	return yaml.dump(redacted, allow_unicode=True, default_flow_style=False, sort_keys=False)


def _write_config(config: dict) -> None:
	"""Atomically replace config.yaml under config_lock with Windows replace retry."""
	with config_lock:
		CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
		temporary_path = None
		try:
			with tempfile.NamedTemporaryFile(
				"w",
				encoding="utf-8",
				dir=CONFIG_PATH.parent,
				prefix=f".{CONFIG_PATH.name}.",
				suffix=".tmp",
				delete=False,
			) as temporary:
				temporary_path = Path(temporary.name)
				yaml.dump(config, temporary, allow_unicode=True, default_flow_style=False, sort_keys=False)
				temporary.flush()
				os.fsync(temporary.fileno())
			for attempt in range(5):
				try:
					os.replace(temporary_path, CONFIG_PATH)
					temporary_path = None
					break
				except PermissionError:
					if attempt == 4:
						raise
					time.sleep(0.05 * (attempt + 1))
		finally:
			if temporary_path is not None:
				try:
					temporary_path.unlink()
				except FileNotFoundError:
					pass


def _sanitize_config_for_write(data):
	"""Remove browser-only fields and preserve existing secrets on blank posts."""
	cleaned = remove_retired_collection_settings(deepcopy(data))
	ai_cfg = cleaned.get("ai")
	if not isinstance(ai_cfg, dict):
		return cleaned

	ai_cfg.pop("api_key_masked", None)
	ai_cfg.pop("has_api_key", None)
	ai_cfg.pop("auth_token_masked", None)
	ai_cfg.pop("has_auth_token", None)

	existing_ai = load_config(CONFIG_PATH).get("ai", {})
	existing_service = existing_ai.get("service")
	service = ai_cfg.get("service") or existing_service
	if service not in AI_SERVICE_PRESETS:
		provider = ai_cfg.get("provider") or existing_ai.get("provider") or "openai_compatible"
		if provider == "anthropic":
			service = "anthropic"
		elif provider == "openai_compatible":
			service = "custom"
		else:
			service = "deepseek"
	ai_cfg["service"] = service
	ai_cfg["provider"] = AI_SERVICE_PRESETS[service]["provider"]

	existing_base_url = str(existing_ai.get("base_url") or "").strip().rstrip("/")
	posted_base_url = str(ai_cfg.get("base_url") or "").strip().rstrip("/")
	endpoint_changed = (
		(bool(existing_service) and existing_service in AI_SERVICE_PRESETS and service != existing_service)
		or (bool(existing_base_url) and bool(posted_base_url) and posted_base_url != existing_base_url)
	)
	clear_credentials = bool(ai_cfg.pop("clear_credentials", False)) or endpoint_changed

	for field in ("api_key", "auth_token"):
		if clear_credentials:
			posted_value = ai_cfg.get(field)
			if posted_value is None or str(posted_value).strip() == "":
				ai_cfg.pop(field, None)
			continue
		posted_value = ai_cfg.get(field)
		existing_value = existing_ai.get(field)
		existing_mask = _mask_api_key(str(existing_value)) if existing_value else ""
		should_preserve = (
			posted_value is None
			or str(posted_value).strip() == ""
			or (existing_mask and posted_value == existing_mask)
		)

		if should_preserve:
			if existing_value:
				ai_cfg[field] = existing_value
			else:
				ai_cfg.pop(field, None)

	return cleaned


from openjob.ai.fact_policy import TEMPLATE_RESUME_MARKERS as _RESUME_TEMPLATE_MARKERS
from openjob.ai.resume_source import is_trusted_resume_file as _shared_is_trusted_resume_file


def _is_trusted_resume_file(raw_path: object) -> bool:
	"""Return whether a configured file is an explicit, non-template resume source."""
	return _shared_is_trusted_resume_file(raw_path)


def _has_any_resume_source() -> bool:
	"""只有真实上传底稿才能驱动评分与简历引擎，项目示例永不算来源。"""
	config = load_config(CONFIG_PATH)
	profile = config.get("profile") or {}
	if _is_trusted_resume_file(profile.get("resume_path")):
		return True
	db = _get_web_db()
	try:
		rows = db.execute("SELECT content_md FROM base_resumes").fetchall()
	finally:
		db.close()
	return any(
		bool(str(row["content_md"] or "").strip())
		and not any(marker in str(row["content_md"] or "") for marker in _RESUME_TEMPLATE_MARKERS)
		for row in rows
	)



def _preflight_messages(mode: str, config: dict, options: dict | None = None) -> list[str]:
	"""Return user-actionable blockers before starting a dashboard task."""
	messages: list[str] = []
	if mode not in {"full", "collect", "rescore", "monitor"}:
		messages.append(f"不支持的任务模式：{mode}")
	if mode == "collect":
		try:
			collection_options = normalize_collection_options(config, options)
		except ValueError as exc:
			messages.append(str(exc))
			return messages
		if collection_options.get("auto_score"):
			if not _has_any_resume_source():
				messages.append("自动评分前请先在配置页上传简历，或上传至少一份多方向底稿。")
			if not get_ai_api_key(config):
				messages.append("选择自动评分后，请先配置当前 AI 服务的 API Key。")
			return messages

	profile = config.get("profile", {})
	resume_path = profile.get("resume_path", "")
	if mode in {"full", "rescore"} and not _has_any_resume_source():
		messages.append("请先在配置页上传简历，或上传至少一份多方向底稿。")

	if mode == "full":
		try:
			full_options = normalize_collection_options(config, options)
		except ValueError as exc:
			messages.append(str(exc))
		else:
			if not full_options.get("platform_order"):
				messages.append("运行全流程至少需要选择一个采集平台。")

	if mode in {"full", "rescore"} and not get_ai_api_key(config):
		messages.append("请先在配置页填写当前 AI 服务的 API Key，或设置对应的标准环境变量。")

	return messages


def _task_config(extra: dict | None = None) -> dict:
	config = load_config(CONFIG_PATH)
	if extra:
		config.update(extra)
	return config


def _runner_active_task():
	if hasattr(task_runner, "active_task"):
		return task_runner.active_task()
	active = (task_runner.status() or {}).get("active") or {}
	return getattr(task_runner, "_tasks", {}).get(active.get("id"))


def _runner_snapshot_of(task: WorkbenchTask) -> dict:
	if hasattr(task_runner, "snapshot_of"):
		return task_runner.snapshot_of(task)
	return task.snapshot()


def _log(task: WorkbenchTask, message: str) -> None:
	if hasattr(task_runner, "append_log"):
		task_runner.append_log(task, message)
	else:
		task.logs.append(message)
	_append_task_log_file(str(task.id), message)


TASK_LOG_MAX_BYTES = 5 * 1024 * 1024  # C2：单文件 5MB，超过轮转为 .1


def _append_task_log_file(task_id: str, message: str) -> None:
	"""任务日志持久化到 data/logs/{task_id}.log（加锁防止并发轮转冲突，失败不阻塞任务）。"""
	with task_log_lock:
		try:
			log_path = DATA_DIR / "logs" / f"{task_id}.log"
			log_path.parent.mkdir(parents=True, exist_ok=True)
			if log_path.exists() and log_path.stat().st_size + len(message.encode("utf-8")) > TASK_LOG_MAX_BYTES:
				rotated = log_path.with_suffix(".log.1")
				if rotated.exists():
					rotated.unlink()
				log_path.replace(rotated)
			with log_path.open("a", encoding="utf-8") as handle:
				handle.write(f"{message}\n")
		except OSError:
			pass


def _record_collect_progress(task: WorkbenchTask, state: dict) -> None:
	task_runner.update_metrics(task, {
		"collect_seen": int(state.get("seen") or 0),
		"collect_new": int(state.get("new") or 0),
		"collect_duplicate": int(state.get("duplicate") or 0),
		"collect_filtered": int(state.get("filtered") or 0),
		"collect_parse_failed": int(state.get("parse_failed") or 0),
		"collect_save_failed": int(state.get("save_failed") or 0),
		"collect_search_pages": int(state.get("search_pages") or 0),
	})
	progress = state.get("progress")
	if not isinstance(progress, dict):
		return

	task_runner.set_progress(task, progress)
	platform = str(progress.get("current_platform") or "")
	platforms = progress.get("platforms") if isinstance(progress.get("platforms"), dict) else {}
	platform_state = platforms.get(platform) if isinstance(platforms.get(platform), dict) else {}
	outcome = str(progress.get("outcome") or "")
	marker = (
		outcome,
		platform,
		str(platform_state.get("keyword") or ""),
		str(platform_state.get("city") or ""),
		int(platform_state.get("page") or 0),
		int(platform_state.get("max_pages") or 0),
	)
	if marker == task.context.get("_last_collect_progress_log_marker"):
		return
	task.context["_last_collect_progress_log_marker"] = marker
	if outcome == "scoring":
		_log(task, "本轮采集完成，开始 AI 评分")
		return
	if platform and marker[2] and marker[3] and marker[4]:
		labels = {"boss": "BOSS 直聘", "zhilian": "智联招聘", "51job": "前程无忧"}
		page_total = marker[5] or "?"
		_log(task, f"正在采集：{labels.get(platform, platform)} · {marker[2]} · {marker[3]} · 第 {marker[4]}/{page_total} 页")


def _record_score_progress(task: WorkbenchTask, state: dict) -> None:
	completed = int(state.get("completed") or 0)
	total = int(state.get("total") or 0)
	scored = int(state.get("scored") or 0)
	filtered = int(state.get("filtered") or 0)
	failed = int(state.get("failed") or 0)
	task_runner.update_metrics(task, {
		"ai_completed": completed,
		"ai_total": total,
		"ai_passed": scored,
		"ai_filtered": filtered,
		"ai_failed": failed,
	})
	if task.progress:
		task_runner.set_progress(task, {**task.progress, "outcome": "scoring"})

	if total <= 0:
		return
	bucket = min(10, completed * 10 // total)
	should_log = completed in {1, total} or bucket != task.context.get("_last_score_progress_log_bucket")
	if not should_log:
		return
	task.context["_last_score_progress_log_bucket"] = bucket
	_log(task, f"AI 评分进度 {completed}/{total}：通过 {scored}，过滤 {filtered}，失败 {failed}")


def _execute_collect(task: WorkbenchTask, config: dict) -> None:
	_log(task, "开始采集岗位")
	collect_config = dict(config)
	collect_config["_workbench_stop_event"] = task.stop_requested
	collect_config["_workbench_collect_progress"] = lambda state: _record_collect_progress(task, state)
	collect_config["_workbench_score_progress"] = lambda state: _record_score_progress(task, state)
	collect_config["_workbench_log"] = lambda message: _log(task, message)
	if "_collection_options" not in config:
		# Preserve the old private executor seam used by legacy callers. New Web
		# collection tasks always inject normalized options before starting.
		from openjob.ai.scorer import score_jobs
		from openjob.scraper.jobs import scrape_jobs
		keywords = config.get("search", {}).get("keywords", [])
		collected_job_ids: list[str] = []
		scrape_jobs(collect_config, keywords, collected_job_ids=collected_job_ids)
		collect_report = collect_config.get("_workbench_collect_report", {})
		_stop_or_log_boss_collection_reason(task, str(collect_report.get("stop_reason") or ""))
		if task.stop_requested.is_set():
			return
		task.context["boss_collection_completed_monotonic"] = time.monotonic()
		_log(task, f"本轮采集完成：扫描 {task.metrics.get('collect_seen', 0)}，新增 {task.metrics.get('collect_new', 0)}，重复 {task.metrics.get('collect_duplicate', 0)}")
		_log(task, f"开始 AI 评分：处理全部未评分岗位（本轮新增 {len(collected_job_ids)} 个）")
		score_config = dict(config)
		score_config["_workbench_stop_event"] = task.stop_requested
		score_config["_workbench_log"] = lambda message: _log(task, message)
		score_config["_workbench_score_progress"] = lambda state: _record_score_progress(task, state)
		score_jobs(score_config)
		return

	result = CollectionOrchestrator(
		collect_config,
		db_path=DATA_DIR / "openjob.db",
		task_id=task.id,
	).run(config.get("_collection_options"))
	task_runner.set_progress(task, {
		"run_id": result.get("run_id", ""),
		"outcome": result.get("status", "completed"),
		"platforms": result.get("platforms", {}),
		"collected_job_ids": result.get("collected_job_ids", []),
	})
	boss_state = result.get("platforms", {}).get("boss", {})
	if isinstance(boss_state, dict):
		_stop_or_log_boss_collection_reason(task, str(boss_state.get("reason_code") or ""))
		if boss_state.get("status") not in {None, "queued"}:
			task.context["boss_collection_completed_monotonic"] = time.monotonic()
	_log(task, f"本轮采集完成：新增 {len(result.get('collected_job_ids', []))}，状态 {result.get('status', 'completed')}")
	if task.stop_requested.is_set():
		return


def _stop_or_log_boss_collection_reason(task: WorkbenchTask, stop_reason: str) -> None:
	limit_labels = {
		"daily_search_page_limit": "BOSS 单日搜索页上限",
		"daily_detail_page_limit": "BOSS 单日详情页上限",
		"daily_platform_page_limit": "BOSS 单日页面访问总上限",
		"persistent_risk_lock": "BOSS 风险冷却锁",
	}
	risk_labels = {
		"captcha": "BOSS 验证码",
		"blocked": "BOSS 账号或请求拦截",
		"rate_limit": "BOSS 频率限制",
		"login_required": "BOSS 登录状态失效",
		"consecutive_page_failures": "BOSS 连续页面失败",
	}
	if stop_reason in limit_labels:
		_log(task, f"为了账户安全，已达到{limit_labels[stop_reason]}，仅停止 BOSS 访问；智联和 51job 不占用该额度")
	elif stop_reason in risk_labels:
		reason = f"为了账户安全，检测到{risk_labels[stop_reason]}，已立即停止并进入安全冷却"
		task.stop_reason = reason
		task.stop_requested.set()
		_log(task, reason)


def _execute_rescore(task: WorkbenchTask, config: dict) -> None:
	from openjob.ai.scorer import score_jobs

	score_config = dict(config)
	score_config["_workbench_stop_event"] = task.stop_requested
	score_config["_workbench_log"] = lambda message: _log(task, message)
	score_config["_workbench_score_progress"] = lambda state: _record_score_progress(task, state)
	_log(task, "开始重新评分")
	score_jobs(score_config, rescore_filtered=True)


def _execute_score(task: WorkbenchTask, config: dict) -> None:
	from openjob.ai.scorer import score_jobs

	run_id = str(config.get("_score_run_id") or "")
	options = config.get("_score_options", {}) if isinstance(config.get("_score_options"), dict) else {}
	db_path = DATA_DIR / "openjob.db"

	def checkpoint(state: dict) -> None:
		remaining = [str(job_id) for job_id in state.get("remaining_job_ids", []) if str(job_id)]
		status = str(state.get("status") or "running")
		update_scoring_run(
			db_path,
			run_id,
			status=status,
			remaining_job_ids=remaining,
			progress={**task.metrics, "remaining": len(remaining)},
			pause_reason=str(state.get("pause_reason") or "") if status == "paused" else None,
		)
		if status == "paused":
			task_runner.set_stop_reason(task, str(state.get("pause_reason") or "评分任务已暂停"))
			task.stop_requested.set()

	score_config = dict(config)
	score_config["_workbench_stop_event"] = task.stop_requested
	score_config["_workbench_log"] = lambda message: _log(task, message)
	score_config["_workbench_score_progress"] = lambda state: _record_score_progress(task, state)
	score_config["_workbench_score_checkpoint"] = checkpoint
	_log(task, f"开始单独 AI 评分：{len(options.get('job_ids', []))} 个岗位")
	try:
		score_jobs(
			score_config,
			scope="selected",
			limit=None,
			job_ids=list(options.get("job_ids", [])),
			force_rescore=bool(options.get("force_rescore")),
		)
	except Exception as exc:
		update_scoring_run(db_path, run_id, status="failed", error=str(exc)[:1000])
		raise


def _shared_delivery_queue_lock(task: WorkbenchTask) -> Lock:
	"""Share one lock across monitor and active delivery queues so pending_deliveries is never raced."""
	lock = task.context.get("delivery_queue_lock") or task.context.get("monitor_queue_lock")
	if lock is None:
		lock = Lock()
	task.context["delivery_queue_lock"] = lock
	task.context["monitor_queue_lock"] = lock
	return lock


def _queue_monitor_delivery(
	task: WorkbenchTask,
	job_ids: list[str],
	*,
	direct_send: bool = False,
	boss_default: bool = False,
	generate_only: bool = False,
) -> dict:
	"""Queue confirmed jobs on a task that is already in its monitor loop."""
	queue_lock = _shared_delivery_queue_lock(task)
	with queue_lock:
		pending = task.context.setdefault("pending_deliveries", [])
		queued_ids = {
			str(job_id)
			for batch in pending
			for job_id in batch.get("job_ids", [])
		}
		new_ids = [job_id for job_id in job_ids if job_id not in queued_ids]
		if new_ids:
			batch: dict = {"job_ids": new_ids, "direct_send": direct_send}
			if boss_default:
				batch["boss_default"] = True
			if generate_only:
				batch["generate_only"] = True
			pending.append(batch)
			_log(task, f"监测期间新增 {len(new_ids)} 个确认投递岗位，已加入发送队列")
	wakeup_event = task.context.get("monitor_wakeup_event")
	if isinstance(wakeup_event, Event):
		wakeup_event.set()
	return _runner_snapshot_of(task)


def _take_monitor_deliveries(task: WorkbenchTask) -> list[dict]:
	queue_lock = task.context.get("delivery_queue_lock") or task.context.get("monitor_queue_lock")
	if queue_lock is None:
		return []
	with queue_lock:
		pending = list(task.context.get("pending_deliveries", []))
		task.context["pending_deliveries"] = []
	return pending


def _execute_monitor(task: WorkbenchTask, config: dict, *, initial_cooldown: bool = False) -> None:
	from openjob.executor.monitor import (
		get_effective_monitor_interval_minutes,
		monitor_and_send_resumes,
	)
	if _stop_for_active_platform_lock(task):
		return

	monitor_config = dict(config)
	monitor_config["_workbench_stop_event"] = task.stop_requested
	interval_min = get_effective_monitor_interval_minutes(config)
	interval_sec = max(interval_min * 60, 1)
	_shared_delivery_queue_lock(task)
	wakeup_event = task.context.setdefault("monitor_wakeup_event", Event())
	task.context["monitoring"] = True
	try:
		if initial_cooldown and wait_for_initial_monitor_cooldown(task, config, _log):
			return
		while not task.stop_requested.is_set():
			for batch in _take_monitor_deliveries(task):
				deliver_config = dict(config)
				deliver_config["_workbench_job_ids"] = batch.get("job_ids", [])
				if batch.get("direct_send"):
					deliver_config["_workbench_skip_greeting"] = True
				if batch.get("boss_default"):
					deliver_config["_workbench_skip_greeting"] = True
					deliver_config["_workbench_boss_default"] = True
				if batch.get("generate_only"):
					deliver_config["_workbench_generate_only"] = True
				_log(task, f"处理监测期间新增的 {len(deliver_config['_workbench_job_ids'])} 个投递岗位")
				_execute_deliver(task, deliver_config)
				if task.stop_requested.is_set():
					return
			_log(task, "执行一轮监测")
			summary = monitor_and_send_resumes(monitor_config)
			if task.stop_requested.is_set():
				return
			stop_reason = summary.get("stop_reason")
			if stop_reason:
				reason_labels = {
					"captcha": "验证码",
					"rate_limit": "频率限制",
					"blocked": "账号或请求被拦截",
					"consecutive_page_failures": "连续页面失败",
					"daily_platform_page_limit": "单日平台页面访问上限",
					"persistent_risk_lock": "平台安全锁冷却",
				}
				reason = f"监测已安全停止：检测到{reason_labels.get(stop_reason, '风险信号')}"
				task_runner.set_stop_reason(task, reason)
				task.stop_requested.set()
				_log(task, reason)
				return
			_log(task, f"本轮监测完成，{interval_min:g} 分钟后再次检查")
			wakeup_event.wait(interval_sec)
			wakeup_event.clear()
	finally:
		task.context["monitoring"] = False
		task.context.pop("monitor_wakeup_event", None)
		task.context.pop("monitor_queue_lock", None)


def _execute_full(task: WorkbenchTask, config: dict) -> None:
	db = _get_web_db()
	try:
		deferred_job_ids = [str(job["id"]) for job in get_jobs_with_delivery_backlog(db)]
	finally:
		db.close()
	if deferred_job_ids:
		_log(task, f"优先续发上次已确认但未完成的 {len(deferred_job_ids)} 个岗位")
		deferred_config = load_config(CONFIG_PATH)
		deferred_config["_workbench_job_ids"] = deferred_job_ids
		deferred_config["_workbench_skip_greeting"] = True
		_execute_deliver(task, deferred_config)
		if task.stop_requested.is_set():
			return

	full_collection_config = dict(config)
	try:
		configured_options = full_collection_config.get("_collection_options")
		if not isinstance(configured_options, dict):
			configured_options = normalize_collection_options(full_collection_config, None)
		full_collection_config["_collection_options"] = {
			**configured_options,
			"auto_score": True,
		}
	except ValueError as exc:
		if "不支持已启用的智联招聘" in str(exc):
			raise
		# Keep the legacy executor path available for callers/tests that supply
		# an intentionally minimal config and replace collection externally.
		full_collection_config.pop("_collection_options", None)
	_execute_collect(task, full_collection_config)
	if task.stop_requested.is_set():
		return

	db = _get_web_db()
	try:
		threshold = int(config.get("scoring", {}).get("threshold", 71) or 71)
		pending_confirmation = _get_confirmable_jobs(db, threshold)
	finally:
		db.close()
	if not pending_confirmation:
		task.context["waiting_confirmation"] = False
		task.context["confirmation_complete"] = True
		_log(task, "没有待确认岗位，流程结束")
		return

	confirmation_event = Event()
	task.context["confirmation_event"] = confirmation_event
	task.context["waiting_confirmation"] = True
	if task.context.get("delivery_requested"):
		confirmation_event.set()
	_log(task, "等待前端确认投递")
	while not task.stop_requested.is_set() and not confirmation_event.wait(0.5):
		pass
	if task.stop_requested.is_set():
		return

	job_ids = [str(job_id) for job_id in task.context.get("confirmed_job_ids", []) if str(job_id)]
	task.context["waiting_confirmation"] = False
	task.context["confirmation_complete"] = True
	task.context["delivery_requested"] = False
	if not job_ids:
		_log(task, "未收到前端确认岗位，流程结束")
		return

	_log(task, f"前端已确认 {len(job_ids)} 个岗位，继续投递")
	if _wait_for_collection_delivery_cooldown(task, config):
		return
	# The user may adjust the daily limit or other send settings while reviewing
	# jobs. Reload immediately before delivery instead of using the task-start snapshot.
	deliver_config = load_config(CONFIG_PATH)
	deliver_config["_workbench_job_ids"] = job_ids
	if task.context.pop("confirmed_boss_default", False):
		deliver_config["_workbench_skip_greeting"] = True
		deliver_config["_workbench_boss_default"] = True
	if task.context.pop("confirmed_generate_only", False):
		deliver_config["_workbench_generate_only"] = True
	_execute_deliver(task, deliver_config)
	if task.stop_requested.is_set():
		return
	_execute_monitor(task, load_config(CONFIG_PATH), initial_cooldown=True)


def _queue_active_delivery(
	task: WorkbenchTask,
	job_ids: list[str],
	*,
	direct_send: bool,
	boss_default: bool = False,
	generate_only: bool = False,
) -> tuple[dict, list[str]]:
	"""Append jobs to the currently running single delivery worker."""
	queue_lock = _shared_delivery_queue_lock(task)
	with queue_lock:
		if not task.context.get("delivering"):
			raise TaskAlreadyRunningError("当前发送任务即将结束，请稍后重试")
		scheduled_ids = task.context.setdefault("delivery_scheduled_ids", set())
		new_ids = [job_id for job_id in job_ids if job_id not in scheduled_ids]
		already_queued_count = len(job_ids) - len(new_ids)
		if new_ids:
			batch = {"job_ids": new_ids, "direct_send": direct_send}
			if boss_default:
				batch["boss_default"] = True  # 仅 boss_default 时带键，保持既有队列字典形状
			if generate_only:
				batch["generate_only"] = True
			task.context.setdefault("pending_deliveries", []).append(batch)
			scheduled_ids.update(new_ids)
			_log(task, f"新增 {len(new_ids)} 个岗位，已加入当前发送队列")
		elif already_queued_count:
			_log(task, f"所选 {already_queued_count} 个岗位已在当前发送队列中")
	payload = _runner_snapshot_of(task)
	payload["queued_count"] = len(new_ids)
	payload["already_queued_count"] = already_queued_count
	return payload, new_ids


def _take_active_delivery(task: WorkbenchTask) -> dict | None:
	queue_lock = task.context.get("delivery_queue_lock") or task.context.get("monitor_queue_lock")
	if queue_lock is None:
		return None
	with queue_lock:
		pending = task.context.setdefault("pending_deliveries", [])
		if pending:
			return pending.pop(0)
		task.context["delivering"] = False
		return None


def _execute_deliver(task: WorkbenchTask, config: dict) -> None:
	"""Run one delivery worker and drain batches queued while it is active."""
	if _stop_for_active_platform_lock(task):
		return
	queue_lock = _shared_delivery_queue_lock(task)
	with queue_lock:
		task.context["delivering"] = True
		task.context.setdefault("pending_deliveries", [])
		task.context.setdefault("delivery_scheduled_ids", set()).update(
			str(job_id) for job_id in config.get("_workbench_job_ids", []) if str(job_id)
		)

	current_config = config
	try:
		while not task.stop_requested.is_set():
			_execute_deliver_batch(task, current_config)
			if task.stop_requested.is_set():
				return
			batch = _take_active_delivery(task)
			if not batch:
				return
			current_config = dict(config)
			current_config["_workbench_job_ids"] = batch.get("job_ids", [])
			if batch.get("direct_send"):
				current_config["_workbench_skip_greeting"] = True
			else:
				current_config.pop("_workbench_skip_greeting", None)
			if batch.get("boss_default"):
				current_config["_workbench_skip_greeting"] = True
				current_config["_workbench_boss_default"] = True
			else:
				current_config.pop("_workbench_boss_default", None)
			if batch.get("generate_only"):
				current_config["_workbench_generate_only"] = True
			else:
				current_config.pop("_workbench_generate_only", None)
			_log(task, f"继续处理队列中的 {len(current_config['_workbench_job_ids'])} 个岗位")
	finally:
		with queue_lock:
			task.context["delivering"] = False
			task.context.pop("delivery_scheduled_ids", None)
			if not task.context.get("monitoring"):
				task.context.pop("pending_deliveries", None)


def _stop_for_active_platform_lock(task: WorkbenchTask) -> bool:
	db = _get_web_db()
	try:
		lock = get_active_platform_safety_lock(db)
	finally:
		db.close()
	if not lock:
		return False
	reason = "为了账户安全，平台风险冷却尚未结束，已停止本次平台访问"
	task.stop_reason = reason
	task.stop_requested.set()
	_log(task, reason)
	return True


def _wait_for_collection_delivery_cooldown(task: WorkbenchTask, config: dict) -> bool:
	completed_at = task.context.get("boss_collection_completed_monotonic")
	if not isinstance(completed_at, (int, float)):
		return False
	collection_config = config.get("collection", {})
	selected_minutes = task.context.get("boss_delivery_cooldown_minutes")
	if not isinstance(selected_minutes, (int, float)):
		if (
			"delivery_cooldown_min_minutes" in collection_config
			or "delivery_cooldown_max_minutes" in collection_config
		):
			try:
				minimum = max(float(collection_config.get("delivery_cooldown_min_minutes", 5)), 0)
			except (TypeError, ValueError):
				minimum = 5
			try:
				maximum = max(float(collection_config.get("delivery_cooldown_max_minutes", 15)), 0)
			except (TypeError, ValueError):
				maximum = 15
			minimum, maximum = sorted((minimum, maximum))
			selected_minutes = random.uniform(minimum, maximum)
		else:
			# Compatibility with configurations saved before random cooldown ranges.
			try:
				selected_minutes = max(float(collection_config.get("delivery_cooldown_minutes", 10)), 0)
			except (TypeError, ValueError):
				selected_minutes = 10
		task.context["boss_delivery_cooldown_minutes"] = selected_minutes
	cooldown_seconds = float(selected_minutes) * 60
	remaining = max(cooldown_seconds - (time.monotonic() - completed_at), 0)
	if remaining <= 0:
		return False
	_log(task, f"为了账户安全，BOSS 采集结束后冷却 {remaining / 60:.1f} 分钟再开始 BOSS 投递")
	if task.stop_requested.wait(remaining):
		_log(task, "采集到投递的安全冷却已取消")
		return True
	return False


def _execute_deliver_batch(task: WorkbenchTask, config: dict) -> None:
	from openjob.ai.greeter import generate_greetings
	from openjob.executor.sender import send_greetings

	config = dict(config)
	config["_workbench_stop_event"] = task.stop_requested
	config["_workbench_log"] = lambda message: _log(task, message)
	selected_job_ids = [str(job_id) for job_id in config.get("_workbench_job_ids", []) if str(job_id)]
	if not config.get("_workbench_skip_greeting"):
		_log(task, "生成招呼语")
		generated_count = generate_greetings(config)
		_log(task, f"招呼语生成完成：{generated_count}/{len(selected_job_ids) or generated_count}")
		if task.stop_requested.is_set():
			return
		if selected_job_ids and generated_count != len(selected_job_ids):
			raise RuntimeError(
				f"招呼语生成失败：选择 {len(selected_job_ids)} 个岗位，仅成功生成 {generated_count} 条；未发送任何消息"
			)
	if config.get("_workbench_generate_only"):
		# 两段式投递：生成阶段到此为止，招呼语停在「待发送招呼语」供人工审阅；
		# 发送由用户审阅后显式确认（direct_send）进入发送队列。
		_log(task, "已生成全部招呼语并暂停等待人工审阅（本任务未发送任何内容）")
		return
	_log(task, "发送招呼语")
	# The workbench must obey the same send window and day-off guard as the CLI.
	# ``force`` remains an explicit CLI-only override and is never implied by a
	# browser button click.
	sent_count = send_greetings(config, force=False)
	report = config.get("_workbench_send_report", {})
	failed_count = int(report.get("failed_count", 0) or 0)
	deferred_count = int(report.get("deferred_count", 0) or 0)
	quota_deferred_count = min(
		int(report.get("quota_deferred_count", 0) or 0),
		deferred_count,
	)
	paused_count = max(deferred_count - quota_deferred_count, 0)
	task.metrics.update({
		"send_requested": int(report.get("requested_count", len(selected_job_ids)) or 0),
		"send_success": int(report.get("sent_count", sent_count) or 0),
		"send_failed": failed_count,
		"send_deferred": deferred_count,
		"send_quota_deferred": quota_deferred_count,
		"send_already_today": int(report.get("already_sent", 0) or 0),
		"send_daily_limit": int(report.get("daily_limit", 0) or 0),
		"send_remaining_quota": int(report.get("remaining_quota", 0) or 0),
	})
	total_count = len(selected_job_ids) or sent_count + failed_count + deferred_count
	_log(
		task,
		f"招呼语发送结果：成功 {sent_count}，失败 {failed_count}，待下次发送 {deferred_count}（共 {total_count}）",
	)
	if sent_count:
		try:
			from openjob.notify import notify_desktop

			notify_desktop(
				f"投递完成：成功 {sent_count} 条",
				f"失败 {failed_count}，待下次发送 {deferred_count}；今日剩余额度 {int(report.get('remaining_quota', 0) or 0)} 封",
				config,
			)
		except Exception:
			pass
	if failed_count:
		_log(task, f"{failed_count} 个岗位发送失败已单独记录，继续后续流程")
	if quota_deferred_count:
		_log(task, f"{quota_deferred_count} 个岗位因今日发送额度未执行，已保留在“待发送招呼语”")
	if paused_count:
		_log(task, f"{paused_count} 个岗位本轮未执行，已保留在“待发送招呼语”")

	stop_reason = report.get("stop_reason")
	if stop_reason:
		task.stop_reason = str(stop_reason)
	if stop_reason in {"captcha", "rate_limit", "blocked", "consecutive_errors"}:
		reason_labels = {
			"captcha": "验证码",
			"rate_limit": "频率限制",
			"blocked": "账号或请求被拦截",
			"consecutive_errors": "连续错误过多",
		}
		raise RuntimeError(f"发送已安全暂停：检测到{reason_labels[stop_reason]}")


task_runner._executors.update({
	"full": _execute_full,
	"collect": _execute_collect,
	"rescore": _execute_rescore,
	"score": _execute_score,
	"monitor": _execute_monitor,
	"deliver": _execute_deliver,
})


def _scheduled_collection_preflight(mode: str, config: dict, options: dict) -> list[str]:
	"""Run full due-time checks; a bad environment skips instead of retrying."""
	messages = _preflight_messages(mode, config, options)
	if messages:
		return messages
	db = _get_web_db()
	try:
		lock = get_active_platform_safety_lock(db)
	finally:
		db.close()
	if lock:
		return [f"平台风控锁生效：{lock.get('reason') or '请稍后再试'}"]
	try:
		return error_messages(collect_preflight_checks(mode, config, options))
	except Exception:
		return ["启动检查失败，请检查浏览器（Chrome / Edge）、平台页面和 AI 配置"]


def _scheduled_collection_notify(title: str, message: str, _task: dict) -> bool:
	from openjob.notify import notify_desktop
	return notify_desktop(title, message, load_config(CONFIG_PATH))


scheduled_collection_scheduler = ScheduledCollectionScheduler(
	db_path_provider=lambda: DATA_DIR / "openjob.db",
	config_loader=lambda: load_config(CONFIG_PATH),
	task_runner=task_runner,
	task_config_builder=_task_config,
	preflight=_scheduled_collection_preflight,
	notify=_scheduled_collection_notify,
)


def _optional_float_param(name: str, *, minimum: float = 0, maximum: float | None = None):
	raw_value = request.params.get(name)
	if raw_value in (None, ""):
		return None
	try:
		value = float(raw_value)
	except (TypeError, ValueError) as exc:
		raise ValueError(f"{name} 必须是数字") from exc
	if not math.isfinite(value):
		raise ValueError(f"{name} 必须是有限数字")
	if value < minimum or (maximum is not None and value > maximum):
		raise ValueError(f"{name} 超出允许范围")
	return value


def _integer_param(name: str, default: int, *, minimum: int, maximum: int | None = None):
	raw_value = request.params.get(name, str(default))
	try:
		value = int(raw_value)
	except (TypeError, ValueError) as exc:
		raise ValueError(f"{name} 必须是整数") from exc
	if value < minimum or (maximum is not None and value > maximum):
		raise ValueError(f"{name} 超出允许范围")
	return value


def _active_task_mutation_error():
	active = task_runner.status().get("active")
	if not active:
		return None
	return _json_response({
		"error": f"当前后台任务「{active.get('label', '未知任务')}」仍在运行，请停止或等待结束后再修改岗位状态",
		"code": "active_task_conflict",
		"task_id": active.get("id"),
	}, 409)


# ---------- 简历素材库路径基准（set_base_dir 后随 BASE_DIR 走） ----------

MATERIALS_DATA_DIR = DATA_DIR


# ─── Domain Route Modules (registered before SPA catch-all) ─
from openjob.web.routes import register_domain_routes
from openjob.web.routes.resume import material_library_lock
from openjob.web.routes.stats import ERROR_CATEGORY_RULES

_exported_routes = register_domain_routes(app, sys.modules[__name__])
health = _exported_routes["health"]


# ─── Static Files + SPA Fallback ─────────────────────────

_STATIC_MIME_TYPES = {
	".css": "text/css; charset=utf-8",
	".cjs": "text/javascript; charset=utf-8",
	".html": "text/html; charset=utf-8",
	".js": "application/javascript; charset=utf-8",
	".json": "application/json; charset=utf-8",
	".mjs": "application/javascript; charset=utf-8",
	".svg": "image/svg+xml",
}


def _serve_static(filename: str, root: Path):
	"""Serve static assets with stable MIME types while retaining range/cache support."""
	mimetype = _STATIC_MIME_TYPES.get(Path(filename).suffix.lower(), "auto")
	return static_file(filename, root=str(root), mimetype=mimetype)


@app.route("/hr-avatars/<filename>")
def serve_hr_avatar(filename):
	# HR 头像（个人照片）：文件名白名单防穿越，规则与公司 Logo 路由一致
	if not re.fullmatch(r"[0-9a-f]{16}\.(?:png|jpg|webp|gif)", str(filename)):
		return _json_response({"error": "Not found"}, 404)
	return _serve_static(filename, DATA_DIR / "assets" / "hr_avatars")


@app.route("/company-logos/<filename>")
def serve_company_logo(filename):
	# 只放行采集端落盘的公司 Logo（sha1 前 16 位 hex + 图片扩展名），
	# 正则白名单即路径穿越防护（_serve_static 的 static_file 另有校验）
	if not re.fullmatch(r"[0-9a-f]{16}\.(?:png|jpg|webp|gif)", str(filename)):
		return _json_response({"error": "Not found"}, 404)
	return _serve_static(filename, DATA_DIR / "assets" / "logos")


@app.route("/assets/<filepath:path>")
def serve_assets(filepath):
	return _serve_static(filepath, FRONTEND_DIR / "assets")


@app.route("/")
@app.route("/<filepath:path>")
def serve_spa(filepath="index.html"):
	if str(filepath).startswith("api/"):
		return _json_response({"error": "Not found"}, 404)

	# Try serving the exact file first (strictly inside FRONTEND_DIR to avoid path traversal oracle)
	file_path = FRONTEND_DIR / filepath
	if _is_path_within(file_path, FRONTEND_DIR) and file_path.is_file():
		return _serve_static(filepath, FRONTEND_DIR)
	# SPA fallback: return index.html for all non-API routes
	return _serve_static("index.html", FRONTEND_DIR)


# ─── Error Handlers ──────────────────────────────────────

@app.error(404)
def error404(error):
	if request.path.startswith("/api/"):
		response.content_type = "application/json; charset=utf-8"
		return json.dumps({"error": "Not found"}, ensure_ascii=False)
	# SPA fallback for non-API 404s
	return _serve_static("index.html", FRONTEND_DIR)


@app.error(500)
def error500(error):
	response.content_type = "application/json; charset=utf-8"
	return json.dumps({"error": str(error.body)}, ensure_ascii=False)


# ─── Run ─────────────────────────────────────────────────



class _GzipMiddleware:
	"""WSGI 中间件：对 JS/CSS/JSON/SVG 响应做 gzip，静态资源传输体积约降 3 倍。"""

	_COMPRESSIBLE = ("javascript", "css", "json", "svg")
	_MIN_SIZE = 1024

	def __init__(self, wrapped):
		self.wrapped = wrapped

	def __call__(self, environ, start_response):
		accepts = environ.get("HTTP_ACCEPT_ENCODING", "")
		http_accept = environ.get("HTTP_ACCEPT", "")
		path_info = environ.get("PATH_INFO", "")
		if (
			"gzip" not in accepts.lower()
			or environ.get("REQUEST_METHOD") == "HEAD"
			or "text/event-stream" in http_accept.lower()
			or path_info.endswith("/stream")
		):
			return self.wrapped(environ, start_response)

		status_headers: dict = {}

		def sr(status, headers, exc_info=None):
			status_headers["status"] = status
			status_headers["headers"] = list(headers)

		app_iter = self.wrapped(environ, sr)
		try:
			body = b"".join(
				chunk if isinstance(chunk, (bytes, bytearray)) else str(chunk).encode("utf-8")
				for chunk in app_iter
			)
		finally:
			if hasattr(app_iter, "close"):
				try:
					app_iter.close()
				except Exception:
					pass

		status = status_headers.get("status", "200 OK")
		raw_headers = status_headers.get("headers", [])
		headers_lower = {k.lower(): v for k, v in raw_headers}
		content_type = headers_lower.get("content-type", "")
		status_code = int(status.split(" ", 1)[0]) if status[:3].isdigit() else 200
		already_encoded = "content-encoding" in headers_lower
		if (
			status_code != 200
			or already_encoded
			or not any(t in content_type for t in self._COMPRESSIBLE)
			or len(body) < self._MIN_SIZE
		):
			start_response(status, raw_headers)
			return [body]

		import gzip as _gzip

		compressed = _gzip.compress(body, 6)
		out_headers = [(k, v) for k, v in raw_headers if k.lower() not in ("content-length", "vary")]
		existing_vary = headers_lower.get("vary", "")
		vary_val = f"{existing_vary}, Accept-Encoding" if existing_vary and "accept-encoding" not in existing_vary.lower() else (existing_vary or "Accept-Encoding")
		out_headers.append(("Vary", vary_val))
		out_headers.append(("Content-Encoding", "gzip"))
		out_headers.append(("Content-Length", str(len(compressed))))
		start_response(status, out_headers)
		return [compressed]

def run_server(host: str = "127.0.0.1", port: int = 8686, open_browser: bool = True):
	"""Start the web server."""
	register_allowed_host(host)
	wrapped = _GzipMiddleware(app)
	try:
		httpd = make_server(host, port, wrapped, server_class=ThreadingWSGIServer)
	except OSError as exc:
		if exc.errno in {errno.EADDRINUSE, 10048, 10013}:
			raise OSError(
				exc.errno,
				f"端口 {host}:{port} 已被其他程序占用，请关闭旧的 OpenJob 窗口或使用 --port 指定其他端口。",
			) from exc
		raise

	with httpd:
		if open_browser:
			import webbrowser
			import threading

			def _open():
				time.sleep(1)
				webbrowser.open(f"http://{host}:{port}")

			threading.Thread(target=_open, daemon=True).start()

		print(f"Serving on http://{host}:{port}")
		scheduled_collection_scheduler.start()
		try:
			httpd.serve_forever()
		finally:
			scheduled_collection_scheduler.stop()
