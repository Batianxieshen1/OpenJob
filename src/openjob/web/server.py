"""OpenJob Web Server - Bottle HTTP service + API routes.

Serves:
- /api/* → JSON data endpoints
- /* → Frontend static files (dist/)
"""

import json
import math
import mimetypes
import os
import random
import re
import sqlite3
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

task_runner = WorkbenchTaskRunner()
job_mutation_lock = Lock()
config_lock = RLock()
task_log_lock = Lock()
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
	"""Handle Chrome preconnect sockets without blocking other requests."""

	daemon_threads = True
	allow_reuse_address = True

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


# ─── Health ───────────────────────────────────────────────

@app.route("/api/market/stats")
def api_market_stats():
	scope = request.params.get("scope", "all").strip()
	if scope not in {"all", "pass", "filtered"}:
		scope = "all"
	where = {
		"all": "deleted_at IS NULL",
		"pass": (
			"deleted_at IS NULL AND status IN ("
			"'ready', 'approved', 'sent', 'replied', 'needs_resume', 'resume_sent', "
			"'follow_up_sent', 'interview', 'offer', 'hr_rejected', 'closed')"
		),
		"filtered": "deleted_at IS NULL AND status = 'filtered'",
	}[scope]
	db = _get_web_db()
	try:
		rows = db.execute(
			f"SELECT company, salary, city, education, experience, recruitment_type, source_platform, jd, "
			f"company_logo_path FROM jobs WHERE {where}"
		).fetchall()
	finally:
		db.close()
	from openjob.web.market_stats import compute_market_stats

	result = compute_market_stats([dict(r) for r in rows])
	result["scope"] = scope
	return _json_response(result)


@app.route("/api/usage/summary")
def api_usage_summary():
	days = request.params.get("days", "7")
	try:
		days = max(1, min(int(days), 90))
	except ValueError:
		days = 7
	from openjob.ai.usage import summarize_usage

	return _json_response(summarize_usage(days, usage_file=DATA_DIR / "usage.jsonl"))


@app.route("/api/health")
def health():
	return _json_response({"status": "ok", "version": __version__})


# ─── Dashboard APIs ──────────────────────────────────────

@app.route("/api/funnel")
def api_funnel():
	db = _get_web_db()
	try:
		data = get_funnel_stats(db)
		return _json_response(data)
	finally:
		db.close()


@app.route("/api/stats")
def api_stats():
	db = _get_web_db()
	try:
		data = get_stats(db)
		return _json_response(data)
	finally:
		db.close()


@app.route("/api/hr-stats")
def api_hr_stats():
	"""按 公司+HR 聚合本地会话台账（conversations）：近期沟通次数与最近时间。

	零采集——数据来自 monitor 的回流记录；Boss 聊天页无"沟通 N 次"计数面板
	（2026-10-05 S0），本地台账即 B 方案指标的权威来源。
	"""
	# 中文参数经 Bottle 的 latin-1 解码会乱码（WSGI QUERY_STRING 复现），
	# 直接按 UTF-8 手动解析原始查询串
	from urllib.parse import parse_qs

	query_values = parse_qs(request.query_string or "", encoding="utf-8")
	company = str(query_values.get("company", [""])[0]).strip()
	hr_name = str(query_values.get("hr_name", [""])[0]).strip()
	if not company or not hr_name:
		return _json_response({"error": "company 与 hr_name 必填"}, 400)
	db = _get_web_db()
	try:
		row = db.execute(
			"SELECT COUNT(*) AS messages, MAX(updated_at) AS last_at FROM conversations "
			"WHERE company = ? AND hr_name = ?",
			(company, hr_name),
		).fetchone()
		return _json_response({
			"company": company,
			"hr_name": hr_name,
			"messages": int(row["messages"] or 0),
			"last_at": row["last_at"],
		})
	finally:
		db.close()


@app.route("/api/trends")
def api_trends():
	try:
		days = int(request.params.get("days", 7))
	except (TypeError, ValueError):
		days = 7
	days = min(max(days, 1), 30)
	db = _get_web_db()
	try:
		from openjob.db import get_weekly_trends

		return _json_response(get_weekly_trends(db, days))
	finally:
		db.close()


@app.route("/api/activity")
def api_activity():
	try:
		days = _integer_param("days", 7, minimum=1, maximum=365)
	except ValueError as exc:
		return _json_response({"error": str(exc)}, 400)
	db = _get_web_db()
	try:
		data = get_daily_activity(db, days)
		return _json_response(data)
	finally:
		db.close()


@app.route("/api/jobs")
def api_jobs():
	try:
		deleted = request.params.get("deleted", "active").strip()
		limit = int(request.params.get("limit", 100))
		offset = int(request.params.get("offset", 0))
		if deleted not in {"active", "only", "all"} or not 1 <= limit <= 500 or offset < 0:
			raise ValueError("岗位查询参数无效")
	except (TypeError, ValueError) as exc:
		return _json_response({"error": str(exc)}, 400)

	db = _get_web_db()
	try:
		jobs, total = query_jobs(db, deleted=deleted, limit=limit, offset=offset)
		# 推荐页计划 §9.4：多来源标签（缺 observation 时回退 source_channel，不崩溃）
		from openjob.db import get_job_source_summaries

		summaries = get_job_source_summaries(db, [str(job.get("id")) for job in jobs])
		for job in jobs:
			summary = summaries.get(str(job.get("id"))) or {}
			job["source_channels"] = summary.get("source_channels") or [str(job.get("source_channel") or "search")]
			job["source_labels"] = summary.get("source_labels") or []
			job["source_observations"] = summary.get("source_observations") or []
		# HR 沟通台账（阶段3，2026-10-20 修正）：conversations.job_id 是 monitor
		# 记录时已建立的精确关联（老岗位 hr_name 为空、按公司+HR 配对连不上）——
		# 以 job_id 聚合为主；会话里记录的 HR 姓名/公司回填为该岗位的展示字段；
		# 仅当 job_id 未命中时用 公司+HR 配对兜底（跨岗位同 HR 的会话）。
		job_id_keys = [str(job.get("id") or "") for job in jobs]
		hr_stats_by_job: dict[str, tuple[int, str | None, str, str]] = {}
		if job_id_keys:
			placeholders = ",".join("?" for _ in job_id_keys)
			for row in db.execute(
				f"SELECT job_id, COUNT(*) AS messages, MAX(updated_at) AS last_at, "
				f"MAX(hr_name) AS hr_name, MAX(company) AS company "
				f"FROM conversations WHERE job_id IN ({placeholders}) GROUP BY job_id",
				job_id_keys,
			).fetchall():
				hr_stats_by_job[str(row["job_id"])] = (
					int(row["messages"] or 0), row["last_at"],
					str(row["hr_name"] or ""), str(row["company"] or ""),
				)
		for job in jobs:
			job_id = str(job.get("id") or "")
			if job_id in hr_stats_by_job:
				messages, last_at, chat_hr_name, _chat_company = hr_stats_by_job[job_id]
				job["hr_messages"] = messages
				job["hr_last_at"] = last_at
				# 岗位行 hr_name 为空（旧采集）时用会话记录的姓名作展示值
				# （仅响应层：不写回数据库列；头像走首字占位）
				if messages > 0 and not str(job.get("hr_name") or "").strip() and chat_hr_name:
					job["hr_name"] = chat_hr_name
				continue
			pair = (str(job.get("company") or "").strip(), str(job.get("hr_name") or "").strip())
			job["hr_messages"] = 0
			job["hr_last_at"] = None
		# 公司+HR 配对兜底（针对本轮未按 job_id 命中、但有 HR 姓名的岗位）
		hr_pairs = sorted({
			(str(job.get("company") or "").strip(), str(job.get("hr_name") or "").strip())
			for job in jobs
			if str(job.get("hr_name") or "").strip() and str(job.get("id") or "") not in hr_stats_by_job
		})
		if hr_pairs:
			hr_stats: dict[tuple[str, str], tuple[int, str | None]] = {}
			for start in range(0, len(hr_pairs), 200):
				chunk = hr_pairs[start:start + 200]
				pair_sql = " OR ".join(["(company = ? AND hr_name = ?)"] * len(chunk))
				pair_params = [value for pair in chunk for value in pair]
				agg_rows = db.execute(
					f"SELECT company, hr_name, COUNT(*) AS messages, MAX(updated_at) AS last_at "
					f"FROM conversations WHERE {pair_sql} GROUP BY company, hr_name",
					pair_params,
				).fetchall()
				for r in agg_rows:
					hr_stats[(str(r["company"]).strip(), str(r["hr_name"]).strip())] = (
						int(r["messages"] or 0), r["last_at"]
					)
			for job in jobs:
				job_id = str(job.get("id") or "")
				if job_id in hr_stats_by_job and int(job.get("hr_messages") or 0) > 0:
					continue  # job_id 命中优先生效，避免双计
				if str(job.get("id") or "") not in hr_stats_by_job:
					key = (str(job.get("company") or "").strip(), str(job.get("hr_name") or "").strip())
					messages, last_at = hr_stats.get(key, (0, None))
					job["hr_messages"] = messages
					job["hr_last_at"] = last_at
		response.headers["X-Total-Count"] = str(total)
		return _json_response(jobs)
	finally:
		db.close()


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


@app.route("/api/jobs/search")
def api_job_search():
	try:
		minimum_score = _optional_float_param("min_score", maximum=100)
		salary_min = _optional_float_param("salary_min")
		salary_max = _optional_float_param("salary_max")
		limit = _integer_param("limit", 15, minimum=1, maximum=100)
		offset = _integer_param("offset", 0, minimum=0)
		if salary_min is not None and salary_max is not None and salary_min > salary_max:
			raise ValueError("最低薪资不能高于最高薪资")
		created_within = request.params.get("created_within", "").strip()
		if created_within and created_within not in {"today", "3d", "7d"}:
			raise ValueError("created_within 参数无效")
		recruitment_type = request.params.get("recruitment_type", "").strip()
		if recruitment_type and recruitment_type not in {"campus", "experienced", "unknown"}:
			raise ValueError("recruitment_type 参数无效")
		education_filter = (request.query.getunicode("education") or "").strip()
		if education_filter and education_filter not in {"博士", "硕士", "本科", "大专", "不限", "其他", "unknown"}:
			raise ValueError("education 参数无效")
		sort_by = request.params.get("sort_by", "created_at").strip()
		if sort_by not in {"salary", "education", "score", "status", "hr_active", "created_at"}:
			raise ValueError("sort_by 参数无效")
		sort_order = request.params.get("sort_order", "desc").strip().lower()
		if sort_order not in {"asc", "desc"}:
			raise ValueError("sort_order 参数无效")
	except ValueError as exc:
		return _json_response({"error": str(exc)}, 400)

	query = "SELECT * FROM jobs"
	conditions = ["deleted_at IS NULL"]
	params = []
	keyword = (request.query.getunicode("q") or "").strip()
	status_filter = request.params.get("status", "").strip()
	if keyword:
		conditions.append("(title LIKE ? OR company LIKE ? OR jd LIKE ? OR score_reason LIKE ?)")
		keyword_param = f"%{keyword}%"
		params.extend([keyword_param] * 4)
	if minimum_score is not None:
		conditions.append("score >= ?")
		params.append(minimum_score)
	if status_filter:
		conditions.append("status = ?")
		params.append(status_filter)
	source_platform = request.params.get("source_platform", "").strip()
	if source_platform:
		if source_platform not in {"boss", "zhilian", "51job"}:
			return _json_response({"error": "source_platform 参数无效"}, 400)
		conditions.append("COALESCE(source_platform, 'boss') = ?")
		params.append(source_platform)
	source_channel = request.params.get("source_channel", "").strip()
	if source_channel:
		if source_channel not in {"search", "recommendation"}:
			return _json_response({"error": "source_channel 参数无效"}, 400)
		# 主来源或来源观察命中均可（推荐页采集过的岗位即使主来源是 search 也能筛出）
		conditions.append(
			"(COALESCE(source_channel, 'search') = ? OR id IN "
			"(SELECT job_id FROM job_source_observations WHERE source_channel = ?))"
		)
		params.extend([source_channel, source_channel])
	if recruitment_type:
		conditions.append("COALESCE(recruitment_type, 'unknown') = ?")
		params.append(recruitment_type)
	if education_filter:
		if education_filter == "unknown":
			conditions.append("COALESCE(TRIM(education), '') = ''")
		else:
			conditions.append("education LIKE ?")
			params.append(f"%{education_filter}%")
	if created_within == "today":
		conditions.append("created_at >= datetime('now', 'localtime', 'start of day', 'utc')")
	elif created_within == "3d":
		conditions.append("created_at >= datetime('now', '-3 days')")
	elif created_within == "7d":
		conditions.append("created_at >= datetime('now', '-7 days')")
	if conditions:
		query += " WHERE " + " AND ".join(conditions)
	sort_expressions = {
		"salary": "CAST(REPLACE(substr(COALESCE(salary, ''), 1, CASE WHEN instr(salary, 'K') > 0 THEN instr(salary, 'K') - 1 ELSE length(salary) END), ',', '') AS REAL)",
		"education": "CASE TRIM(COALESCE(education, '')) WHEN '博士' THEN 5 WHEN '硕士' THEN 4 WHEN '本科' THEN 3 WHEN '大专' THEN 2 WHEN '不限' THEN 1 ELSE 0 END",
		"score": "COALESCE(score, 0)",
		"status": "COALESCE(status, '')",
		"hr_active": "COALESCE(hr_active, '')",
		"created_at": "COALESCE(created_at, '')",
	}
	query += f" ORDER BY {sort_expressions[sort_by]} {sort_order.upper()}, created_at DESC, score DESC"

	db = _get_web_db()
	try:
		all_total = db.execute("SELECT COUNT(*) FROM jobs WHERE deleted_at IS NULL").fetchone()[0]
		rows = [dict(row) for row in db.execute(query, params).fetchall()]
		if salary_min is not None or salary_max is not None:
			filtered_rows = []
			for row in rows:
				salary_range = parse_monthly_salary_k(row.get("salary", ""))
				if salary_range is None:
					continue
				job_min, job_max = salary_range
				if salary_min is not None and job_max < salary_min:
					continue
				if salary_max is not None and job_min > salary_max:
					continue
				filtered_rows.append(row)
			rows = filtered_rows
		if sort_by == "salary":
			# 按统一换算后的月薪（K）排序，避免“8000元/月”或“150元/天”排在“50-80K”前面
			reverse = sort_order == "desc"
			def _salary_sort_key(item: dict):
				parsed = parse_monthly_salary_k(item.get("salary", ""))
				if parsed is None:
					return (0, -1.0 if reverse else float("inf"), -1.0 if reverse else float("inf"))
				return (1, float(parsed[0]), float(parsed[1]))
			with_salary = [r for r in rows if parse_monthly_salary_k(r.get("salary", "")) is not None]
			without_salary = [r for r in rows if parse_monthly_salary_k(r.get("salary", "")) is None]
			with_salary.sort(key=lambda r: parse_monthly_salary_k(r.get("salary", "")) or (0.0, 0.0), reverse=reverse)
			rows = with_salary + without_salary
		total = len(rows)
		filtered_total = sum(1 for r in rows if r.get("status") == "filtered")
		return _json_response({
			"items": rows[offset:offset + limit],
			"total": total,
			"filtered_total": filtered_total,
			"all_total": all_total,
			"limit": limit,
			"offset": offset,
		})
	finally:
		db.close()


