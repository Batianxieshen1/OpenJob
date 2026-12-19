"""Job listing, search, status transitions, greeting edits, export, and lifecycle routes."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs

from bottle import request, response, static_file

from openjob.contracts import (
	IllegalJobStatusTransition,
	JOB_STATUS_LABELS,
	JOB_STATUS_TRANSITIONS,
)
from openjob.db import (
	JobDeletionConflictError,
	JobManualSentConflictError,
	get_job_source_summaries,
)
from openjob.job_export import InvalidJobSelectionError
from openjob.job_filters import parse_monthly_salary_k


def _job_action_payload():
	body = request.json or {}
	if not isinstance(body, dict):
		raise ValueError("请求体必须是对象")
	job_ids = body.get("job_ids")
	if not isinstance(job_ids, list):
		raise ValueError("岗位 ID 必须是数组")
	return body, job_ids


def _job_action_error(srv, exc: ValueError):
	payload = {"error": str(exc), "code": getattr(exc, "code", "invalid_request")}
	if isinstance(exc, (JobDeletionConflictError, JobManualSentConflictError)):
		payload["blocked"] = exc.blocked
		payload["not_found"] = exc.not_found
	return srv._json_response(
		payload,
		409 if isinstance(exc, (JobDeletionConflictError, JobManualSentConflictError)) else 400,
	)


def register(app, srv) -> None:
	@app.route("/api/jobs")
	def api_jobs():
		try:
			deleted = request.params.get("deleted", "active").strip()
			limit = int(request.params.get("limit", 100))
			offset = int(request.params.get("offset", 0))
			if deleted not in {"active", "only", "all"} or not 1 <= limit <= 500 or offset < 0:
				raise ValueError("岗位查询参数无效")
		except (TypeError, ValueError) as exc:
			return srv._json_response({"error": str(exc)}, 400)

		db = srv._get_web_db()
		try:
			jobs, total = srv.query_jobs(db, deleted=deleted, limit=limit, offset=offset)
			summaries = get_job_source_summaries(db, [str(job.get("id")) for job in jobs])
			for job in jobs:
				summary = summaries.get(str(job.get("id"))) or {}
				job["source_channels"] = summary.get("source_channels") or [str(job.get("source_channel") or "search")]
				job["source_labels"] = summary.get("source_labels") or []
				job["source_observations"] = summary.get("source_observations") or []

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
						int(row["messages"] or 0),
						row["last_at"],
						str(row["hr_name"] or ""),
						str(row["company"] or ""),
					)
			for job in jobs:
				job_id = str(job.get("id") or "")
				if job_id in hr_stats_by_job:
					messages, last_at, chat_hr_name, _chat_company = hr_stats_by_job[job_id]
					job["hr_messages"] = messages
					job["hr_last_at"] = last_at
					if messages > 0 and not str(job.get("hr_name") or "").strip() and chat_hr_name:
						job["hr_name"] = chat_hr_name
					continue
				job["hr_messages"] = 0
				job["hr_last_at"] = None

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
							int(r["messages"] or 0),
							r["last_at"],
						)
				for job in jobs:
					job_id = str(job.get("id") or "")
					if job_id in hr_stats_by_job and int(job.get("hr_messages") or 0) > 0:
						continue
					if str(job.get("id") or "") not in hr_stats_by_job:
						key = (str(job.get("company") or "").strip(), str(job.get("hr_name") or "").strip())
						messages, last_at = hr_stats.get(key, (0, None))
						job["hr_messages"] = messages
						job["hr_last_at"] = last_at
			response.headers["X-Total-Count"] = str(total)
			return srv._json_response(jobs)
		finally:
			db.close()

	@app.route("/api/jobs/search")
	def api_job_search():
		try:
			minimum_score = srv._optional_float_param("min_score", maximum=100)
			salary_min = srv._optional_float_param("salary_min")
			salary_max = srv._optional_float_param("salary_max")
			limit = srv._integer_param("limit", 15, minimum=1, maximum=100)
			offset = srv._integer_param("offset", 0, minimum=0)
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
			return srv._json_response({"error": str(exc)}, 400)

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
				return srv._json_response({"error": "source_platform 参数无效"}, 400)
			conditions.append("COALESCE(source_platform, 'boss') = ?")
			params.append(source_platform)
		source_channel = request.params.get("source_channel", "").strip()
		if source_channel:
			if source_channel not in {"search", "recommendation"}:
				return srv._json_response({"error": "source_channel 参数无效"}, 400)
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

		db = srv._get_web_db()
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
				reverse = sort_order == "desc"
				with_salary = [r for r in rows if parse_monthly_salary_k(r.get("salary", "")) is not None]
				without_salary = [r for r in rows if parse_monthly_salary_k(r.get("salary", "")) is None]
				with_salary.sort(key=lambda r: parse_monthly_salary_k(r.get("salary", "")) or (0.0, 0.0), reverse=reverse)
				rows = with_salary + without_salary
			total = len(rows)
			filtered_total = sum(1 for r in rows if r.get("status") == "filtered")
			return srv._json_response({
				"items": rows[offset:offset + limit],
				"total": total,
				"filtered_total": filtered_total,
				"all_total": all_total,
				"limit": limit,
				"offset": offset,
			})
		finally:
			db.close()

	@app.route("/api/jobs/bulk-approve", method="POST")
	def api_jobs_bulk_approve():
		"""岗位池批量放行：被 AI 过滤的岗位批量回到确认队列（人工判断优先于评分）。"""
		try:
			data = request.json
		except Exception:
			return srv._api_error("INVALID_JSON", "请求体必须是 JSON", status_code=400)
		if not isinstance(data, dict) or not isinstance(data.get("job_ids"), list):
			return srv._api_error("INVALID_REQUEST", "缺少 job_ids 数组", status_code=400)
		job_ids = [str(jid) for jid in data["job_ids"] if str(jid)]
		if not job_ids or len(job_ids) > 1000:
			return srv._api_error("INVALID_REQUEST", "job_ids 必须是 1-1000 个岗位", status_code=400)

		db = srv._get_web_db()
		try:
			with srv.job_mutation_lock:
				conflict = srv._active_task_mutation_error()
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
						srv.transition_job_status(db, job_id, "ready")
						srv.add_history(db, job_id, "approved", "人工放行（批量）：用户判断优先于 AI 评分，岗位重新进入确认队列")
						approved_count += 1
					except IllegalJobStatusTransition as exc:
						skipped.append({"job_id": job_id, "reason": str(exc)})
			return srv._api_envelope({"approved_count": approved_count, "skipped": skipped})
		finally:
			db.close()

	@app.route("/api/jobs/stale-exit", method="POST")
	def api_jobs_stale_exit():
		"""B9 积压治理：审批后长期未发送的岗位批量退出队列（→stale，可重激活）。"""
		try:
			data = request.json
		except Exception:
			return srv._api_error("INVALID_JSON", "请求体必须是 JSON", status_code=400)
		if not isinstance(data, dict) or not isinstance(data.get("job_ids"), list):
			return srv._api_error("INVALID_REQUEST", "缺少 job_ids 数组", status_code=400)
		job_ids = [str(jid) for jid in data["job_ids"] if str(jid)]
		if not job_ids or len(job_ids) > 1000:
			return srv._api_error("INVALID_REQUEST", "job_ids 必须是 1-1000 个岗位", status_code=400)

		db = srv._get_web_db()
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
					srv.transition_job_status(db, job_id, "stale")
					srv.add_history(db, job_id, "stale", "Web Dashboard 批量过期退出（审批后未发送）")
					stale_count += 1
				except IllegalJobStatusTransition as exc:
					skipped.append({"job_id": job_id, "reason": str(exc)})
			return srv._api_envelope({"stale_count": stale_count, "skipped": skipped})
		finally:
			db.close()

	@app.route("/api/jobs/export", method="POST")
	def api_jobs_export():
		db = srv._get_web_db()
		try:
			body = request.json or {}
			if not isinstance(body, dict):
				return srv._json_response({"error": "请求体必须是对象"}, 400)
			format_value = body.get("format", "xlsx")
			scope = body.get("scope", "all")
			job_ids = body.get("job_ids", [])
			filters = body.get("filters", {})
			if not isinstance(job_ids, list):
				return srv._json_response({"error": "岗位 ID 必须是数组"}, 400)
			if not isinstance(filters, dict):
				return srv._json_response({"error": "筛选条件必须是对象"}, 400)
			content, content_type, filename = srv.export_jobs(
				db,
				format=format_value,
				scope=scope,
				job_ids=job_ids,
				filters=filters,
			)
			exported_count = srv.export_row_count(db, scope=scope, job_ids=job_ids, filters=filters)
			response.content_type = content_type
			response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
			response.headers["Content-Length"] = str(len(content))
			response.headers["X-Exported-Count"] = str(exported_count)
			return content
		except InvalidJobSelectionError as exc:
			return srv._json_response({
				"error": str(exc),
				"code": "invalid_job_ids",
				"invalid_ids": exc.invalid_ids,
			}, 400)
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		except Exception:
			return srv._json_response({"error": "岗位导出失败"}, 500)
		finally:
			db.close()

	@app.route("/api/jobs/soft-delete", method="POST")
	def api_jobs_soft_delete():
		db = srv._get_web_db()
		try:
			body, job_ids = _job_action_payload()
			with srv.job_mutation_lock:
				conflict = srv._active_task_mutation_error()
				if conflict is not None:
					return conflict
				result = srv.soft_delete_jobs(
					db,
					job_ids,
					confirmed=body.get("confirmed") is True,
					reason=str(body.get("reason") or "用户移入回收站"),
				)
			return srv._json_response(result)
		except (ValueError, JobDeletionConflictError) as exc:
			return _job_action_error(srv, exc)
		finally:
			db.close()

	@app.route("/api/jobs/restore", method="POST")
	def api_jobs_restore():
		db = srv._get_web_db()
		try:
			body, job_ids = _job_action_payload()
			with srv.job_mutation_lock:
				conflict = srv._active_task_mutation_error()
				if conflict is not None:
					return conflict
				result = srv.restore_jobs(db, job_ids, confirmed=body.get("confirmed") is True)
			return srv._json_response(result)
		except (ValueError, JobDeletionConflictError) as exc:
			return _job_action_error(srv, exc)
		finally:
			db.close()

	@app.route("/api/jobs/manual-sent", method="POST")
	def api_jobs_manual_sent():
		db = srv._get_web_db()
		try:
			body, job_ids = _job_action_payload()
			with srv.job_mutation_lock:
				conflict = srv._active_task_mutation_error()
				if conflict is not None:
					return conflict
				result = srv.mark_external_jobs_sent(
					db,
					job_ids,
					confirmed=body.get("confirmed") is True,
				)
			return srv._json_response(result)
		except (ValueError, JobManualSentConflictError) as exc:
			return _job_action_error(srv, exc)
		finally:
			db.close()

	@app.route("/api/jobs/permanent-delete", method="POST")
	def api_jobs_permanent_delete():
		db = srv._get_web_db()
		try:
			body, job_ids = _job_action_payload()
			with srv.job_mutation_lock:
				conflict = srv._active_task_mutation_error()
				if conflict is not None:
					return conflict
				result = srv.permanent_delete_jobs(
					db,
					job_ids,
					confirmed=body.get("confirmed") is True,
					confirmation=body.get("confirmation", ""),
				)
			return srv._json_response(result)
		except (ValueError, JobDeletionConflictError) as exc:
			return _job_action_error(srv, exc)
		finally:
			db.close()

	@app.route("/api/jobs/<job_id>/approve", method="POST")
	def api_job_approve(job_id):
		"""人工放行：用户判断优先于 AI 评分，把被过滤岗位放回确认队列。"""
		db = srv._get_web_db()
		try:
			row = db.execute(
				"SELECT status FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
			).fetchone()
			if not row:
				return srv._json_response({"error": "岗位不存在"}, 404)
			if str(row["status"]) != "filtered":
				return srv._json_response({"error": "只有被 AI 过滤的岗位才需要放行"}, 409)
			srv.transition_job_status(db, job_id, "ready")
			srv.add_history(db, job_id, "approved", "人工放行：用户判断优先于 AI 评分，岗位重新进入确认队列")
			return srv._json_response({"success": True})
		except IllegalJobStatusTransition as exc:
			return srv._api_error("ILLEGAL_STATUS_TRANSITION", str(exc), status_code=409)
		finally:
			db.close()

	@app.route("/api/jobs/<job_id>/greeting", method="POST")
	def api_job_greeting_edit(job_id):
		"""人工编辑招呼语：保存前重新走完整事实校验（WP-S1 用户编辑再校验）。"""
		try:
			data = request.json
		except Exception:
			return srv._api_error("INVALID_JSON", "请求体必须是 JSON", status_code=400)
		if not isinstance(data, dict):
			return srv._api_error("INVALID_JSON", "请求体必须是对象", status_code=400)
		greeting = str(data.get("greeting") or "").strip()
		if not greeting:
			return srv._api_error("EMPTY_GREETING", "招呼语不能为空", status_code=400)

		db = srv._get_web_db()
		try:
			row = db.execute(
				"SELECT id, greeting_source_json FROM jobs WHERE id = ? AND deleted_at IS NULL",
				(job_id,),
			).fetchone()
			if not row:
				return srv._api_error("JOB_NOT_FOUND", "岗位不存在或已进入回收站", status_code=404)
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
				return srv._api_error(
					"FACT_PROVENANCE_MISSING",
					"该岗位招呼语没有事实溯源记录，请先重新生成招呼语再编辑",
					status_code=409,
				)

			from openjob.ai.fact_policy import rebuild_trusted_baseline, validate_generated_text

			source = {
				**source,
				"source_type": "user_confirmed_fact",
				"edited_by": "web_dashboard",
				"edited_at": datetime.now().isoformat(timespec="seconds"),
			}
			trusted, missing = rebuild_trusted_baseline(
				db, source, srv.load_config(srv.CONFIG_PATH), data_dir=srv.DATA_DIR
			)
			if missing:
				return srv._api_error(
					"FACT_SOURCES_MISSING",
					"事实来源已不存在，拒绝编辑保存：" + "；".join(missing[:3]),
					status_code=409,
					details={"missing": missing},
				)
			issues = validate_generated_text(greeting, trusted)
			if issues:
				return srv._api_error(
					"FACT_VALIDATION_FAILED",
					"编辑内容包含真实底稿/素材库之外的事实，已拒绝保存；请先把这些经历补进素材库",
					status_code=422,
					details={"issues": issues},
				)
			srv.update_job_greeting(
				db,
				job_id,
				greeting,
				fact_status="verified",
				source_json=json.dumps(source, ensure_ascii=False),
			)
			srv.add_history(db, job_id, "greeting_edited", "用户编辑招呼语并通过事实校验")
			return srv._api_envelope({"job_id": job_id, "fact_status": "verified", "issues": []})
		finally:
			db.close()

	@app.route("/api/jobs/<job_id>/mark-replied", method="POST")
	def api_job_mark_replied(job_id):
		"""A1 手动兜底：监测未自动回流时，人工把岗位标记为已回复。"""
		db = srv._get_web_db()
		try:
			try:
				body = request.json or {}
			except Exception:
				body = {}
			if not isinstance(body, dict):
				return srv._api_error("INVALID_JSON", "请求体必须是对象", status_code=400)
			row = db.execute(
				"SELECT id FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
			).fetchone()
			if not row:
				return srv._api_error("JOB_NOT_FOUND", "岗位不存在或已进入回收站", status_code=404)
			snippet = str(body.get("snippet") or "").strip()[:60]
			srv.transition_job_status(db, job_id, "replied")
			srv.record_job_reply(db, job_id, snippet)
			srv.add_history(db, job_id, "replied", "Web Dashboard 手动标记已回复")
			return srv._api_envelope({"job_id": job_id, "status": "replied"})
		except IllegalJobStatusTransition as exc:
			return srv._api_error("ILLEGAL_STATUS_TRANSITION", str(exc), status_code=409)
		finally:
			db.close()

	@app.route("/api/jobs/<job_id>/transition", method="POST")
	def api_job_transition(job_id):
		"""A2 手动流转：按状态白名单推进投后状态（约面/Offer/关闭/HR拒绝/stale 重激活）。"""
		try:
			data = request.json
		except Exception:
			return srv._api_error("INVALID_JSON", "请求体必须是 JSON", status_code=400)
		if not isinstance(data, dict):
			return srv._api_error("INVALID_JSON", "请求体必须是对象", status_code=400)
		new_status = str(data.get("status") or "").strip()
		if new_status not in JOB_STATUS_TRANSITIONS:
			return srv._api_error("UNKNOWN_STATUS", f"未知岗位状态：{new_status}", status_code=400)
		reason = str(data.get("reason") or "").strip()

		db = srv._get_web_db()
		try:
			row = db.execute(
				"SELECT id, status FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
			).fetchone()
			if not row:
				return srv._api_error("JOB_NOT_FOUND", "岗位不存在或已进入回收站", status_code=404)
			srv.transition_job_status(db, job_id, new_status, closed_reason=reason or None)
			detail = f"Web Dashboard 手动流转：{JOB_STATUS_LABELS.get(new_status, new_status)}"
			if reason:
				detail += f"（{reason[:40]}）"
			srv.add_history(db, job_id, new_status, detail)
			return srv._api_envelope({"job_id": job_id, "status": new_status})
		except IllegalJobStatusTransition as exc:
			return srv._api_error("ILLEGAL_STATUS_TRANSITION", str(exc), status_code=409)
		finally:
			db.close()

	@app.route("/api/jobs/<job_id>/verify-welfare")
	def api_job_verify_welfare(job_id):
		"""福利核验：逐个关键词查 JD 原文并摘录证据。"""
		query_values = parse_qs(request.query_string or "", encoding="utf-8")
		welfare_raw = str(query_values.get("welfare", [""])[0] or request.query.getunicode("welfare") or "")
		keywords = [w.strip() for w in welfare_raw.replace("，", ",").split(",") if w.strip()]
		if not keywords:
			return srv._json_response({"error": "请提供要核验的福利关键词，逗号分隔"}, 400)

		db = srv._get_web_db()
		try:
			row = db.execute("SELECT jd FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)).fetchone()
		finally:
			db.close()
		if not row:
			return srv._json_response({"error": "岗位不存在"}, 404)
		jd_text = str(row["jd"] or "")
		if not jd_text.strip():
			return srv._json_response({"error": "该岗位没有 JD 原文，无法核验"}, 404)

		results = []
		for kw in keywords:
			idx = jd_text.find(kw)
			if idx >= 0:
				snippet = jd_text[max(0, idx - 20): idx + len(kw) + 30].replace("\n", " ")
				results.append({"keyword": kw, "found": True, "evidence": snippet})
			else:
				results.append({"keyword": kw, "found": False, "evidence": ""})
		return srv._json_response({"results": results})

	@app.route("/api/jobs/<job_id>")
	def api_job_detail(job_id):
		db = srv._get_web_db()
		try:
			row = db.execute("SELECT * FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)).fetchone()
			if not row:
				return srv._json_response({"error": "岗位不存在"}, 404)
			job = dict(row)
			history_rows = db.execute(
				"SELECT id, action, detail, created_at FROM history WHERE job_id = ? ORDER BY id DESC LIMIT 100",
				(job_id,),
			).fetchall()
			job["history"] = [dict(item) for item in history_rows]
			summary = (get_job_source_summaries(db, [str(job_id)]) or {}).get(str(job_id)) or {}
			job["source_channels"] = summary.get("source_channels") or [str(job.get("source_channel") or "search")]
			job["source_labels"] = summary.get("source_labels") or []
			job["source_observations"] = summary.get("source_observations") or []
			return srv._json_response(job)
		finally:
			db.close()

	@app.route("/api/jobs/<job_id>/mark-resume-sent", method="POST")
	def api_job_mark_resume_sent(job_id):
		db = srv._get_web_db()
		try:
			row = db.execute(
				"SELECT source_platform FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
			).fetchone()
			if not row:
				return srv._json_response({"error": "岗位不存在或已进入回收站"}, 404)
			if not srv.platform_supports(str(row["source_platform"] or "boss"), "deliver"):
				return srv._json_response({"error": "该岗位来源平台当前不支持投递或简历发送链路"}, 403)
			srv.transition_job_status(db, job_id, "resume_sent")
			srv.add_history(db, job_id, "resume_sent", "Web Dashboard 标记定制简历已发送")
			return srv._json_response({"success": True})
		except IllegalJobStatusTransition as exc:
			return srv._api_error("ILLEGAL_STATUS_TRANSITION", str(exc), status_code=409)
		finally:
			db.close()

	@app.route("/api/jobs/<job_id>/resume/download")
	def api_job_resume_download(job_id):
		db = srv._get_web_db()
		try:
			row = db.execute(
				"SELECT resume_path FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
			).fetchone()
			if not row or not row["resume_path"]:
				return srv._json_response({"error": "定制简历不存在"}, 404)
			resume_path = Path(row["resume_path"])
			if not resume_path.is_file():
				return srv._json_response({"error": "定制简历文件不存在"}, 404)
			config = srv.load_config(srv.CONFIG_PATH)
			custom_out = str((config.get("profile") or {}).get("resume_output_dir") or "").strip()
			allowed_roots = [srv.DATA_DIR, srv.BASE_DIR]
			if custom_out:
				allowed_roots.append(Path(custom_out))
			if not any(srv._is_path_within(resume_path, root) for root in allowed_roots):
				return srv._json_response({"error": "定制简历路径越界，拒绝下载"}, 403)
			return static_file(resume_path.name, root=str(resume_path.parent), download=resume_path.name)
		finally:
			db.close()

	@app.route("/api/jobs/<job_id>/interview-prep")
	def api_job_interview_prep_get(job_id):
		"""读取该岗位已保存的约面准备卡。"""
		from openjob.db import get_interview_prep

		db = srv._get_web_db()
		try:
			row = db.execute(
				"SELECT id, title, company, city, salary, score, status FROM jobs WHERE id = ? AND deleted_at IS NULL",
				(job_id,),
			).fetchone()
			if not row:
				return srv._api_error("JOB_NOT_FOUND", "岗位不存在或已进入回收站", status_code=404)
			prep = get_interview_prep(db, str(job_id))
			return srv._api_envelope({
				"job": dict(row),
				"exists": prep is not None,
				"prep": prep,
			})
		finally:
			db.close()

	@app.route("/api/jobs/<job_id>/interview-prep", method="POST")
	def api_job_interview_prep_generate(job_id):
		"""按岗位 JD、评分理由与最新定制简历生成（或重新生成）约面准备卡。"""
		from openjob.ai.interview_prep import generate_or_load_interview_prep

		try:
			body = srv._parse_json_object()
		except ValueError as exc:
			return srv._api_error("INVALID_REQUEST", str(exc), status_code=400)
		regenerate = bool(body.get("regenerate", False))
		db = srv._get_web_db()
		try:
			row = db.execute(
				"SELECT * FROM jobs WHERE id = ? AND deleted_at IS NULL",
				(job_id,),
			).fetchone()
			if not row:
				return srv._api_error("JOB_NOT_FOUND", "岗位不存在或已进入回收站", status_code=404)
			job = dict(row)
			config = srv.load_config(srv.CONFIG_PATH)
			prep, notice = generate_or_load_interview_prep(
				db,
				job,
				config,
				regenerate=regenerate,
				demo_mode=bool(getattr(srv, "DEMO_MODE", False)),
			)
			return srv._api_envelope({
				"job": {
					"id": job["id"],
					"title": job.get("title"),
					"company": job.get("company"),
					"city": job.get("city"),
					"salary": job.get("salary"),
					"score": job.get("score"),
					"status": job.get("status"),
				},
				"exists": True,
				"prep": prep,
				"notice": notice,
			})
		finally:
			db.close()

	@app.route("/api/jobs/<job_id>/interview-prep/notes", method="PUT")
	def api_job_interview_prep_notes(job_id):
		"""保存用户面试笔记并同步刷新可复制 Markdown。"""
		from openjob.ai.interview_prep import render_interview_prep_markdown
		from openjob.db import get_interview_prep, update_interview_prep_notes

		try:
			body = srv._parse_json_object(allow_empty=False)
		except ValueError as exc:
			return srv._api_error("INVALID_REQUEST", str(exc), status_code=400)
		notes = str(body.get("notes") or "")
		if len(notes) > 8000:
			return srv._api_error("INVALID_REQUEST", "面试笔记过长（最多 8000 字）", status_code=400)

		db = srv._get_web_db()
		try:
			row = db.execute(
				"SELECT * FROM jobs WHERE id = ? AND deleted_at IS NULL",
				(job_id,),
			).fetchone()
			if not row:
				return srv._api_error("JOB_NOT_FOUND", "岗位不存在或已进入回收站", status_code=404)
			existing = get_interview_prep(db, str(job_id))
			if not existing:
				return srv._api_error("PREP_NOT_FOUND", "请先生成约面准备卡后再保存笔记", status_code=404)
			refreshed_md = render_interview_prep_markdown(dict(row), {**existing, "notes": notes})
			updated = update_interview_prep_notes(db, str(job_id), notes, markdown=refreshed_md)
			return srv._api_envelope({"prep": updated})
		finally:
			db.close()
