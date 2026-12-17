"""Workbench aggregation, scoring runs, collection tasks, delivery, and rejection routes."""

from __future__ import annotations

from threading import Event
from uuid import uuid4

from bottle import request

from openjob.contracts import IllegalJobStatusTransition, validate_job_status_transition
from openjob.db import MAX_JOB_IDS, backup_database
from openjob.web.tasks import TaskAlreadyRunningError


def _scoring_options_from_body(srv, body: dict) -> dict:
	raw_options = body.get("options", body)
	if not isinstance(raw_options, dict):
		raise ValueError("评分参数必须是对象")
	return srv.validate_options(
		raw_options.get("scope", "pending"),
		raw_options.get("limit"),
		raw_options.get("job_ids", []),
		raw_options.get("force_rescore", False),
	)


def register(app, srv) -> None:
	@app.route("/api/workbench")
	def api_workbench():
		db = srv._get_web_db()
		try:
			config = srv.load_config(srv.CONFIG_PATH)
			threshold = config.get("scoring", {}).get("threshold", 71)
			daily_limit = int(config.get("throttle", {}).get("daily_limit", 30) or 30)
			today_sent_row = db.execute(
				"SELECT COUNT(*) AS cnt FROM history WHERE action='sent' AND date(created_at,'localtime')=date('now','localtime')"
			).fetchone()
			today_sent = int(today_sent_row["cnt"] if today_sent_row else 0)
			status = srv.task_runner.status()
			return srv._json_response({
				"funnel": srv.get_funnel_stats(db),
				"funnel_today": srv.get_funnel_stats(db, today=True),
				"pending_confirmation": srv._get_confirmable_jobs(db, threshold),
				"pending_greetings": [
					job for job in srv.get_jobs_ready_to_send(db)
					if srv.platform_supports(str(job.get("source_platform") or "boss"), "deliver")
				],
				"send_errors": [
					job for job in srv.get_jobs_with_send_errors(db)
					if srv.platform_supports(str(job.get("source_platform") or "boss"), "deliver")
				],
				"needs_resume": [
					job for job in srv.get_jobs_needing_resume(db)
					if srv.platform_supports(str(job.get("source_platform") or "boss"), "deliver")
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
					"pending_replies": int(srv.count_unresolved_monitor_items(db) or 0) + int(db.execute(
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
				"scheduled_collection": srv.scheduled_collection_scheduler.summary(),
			})
		finally:
			db.close()

	@app.route("/api/scoring/preview", method="POST")
	def api_scoring_preview():
		try:
			body = request.json or {}
			if not isinstance(body, dict):
				raise ValueError("请求体必须是对象")
			options = _scoring_options_from_body(srv, body)
			config = srv.load_config(srv.CONFIG_PATH)
			max_attempts = config.get("ai", {}).get("scoring_max_attempts", 2)
			db = srv._get_web_db()
			try:
				return srv._json_response(srv.preview_scoring(db, **options, max_attempts_per_job=max_attempts))
			finally:
				db.close()
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)

	@app.route("/api/scoring/start", method="POST")
	def api_scoring_start():
		run_id = str(uuid4())
		db_path = srv.DATA_DIR / "openjob.db"
		try:
			body = srv._parse_json_object()
			options = _scoring_options_from_body(srv, body)
			config = srv.load_config(srv.CONFIG_PATH)
			messages = srv._preflight_messages("rescore", config)
			if messages:
				return srv._json_response({"error": "请先处理评分启动检查", "messages": messages}, 400)
			with srv.job_mutation_lock:
				active_runs = [
					run for run in srv.list_scoring_runs(db_path, limit=100)
					if run.get("status") in {"running", "paused"}
				]
				if active_runs:
					return srv._json_response({"error": "已有独立评分任务正在运行或等待恢复，请先继续或结束该任务"}, 409)
				db = srv._get_web_db()
				try:
					selected = srv.select_scoring_jobs(db, **options)
				finally:
					db.close()
				job_ids = [str(job["id"]) for job in selected]
				if not job_ids:
					return srv._json_response({"error": "没有符合条件的待评分岗位"}, 400)
				stored_options = {
					"scope": options["scope"],
					"limit": options["limit"],
					"force_rescore": options["force_rescore"],
				}
				srv.create_scoring_run(db_path, run_id=run_id, options=stored_options, job_ids=job_ids)
				runtime_options = {"job_ids": job_ids, "force_rescore": options["force_rescore"]}
				srv.update_scoring_run(db_path, run_id, status="running")
				task = srv.task_runner.start("score", srv._task_config({
					"_score_run_id": run_id,
					"_score_options": runtime_options,
				}))
				srv.update_scoring_run(db_path, run_id, task_id=str(task["id"]))
			return srv._json_response({"run": srv.get_scoring_run(db_path, run_id), "task": task})
		except TaskAlreadyRunningError as exc:
			srv.update_scoring_run(db_path, run_id, status="stopped", error=str(exc))
			return srv._json_response({"error": str(exc)}, 409)
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		except Exception as exc:
			srv.update_scoring_run(db_path, run_id, status="failed", error=str(exc)[:1000])
			return srv._json_response({"error": "启动评分失败"}, 500)

	@app.route("/api/scoring/runs")
	def api_scoring_runs():
		return srv._json_response(srv.list_scoring_runs(srv.DATA_DIR / "openjob.db"))

	@app.route("/api/scoring/runs/<run_id>/pause", method="POST")
	def api_scoring_pause(run_id):
		db_path = srv.DATA_DIR / "openjob.db"
		run = srv.get_scoring_run(db_path, run_id)
		if not run:
			return srv._json_response({"error": "评分任务不存在"}, 404)
		if run.get("status") != "running":
			return srv._json_response(run)
		try:
			task = srv.task_runner.stop(str(run.get("task_id") or ""), "用户暂停独立评分")
		except KeyError:
			task = {"status": "stopped"}
		latest = srv.get_scoring_run(db_path, run_id) or run
		if task.get("status") not in {"completed", "failed"} and latest.get("remaining_job_ids"):
			latest = srv.update_scoring_run(db_path, run_id, status="paused", pause_reason="用户暂停独立评分") or latest
		return srv._json_response(latest)

	@app.route("/api/scoring/runs/<run_id>/resume", method="POST")
	def api_scoring_resume(run_id):
		db_path = srv.DATA_DIR / "openjob.db"
		run = srv.get_scoring_run(db_path, run_id)
		if not run:
			return srv._json_response({"error": "评分任务不存在"}, 404)
		if run.get("status") != "paused":
			return srv._json_response({"error": "只有已暂停的评分任务可以恢复"}, 409)
		remaining = [str(job_id) for job_id in run.get("remaining_job_ids", []) if str(job_id)]
		if not remaining:
			return srv._json_response({"error": "该评分任务没有剩余岗位"}, 400)
		config = srv.load_config(srv.CONFIG_PATH)
		messages = srv._preflight_messages("rescore", config)
		if messages:
			return srv._json_response({"error": "请先处理评分启动检查", "messages": messages}, 400)
		force_rescore = bool(run.get("options", {}).get("force_rescore"))
		db = srv._get_web_db()
		try:
			eligible = srv.select_scoring_jobs(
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
			completed = srv.update_scoring_run(db_path, run_id, status="completed", remaining_job_ids=[])
			return srv._json_response(completed)
		try:
			with srv.job_mutation_lock:
				latest = srv.get_scoring_run(db_path, run_id)
				if not latest or latest.get("status") != "paused":
					return srv._json_response({"error": "只有已暂停的评分任务可以恢复"}, 409)
				srv.update_scoring_run(
					db_path, run_id, status="running", remaining_job_ids=remaining, allow_resume=True
				)
				task = srv.task_runner.start("score", srv._task_config({
					"_score_run_id": run_id,
					"_score_options": {"job_ids": remaining, "force_rescore": force_rescore},
				}))
				srv.update_scoring_run(db_path, run_id, task_id=str(task["id"]))
			return srv._json_response({"run": srv.get_scoring_run(db_path, run_id), "task": task})
		except TaskAlreadyRunningError as exc:
			srv.update_scoring_run(db_path, run_id, status="paused", pause_reason=str(exc))
			return srv._json_response({"error": str(exc)}, 409)

	@app.route("/api/scoring/runs/<run_id>/end", method="POST")
	def api_scoring_end(run_id):
		db_path = srv.DATA_DIR / "openjob.db"
		run = srv.get_scoring_run(db_path, run_id)
		if not run:
			return srv._json_response({"error": "评分任务不存在"}, 404)
		if run.get("status") == "running" and run.get("task_id"):
			try:
				srv.task_runner.stop(str(run["task_id"]), "用户结束独立评分")
			except KeyError:
				pass
		ended = srv.update_scoring_run(db_path, run_id, status="stopped", remaining_job_ids=[])
		return srv._json_response(ended)

	@app.route("/api/workbench/task", method="POST")
	def api_workbench_task_start():
		try:
			body = request.json or {}
			if not isinstance(body, dict):
				return srv._json_response({"error": "请求体必须是对象"}, 400)
			mode = str(body.get("mode", ""))
			base_config = srv.load_config(srv.CONFIG_PATH)
			options = body.get("options") if isinstance(body.get("options"), dict) else None
			collection_options = None
			if mode == "collect":
				try:
					collection_options = srv.normalize_collection_options(base_config, options)
				except ValueError as exc:
					return srv._json_response({"error": str(exc)}, 400)
			elif mode == "full":
				try:
					collection_options = srv.normalize_collection_options(base_config, options)
				except ValueError as exc:
					return srv._json_response({"error": str(exc)}, 400)
				collection_only = [
					platform for platform in collection_options["platform_order"]
					if not srv.platform_supports(platform, "deliver")
				]
				if collection_only:
					return srv._json_response({
						"error": "智联和前程无忧当前只支持单独采集，不能进入发送全流程",
						"collection_only_platforms": collection_only,
					}, 400)
				collection_options["auto_score"] = True
			messages = srv._preflight_messages(mode, base_config, collection_options)
			if messages:
				return srv._json_response({"error": "请先处理启动前检查", "messages": messages}, 400)
			extra = {"_collection_options": collection_options} if collection_options is not None else {}
			if collection_options is not None:
				with srv.config_lock:
					latest_config = srv.load_config(srv.CONFIG_PATH)
					srv.persist_collection_preferences(latest_config, collection_options)
					srv._write_config(latest_config)
			if mode == "collect":
				try:
					backup_database(source=srv.DATA_DIR / "openjob.db")
				except Exception:
					pass

			with srv.job_mutation_lock:
				task = srv.task_runner.start(mode, srv._task_config(extra))
			return srv._json_response(task)
		except TaskAlreadyRunningError as e:
			return srv._json_response({"error": str(e)}, 409)
		except Exception as e:
			return srv._json_response({"error": str(e)}, 500)

	@app.route("/api/collection/runs")
	def api_collection_runs():
		try:
			limit = int(request.params.get("limit", 20))
			return srv._json_response(srv.list_collection_runs(srv.DATA_DIR / "openjob.db", limit=limit))
		except (TypeError, ValueError) as exc:
			return srv._json_response({"error": str(exc)}, 400)

	@app.route("/api/collection/runs/<run_id>")
	def api_collection_run_detail(run_id):
		run = srv.get_collection_run(srv.DATA_DIR / "openjob.db", run_id)
		if not run:
			return srv._json_response({"error": "采集运行记录不存在"}, 404)
		return srv._json_response(run)

	@app.route("/api/workbench/task/<task_id>/stop", method="POST")
	def api_workbench_task_stop(task_id):
		try:
			return srv._json_response(srv.task_runner.stop(task_id))
		except KeyError:
			return srv._json_response({"error": "任务不存在"}, 404)
		except Exception as e:
			return srv._json_response({"error": str(e)}, 500)

	@app.route("/api/workbench/deliver", method="POST")
	def api_workbench_deliver():
		try:
			body = srv._parse_json_object()
			raw_job_ids = body.get("job_ids", [])
			if not isinstance(raw_job_ids, list):
				return srv._json_response({"error": "job_ids 必须是列表"}, 400)
			job_ids = list(dict.fromkeys(str(job_id).strip() for job_id in raw_job_ids if str(job_id).strip()))
			if not job_ids:
				return srv._json_response({"error": "请选择要投递的岗位"}, 400)
			if len(job_ids) > MAX_JOB_IDS:
				return srv._json_response({"error": f"单次最多选择 {MAX_JOB_IDS} 个岗位"}, 400)
			direct_send = bool(body.get("direct_send"))
			boss_default = bool(body.get("boss_default"))
			generate_only = bool(body.get("generate_only"))
			with srv.job_mutation_lock:
				validation_db = srv._get_web_db()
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
					return srv._json_response({"error": "所选岗位不存在或已进入回收站", "invalid_ids": invalid_ids}, 409)
				unsupported = [
					str(row["id"])
					for row in platform_rows
					if not srv.platform_supports(str(row["source_platform"] or "boss"), "deliver")
				]
				if unsupported:
					return srv._json_response({
						"error": "所选岗位的平台暂不支持投递动作",
						"unsupported_platform": "unknown",
						"invalid_ids": unsupported,
					}, 403)
				allowed_statuses = {"ready", "approved", "error"} if (direct_send or boss_default) else {"ready", "approved"}
				invalid_status_ids = [
					str(row["id"])
					for row in platform_rows
					if str(row["status"] or "") not in allowed_statuses
					or (direct_send and not boss_default and not str(row["greeting"] or "").strip())
				]
				if invalid_status_ids:
					return srv._json_response({
						"error": "所选岗位状态不允许投递，不能重复发送已投递岗位",
						"invalid_ids": invalid_status_ids,
					}, 409)

				if direct_send and not boss_default:
					fact_unverified_ids = [
						str(row["id"])
						for row in platform_rows
						if str(row["greeting_fact_status"] or "").strip().lower() != "verified"
						or not str(row["greeting_source_json"] or "").strip()
					]
					if fact_unverified_ids:
						return srv._json_response({
							"error": "招呼语尚未通过事实一致性校验，不能批量发送，请重新生成或人工核验。",
							"invalid_ids": fact_unverified_ids,
							"reason_code": "greeting_fact_unverified",
						}, 409)

				for row in platform_rows:
					validate_job_status_transition(str(row["status"] or ""), "approved")

				active_runtime_task = srv._runner_active_task()
				active_task = (
					srv._runner_snapshot_of(active_runtime_task)
					if active_runtime_task
					else ((srv.task_runner.status() or {}).get("active") or {})
				)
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
					queued_payload, status_job_ids = srv._queue_active_delivery(
						delivery_task,
						job_ids,
						direct_send=direct_send,
						boss_default=boss_default,
						generate_only=generate_only,
					)

				db = srv._get_web_db()
				try:
					for job_id in status_job_ids:
						srv.transition_job_status(db, job_id, "approved")
						if not direct_send:
							srv.add_history(db, job_id, "approved", "Web Dashboard 确认投递")
				finally:
					db.close()

				if queued_payload is not None:
					return srv._json_response(queued_payload)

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
					return srv._json_response(srv._runner_snapshot_of(waiting_task))

				if monitoring_task:
					return srv._json_response(
						srv._queue_monitor_delivery(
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
				task = srv.task_runner.start("deliver", srv._task_config(deliver_options))
				return srv._json_response(task)
		except ValueError as e:
			return srv._json_response({"error": str(e)}, 400)
		except TaskAlreadyRunningError as e:
			return srv._json_response({"error": str(e)}, 409)
		except IllegalJobStatusTransition as e:
			return srv._api_error("ILLEGAL_STATUS_TRANSITION", str(e), status_code=409)
		except Exception as e:
			return srv._json_response({"error": str(e)}, 500)

	@app.route("/api/workbench/reject", method="POST")
	def api_workbench_reject():
		try:
			body = srv._parse_json_object()
			raw_job_ids = body.get("job_ids", [])
			if not isinstance(raw_job_ids, list):
				return srv._json_response({"error": "job_ids 必须是列表"}, 400)
			job_ids = list(dict.fromkeys(str(job_id).strip() for job_id in raw_job_ids if str(job_id).strip()))
			if not job_ids:
				return srv._json_response({"error": "请选择要放弃的岗位"}, 400)
			if len(job_ids) > MAX_JOB_IDS:
				return srv._json_response({"error": f"单次最多选择 {MAX_JOB_IDS} 个岗位"}, 400)

			raw_block = body.get("block_companies") or []
			if not isinstance(raw_block, list):
				return srv._json_response({"error": "block_companies 必须是列表"}, 400)
			block_companies = sorted({
				str(name).strip()
				for name in raw_block
				if str(name).strip()
			})

			db = srv._get_web_db()
			try:
				placeholders = ",".join("?" for _ in job_ids)
				rows = db.execute(
					f"SELECT id, status FROM jobs WHERE deleted_at IS NULL AND id IN ({placeholders})",
					job_ids,
				).fetchall()
				active_ids = {str(row["id"]) for row in rows}
				invalid_ids = [job_id for job_id in job_ids if job_id not in active_ids]
				if invalid_ids:
					return srv._json_response({"error": "所选岗位不存在或已进入回收站", "invalid_ids": invalid_ids}, 409)

				for row in rows:
					validate_job_status_transition(str(row["status"] or ""), "rejected")
				for job_id in job_ids:
					srv.transition_job_status(db, job_id, "rejected")
					srv.add_history(db, job_id, "rejected", "Web Dashboard 放弃投递")
			finally:
				db.close()

			blocked_new = 0
			if block_companies:
				with srv.config_lock:
					config = srv.load_config(srv.CONFIG_PATH)
					profile = config.setdefault("profile", {})
					existing = {str(name) for name in profile.get("blocked_companies") or []}
					profile["blocked_companies"] = sorted(existing | set(block_companies))
					blocked_new = len(profile["blocked_companies"]) - len(existing)
					srv._write_config(config)

			return srv._json_response({
				"success": True,
				"count": len(job_ids),
				"blocked_companies": block_companies,
				"blocked_new": blocked_new,
			})
		except ValueError as e:
			return srv._json_response({"error": str(e)}, 400)
		except IllegalJobStatusTransition as e:
			return srv._api_error("ILLEGAL_STATUS_TRANSITION", str(e), status_code=409)
		except Exception as e:
			return srv._json_response({"error": str(e)}, 500)