@app.route("/api/top-companies")
def api_top_companies():
	try:
		limit = _integer_param("limit", 5, minimum=1, maximum=100)
	except ValueError as exc:
		return _json_response({"error": str(exc)}, 400)
	db = _get_web_db()
	try:
		data = get_top_companies(db, limit)
		return _json_response(data)
	finally:
		db.close()


@app.route("/api/history")
def api_history():
	try:
		limit = _integer_param("limit", 15, minimum=1, maximum=500)
	except ValueError as exc:
		return _json_response({"error": str(exc)}, 400)
	include_unresolved = request.params.get("include_unresolved", "").lower() in ("1", "true", "yes")
	db = _get_web_db()
	try:
		data = get_recent_history(db, limit)
		if include_unresolved:
			seen_ids = {item["id"] for item in data}
			data.extend(
				item
				for item in get_unresolved_resume_failures(db)
				if item["id"] not in seen_ids
			)
			data.sort(
				key=lambda item: (str(item.get("created_at") or ""), int(item.get("id") or 0)),
				reverse=True,
			)
		return _json_response(_serialize_history_items(data))
	finally:
		db.close()


@app.route("/api/history/unresolved-replies/count")
def api_history_unresolved_replies_count():
	db = _get_web_db()
	try:
		return _json_response({"count": count_unresolved_monitor_items(db)})
	finally:
		db.close()


@app.route("/api/workbench")
def api_workbench():
	db = _get_web_db()
	try:
		config = load_config(CONFIG_PATH)
		threshold = config.get("scoring", {}).get("threshold", 71)
		daily_limit = int(config.get("throttle", {}).get("daily_limit", 30) or 30)
		today_sent_row = db.execute(
			"SELECT COUNT(*) AS cnt FROM history WHERE action='sent' AND date(created_at,'localtime')=date('now','localtime')"
		).fetchone()
		today_sent = int(today_sent_row["cnt"] if today_sent_row else 0)
		status = task_runner.status()
		return _json_response({
			"funnel": get_funnel_stats(db),
			"funnel_today": get_funnel_stats(db, today=True),
			"pending_confirmation": _get_confirmable_jobs(db, threshold),
			"pending_greetings": [
				job for job in get_jobs_ready_to_send(db)
				if platform_supports(str(job.get("source_platform") or "boss"), "deliver")
			],
			"send_errors": [
				job for job in get_jobs_with_send_errors(db)
				if platform_supports(str(job.get("source_platform") or "boss"), "deliver")
			],
			"needs_resume": [
				job for job in get_jobs_needing_resume(db)
				if platform_supports(str(job.get("source_platform") or "boss"), "deliver")
			],
			"delivery_aging": {
				"approved_total": int(db.execute(
					"SELECT COUNT(*) AS cnt FROM jobs WHERE status = 'approved' AND deleted_at IS NULL"
				).fetchone()["cnt"]),
				"approved_overdue_7d": int(db.execute(
					"SELECT COUNT(*) AS cnt FROM jobs WHERE status = 'approved' AND deleted_at IS NULL "
					"AND updated_at < datetime('now', '-7 day')"
				).fetchone()["cnt"]),
				"stale_total": int(db.execute(
					"SELECT COUNT(*) AS cnt FROM jobs WHERE status = 'stale' AND deleted_at IS NULL"
				).fetchone()["cnt"]),
				"pending_replies": int(count_unresolved_monitor_items(db) or 0) + int(db.execute(
					"SELECT COUNT(*) AS cnt FROM conversations WHERE handle_status = 'pending'"
				).fetchone()["cnt"]),
			},
			"send_quota": {
				"daily_limit": daily_limit,
				"sent": today_sent,
				"remaining": max(daily_limit - today_sent, 0),
				"exhausted": today_sent >= daily_limit,
			},
			"today_day_off": bool(db.execute(
				"SELECT 1 FROM risk_events WHERE event_type = 'day_off' AND date(created_at, 'localtime') = date('now', 'localtime') LIMIT 1"
			).fetchone()),
			"task": status["active"],
			"last_task": status["last_task"],
			"scheduled_collection": scheduled_collection_scheduler.summary(),
		})
	finally:
		db.close()


@app.route("/api/logs/<task_id>/tail")
def api_task_log_tail(task_id):
	"""C2：任务日志尾部（默认 200 行）；文件不存在回退内存快照。"""
	task_id = str(task_id).strip()
	if not task_id or "/" in task_id or "\\" in task_id or ".." in task_id:
		return _api_error("INVALID_REQUEST", "非法任务 ID", status_code=400)
	try:
		limit = max(1, min(int(request.query.get("lines", "200")), 1000))
	except (TypeError, ValueError):
		limit = 200
	log_path = DATA_DIR / "logs" / f"{task_id}.log"
	lines: list[str] = []
	source = "file"
	if log_path.exists():
		try:
			content = log_path.read_text(encoding="utf-8", errors="replace")
			lines = content.splitlines()
		except OSError:
			lines = []
	if not lines:
		snapshot = task_runner.get(task_id)
		if snapshot:
			lines = list(snapshot.get("logs") or [])
			source = "memory"
	return _api_envelope({
		"task_id": task_id,
		"source": source,
		"total_lines": len(lines),
		"lines": lines[-limit:],
	})


ERROR_CATEGORY_RULES: tuple[tuple[str, str], ...] = (
	("无法找到沟通按钮", "selector_miss:页面结构变化，选择器未命中"),
	("未进入具体聊天会话", "navigation:会话跳转未确认"),
	("AI 评分失败", "ai_timeout:AI 评分超时/频率限制"),
	("AI评分失败", "ai_timeout:AI 评分超时/频率限制"),
	("评分失败", "ai_timeout:AI 评分超时/频率限制"),
	("AI 未返回完整", "ai_parse:AI 返回无法解析"),
	("事实来源已不存在", "fact_source:事实来源缺失被拦截"),
	("包含示例/占位信息", "fact_guard:示例污染被拦截"),
	("未在真实底稿", "fact_guard:事实校验未通过"),
)


@app.route("/api/errors/summary")
def api_errors_summary():
	"""C2 错误归因：把 history 中的失败记录归类聚合，100% 可解释。"""
	days = request.params.get("days", "30")
	try:
		days = max(1, min(int(days), 365))
	except (TypeError, ValueError):
		days = 30
	db = _get_web_db()
	try:
		rows = db.execute(
			"""
			SELECT action, detail, COUNT(*) AS cnt
			FROM history
			WHERE action IN ('error', 'score_failed', 'resume_failed',
			                 'greeting_fact_failed', 'send_blocked_fact_unverified',
			                 'send_blocked_fact_recheck')
			  AND created_at >= datetime('now', ?)
			GROUP BY action, substr(detail, 1, 60)
			ORDER BY cnt DESC
			""",
			(f"-{days} day",),
		).fetchall()
		categories: dict[str, dict] = {}
		unclassified = 0
		total = 0
		for row in rows:
			count = int(row["cnt"])
			total += count
			detail = str(row["detail"] or "")
			# 保留真实岗位上下文线索，但不泄露 JD/招呼语原文（截断 + 只取首行）
			label = detail.splitlines()[0][:60] if detail else row["action"]
			category = None
			for marker, name in ERROR_CATEGORY_RULES:
				if marker in detail:
					category = name
					break
			if category is None:
				category = f"other:{row['action']}"
				unclassified += count
			bucket = categories.setdefault(category, {"count": 0, "samples": []})
			bucket["count"] += count
			if len(bucket["samples"]) < 3:
				bucket["samples"].append({"action": row["action"], "label": label})
		return _api_envelope({
			"days": days,
			"total": total,
			"unclassified": unclassified,
			"categories": [
				{"category": name, "count": item["count"], "samples": item["samples"]}
				for name, item in sorted(categories.items(), key=lambda kv: -kv[1]["count"])
			],
		})
	finally:
		db.close()


@app.route("/api/weekly-report/preview")
def api_weekly_report_preview():
	"""B3 周报预览（dry-run，零写入）。"""
	from openjob.weekly_report import collect_weekly_stats, render_weekly_markdown

	try:
		report = collect_weekly_stats(DATA_DIR / "openjob.db")
		return _api_envelope({
			"report": report,
			"markdown": render_weekly_markdown(report, load_config(CONFIG_PATH)),
			"target_dir": str((load_config(CONFIG_PATH).get("profile") or {}).get("weekly_report_dir") or DATA_DIR / "weekly_reports"),
		})
	except Exception as e:
		return _api_error("WEEKLY_REPORT_FAILED", str(e), status_code=500)


@app.route("/api/weekly-report/write", method="POST")
def api_weekly_report_write():
	"""B3 周报写入：必须显式 confirm=true（未确认零写入）。"""
	try:
		data = request.json or {}
	except Exception:
		data = {}
	if not isinstance(data, dict) or data.get("confirm") is not True:
		return _api_error("CONFIRMATION_REQUIRED", "写入周报需要 confirm=true", status_code=400)
	from openjob.weekly_report import collect_weekly_stats, render_weekly_markdown, write_weekly_report

	try:
		config = load_config(CONFIG_PATH)
		report = collect_weekly_stats(DATA_DIR / "openjob.db")
		path = write_weekly_report(render_weekly_markdown(report, config), config, BASE_DIR)
		return _api_envelope({"path": str(path)})
	except Exception as e:
		return _api_error("WEEKLY_REPORT_FAILED", str(e), status_code=500)


@app.route("/api/greeting-effectiveness")
def api_greeting_effectiveness():
	"""B5 招呼语效果粗对比：按风格特征分组统计回复情况。

	明示边界：相关≠因果——回复受岗位质量、时机等多因素影响，本数据只作参考。
	"""
	db = _get_web_db()
	try:
		rows = db.execute(
			"SELECT greeting_source_json, status FROM jobs "
			"WHERE greeting_source_json IS NOT NULL AND TRIM(greeting_source_json) != '' "
			"AND deleted_at IS NULL"
		).fetchall()
		buckets: dict[str, dict[str, int]] = {}
		total_with_style = 0
		for row in rows:
			try:
				source = json.loads(row["greeting_source_json"])
			except (json.JSONDecodeError, TypeError):
				continue
			style = source.get("style") if isinstance(source, dict) else None
			if not isinstance(style, dict):
				continue
			total_with_style += 1
			length_bucket = "≤60字" if int(style.get("length") or 0) <= 60 else ">60字"
			question = "问句结尾" if style.get("ends_with_question") else "陈述结尾"
			for bucket in (length_bucket, question):
				entry = buckets.setdefault(bucket, {"total": 0, "replied": 0})
				entry["total"] += 1
				if str(row["status"]) in ("replied", "interview", "offer"):
					entry["replied"] += 1
		return _api_envelope({
			"total_with_style": total_with_style,
			"buckets": buckets,
			"note": "相关≠因果：回复率受岗位质量、时机等多因素影响，本数据只作参考，不做因果结论。",
		})
	finally:
		db.close()


@app.route("/api/delivery-log")
def api_delivery_log():
	"""投递记录：发送/失败台账 × 招呼语全文对照（打招呼语进度与内容一屏可见）。"""
	days = request.params.get("days", "7")
	try:
		days = max(1, min(int(days), 90))
	except (TypeError, ValueError):
		days = 7
	db = _get_web_db()
	try:
		rows = db.execute(
			"""
			SELECT h.id, h.job_id, h.action, h.detail, h.created_at,
			       j.company, j.title, j.score, j.status AS job_status,
			       j.greeting, j.greeting_fact_status, j.url
			FROM history h
			JOIN jobs j ON j.id = h.job_id
			WHERE h.action IN ('sent', 'error', 'send_blocked_fact_unverified',
			                   'send_blocked_fact_recheck', 'send_blocked_invalid_url',
			                   'manual_sent')
			  AND h.created_at >= datetime('now', ?)
			  AND j.deleted_at IS NULL
			ORDER BY h.id DESC
			LIMIT 100
			""",
			(f"-{days} day",),
		).fetchall()
		items = [dict(row) for row in rows]
		summary = {
			"sent": sum(1 for item in items if item["action"] in ("sent", "manual_sent")),
			"failed": sum(1 for item in items if item["action"] == "error"),
			"blocked": sum(1 for item in items if item["action"].startswith("send_blocked")),
		}
		return _api_envelope({"days": days, "summary": summary, "items": items})
	finally:
		db.close()


@app.route("/api/workbench/preflight", method=["GET", "POST"])
def api_workbench_preflight():
	try:
		body = _parse_json_object() if request.method == "POST" else {}
	except ValueError as exc:
		return _json_response({"ok": False, "messages": [str(exc)], "error": str(exc)}, 400)
	mode = str(body.get("mode") or request.params.get("mode", ""))
	options = body.get("options") if isinstance(body.get("options"), dict) else None
	try:
		config = load_config(CONFIG_PATH)
		checks = collect_preflight_checks(mode, config, options)
		messages = error_messages(checks)
		return _json_response({"ok": not messages, "messages": messages, "checks": checks})
	except Exception as e:
		return _json_response({"ok": False, "messages": [str(e)]}, 500)


@app.route("/api/diagnostics/ai")
def api_ai_diagnostics():
	try:
		checks = check_ai_connection(load_config(CONFIG_PATH), required=True)
		messages = error_messages(checks)
		return _json_response({"ok": not messages, "messages": messages, "checks": checks})
	except Exception as e:
		return _json_response({"ok": False, "messages": [str(e)]}, 500)


@app.route("/api/diagnostics/browser")
def api_browser_diagnostics():
	try:
		return _json_response(browser_connection_state(load_config(CONFIG_PATH)))
	except Exception as e:
		return _json_response({"ok": False, "error": str(e)}, 500)


@app.route("/api/browser/launch", method="POST")
def api_browser_launch():
	try:
		body = _parse_json_object()
		engine = str(body.get("engine") or "auto")
		config = load_config(CONFIG_PATH)
		ports = (config.get("browser") or {}).get("chrome_ports") or [9222]
		port = int(ports[0]) if isinstance(ports, list) and ports else 9222
		result = launch_browser(engine, DATA_DIR, port=port)
		return _json_response(result)
	except ValueError as e:
		return _json_response({"ok": False, "error": str(e)}, 400)
	except Exception as e:
		return _json_response({"ok": False, "error": str(e)}, 500)


def _scoring_options_from_body(body: dict) -> dict:
	raw_options = body.get("options", body)
	if not isinstance(raw_options, dict):
		raise ValueError("评分参数必须是对象")
	return validate_options(
		raw_options.get("scope", "pending"),
		raw_options.get("limit"),
		raw_options.get("job_ids", []),
		raw_options.get("force_rescore", False),
	)


@app.route("/api/scoring/preview", method="POST")
def api_scoring_preview():
	try:
		body = request.json or {}
		if not isinstance(body, dict):
			raise ValueError("请求体必须是对象")
		options = _scoring_options_from_body(body)
		config = load_config(CONFIG_PATH)
		max_attempts = config.get("ai", {}).get("scoring_max_attempts", 2)
		db = _get_web_db()
		try:
			return _json_response(preview_scoring(db, **options, max_attempts_per_job=max_attempts))
		finally:
			db.close()
	except ValueError as exc:
		return _json_response({"error": str(exc)}, 400)


@app.route("/api/scoring/start", method="POST")
def api_scoring_start():
	run_id = str(uuid4())
	db_path = DATA_DIR / "openjob.db"
	try:
		body = _parse_json_object()
		options = _scoring_options_from_body(body)
		config = load_config(CONFIG_PATH)
		messages = _preflight_messages("rescore", config)
		if messages:
			return _json_response({"error": "请先处理评分启动检查", "messages": messages}, 400)
		with job_mutation_lock:
			active_runs = [run for run in list_scoring_runs(db_path, limit=100) if run.get("status") in {"running", "paused"}]
			if active_runs:
				return _json_response({"error": "已有独立评分任务正在运行或等待恢复，请先继续或结束该任务"}, 409)
			db = _get_web_db()
			try:
				selected = select_scoring_jobs(db, **options)
			finally:
				db.close()
			job_ids = [str(job["id"]) for job in selected]
			if not job_ids:
				return _json_response({"error": "没有符合条件的待评分岗位"}, 400)
			stored_options = {
				"scope": options["scope"],
				"limit": options["limit"],
				"force_rescore": options["force_rescore"],
			}
			create_scoring_run(db_path, run_id=run_id, options=stored_options, job_ids=job_ids)
			runtime_options = {"job_ids": job_ids, "force_rescore": options["force_rescore"]}
			update_scoring_run(db_path, run_id, status="running")
			task = task_runner.start("score", _task_config({
				"_score_run_id": run_id,
				"_score_options": runtime_options,
			}))
			update_scoring_run(db_path, run_id, task_id=str(task["id"]))
		return _json_response({"run": get_scoring_run(db_path, run_id), "task": task})
	except TaskAlreadyRunningError as exc:
		update_scoring_run(db_path, run_id, status="stopped", error=str(exc))
		return _json_response({"error": str(exc)}, 409)
	except ValueError as exc:
		return _json_response({"error": str(exc)}, 400)
	except Exception as exc:
		update_scoring_run(db_path, run_id, status="failed", error=str(exc)[:1000])
		return _json_response({"error": "启动评分失败"}, 500)


@app.route("/api/scoring/runs")
def api_scoring_runs():
	return _json_response(list_scoring_runs(DATA_DIR / "openjob.db"))


@app.route("/api/scoring/runs/<run_id>/pause", method="POST")
def api_scoring_pause(run_id):
	db_path = DATA_DIR / "openjob.db"
	run = get_scoring_run(db_path, run_id)
	if not run:
		return _json_response({"error": "评分任务不存在"}, 404)
	if run.get("status") != "running":
		return _json_response(run)
	try:
		task = task_runner.stop(str(run.get("task_id") or ""), "用户暂停独立评分")
	except KeyError:
		task = {"status": "stopped"}
	latest = get_scoring_run(db_path, run_id) or run
	if task.get("status") not in {"completed", "failed"} and latest.get("remaining_job_ids"):
		latest = update_scoring_run(db_path, run_id, status="paused", pause_reason="用户暂停独立评分") or latest
	return _json_response(latest)


@app.route("/api/scoring/runs/<run_id>/resume", method="POST")
def api_scoring_resume(run_id):
	db_path = DATA_DIR / "openjob.db"
	run = get_scoring_run(db_path, run_id)
	if not run:
		return _json_response({"error": "评分任务不存在"}, 404)
	if run.get("status") != "paused":
		return _json_response({"error": "只有已暂停的评分任务可以恢复"}, 409)
	remaining = [str(job_id) for job_id in run.get("remaining_job_ids", []) if str(job_id)]
	if not remaining:
		return _json_response({"error": "该评分任务没有剩余岗位"}, 400)
	config = load_config(CONFIG_PATH)
	messages = _preflight_messages("rescore", config)
	if messages:
		return _json_response({"error": "请先处理评分启动检查", "messages": messages}, 400)
	force_rescore = bool(run.get("options", {}).get("force_rescore"))
	db = _get_web_db()
	try:
		eligible = select_scoring_jobs(
			db,
			scope="selected",
			limit=None,
			job_ids=remaining,
			force_rescore=force_rescore,
		)
	finally:
		db.close()
	remaining = [str(job["id"]) for job in eligible]
	if not remaining:
		completed = update_scoring_run(db_path, run_id, status="completed", remaining_job_ids=[])
		return _json_response(completed)
	try:
		with job_mutation_lock:
			latest = get_scoring_run(db_path, run_id)
			if not latest or latest.get("status") != "paused":
				return _json_response({"error": "只有已暂停的评分任务可以恢复"}, 409)
			update_scoring_run(
				db_path, run_id, status="running", remaining_job_ids=remaining, allow_resume=True
			)
			task = task_runner.start("score", _task_config({
				"_score_run_id": run_id,
				"_score_options": {"job_ids": remaining, "force_rescore": force_rescore},
			}))
			update_scoring_run(db_path, run_id, task_id=str(task["id"]))
		return _json_response({"run": get_scoring_run(db_path, run_id), "task": task})
	except TaskAlreadyRunningError as exc:
		update_scoring_run(db_path, run_id, status="paused", pause_reason=str(exc))
		return _json_response({"error": str(exc)}, 409)


@app.route("/api/scoring/runs/<run_id>/end", method="POST")
def api_scoring_end(run_id):
	db_path = DATA_DIR / "openjob.db"
	run = get_scoring_run(db_path, run_id)
	if not run:
		return _json_response({"error": "评分任务不存在"}, 404)
	if run.get("status") == "running" and run.get("task_id"):
		try:
			task_runner.stop(str(run["task_id"]), "用户结束独立评分")
		except KeyError:
			pass
	ended = update_scoring_run(db_path, run_id, status="stopped", remaining_job_ids=[])
	return _json_response(ended)


@app.route("/api/workbench/task", method="POST")
def api_workbench_task_start():
	try:
		body = request.json or {}
		if not isinstance(body, dict):
			return _json_response({"error": "请求体必须是对象"}, 400)
		mode = str(body.get("mode", ""))
		base_config = load_config(CONFIG_PATH)
		options = body.get("options") if isinstance(body.get("options"), dict) else None
		collection_options = None
		if mode == "collect":
			try:
				collection_options = normalize_collection_options(base_config, options)
			except ValueError as exc:
				return _json_response({"error": str(exc)}, 400)
		elif mode == "full":
			try:
				collection_options = normalize_collection_options(base_config, options)
			except ValueError as exc:
				return _json_response({"error": str(exc)}, 400)
			collection_only = [
				platform for platform in collection_options["platform_order"]
				if not platform_supports(platform, "deliver")
			]
			if collection_only:
				return _json_response({
					"error": "智联和前程无忧当前只支持单独采集，不能进入发送全流程",
					"collection_only_platforms": collection_only,
				}, 400)
			collection_options["auto_score"] = True
		messages = _preflight_messages(mode, base_config, collection_options)
		if messages:
			return _json_response({"error": "请先处理启动前检查", "messages": messages}, 400)
		extra = {"_collection_options": collection_options} if collection_options is not None else {}
		if collection_options is not None:
			# Persist only non-secret collection preferences so the next dialog can
			# restore each platform's independent fields and queue order.
			# 键位与 normalize_collection_options 的读取权威位一致，并镜像到顶层
			# search（CLI 只读顶层）——消除两源漂移（2026-09-26 审计 R2）。
			with config_lock:
				latest_config = load_config(CONFIG_PATH)
				persist_collection_preferences(latest_config, collection_options)
				_write_config(latest_config)
		if mode == "collect":
			# 采集是每日节奏的锚点，顺手做一次数据库快照（失败不阻塞采集）
			try:
				from openjob.db import backup_database

				backup_database(source=DATA_DIR / "openjob.db")
			except Exception:
				pass

		with job_mutation_lock:
			task = task_runner.start(mode, _task_config(extra))
		return _json_response(task)
	except TaskAlreadyRunningError as e:
		return _json_response({"error": str(e)}, 409)
	except Exception as e:
		return _json_response({"error": str(e)}, 500)


@app.route("/api/collection/runs")
def api_collection_runs():
	try:
		limit = int(request.params.get("limit", 20))
		return _json_response(list_collection_runs(DATA_DIR / "openjob.db", limit=limit))
	except (TypeError, ValueError) as exc:
		return _json_response({"error": str(exc)}, 400)


@app.route("/api/collection/runs/<run_id>")
def api_collection_run_detail(run_id):
	run = get_collection_run(DATA_DIR / "openjob.db", run_id)
	if not run:
		return _json_response({"error": "采集运行记录不存在"}, 404)
	return _json_response(run)


@app.route("/api/workbench/task/<task_id>/stop", method="POST")
def api_workbench_task_stop(task_id):
	try:
		return _json_response(task_runner.stop(task_id))
	except KeyError:
		return _json_response({"error": "任务不存在"}, 404)
	except Exception as e:
		return _json_response({"error": str(e)}, 500)


@app.route("/api/workbench/deliver", method="POST")
def api_workbench_deliver():
	try:
		from openjob.db import MAX_JOB_IDS

		body = _parse_json_object()
		raw_job_ids = body.get("job_ids", [])
		if not isinstance(raw_job_ids, list):
			return _json_response({"error": "job_ids 必须是列表"}, 400)
		job_ids = list(dict.fromkeys(str(job_id).strip() for job_id in raw_job_ids if str(job_id).strip()))
		if not job_ids:
			return _json_response({"error": "请选择要投递的岗位"}, 400)
		if len(job_ids) > MAX_JOB_IDS:
			return _json_response({"error": f"单次最多选择 {MAX_JOB_IDS} 个岗位"}, 400)
		direct_send = bool(body.get("direct_send"))
		boss_default = bool(body.get("boss_default"))
		generate_only = bool(body.get("generate_only"))
		with job_mutation_lock:
			validation_db = _get_web_db()
			try:
				placeholders = ",".join("?" for _ in job_ids)
				active_ids = {
					str(row["id"])
					for row in validation_db.execute(
						f"SELECT id FROM jobs WHERE deleted_at IS NULL AND id IN ({placeholders})",
						job_ids,
					).fetchall()
				}
				platform_rows = validation_db.execute(
					f"SELECT id, status, greeting, greeting_fact_status, greeting_source_json, "
					   f"COALESCE(source_platform, 'boss') AS source_platform "
					   f"FROM jobs WHERE deleted_at IS NULL AND id IN ({placeholders})",
					job_ids,
				).fetchall()
			finally:
				validation_db.close()
			invalid_ids = [job_id for job_id in job_ids if job_id not in active_ids]
			if invalid_ids:
				return _json_response({"error": "所选岗位不存在或已进入回收站", "invalid_ids": invalid_ids}, 409)
			unsupported = [
				str(row["id"])
				for row in platform_rows
				if not platform_supports(str(row["source_platform"] or "boss"), "deliver")
			]
			if unsupported:
				return _json_response({
					"error": "所选岗位的平台暂不支持投递动作",
					"unsupported_platform": "unknown",
					"invalid_ids": unsupported,
				}, 403)
			# boss_default：直接确认 Boss 账号自带默认招呼语（无 OpenJob 文本，事实门不适用）
			allowed_statuses = {"ready", "approved", "error"} if (direct_send or boss_default) else {"ready", "approved"}
			invalid_status_ids = [
				str(row["id"])
				for row in platform_rows
				if str(row["status"] or "") not in allowed_statuses
				or (direct_send and not boss_default and not str(row["greeting"] or "").strip())
			]
			if invalid_status_ids:
				return _json_response({
					"error": "所选岗位状态不允许投递，不能重复发送已投递岗位",
					"invalid_ids": invalid_status_ids,
				}, 409)

			# Defense in depth: direct send is allowed only for a greeting generated from
			# verified resume sources. This blocks historical/platform-default text and
			# prevents callers from bypassing the DB ready-to-send query.
			if direct_send and not boss_default:
				fact_unverified_ids = [
					str(row["id"])
					for row in platform_rows
					if str(row["greeting_fact_status"] or "").strip().lower() != "verified"
					or not str(row["greeting_source_json"] or "").strip()
				]
				if fact_unverified_ids:
					return _json_response({
						"error": "招呼语尚未通过事实一致性校验，不能批量发送，请重新生成或人工核验。",
						"invalid_ids": fact_unverified_ids,
						"reason_code": "greeting_fact_unverified",
					}, 409)

			# 校验全部岗位状态迁移合法，避免混合批次中途 409 造成部分提交
			from openjob.contracts import validate_job_status_transition

			for row in platform_rows:
				validate_job_status_transition(str(row["status"] or ""), "approved")

			active_runtime_task = _runner_active_task()
			active_task = _runner_snapshot_of(active_runtime_task) if active_runtime_task else ((task_runner.status() or {}).get("active") or {})
			monitoring_task = None
			if (
				active_runtime_task
				and active_runtime_task.status == "running"
				and active_runtime_task.context.get("monitoring")
			):
				monitoring_task = active_runtime_task
			delivery_task = None
			if (
				active_runtime_task
				and active_runtime_task.status == "running"
				and active_runtime_task.context.get("delivering")
			):
				delivery_task = active_runtime_task
			waiting_task = None
			if (
				not direct_send
				and active_runtime_task
				and active_runtime_task.mode == "full"
				and active_runtime_task.status == "running"
				and not monitoring_task
				and not delivery_task
				and not active_runtime_task.context.get("confirmation_complete")
			):
				waiting_task = active_runtime_task
			if active_task and not waiting_task and not monitoring_task and not delivery_task:
				raise TaskAlreadyRunningError(
					f"当前已有后台任务「{active_task.get('label', '未知任务')}」正在运行或停止中，请等待其完全结束"
				)

			queued_payload = None
			status_job_ids = job_ids
			if delivery_task:
				queued_payload, status_job_ids = _queue_active_delivery(
					delivery_task,
					job_ids,
					direct_send=direct_send,
					boss_default=boss_default,
					generate_only=generate_only,
				)

			db = _get_web_db()
			try:
				for job_id in status_job_ids:
					transition_job_status(db, job_id, "approved")
					if not direct_send:
						add_history(db, job_id, "approved", "Web Dashboard 确认投递")
			finally:
				db.close()

			if queued_payload is not None:
				return _json_response(queued_payload)

			if waiting_task:
				waiting_task.context["confirmed_job_ids"] = job_ids
				if boss_default:
					waiting_task.context["confirmed_boss_default"] = True
				if generate_only:
					waiting_task.context["confirmed_generate_only"] = True
				waiting_task.context["delivery_requested"] = True
				confirmation_event = waiting_task.context.get("confirmation_event")
				if isinstance(confirmation_event, Event):
					confirmation_event.set()
				return _json_response(_runner_snapshot_of(waiting_task))

			if monitoring_task:
				return _json_response(
					_queue_monitor_delivery(
						monitoring_task,
						job_ids,
						direct_send=direct_send,
						boss_default=boss_default,
						generate_only=generate_only,
					)
				)

			deliver_options = {"_workbench_job_ids": job_ids}
			if direct_send or boss_default:
				deliver_options["_workbench_skip_greeting"] = True
			if boss_default:
				deliver_options["_workbench_boss_default"] = True
			if generate_only:
				deliver_options["_workbench_generate_only"] = True
			task = task_runner.start("deliver", _task_config(deliver_options))
			return _json_response(task)
	except ValueError as e:
		return _json_response({"error": str(e)}, 400)
	except TaskAlreadyRunningError as e:
		return _json_response({"error": str(e)}, 409)
	except IllegalJobStatusTransition as e:
		return _api_error("ILLEGAL_STATUS_TRANSITION", str(e), status_code=409)
	except Exception as e:
		return _json_response({"error": str(e)}, 500)


@app.route("/api/workbench/reject", method="POST")
def api_workbench_reject():
	try:
		from openjob.db import MAX_JOB_IDS

		body = _parse_json_object()
		raw_job_ids = body.get("job_ids", [])
		if not isinstance(raw_job_ids, list):
			return _json_response({"error": "job_ids 必须是列表"}, 400)
		job_ids = list(dict.fromkeys(str(job_id).strip() for job_id in raw_job_ids if str(job_id).strip()))
		if not job_ids:
			return _json_response({"error": "请选择要放弃的岗位"}, 400)
		if len(job_ids) > MAX_JOB_IDS:
			return _json_response({"error": f"单次最多选择 {MAX_JOB_IDS} 个岗位"}, 400)

		raw_block = body.get("block_companies") or []
		if not isinstance(raw_block, list):
			return _json_response({"error": "block_companies 必须是列表"}, 400)
		block_companies = sorted({
			str(name).strip()
			for name in raw_block
			if str(name).strip()
		})

		db = _get_web_db()
		try:
			placeholders = ",".join("?" for _ in job_ids)
			rows = db.execute(
				f"SELECT id, status FROM jobs WHERE deleted_at IS NULL AND id IN ({placeholders})",
				job_ids,
			).fetchall()
			active_ids = {str(row["id"]) for row in rows}
			invalid_ids = [job_id for job_id in job_ids if job_id not in active_ids]
			if invalid_ids:
				return _json_response({"error": "所选岗位不存在或已进入回收站", "invalid_ids": invalid_ids}, 409)
			from openjob.contracts import validate_job_status_transition

			for row in rows:
				validate_job_status_transition(str(row["status"] or ""), "rejected")
			for job_id in job_ids:
				transition_job_status(db, job_id, "rejected")
				add_history(db, job_id, "rejected", "Web Dashboard 放弃投递")
		finally:
			db.close()

		blocked_new = 0
		if block_companies:
			with config_lock:
				config = load_config(CONFIG_PATH)
				profile = config.setdefault("profile", {})
				existing = {str(name) for name in profile.get("blocked_companies") or []}
				profile["blocked_companies"] = sorted(existing | set(block_companies))
				blocked_new = len(profile["blocked_companies"]) - len(existing)
				_write_config(config)

		return _json_response({
			"success": True,
			"count": len(job_ids),
			"blocked_companies": block_companies,
			"blocked_new": blocked_new,
		})
	except ValueError as e:
		return _json_response({"error": str(e)}, 400)
	except IllegalJobStatusTransition as e:
		return _api_error("ILLEGAL_STATUS_TRANSITION", str(e), status_code=409)
	except Exception as e:
		return _json_response({"error": str(e)}, 500)


@app.route("/api/jobs/<job_id>/approve", method="POST")
def api_job_approve(job_id):
	"""人工放行：用户判断优先于 AI 评分，把被过滤岗位放回确认队列。"""
	db = _get_web_db()
	try:
		row = db.execute(
			"SELECT status FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
		).fetchone()
		if not row:
			return _json_response({"error": "岗位不存在"}, 404)
		if str(row["status"]) != "filtered":
			return _json_response({"error": "只有被 AI 过滤的岗位才需要放行"}, 409)
		transition_job_status(db, job_id, "ready")
		add_history(db, job_id, "approved", "人工放行：用户判断优先于 AI 评分，岗位重新进入确认队列")
		return _json_response({"success": True})
	except IllegalJobStatusTransition as exc:
		return _api_error("ILLEGAL_STATUS_TRANSITION", str(exc), status_code=409)
	finally:
		db.close()


@app.route("/api/contracts")
def api_contracts():
	"""WP-S0：契约单一来源查询接口（状态/迁移/能力/事实来源类型）。"""
	return _api_envelope({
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


@app.route("/api/jobs/<job_id>/greeting", method="POST")
def api_job_greeting_edit(job_id):
	"""人工编辑招呼语：保存前重新走完整事实校验（WP-S1 用户编辑再校验）。

	校验失败时拒绝保存并返回具体缺口，让用户把经历补进素材库，而不是绕过校验。
	"""
	try:
		data = request.json
	except Exception:
		return _api_error("INVALID_JSON", "请求体必须是 JSON", status_code=400)
	if not isinstance(data, dict):
		return _api_error("INVALID_JSON", "请求体必须是对象", status_code=400)
	greeting = str(data.get("greeting") or "").strip()
	if not greeting:
		return _api_error("EMPTY_GREETING", "招呼语不能为空", status_code=400)

	db = _get_web_db()
	try:
		row = db.execute(
			"SELECT id, greeting_source_json FROM jobs WHERE id = ? AND deleted_at IS NULL",
			(job_id,),
		).fetchone()
		if not row:
			return _api_error("JOB_NOT_FOUND", "岗位不存在或已进入回收站", status_code=404)
		raw_source = str(row["greeting_source_json"] or "").strip()
		try:
			source = json.loads(raw_source) if raw_source else {}
		except json.JSONDecodeError:
			source = {}
		if not isinstance(source, dict) or not (
			source.get("base_resume_id")
			or source.get("base_resume_name")
			or source.get("candidate_material_ids")
		):
			return _api_error(
				"FACT_PROVENANCE_MISSING",
				"该岗位招呼语没有事实溯源记录，请先重新生成招呼语再编辑",
				status_code=409,
			)

		from openjob.ai.fact_policy import rebuild_trusted_baseline, validate_generated_text
		from datetime import datetime

		source = {
			**source,
			"source_type": "user_confirmed_fact",
			"edited_by": "web_dashboard",
			"edited_at": datetime.now().isoformat(timespec="seconds"),
		}
		trusted, missing = rebuild_trusted_baseline(db, source, load_config(CONFIG_PATH), data_dir=DATA_DIR)
		if missing:
			return _api_error(
				"FACT_SOURCES_MISSING",
				"事实来源已不存在，拒绝编辑保存：" + "；".join(missing[:3]),
				status_code=409,
				details={"missing": missing},
			)
		issues = validate_generated_text(greeting, trusted)
		if issues:
			return _api_error(
				"FACT_VALIDATION_FAILED",
				"编辑内容包含真实底稿/素材库之外的事实，已拒绝保存；请先把这些经历补进素材库",
				status_code=422,
				details={"issues": issues},
			)
		update_job_greeting(
			db, job_id, greeting,
			fact_status="verified",
			source_json=json.dumps(source, ensure_ascii=False),
		)
		add_history(db, job_id, "greeting_edited", "用户编辑招呼语并通过事实校验")
		return _api_envelope({"job_id": job_id, "fact_status": "verified", "issues": []})
	finally:
		db.close()


@app.route("/api/jobs/<job_id>/mark-replied", method="POST")
def api_job_mark_replied(job_id):
	"""A1 手动兜底：监测未自动回流时，人工把岗位标记为已回复。"""
	db = _get_web_db()
	try:
		try:
			body = request.json or {}
		except Exception:
			body = {}
		if not isinstance(body, dict):
			return _api_error("INVALID_JSON", "请求体必须是对象", status_code=400)
		row = db.execute(
			"SELECT id FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
		).fetchone()
		if not row:
			return _api_error("JOB_NOT_FOUND", "岗位不存在或已进入回收站", status_code=404)
		snippet = str(body.get("snippet") or "").strip()[:60]
		transition_job_status(db, job_id, "replied")
		record_job_reply(db, job_id, snippet)
		add_history(db, job_id, "replied", "Web Dashboard 手动标记已回复")
		return _api_envelope({"job_id": job_id, "status": "replied"})
	except IllegalJobStatusTransition as exc:
		return _api_error("ILLEGAL_STATUS_TRANSITION", str(exc), status_code=409)
	finally:
		db.close()


@app.route("/api/jobs/<job_id>/transition", method="POST")
def api_job_transition(job_id):
	"""A2 手动流转：按状态白名单推进投后状态（约面/Offer/关闭/HR拒绝/stale 重激活）。

	非法迁移返回 409 并保留原状态；进入 closed 时可携带 closed_reason。
	"""
	try:
		data = request.json
	except Exception:
		return _api_error("INVALID_JSON", "请求体必须是 JSON", status_code=400)
	if not isinstance(data, dict):
		return _api_error("INVALID_JSON", "请求体必须是对象", status_code=400)
	new_status = str(data.get("status") or "").strip()
	if new_status not in JOB_STATUS_TRANSITIONS:
		return _api_error("UNKNOWN_STATUS", f"未知岗位状态：{new_status}", status_code=400)
	reason = str(data.get("reason") or "").strip()

	db = _get_web_db()
	try:
		row = db.execute(
			"SELECT id, status FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
		).fetchone()
		if not row:
			return _api_error("JOB_NOT_FOUND", "岗位不存在或已进入回收站", status_code=404)
		transition_job_status(db, job_id, new_status, closed_reason=reason or None)
		detail = f"Web Dashboard 手动流转：{JOB_STATUS_LABELS.get(new_status, new_status)}"
		if reason:
			detail += f"（{reason[:40]}）"
		add_history(db, job_id, new_status, detail)
		return _api_envelope({"job_id": job_id, "status": new_status})
	except IllegalJobStatusTransition as exc:
		return _api_error("ILLEGAL_STATUS_TRANSITION", str(exc), status_code=409)
	finally:
		db.close()


@app.route("/api/jobs/bulk-approve", method="POST")
def api_jobs_bulk_approve():
	"""岗位池批量放行：被 AI 过滤的岗位批量回到确认队列（人工判断优先于评分）。"""
	try:
		data = request.json
	except Exception:
		return _api_error("INVALID_JSON", "请求体必须是 JSON", status_code=400)
	if not isinstance(data, dict) or not isinstance(data.get("job_ids"), list):
		return _api_error("INVALID_REQUEST", "缺少 job_ids 数组", status_code=400)
	job_ids = [str(jid) for jid in data["job_ids"] if str(jid)]
	if not job_ids or len(job_ids) > 1000:
		return _api_error("INVALID_REQUEST", "job_ids 必须是 1-1000 个岗位", status_code=400)

	db = _get_web_db()
	try:
		with job_mutation_lock:
			conflict = _active_task_mutation_error()
			if conflict is not None:
				return conflict
			approved_count = 0
			skipped: list[dict] = []
			for job_id in job_ids:
				row = db.execute(
					"SELECT id, status FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
				).fetchone()
				if not row:
					skipped.append({"job_id": job_id, "reason": "岗位不存在或已进入回收站"})
					continue
				if str(row["status"]) != "filtered":
					skipped.append({
						"job_id": job_id,
						"reason": "已在确认队列或状态不支持放行"
						if str(row["status"]) == "ready"
						else f"当前状态（{str(row['status'])}）不支持放行，仅「已过滤」岗位可放行",
					})
					continue
				try:
					transition_job_status(db, job_id, "ready")
					add_history(db, job_id, "approved", "人工放行（批量）：用户判断优先于 AI 评分，岗位重新进入确认队列")
					approved_count += 1
				except IllegalJobStatusTransition as exc:
					skipped.append({"job_id": job_id, "reason": str(exc)})
		return _api_envelope({"approved_count": approved_count, "skipped": skipped})
	finally:
		db.close()


@app.route("/api/jobs/stale-exit", method="POST")
def api_jobs_stale_exit():
	"""B9 积压治理：审批后长期未发送的岗位批量退出队列（→stale，可重激活）。"""
	try:
		data = request.json
	except Exception:
		return _api_error("INVALID_JSON", "请求体必须是 JSON", status_code=400)
	if not isinstance(data, dict) or not isinstance(data.get("job_ids"), list):
		return _api_error("INVALID_REQUEST", "缺少 job_ids 数组", status_code=400)
	job_ids = [str(jid) for jid in data["job_ids"] if str(jid)]
	if not job_ids or len(job_ids) > 1000:
		return _api_error("INVALID_REQUEST", "job_ids 必须是 1-1000 个岗位", status_code=400)

	db = _get_web_db()
	try:
		stale_count = 0
		skipped: list[dict] = []
		for job_id in job_ids:
			existing = db.execute(
				"SELECT id, status FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
			).fetchone()
			if not existing:
				skipped.append({"job_id": job_id, "reason": "岗位不存在或已进入回收站"})
				continue
			try:
				transition_job_status(db, job_id, "stale")
				add_history(db, job_id, "stale", "Web Dashboard 批量过期退出（审批后未发送）")
				stale_count += 1
			except IllegalJobStatusTransition as exc:
				skipped.append({"job_id": job_id, "reason": str(exc)})
		return _api_envelope({"stale_count": stale_count, "skipped": skipped})
	finally:
		db.close()


@app.route("/api/inbox")
def api_inbox():
	"""A3 回复工作台：待处理会话（含未匹配待人工关联）+ 待确认回复计数。"""
	db = _get_web_db()
	try:
		conversations = list_conversations(db, handle_status="pending", limit=100)
		unresolved_replies = count_unresolved_monitor_items(db)
		pending_count = db.execute(
			"SELECT COUNT(*) AS cnt FROM conversations WHERE handle_status = 'pending'"
		).fetchone()["cnt"]
		return _api_envelope({
			"conversations": conversations,
			"unresolved_replies": int(unresolved_replies or 0),
			"pending_count": int(pending_count or 0),
		})
	finally:
		db.close()


@app.route("/api/conversations/<conversation_id>/link", method="POST")
def api_conversation_link(conversation_id):
	"""A3 人工关联：把未匹配/歧义会话绑定到指定岗位。"""
	try:
		conv_id = _parse_positive_int_id(conversation_id, "conversation_id")
		data = _parse_json_object(allow_empty=False)
	except ValueError as exc:
		return _api_error("INVALID_REQUEST", str(exc), status_code=400)
	if not str(data.get("job_id") or "").strip():
		return _api_error("INVALID_REQUEST", "缺少 job_id", status_code=400)
	job_id = str(data["job_id"]).strip()

	db = _get_web_db()
	try:
		job = db.execute(
			"SELECT id FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
		).fetchone()
		if not job:
			return _api_error("JOB_NOT_FOUND", "岗位不存在或已进入回收站", status_code=404)
		if not link_conversation(db, conv_id, job_id):
			return _api_error(
				"CONVERSATION_NOT_LINKABLE",
				"会话不存在或已处置（仅待处理会话可关联）",
				status_code=409,
			)
		add_history(db, job_id, "replied", "回复工作台人工关联会话")
		return _api_envelope({"conversation_id": conv_id, "job_id": job_id})
	finally:
		db.close()


@app.route("/api/conversations/<conversation_id>/dismiss", method="POST")
def api_conversation_dismiss(conversation_id):
	try:
		conv_id = _parse_positive_int_id(conversation_id, "conversation_id")
	except ValueError as exc:
		return _api_error("INVALID_REQUEST", str(exc), status_code=400)
	db = _get_web_db()
	try:
		if not set_conversation_handle_status(db, conv_id, "dismissed"):
			return _api_error("CONVERSATION_NOT_FOUND", "会话不存在", status_code=404)
		return _api_envelope({"conversation_id": conv_id, "handle_status": "dismissed"})
	finally:
		db.close()


@app.route("/api/conversations/<conversation_id>/resolve", method="POST")
def api_conversation_resolve(conversation_id):
	try:
		conv_id = _parse_positive_int_id(conversation_id, "conversation_id")
	except ValueError as exc:
		return _api_error("INVALID_REQUEST", str(exc), status_code=400)
	db = _get_web_db()
	try:
		if not set_conversation_handle_status(db, conv_id, "resolved"):
			return _api_error("CONVERSATION_NOT_FOUND", "会话不存在", status_code=404)
		return _api_envelope({"conversation_id": conv_id, "handle_status": "resolved"})
	finally:
		db.close()


@app.route("/api/conversations/<conversation_id>/draft", method="POST")
def api_conversation_draft(conversation_id):
	"""A3 回复草稿：只生成文本供复制，绝不发送（零平台副作用），生成后过事实校验。"""
	try:
		conv_id = _parse_positive_int_id(conversation_id, "conversation_id")
	except ValueError as exc:
		return _api_error("INVALID_REQUEST", str(exc), status_code=400)
	db = _get_web_db()
	try:
		conv = get_conversation(db, conv_id)
		if not conv:
			return _api_error("CONVERSATION_NOT_FOUND", "会话不存在", status_code=404)
		job_id = str(conv.get("job_id") or "").strip()
		if not job_id:
			return _api_error(
				"CONVERSATION_UNLINKED",
				"该会话尚未关联岗位，请先人工关联再生成草稿",
				status_code=409,
			)
		job_row = db.execute(
			"SELECT * FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
		).fetchone()
		if not job_row:
			return _api_error("JOB_NOT_FOUND", "关联岗位不存在或已进入回收站", status_code=404)
		from openjob.ai.greeter import generate_reply_draft

		result = generate_reply_draft(
			db, dict(job_row), str(conv.get("last_message_snippet") or ""), load_config(CONFIG_PATH)
		)
		issues = list(result.get("issues") or [])
		return _api_envelope({
			"conversation_id": conv_id,
			"job_id": job_id,
			"draft": result.get("draft"),
			"fact_status": "verified" if (result.get("draft") and not issues) else "unverified",
			"issues": issues,
			"injection_risks": list((result.get("source") or {}).get("hr_injection_risks") or []),
		})
	finally:
		db.close()


@app.route("/api/resume/version/<resume_id>/download")
def api_resume_version_download(resume_id):
	"""下载定制简历版本文件（?format=docx|pdf|md，默认 pdf）。"""
	format_requested = request.params.get("format", "pdf").strip().lower()
	db = _get_web_db()
	try:
		row = db.execute(
			"SELECT pdf_path, docx_path, content_md FROM resumes WHERE id = ?", (resume_id,)
		).fetchone()
	finally:
		db.close()
	if not row:
		return _json_response({"error": "简历版本不存在"}, 404)

	from openjob.ai.resume_engine.exporter import save_markdown

	path: Path | None = None
	if format_requested == "docx":
		path = Path(row["docx_path"]) if row["docx_path"] else None
	elif format_requested == "md":
		if row["content_md"]:
			path = save_markdown(row["content_md"], RESUME_DIR / f"resume_{resume_id}.md")
	else:
		path = Path(row["pdf_path"]) if row["pdf_path"] else None

	if not path or not path.is_file():
		return _json_response({"error": f"{format_requested.upper()} 文件不存在（可能未导出）"}, 404)
	config = load_config(CONFIG_PATH)
	custom_out = str((config.get("profile") or {}).get("resume_output_dir") or "").strip()
	allowed_roots = [DATA_DIR, BASE_DIR]
	if custom_out:
		allowed_roots.append(Path(custom_out))
	if not any(_is_path_within(path, root) for root in allowed_roots):
		return _json_response({"error": "简历文件路径越界，拒绝下载"}, 403)
	return static_file(path.name, root=str(path.parent), download=path.name)


@app.route("/api/jobs/<job_id>/verify-welfare")
def api_job_verify_welfare(job_id):
	"""福利核验：逐个关键词查 JD 原文并摘录证据（V1 迁入）。

	列表标签可能不完整/不真实，福利必须以 JD 原文为准。
	"""
	from urllib.parse import parse_qs

	query_values = parse_qs(request.query_string or "", encoding="utf-8")
	welfare_raw = str(query_values.get("welfare", [""])[0] or request.query.getunicode("welfare") or "")
	keywords = [w.strip() for w in welfare_raw.replace("，", ",").split(",") if w.strip()]
	if not keywords:
		return _json_response({"error": "请提供要核验的福利关键词，逗号分隔"}, 400)

	db = _get_web_db()
	try:
		row = db.execute("SELECT jd FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)).fetchone()
	finally:
		db.close()
	if not row:
		return _json_response({"error": "岗位不存在"}, 404)
	jd_text = str(row["jd"] or "")
	if not jd_text.strip():
		return _json_response({"error": "该岗位没有 JD 原文，无法核验"}, 404)

	results = []
	for kw in keywords:
		idx = jd_text.find(kw)
		if idx >= 0:
			snippet = jd_text[max(0, idx - 20): idx + len(kw) + 30].replace("\n", " ")
			results.append({"keyword": kw, "found": True, "evidence": snippet})
		else:
			results.append({"keyword": kw, "found": False, "evidence": ""})
	return _json_response({"results": results})


@app.route("/api/jobs/<job_id>")
def api_job_detail(job_id):
	db = _get_web_db()
	try:
		row = db.execute("SELECT * FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)).fetchone()
		if not row:
			return _json_response({"error": "岗位不存在"}, 404)
		job = dict(row)
		history_rows = db.execute(
			"SELECT id, action, detail, created_at FROM history WHERE job_id = ? ORDER BY id DESC LIMIT 100",
			(job_id,),
		).fetchall()
		job["history"] = [dict(item) for item in history_rows]
		from openjob.db import get_job_source_summaries

		summary = (get_job_source_summaries(db, [str(job_id)]) or {}).get(str(job_id)) or {}
		job["source_channels"] = summary.get("source_channels") or [str(job.get("source_channel") or "search")]
		job["source_labels"] = summary.get("source_labels") or []
		job["source_observations"] = summary.get("source_observations") or []
		return _json_response(job)
	finally:
		db.close()


@app.route("/api/jobs/<job_id>/mark-resume-sent", method="POST")
def api_job_mark_resume_sent(job_id):
	db = _get_web_db()
	try:
		row = db.execute("SELECT source_platform FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)).fetchone()
		if not row:
			return _json_response({"error": "岗位不存在或已进入回收站"}, 404)
		if not platform_supports(str(row["source_platform"] or "boss"), "deliver"):
			return _json_response({"error": "该岗位来源平台当前不支持投递或简历发送链路"}, 403)
		transition_job_status(db, job_id, "resume_sent")
		add_history(db, job_id, "resume_sent", "Web Dashboard 标记定制简历已发送")
		return _json_response({"success": True})
	except IllegalJobStatusTransition as exc:
		return _api_error("ILLEGAL_STATUS_TRANSITION", str(exc), status_code=409)
	finally:
		db.close()


@app.route("/api/jobs/<job_id>/resume/download")
def api_job_resume_download(job_id):
	db = _get_web_db()
	try:
		row = db.execute("SELECT resume_path FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)).fetchone()
		if not row or not row["resume_path"]:
			return _json_response({"error": "定制简历不存在"}, 404)
		resume_path = Path(row["resume_path"])
		if not resume_path.is_file():
			return _json_response({"error": "定制简历文件不存在"}, 404)
		config = load_config(CONFIG_PATH)
		custom_out = str((config.get("profile") or {}).get("resume_output_dir") or "").strip()
		allowed_roots = [DATA_DIR, BASE_DIR]
		if custom_out:
			allowed_roots.append(Path(custom_out))
		if not any(_is_path_within(resume_path, root) for root in allowed_roots):
			return _json_response({"error": "定制简历路径越界，拒绝下载"}, 403)
		return static_file(resume_path.name, root=str(resume_path.parent), download=resume_path.name)
	finally:
		db.close()




# ---------- 简历素材库 API（本地数据；source/notes 不出索引） ----------

MATERIALS_DATA_DIR = DATA_DIR  # set_base_dir 后随 BASE_DIR 走


def _materials_paths():
    from openjob.config import load_config
    from openjob.resume_materials import resolve_library_paths

    config = load_config(CONFIG_PATH)
    enabled = bool((config.get("profile") or {}).get("resume_materials_enabled", True))
    xlsx_path, index_path = resolve_library_paths(config, DATA_DIR)
    return enabled, xlsx_path, index_path


material_library_lock = Lock()


def _materials_import_in_progress() -> bool:
    from openjob.resume_materials_import import cleanup_expired_import_sessions

    base = DATA_DIR / "resume_material_imports"
    cleanup_expired_import_sessions(base)
    return base.exists() and any(p.is_dir() for p in base.iterdir())


def _load_material_import_session(data: dict):
    """加载并校验服务端暂存导入会话，绝不信任客户端的文件或 hash。"""
    import hashlib
    import re

    from openjob.resume_materials_import import IMPORT_ID_PATTERN, ImportSession

    import_id = data.get("import_id")
    if not isinstance(import_id, str) or not IMPORT_ID_PATTERN.fullmatch(import_id):
        raise ValueError("import_id 必须是 32 位小写十六进制")
    imports_base = (DATA_DIR / "resume_material_imports").resolve()
    session_dir = (imports_base / import_id).resolve()
    try:
        session_dir.relative_to(imports_base)
    except ValueError as exc:
        raise ValueError("非法 import_id") from exc
    staged = session_dir / "source.xlsx"
    analysis_path = session_dir / "analysis.json"
    if not staged.is_file() or not analysis_path.is_file():
        raise FileNotFoundError("导入会话不存在或已过期，请重新分析")
    client_hash = data.get("source_sha256")
    if not isinstance(client_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", client_hash):
        raise ValueError("source_sha256 必须是完整的 64 位小写十六进制 SHA-256")
    try:
        stored = json.loads(analysis_path.read_text(encoding="utf-8"))
        if not isinstance(stored, dict):
            raise ValueError("analysis.json 不是对象")
        session = ImportSession.from_storage_dict(stored)
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("导入会话数据已损坏，请重新分析") from exc

    if session.import_id != import_id or not re.fullmatch(r"[0-9a-f]{64}", session.source_sha256):
        raise ValueError("导入会话完整性校验失败，请重新分析")
    source_content = staged.read_bytes()
    staged_hash = hashlib.sha256(source_content).hexdigest()
    if client_hash != session.source_sha256 or staged_hash != session.source_sha256:
        raise ValueError("源文件在分析后已变化，请重新分析")
    return session_dir, session, source_content


def _materials_status_payload() -> dict:
    import hashlib

    enabled, xlsx_path, index_path = _materials_paths()
    payload = {
        "enabled": enabled, "valid": False, "stale": False, "source_sha256": "",
        "import_in_progress": _materials_import_in_progress(),
        "filename": xlsx_path.name, "count": 0, "sha256": "", "updated_at": "", "errors": [],
    }
    if not xlsx_path.exists() or not index_path.exists():
        return payload
    try:
        from openjob.resume_materials import load_index

        library = load_index(index_path)
        source_sha = hashlib.sha256(xlsx_path.read_bytes()).hexdigest()
        stale = source_sha != library.sha256
        payload.update(
            valid=True, stale=stale, count=library.count,
            sha256=library.sha256[:12], source_sha256=source_sha[:12],
            updated_at=library.updated_at,
        )
    except Exception as exc:
        payload["errors"] = [str(exc)]
    return payload


@app.route("/api/resume/materials/status")
def api_materials_status():
    from openjob.resume_materials import MaterialLibraryError

    try:
        return _json_response(_materials_status_payload())
    except MaterialLibraryError as exc:
        return _json_response({"error": str(exc)}, 400)


@app.route("/api/resume/materials")
def api_materials_list():
    from openjob.resume_materials import MaterialLibraryError, load_index

    def _fix_query_mojibake(value: str) -> str:
        """bottle 对 QUERY_STRING 的中文按 latin-1 解码产生 mojibake，转回 utf-8。"""
        try:
            return value.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return value

    try:
        payload = _materials_status_payload()
    except MaterialLibraryError as exc:
        return _json_response({"error": str(exc)}, 400)
    if not payload["valid"]:
        return _json_response({"items": [], "total": 0, **payload})

    _, _, index_path = _materials_paths()
    library = load_index(index_path)
    type_filter = _fix_query_mojibake(request.params.get("type", "")).strip().lower()
    query = _fix_query_mojibake(request.params.get("q", "")).strip().lower()
    try:
        limit = max(1, min(200, int(request.params.get("limit", "50"))))
    except ValueError:
        limit = 50
    items = []
    for item in library.items:
        if type_filter and item.get("type") != type_filter:
            continue
        blob = " ".join(str(item.get(k) or "") for k in ("title", "organization", "role", "description", "skills", "keywords")).lower()
        if query and query not in blob:
            continue
        items.append({k: v for k, v in item.items() if k not in ("source", "notes")})
    return _json_response({"items": items[:limit], "total": len(items), **payload})


@app.route("/api/resume/materials/analyze", method="POST")
def api_materials_analyze():
    """智能导入第一步：扫描任意 Excel，生成导入会话（不覆盖正式库）。"""
    from openjob.resume_materials_import import cleanup_expired_import_sessions

    cleanup_expired_import_sessions(DATA_DIR / "resume_material_imports")
    upload = request.files.get("file")
    raw_name = _upload_filename(upload) if upload is not None else ""
    if upload is None or not raw_name:
        return _json_response({"error": "请选择 .xlsx 文件"}, 400)
    try:
        content = _read_upload_bytes(upload)
    except ValueError as exc:
        return _json_response({"error": str(exc)}, 400)
    from openjob.resume_materials_import import analyze_workbook

    imports_dir = DATA_DIR / "resume_material_imports"
    try:
        session = analyze_workbook(content, filename=raw_name, imports_dir=imports_dir)
    except Exception as exc:
        message = str(exc)
        if "10MB" in message or "xlsx" in message or "XLSX" in message or "ZIP" in message:
            return _json_response({"error": message}, 400)
        return _json_response({"error": f"分析失败：{message}"}, 400)
    return _json_response({"success": True, **session.to_public_dict(), "requires_confirmation": True})


@app.route("/api/resume/materials/preview", method="POST")
def api_materials_preview():
    """确认前预览：重新读取暂存文件，返回行级验证结果（分页）。"""
    from openjob.resume_materials import MaterialLibraryError
    from openjob.resume_materials_import import validate_import_sheet

    try:
        data = _parse_json_object(allow_empty=False)
    except ValueError as exc:
        return _json_response({"error": str(exc)}, 400)
    if not data.get("import_id"):
        return _json_response({"error": "缺少 import_id"}, 400)

    try:
        _, session, source_content = _load_material_import_session(data)
    except FileNotFoundError as exc:
        return _json_response({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json_response({"error": str(exc)}, 400)

    raw_sheet = data.get("sheet")
    if not isinstance(raw_sheet, dict):
        return _json_response({"error": "sheet 必须是对象"}, 400)
    sheet_config = dict(raw_sheet)
    name = str(sheet_config.get("name") or "")
    if not name:
        return _json_response({"error": "缺少 sheet.name"}, 400)

    raw_defaults = data.get("defaults")
    if raw_defaults is not None and not isinstance(raw_defaults, dict):
        return _json_response({"error": "defaults 必须是对象"}, 400)
    defaults = raw_defaults or {"resume_allowed": True, "priority": 3}
    try:
        result = validate_import_sheet(
            source_content, session=session, sheet_config=sheet_config, defaults=defaults,
        )
    except ValueError as exc:
        return _json_response({"error": str(exc)}, 400)
    except MaterialLibraryError as exc:
        return _json_response({"error": str(exc)}, 400)

    try:
        page = max(1, int(data.get("page", 1)))
        page_size = max(1, min(200, int(data.get("page_size", 50))))
    except (TypeError, ValueError):
        page, page_size = 1, 50

    rows_payload = [
        {
            "excel_row": row.excel_row,
            "generated_id": row.generated_id,
            "type": row.material.get("type", "other"),
            "title": row.material.get("title", ""),
            "description": (row.material.get("description") or "")[:80],
            "status": row.status,
            "issues": list(row.issues),
            "excluded": row.excluded,
        }
        for row in result.rows
    ]
    total_rows = len(rows_payload)
    total_pages = max(1, -(-total_rows // page_size))
    page = min(max(1, page), total_pages)
    paged = rows_payload[(page - 1) * page_size : page * page_size]

    return _json_response({
        "success": True,
        "sheet": {
            "name": result.name,
            "columns": list(result.columns),
            "mapping": [dict(m) for m in result.mapping],
            "total_rows": total_rows,
            "valid_rows": len(result.valid_rows),
            "invalid_rows": len(result.invalid_rows),
            "blank_rows": len(result.blank_rows),
            "excluded_rows": sum(1 for r in result.rows if r.excluded),
        },
        "rows": paged,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    })


@app.route("/api/resume/materials/confirm", method="POST")
def api_materials_confirm():
    """智能导入第二步：按用户确认的映射严格转换并原子落盘。"""
    try:
        data = request.json
    except Exception:
        return _json_response({"error": "请求体必须是 JSON"}, 400)
    if not isinstance(data, dict) or not data.get("import_id"):
        return _json_response({"error": "缺少 import_id"}, 400)

    try:
        session_dir, session, source_content = _load_material_import_session(data)
    except FileNotFoundError as exc:
        return _json_response({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json_response({"error": str(exc)}, 400)

    sheets = data.get("sheets")
    if not isinstance(sheets, list):
        return _json_response({"error": "sheets 必须是数组"}, 400)
    included_names: set[str] = set()
    for sheet_conf in sheets:
        if not isinstance(sheet_conf, dict):
            return _json_response({"error": "sheets 的每项必须是对象"}, 400)
        name = str(sheet_conf.get("name") or "")
        if name in included_names:
            return _json_response({"error": f"Sheet「{name}」重复提交"}, 400)
        included_names.add(name)

    enabled, official_xlsx, official_index = _materials_paths()
    defaults = data.get("defaults") or {"resume_allowed": True, "priority": 3}
    from openjob.resume_materials import MaterialLibraryError
    from openjob.resume_materials_import import cleanup_expired_import_sessions, validate_import_sheet

    cleanup_expired_import_sessions(DATA_DIR / "resume_material_imports")

    warnings: list = []
    invalid_summary: list[dict] = []
    excluded_total = 0
    ignored_total = 0
    all_items: list[dict] = []
    seen_item_ids: dict[str, tuple[str, int]] = {}
    try:
        for sheet_conf in sheets:
            if not sheet_conf.get("include", True):
                # 即使用户选择跳过，也需要校验 Sheet 属于当前会话。
                if not any(s.get("name") == sheet_conf.get("name") for s in session.sheets):
                    raise ValueError(f"Sheet「{sheet_conf.get('name')}」不在分析会话中")
                warnings.append(f"Sheet「{sheet_conf.get('name')}」已按你的选择跳过")
                continue
            result = validate_import_sheet(
                source_content, session=session, sheet_config=sheet_conf, defaults=defaults,
            )
            for row in result.rows:
                if row.status == "example":
                    excluded_total += 1
                    warnings.append(f"Sheet「{result.name}」第 {row.excel_row} 行为模板示例行，已忽略")
                    continue
                if row.status == "blank":
                    # Numbered-but-empty template rows are an expected shape,
                    # not user exclusions or import errors.
                    ignored_total += 1
                    continue
                if row.excluded:
                    excluded_total += 1
                    warnings.append(f"Sheet「{result.name}」第 {row.excel_row} 行已按你的选择排除")
                    continue
                if row.status == "invalid":
                    invalid_summary.append({
                        "sheet": result.name, "excel_row": row.excel_row,
                        "issues": list(row.issues),
                    })
                    continue
                previous = seen_item_ids.get(row.generated_id)
                if previous:
                    invalid_summary.append({
                        "sheet": result.name, "excel_row": row.excel_row,
                        "issues": [
                            f"id「{row.generated_id}」与 Sheet「{previous[0]}」第 {previous[1]} 行重复"
                        ],
                    })
                    continue
                seen_item_ids[row.generated_id] = (result.name, row.excel_row)
                all_items.append(row.material)
        if invalid_summary:
            return _json_response({
                "error": f"仍有 {len(invalid_summary)} 个未排除的错误行，请先在预览中排除或修正映射",
                "invalid_rows": invalid_summary,
                "warnings": warnings,
            }, 422)
        if not all_items:
            return _json_response({"error": "没有可导入的有效素材行", "warnings": warnings}, 400)
    except ValueError as exc:
        return _json_response({"error": str(exc), "warnings": warnings}, 400)
    except MaterialLibraryError as exc:
        return _json_response({"error": str(exc), "warnings": warnings}, 400)
    except Exception as exc:
        return _json_response({"error": f"导入失败：{exc}", "warnings": warnings}, 400)

    with material_library_lock:
        try:
            from openjob.resume_materials_import import commit_import

            library = commit_import(source_content, all_items, xlsx_path=official_xlsx, index_path=official_index)
        except MaterialLibraryError as exc:
            return _json_response({"error": str(exc), "warnings": warnings}, 400)
        except Exception as exc:
            return _json_response({"error": f"写入正式库失败：{exc}", "warnings": warnings}, 400)

    # 成功后清理暂存
    import shutil

    shutil.rmtree(session_dir, ignore_errors=True)
    return _json_response({
        "success": True,
        "count": library.count,
        "sha256": library.sha256[:12],
        "warnings": warnings,
        "excluded_rows": excluded_total,
        "ignored_rows": ignored_total,
    })


@app.route("/api/resume/materials/import/<import_id>", method="DELETE")
def api_materials_import_cancel(import_id):
    """取消并删除暂存导入会话；不影响正式素材库。"""
    import shutil

    from openjob.resume_materials_import import IMPORT_ID_PATTERN, cleanup_expired_import_sessions

    if not IMPORT_ID_PATTERN.fullmatch(import_id):
        return _json_response({"error": "import_id 必须是 32 位小写十六进制"}, 400)
    base = (DATA_DIR / "resume_material_imports").resolve()
    cleanup_expired_import_sessions(base)
    if not base.exists():
        return _json_response({"error": "导入会话不存在"}, 404)
    target = (base / import_id).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return _json_response({"error": "非法 import_id"}, 400)
    if not target.is_dir():
        return _json_response({"error": "导入会话不存在"}, 404)
    shutil.rmtree(target, ignore_errors=True)
    return _json_response({"success": True})


@app.route("/api/resume/materials/upload", method="POST")
def api_materials_upload():
    upload = request.files.get("file")
    raw_name = _upload_filename(upload) if upload is not None else ""
    if upload is None or not raw_name:
        return _json_response({"error": "请选择 .xlsx 素材文件"}, 400)
    try:
        content = _read_upload_bytes(upload)
    except ValueError as exc:
        return _json_response({"error": str(exc)}, 400)
    from openjob.resume_materials import MaterialLibraryError, parse_workbook, save_library_atomically

    try:
        library = parse_workbook(content, filename=raw_name)
    except MaterialLibraryError as exc:
        return _json_response({"error": str(exc)}, 400)
    except Exception as exc:
        return _json_response({"error": f"素材文件处理失败：{exc}"}, 500)

    try:
        _, xlsx_path, index_path = _materials_paths()
    except MaterialLibraryError as exc:
        return _json_response({"error": str(exc)}, 400)
    try:
        with material_library_lock:
            save_library_atomically(library, content, xlsx_path=xlsx_path, index_path=index_path)
    except OSError as exc:
        return _json_response({"error": f"保存失败：{exc}"}, 500)
    return _json_response({"success": True, "filename": raw_name, "count": library.count, "sha256": library.sha256[:12]})


@app.route("/api/resume/materials/refresh", method="POST")
def api_materials_refresh():
    from openjob.resume_materials import MaterialLibraryError, load_or_refresh_library

    try:
        _, xlsx_path, index_path = _materials_paths()
    except MaterialLibraryError as exc:
        return _json_response({"error": str(exc)}, 400)
    if not xlsx_path.exists():
        return _json_response({"error": "未找到素材库文件，请先上传"}, 400)
    try:
        with material_library_lock:
            library = load_or_refresh_library(xlsx_path, index_path)
    except MaterialLibraryError as exc:
        return _json_response({"error": str(exc)}, 400)
    return _json_response({"success": True, "count": library.count, "sha256": library.sha256[:12]})


@app.route("/api/resume/materials/template")
def api_materials_template():
    from openjob.resume_materials import build_template_workbook

    content = build_template_workbook()
    response.set_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response.set_header("Content-Disposition", 'attachment; filename="openjob-resume-materials-template.xlsx"')
    return content


@app.route("/api/resume/materials", method="DELETE")
def api_materials_delete():
    from openjob.resume_materials import MaterialLibraryError

    try:
        _, xlsx_path, index_path = _materials_paths()
    except MaterialLibraryError as exc:
        return _json_response({"error": str(exc)}, 400)
    # 只允许删除位于 DATA_DIR 内的文件；边界用 resolve()+relative_to 校验，不用字符串前缀
    with material_library_lock:
        for path in (xlsx_path, index_path):
            if not path.exists():
                continue
            try:
                path.resolve().relative_to(DATA_DIR.resolve())
            except ValueError:
                return _json_response({"error": "素材库路径越界，拒绝删除"}, 400)
            path.unlink()
    return _json_response({"success": True})


@app.route("/api/resume/bases")
def api_resume_bases_list():
	db = _get_web_db()
	try:
		return _json_response({"bases": list_base_resumes(db)})
	finally:
		db.close()


@app.route("/api/resume/bases", method="POST")
def api_resume_bases_upload():
	"""上传一份底稿：multipart(file, name, direction, is_default)。"""
	try:
		upload = request.files.get("file")
	except Exception:
		upload = None
	raw_name = _upload_filename(upload) if upload is not None else ""
	if upload is None or not raw_name:
		return _json_response({"error": "请选择简历文件（md/docx/带文字层 pdf）"}, 400)

	name = (request.forms.get("name") or "").strip()
	direction = (request.forms.get("direction") or "").strip()
	is_default_raw = request.forms.get("is_default")
	is_default = str(is_default_raw or "").lower() in {"1", "true", "yes"}

	try:
		_original_bytes = _read_upload_bytes(upload)
	except ValueError as exc:
		return _json_response({"error": str(exc)}, 400)
	try:
		_stored_name, content = prepare_resume_content(raw_name, _original_bytes)
	except ResumeUploadError as exc:
		return _json_response({"error": str(exc)}, 400)
	if isinstance(content, bytes):
		content = content.decode("utf-8", errors="replace")
	if not content.strip():
		return _json_response({"error": "解析出的简历内容为空"}, 400)
	content_text = content.decode("utf-8", errors="replace") if isinstance(content, bytes) else str(content)
	if any(marker in content_text for marker in _RESUME_TEMPLATE_MARKERS):
		return _json_response({"error": "检测到示例/占位身份信息，请上传真实简历底稿"}, 400)

	display_name = name or Path(raw_name).stem
	# 保存原始文件作为排版模板（仅 Word；其他格式无模板）
	upload_is_docx = Path(raw_name).suffix.lower() == ".docx"
	existing = None
	if upload_is_docx:
		template_dir = RESUME_DIR / "templates"
		template_dir.mkdir(parents=True, exist_ok=True)

		db = _get_web_db()
		try:
			existing = db.execute(
				"SELECT id FROM base_resumes WHERE name = ? OR (direction != '' AND direction = ?) LIMIT 1",
				(display_name, direction),
			).fetchone()
		finally:
			db.close()

	db = _get_web_db()
	try:
		if upload_is_docx and existing:
			# 同名/同方向重传 → 更新内容、模板与元数据，不新增重复记录
			base_id = str(existing["id"])
			from openjob.db import update_base_resume as _update_base

			template_path = RESUME_DIR / "templates" / f"{base_id}.docx"
			template_path.parent.mkdir(parents=True, exist_ok=True)
			template_path.write_bytes(_original_bytes)
			_update_base(
				db,
				base_id,
				name=display_name if name else None,
				direction=direction if direction else None,
				is_default=True if is_default else None,
				content_md=content_text,
				template_path=str(template_path),
			)
			return _json_response({"success": True, "id": base_id, "name": display_name, "updated": True})

		base_id = str(uuid4())
		insert_base_resume(db, base_id=base_id, name=display_name, direction=direction,
			content_md=content_text,
			is_default=is_default)
		if upload_is_docx:
			template_path = RESUME_DIR / "templates" / f"{base_id}.docx"
			template_path.parent.mkdir(parents=True, exist_ok=True)
			template_path.write_bytes(_original_bytes)
			from openjob.db import update_base_resume as _update_base

			_update_base(db, base_id, template_path=str(template_path))
		return _json_response({"success": True, "id": base_id, "name": display_name})
	finally:
		db.close()


@app.route("/api/resume/bases/<base_id>", method="PATCH")
def api_resume_bases_update(base_id):
	try:
		data = request.json
	except Exception:
		return _json_response({"error": "请求体必须是 JSON"}, 400)
	if not isinstance(data, dict):
		return _json_response({"error": "请求体必须是 JSON"}, 400)

	db = _get_web_db()
	try:
		updated = update_base_resume(
			db,
			base_id,
			name=(str(data["name"]).strip() or None) if "name" in data else None,
			direction=(str(data["direction"]).strip()) if "direction" in data else None,
			is_default=bool(data["is_default"]) if "is_default" in data else None,
		)
		if not updated:
			return _json_response({"error": "底稿不存在"}, 404)
		return _json_response({"success": True})
	finally:
		db.close()


@app.route("/api/resume/bases/<base_id>", method="DELETE")
def api_resume_bases_delete(base_id):
	db = _get_web_db()
	try:
		if not delete_base_resume(db, base_id):
			return _json_response({"error": "底稿不存在"}, 404)
		return _json_response({"success": True})
	finally:
		db.close()

@app.route("/api/resume/jobs-with-versions")
def api_resume_jobs_with_versions():
	"""有定制简历版本的岗位列表（供简历工作台下拉置顶）。"""
	db = _get_web_db()
	try:
		rows = db.execute(
			"SELECT DISTINCT j.id, j.title, j.company, COUNT(r.id) AS version_count "
			"FROM resumes r JOIN jobs j ON j.id = r.job_id "
			"WHERE j.deleted_at IS NULL "
			"GROUP BY j.id, j.title, j.company ORDER BY version_count DESC, j.created_at DESC"
		).fetchall()
	finally:
		db.close()
	return _json_response({"jobs": [dict(r) for r in rows]})


@app.route("/api/resume/generate", method="POST")
def api_resume_generate():
	"""触发定制简历生成（幂等：已有 review 版返回既有；重新生成需 confirm）。"""
	try:
		data = request.json
	except Exception:
		return _json_response({"error": "请求体必须是 JSON"}, 400)
	if not isinstance(data, dict) or not str(data.get("job_id") or "").strip():
		return _json_response({"error": "缺少 job_id"}, 400)

	job_id = str(data["job_id"]).strip()
	confirm = bool(data.get("confirm_regenerate"))
	config = load_config(CONFIG_PATH)

	from openjob.ai.resume_engine import generate_resume

	try:
		result = generate_resume(job_id, config, confirm_regenerate=confirm)
	except OperationCancelled:
		return _json_response({"error": "任务已取消"}, 409)
	except Exception as exc:
		reason = getattr(exc, "user_message", None) or getattr(exc, "reason", None) or str(exc)
		return _json_response({"error": reason}, 400)
	if not result.ok:
		return _json_response({"error": result.reason or "生成失败"}, 400)
	return _json_response({
		"success": True,
		"resume_id": result.resume_id,
		"reused": result.reused,
		"content_md": result.content_md,
	})


@app.route("/api/resume/<job_id>/versions")
def api_resume_versions(job_id):
	db = _get_web_db()
	try:
		row = db.execute("SELECT 1 FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)).fetchone()
		if not row:
			return _json_response({"error": "岗位不存在"}, 404)
		rows = db.execute(
			"SELECT id, version, status, pdf_path, risk_flags_json, error, created_at, updated_at "
			"FROM resumes WHERE job_id = ? ORDER BY version DESC",
			(job_id,),
		).fetchall()
		return _json_response({"versions": [dict(r) for r in rows]})
	finally:
		db.close()


@app.route("/api/resume/version/<resume_id>")
def api_resume_version_detail(resume_id):
	db = _get_web_db()
	try:
		row = db.execute("SELECT * FROM resumes WHERE id = ?", (resume_id,)).fetchone()
		if not row:
			return _json_response({"error": "简历版本不存在"}, 404)
		return _json_response(dict(row))
	finally:
		db.close()


@app.route("/api/resume/version/<resume_id>", method="PATCH")
def api_resume_version_patch(resume_id):
	"""逐块采纳/撤销/手改：提交完整 diff，服务端基于 base_md 重新合成。"""
	try:
		data = request.json
	except Exception:
		return _json_response({"error": "请求体必须是 JSON"}, 400)
	if not isinstance(data, dict) or not isinstance(data.get("diff"), list):
		return _json_response({"error": "缺少 diff 数组"}, 400)

	db = _get_web_db()
	try:
		record = db.execute("SELECT * FROM resumes WHERE id = ?", (resume_id,)).fetchone()
		if not record:
			return _json_response({"error": "简历版本不存在"}, 404)
		if record["status"] not in ("review", "exported"):
			return _json_response({"error": f"当前状态 {record['status']} 不可编辑"}, 409)

		base_md = record["base_md"] or ""
		# 素材审计：material_ids 必须是本版本已审计选中素材的子集（旧版本只允许空数组）
		allowed_material_ids: set[str] = set()
		if record["material_selection_json"]:
			try:
				selection = json.loads(record["material_selection_json"])
				allowed_material_ids = {str(m.get("id")) for m in selection if isinstance(m, dict)}
			except (json.JSONDecodeError, TypeError):
				allowed_material_ids = set()

		diff = []
		used_material_ids: list[str] = []
		material_backed_changes = 0
		for item in data["diff"]:
			if not isinstance(item, dict):
				return _json_response({"error": "diff 项必须是对象"}, 400)
			material_ids_raw = item.get("material_ids", [])
			if not isinstance(material_ids_raw, list):
				return _json_response({"error": "material_ids 必须是字符串数组"}, 400)
			material_ids = []
			for raw_id in material_ids_raw:
				value = str(raw_id or "").strip()
				if not value:
					continue
				if value not in allowed_material_ids:
					return _json_response({"error": f"material_ids 引用了本版本选中素材之外的素材：{value}"}, 400)
				if value not in material_ids:
					material_ids.append(value)
				if value not in used_material_ids:
					used_material_ids.append(value)
			if material_ids:
				material_backed_changes += 1
			if len(used_material_ids) > MAX_SELECTED_MATERIALS:
				return _json_response({"error": f"本次改写最多只能引用 {MAX_SELECTED_MATERIALS} 条素材"}, 400)
			if material_backed_changes > MAX_MATERIAL_BACKED_CHANGES:
				return _json_response({"error": f"本次改写最多只能让 {MAX_MATERIAL_BACKED_CHANGES} 个简历变量行使用新增素材"}, 400)
			diff.append({
				"section": str(item.get("section") or ""),
				"before": str(item.get("before") or ""),
				"after": str(item.get("after") or ""),
				"reason": str(item.get("reason") or ""),
				"risk": str(item.get("risk") or ""),
				"adopted": bool(item.get("adopted", True)),
				"material_ids": material_ids,
			})

		from openjob.ai.resume_engine import reassemble_from_diff
		from openjob.ai.resume_engine.optimizer import validate_assembled

		assembled = reassemble_from_diff(base_md, diff)
		# PATCH 时素材事实已经过生成期审计，此处不做重复放宽
		blocking, warnings = validate_assembled(base_md, assembled)
		if blocking:
			return _json_response({"error": "；".join(blocking), "blocking": blocking}, 400)

		risk_flags = sorted({item["risk"] for item in diff if item["adopted"] and item["risk"]} | set(warnings))
		update_resume_version(
			db,
			resume_id,
			diff_json=json.dumps(diff, ensure_ascii=False),
			content_md=assembled,
			risk_flags_json=json.dumps(risk_flags, ensure_ascii=False),
			status="review",
		)
		set_job_resume_pointer(db, record["job_id"], resume_id=resume_id, resume_status="review")
		return _json_response({"success": True, "content_md": assembled, "risk_flags": risk_flags})
	finally:
		db.close()


@app.route("/api/resume/version/<resume_id>/export", method="POST")
def api_resume_version_export(resume_id):
	try:
		body = _parse_json_object()
	except ValueError as exc:
		return _json_response({"error": str(exc)}, 400)
	fmt = str(body.get("format") or "both").strip().lower()
	if fmt not in {"pdf", "docx", "md", "both"}:
		return _json_response({"error": "format 只支持 pdf / docx / md / both"}, 400)

	db = _get_web_db()
	try:
		record = db.execute("SELECT status FROM resumes WHERE id = ?", (resume_id,)).fetchone()
		if not record:
			return _json_response({"error": "简历版本不存在"}, 404)
		if record["status"] not in ("review", "exported"):
			return _json_response({"error": f"当前状态 {record['status']} 不可导出"}, 409)
	finally:
		db.close()

	from openjob.ai.resume_engine import export_resume_pdf

	try:
		path = export_resume_pdf(resume_id, load_config(CONFIG_PATH), fmt=fmt)
	except Exception as exc:
		return _json_response({"error": f"导出失败：{exc}"}, 500)
	if path is None:
		return _json_response({"error": "导出失败：缺少简历内容"}, 400)
	return _json_response({"success": True, "path": str(path)})


@app.route("/api/resume/version/<resume_id>/mark-sent", method="POST")
def api_resume_version_mark_sent(resume_id):
	try:
		data = request.json
	except Exception:
		data = {}
	if not isinstance(data, dict):
		data = {}
	job_id = str(data.get("job_id") or "").strip()
	if not job_id:
		return _json_response({"error": "缺少 job_id"}, 400)

	db = _get_web_db()
	try:
		from openjob.ai.resume_engine import mark_resume_sent

		if not mark_resume_sent(resume_id, job_id, "Web Dashboard 标记定制简历已发送"):
			return _json_response({"error": "简历版本与岗位不匹配"}, 404)
		return _json_response({"success": True})
	finally:
		db.close()


@app.route("/api/history/<history_id>/reply", method="POST")
def api_history_reply(history_id):
	try:
		hist_id = _parse_positive_int_id(history_id, "history_id")
		body = _parse_json_object()
	except ValueError as exc:
		return _json_response({"error": str(exc)}, 400)
	db = _get_web_db()
	try:
		message = str(body.get("message", "")).strip()
		if not message:
			return _json_response({"error": "回复内容不能为空"}, 400)

		row = db.execute(
			"SELECT id, job_id, action, detail FROM history WHERE id = ?",
			(hist_id,),
		).fetchone()
		if not row:
			return _json_response({"error": "待回复记录不存在"}, 404)
		if row["action"] != "reply_pending":
			return _json_response({"error": "只能确认待回复记录"}, 400)

		from openjob.executor.monitor import _build_reply_resolution_detail, _parse_reply_detail

		# 先校验并迁移状态，避免状态冲突 409 时已经提前提交 replied 台账
		transition_job_status(db, row["job_id"], "replied")
		add_history(
			db,
			row["job_id"],
			"replied",
			_build_reply_resolution_detail(
				"replied.v1",
				"Web Dashboard 确认回复",
				row["detail"],
				message,
				int(row["id"]),
			),
		)
		pending_payload = _parse_reply_detail(row["detail"])
		hr_question = str(pending_payload.get("hr_question") or "").strip()
		record_job_reply(db, row["job_id"], hr_question[:60])
		return _json_response({"success": True, "message": "回复已记录，请在招聘平台手动发送。"})
	except IllegalJobStatusTransition as e:
		return _api_error("ILLEGAL_STATUS_TRANSITION", str(e), status_code=409)
	except Exception as e:
		return _json_response({"error": str(e)}, 500)
	finally:
		db.close()


@app.route("/api/history/<history_id>/dismiss", method="POST")
def api_history_dismiss(history_id):
	db = _get_web_db()
	try:
		row = db.execute(
			"SELECT id, job_id, action, detail FROM history WHERE id = ?",
			(history_id,),
		).fetchone()
		if not row:
			return _json_response({"error": "待回复记录不存在"}, 404)
		if row["action"] != "reply_pending":
			return _json_response({"error": "只能放弃待回复记录"}, 400)

		from openjob.executor.monitor import _build_reply_resolution_detail

		add_history(
			db,
			row["job_id"],
			"reply_dismissed",
			_build_reply_resolution_detail(
				"reply_dismissed.v1",
				"Web Dashboard 放弃回复建议",
				row["detail"],
				pending_history_id=int(row["id"]),
			),
		)
		return _json_response({"success": True})
	finally:
		db.close()


# ─── Config APIs ─────────────────────────────────────────

@app.route("/api/config")
def api_config_get():
	try:
		config = _redact_config_for_response(load_config(CONFIG_PATH))
		return _json_response(config)
	except Exception as e:
		return _json_response({"error": str(e)}, 500)


@app.route("/api/config", method="POST")
def api_config_post():
	try:
		data = _parse_json_object(allow_empty=False)
		if not data:
			return _json_response({"error": "Empty body"}, 400)
		with config_lock:
			data = _sanitize_config_for_write(data)
			normalize_schedule_config(data)

			# Basic validation
			profile = data.get("profile", {})
			if profile is None:
				profile = {}
			if not isinstance(profile, dict):
				return _json_response({"error": "profile 必须是对象"}, 400)
			try:
				sal_min = float(profile.get("salary_min", 0) or 0)
				sal_max = float(profile.get("salary_max", 0) or 0)
			except (TypeError, ValueError):
				return _json_response({"error": "薪资上下限必须是数字"}, 400)
			if sal_min > sal_max and sal_max > 0:
				return _json_response({"error": "salary_min must be <= salary_max"}, 400)

			# Write YAML (backend exclusively owns YAML serialization)
			_write_config(data)

		return _json_response({"success": True, "message": "配置已保存"})
	except ValueError as e:
		return _json_response({"error": str(e)}, 400)
	except Exception as e:
		return _json_response({"error": str(e)}, 500)


@app.route("/api/config/schema")
def api_config_schema():
	try:
		with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
			schema = json.load(f)
		return _json_response(schema)
	except Exception as e:
		return _json_response({"error": str(e)}, 500)


@app.route("/api/config/download")
def api_config_download():
	if CONFIG_PATH.exists():
		response.content_type = "application/x-yaml; charset=utf-8"
		response.headers["Content-Disposition"] = "attachment; filename=config.yaml"
		return _config_download_payload(load_config(CONFIG_PATH))
	abort(404, "config.yaml not found")


@app.route("/api/config/cities")
def api_cities():
	return _json_response(get_city_map(BASE_DIR))


@app.route("/api/config/cities/lookup", method="POST")
def api_city_lookup():
	try:
		body = _parse_json_object()
		city = str(body.get("city") or "").strip()
		city_code = get_city_map(BASE_DIR).get(city)
		if city_code:
			return _json_response({"name": city, "code": city_code})
		return _json_response(lookup_city(city))
	except (CityLookupError, ValueError) as exc:
		return _json_response({"error": str(exc)}, 400)


@app.route("/api/cities")
def api_city_snapshot():
	platform = request.params.get("platform", "").strip().lower()
	if platform == "zhilian":
		snapshot = load_zhilian_city_snapshot()
		return _json_response({
			"ok": True,
			"source": snapshot["source"],
			"count": len(snapshot["cities"]),
			"updated_at": snapshot.get("fetched_at"),
			"note": snapshot.get("note", ""),
			"cities": snapshot["cities"],
		})
	if platform == "51job":
		snapshot = load_51job_city_snapshot()
		return _json_response({
			"ok": True,
			"source": snapshot["source"],
			"count": len(snapshot["cities"]),
			"note": snapshot.get("note", ""),
			"cities": snapshot["cities"],
		})
	try:
		snapshot = load_city_snapshot(BASE_DIR)
		return _json_response({
			"ok": True,
			"source": snapshot.get("source", "bundled"),
			"count": len(snapshot.get("cities", [])),
			"updated_at": snapshot.get("fetched_at"),
			"cities": snapshot.get("cities", []),
		})
	except Exception:
		return _json_response({
			"ok": False,
			"source": "bundled",
			"count": 0,
			"cities": [],
			"error": "本地城市列表不可用",
		}, 500)


@app.route("/api/cities/refresh", method="POST")
def api_city_refresh():
	platform = request.params.get("platform", "").strip().lower()
	if platform in {"zhilian", "51job"}:
		label = "智联" if platform == "zhilian" else "51job"
		return _json_response({
			"ok": False,
			"source": "local",
			"using_local_data": True,
			"error": f"{label}使用内置城市目录，不执行联网刷新；岗位采集窗口会根据城市名称自动匹配编码。",
		}, 409)
	try:
		snapshot = refresh_city_cache(DATA_DIR / "cities.cache.json")
		return _json_response({
			"ok": True,
			"source": "cache",
			"count": len(snapshot.get("cities", [])),
			"updated_at": snapshot.get("fetched_at"),
			"cities": snapshot.get("cities", []),
		})
	except CityRefreshError as exc:
		return _json_response({
			"ok": False,
			"source": "local",
			"using_local_data": True,
			"error": str(exc),
		}, 502)


@app.route("/api/jobs/export", method="POST")
def api_jobs_export():
	db = _get_web_db()
	try:
		body = request.json or {}
		if not isinstance(body, dict):
			return _json_response({"error": "请求体必须是对象"}, 400)
		format_value = body.get("format", "xlsx")
		scope = body.get("scope", "all")
		job_ids = body.get("job_ids", [])
		filters = body.get("filters", {})
		if not isinstance(job_ids, list):
			return _json_response({"error": "岗位 ID 必须是数组"}, 400)
		if not isinstance(filters, dict):
			return _json_response({"error": "筛选条件必须是对象"}, 400)
		content, content_type, filename = export_jobs(
			db,
			format=format_value,
			scope=scope,
			job_ids=job_ids,
			filters=filters,
		)
		exported_count = export_row_count(db, scope=scope, job_ids=job_ids, filters=filters)
		response.content_type = content_type
		response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
		response.headers["Content-Length"] = str(len(content))
		response.headers["X-Exported-Count"] = str(exported_count)
		return content
	except InvalidJobSelectionError as exc:
		return _json_response({
			"error": str(exc),
			"code": "invalid_job_ids",
			"invalid_ids": exc.invalid_ids,
		}, 400)
	except ValueError as exc:
		return _json_response({"error": str(exc)}, 400)
	except Exception:
		return _json_response({"error": "岗位导出失败"}, 500)
	finally:
		db.close()


def _job_action_payload():
	body = request.json or {}
	if not isinstance(body, dict):
		raise ValueError("请求体必须是对象")
	job_ids = body.get("job_ids")
	if not isinstance(job_ids, list):
		raise ValueError("岗位 ID 必须是数组")
	return body, job_ids


def _job_action_error(exc: ValueError):
	payload = {"error": str(exc), "code": getattr(exc, "code", "invalid_request")}
	if isinstance(exc, (JobDeletionConflictError, JobManualSentConflictError)):
		payload["blocked"] = exc.blocked
		payload["not_found"] = exc.not_found
	return _json_response(payload, 409 if isinstance(exc, (JobDeletionConflictError, JobManualSentConflictError)) else 400)


def _active_task_mutation_error():
	active = task_runner.status().get("active")
	if not active:
		return None
	return _json_response({
		"error": f"当前后台任务「{active.get('label', '未知任务')}」仍在运行，请停止或等待结束后再修改岗位状态",
		"code": "active_task_conflict",
		"task_id": active.get("id"),
	}, 409)


@app.route("/api/jobs/soft-delete", method="POST")
def api_jobs_soft_delete():
	db = _get_web_db()
	try:
		body, job_ids = _job_action_payload()
		with job_mutation_lock:
			conflict = _active_task_mutation_error()
			if conflict is not None:
				return conflict
			result = soft_delete_jobs(
				db,
				job_ids,
				confirmed=body.get("confirmed") is True,
				reason=str(body.get("reason") or "用户移入回收站"),
			)
		return _json_response(result)
	except (ValueError, JobDeletionConflictError) as exc:
		return _job_action_error(exc)
	finally:
		db.close()


@app.route("/api/jobs/restore", method="POST")
def api_jobs_restore():
	db = _get_web_db()
	try:
		body, job_ids = _job_action_payload()
		with job_mutation_lock:
			conflict = _active_task_mutation_error()
			if conflict is not None:
				return conflict
			result = restore_jobs(db, job_ids, confirmed=body.get("confirmed") is True)
		return _json_response(result)
	except (ValueError, JobDeletionConflictError) as exc:
		return _job_action_error(exc)
	finally:
		db.close()


@app.route("/api/jobs/manual-sent", method="POST")
def api_jobs_manual_sent():
	db = _get_web_db()
	try:
		body, job_ids = _job_action_payload()
		with job_mutation_lock:
			conflict = _active_task_mutation_error()
			if conflict is not None:
				return conflict
			result = mark_external_jobs_sent(
				db,
				job_ids,
				confirmed=body.get("confirmed") is True,
			)
		return _json_response(result)
	except (ValueError, JobManualSentConflictError) as exc:
		return _job_action_error(exc)
	finally:
		db.close()


@app.route("/api/jobs/permanent-delete", method="POST")
def api_jobs_permanent_delete():
	db = _get_web_db()
	try:
		body, job_ids = _job_action_payload()
		with job_mutation_lock:
			conflict = _active_task_mutation_error()
			if conflict is not None:
				return conflict
			result = permanent_delete_jobs(
				db,
				job_ids,
				confirmed=body.get("confirmed") is True,
				confirmation=body.get("confirmation", ""),
			)
		return _json_response(result)
	except (ValueError, JobDeletionConflictError) as exc:
		return _job_action_error(exc)
	finally:
		db.close()


# ─── Resume APIs ─────────────────────────────────────────

@app.route("/api/resume")
def api_resume_get():
	try:
		config = load_config(CONFIG_PATH)
		resume_path = config.get("profile", {}).get("resume_path", "")
		if resume_path and Path(resume_path).exists():
			p = Path(resume_path)
			stat = p.stat()
			return _json_response({
				"filename": p.name,
				"size": stat.st_size,
				"uploaded_at": time.strftime("%Y-%m-%d %H:%M", time.localtime(stat.st_mtime)),
				"path": str(p)
			})
		return _json_response(None)
	except Exception as e:
		return _json_response({"error": str(e)}, 500)


@app.route("/api/resume/upload", method="POST")
def api_resume_upload():
	try:
		import yaml
		upload = request.files.get("file")
		if not upload:
			return _json_response({"error": "No file uploaded"}, 400)

		# Validate size (10MB max) without buffering unbounded streams into RAM
		try:
			content = _read_upload_bytes(upload)
		except ValueError as exc:
			return _json_response({"error": str(exc)}, 400)

		# Bottle's normalized `filename` strips non-ASCII characters. Use the
		# raw browser filename and apply our own Unicode-safe sanitization.
		raw_name = _upload_filename(upload)
		safe_name, stored_content = prepare_resume_content(raw_name, content)
		RESUME_DIR.mkdir(parents=True, exist_ok=True)
		dest = RESUME_DIR / safe_name
		dest.write_bytes(stored_content)

		# Update config atomically under config_lock
		with config_lock:
			config = load_config(CONFIG_PATH)
			config.setdefault("profile", {})["resume_path"] = str(dest)
			_write_config(config)

		return _json_response({
			"success": True,
			"filename": safe_name,
			"size": len(stored_content),
			"path": str(dest)
		})
	except ResumeUploadError as e:
		return _json_response({"error": str(e)}, 400)
	except Exception as e:
		return _json_response({"error": str(e)}, 500)


@app.route("/api/resume", method="DELETE")
def api_resume_delete():
	try:
		with config_lock:
			config = load_config(CONFIG_PATH)
			# Never delete the master resume from disk; only detach it from config.
			config.setdefault("profile", {})["resume_path"] = ""
			_write_config(config)

		return _json_response({"success": True})
	except Exception as e:
		return _json_response({"error": str(e)}, 500)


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
		if "gzip" not in accepts.lower() or environ.get("REQUEST_METHOD") == "HEAD":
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
	if open_browser:
		import webbrowser
		import threading
		def _open():
			time.sleep(1)
			webbrowser.open(f"http://{host}:{port}")
		threading.Thread(target=_open, daemon=True).start()

	wrapped = _GzipMiddleware(app)
	with make_server(host, port, wrapped, server_class=ThreadingWSGIServer) as httpd:
		print(f"Serving on http://{host}:{port}")
		scheduled_collection_scheduler.start()
		try:
			httpd.serve_forever()
		finally:
			scheduled_collection_scheduler.stop()
