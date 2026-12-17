"""Inbox, conversations, and history reply API routes."""

from __future__ import annotations

from bottle import request

from openjob.contracts import IllegalJobStatusTransition
from openjob.db import (
	add_history,
	count_unresolved_monitor_items,
	get_conversation,
	get_recent_history,
	get_unresolved_resume_failures,
	link_conversation,
	list_conversations,
	record_job_reply,
	set_conversation_handle_status,
	transition_job_status,
)


def register(app, srv) -> None:
	@app.route("/api/history")
	def api_history():
		try:
			limit = srv._integer_param("limit", 15, minimum=1, maximum=500)
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		include_unresolved = request.params.get("include_unresolved", "").lower() in ("1", "true", "yes")
		db = srv._get_web_db()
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
			return srv._json_response(srv._serialize_history_items(data))
		finally:
			db.close()

	@app.route("/api/history/unresolved-replies/count")
	def api_history_unresolved_replies_count():
		db = srv._get_web_db()
		try:
			return srv._json_response({"count": count_unresolved_monitor_items(db)})
		finally:
			db.close()

	@app.route("/api/inbox")
	def api_inbox():
		"""A3 回复工作台：待处理会话（含未匹配待人工关联）+ 待确认回复计数。"""
		db = srv._get_web_db()
		try:
			conversations = list_conversations(db, handle_status="pending", limit=100)
			unresolved_replies = count_unresolved_monitor_items(db)
			pending_count = db.execute(
				"SELECT COUNT(*) AS cnt FROM conversations WHERE handle_status = 'pending'"
			).fetchone()["cnt"]
			return srv._api_envelope({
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
			conv_id = srv._parse_positive_int_id(conversation_id, "conversation_id")
			data = srv._parse_json_object(allow_empty=False)
		except ValueError as exc:
			return srv._api_error("INVALID_REQUEST", str(exc), status_code=400)
		if not str(data.get("job_id") or "").strip():
			return srv._api_error("INVALID_REQUEST", "缺少 job_id", status_code=400)
		job_id = str(data["job_id"]).strip()

		db = srv._get_web_db()
		try:
			job = db.execute(
				"SELECT id FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
			).fetchone()
			if not job:
				return srv._api_error("JOB_NOT_FOUND", "岗位不存在或已进入回收站", status_code=404)
			if not link_conversation(db, conv_id, job_id):
				return srv._api_error(
					"CONVERSATION_NOT_LINKABLE",
					"会话不存在或已处置（仅待处理会话可关联）",
					status_code=409,
				)
			add_history(db, job_id, "replied", "回复工作台人工关联会话")
			return srv._api_envelope({"conversation_id": conv_id, "job_id": job_id})
		finally:
			db.close()

	@app.route("/api/conversations/<conversation_id>/dismiss", method="POST")
	def api_conversation_dismiss(conversation_id):
		try:
			conv_id = srv._parse_positive_int_id(conversation_id, "conversation_id")
		except ValueError as exc:
			return srv._api_error("INVALID_REQUEST", str(exc), status_code=400)
		db = srv._get_web_db()
		try:
			if not set_conversation_handle_status(db, conv_id, "dismissed"):
				return srv._api_error("CONVERSATION_NOT_FOUND", "会话不存在", status_code=404)
			return srv._api_envelope({"conversation_id": conv_id, "handle_status": "dismissed"})
		finally:
			db.close()

	@app.route("/api/conversations/<conversation_id>/resolve", method="POST")
	def api_conversation_resolve(conversation_id):
		try:
			conv_id = srv._parse_positive_int_id(conversation_id, "conversation_id")
		except ValueError as exc:
			return srv._api_error("INVALID_REQUEST", str(exc), status_code=400)
		db = srv._get_web_db()
		try:
			if not set_conversation_handle_status(db, conv_id, "resolved"):
				return srv._api_error("CONVERSATION_NOT_FOUND", "会话不存在", status_code=404)
			return srv._api_envelope({"conversation_id": conv_id, "handle_status": "resolved"})
		finally:
			db.close()

	@app.route("/api/conversations/<conversation_id>/draft", method="POST")
	def api_conversation_draft(conversation_id):
		"""A3 回复草稿：只生成文本供复制，绝不发送（零平台副作用），生成后过事实校验。"""
		try:
			conv_id = srv._parse_positive_int_id(conversation_id, "conversation_id")
		except ValueError as exc:
			return srv._api_error("INVALID_REQUEST", str(exc), status_code=400)
		db = srv._get_web_db()
		try:
			conv = get_conversation(db, conv_id)
			if not conv:
				return srv._api_error("CONVERSATION_NOT_FOUND", "会话不存在", status_code=404)
			job_id = str(conv.get("job_id") or "").strip()
			if not job_id:
				return srv._api_error(
					"CONVERSATION_UNLINKED",
					"该会话尚未关联岗位，请先人工关联再生成草稿",
					status_code=409,
				)
			job_row = db.execute(
				"SELECT * FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
			).fetchone()
			if not job_row:
				return srv._api_error("JOB_NOT_FOUND", "关联岗位不存在或已进入回收站", status_code=404)
			from openjob.ai.greeter import generate_reply_draft

			result = generate_reply_draft(
				db, dict(job_row), str(conv.get("last_message_snippet") or ""), srv.load_config(srv.CONFIG_PATH)
			)
			issues = list(result.get("issues") or [])
			return srv._api_envelope({
				"conversation_id": conv_id,
				"job_id": job_id,
				"draft": result.get("draft"),
				"fact_status": "verified" if (result.get("draft") and not issues) else "unverified",
				"issues": issues,
				"injection_risks": list((result.get("source") or {}).get("hr_injection_risks") or []),
			})
		finally:
			db.close()

	@app.route("/api/history/<history_id>/reply", method="POST")
	def api_history_reply(history_id):
		try:
			hist_id = srv._parse_positive_int_id(history_id, "history_id")
			body = srv._parse_json_object()
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		db = srv._get_web_db()
		try:
			message = str(body.get("message", "")).strip()
			if not message:
				return srv._json_response({"error": "回复内容不能为空"}, 400)

			row = db.execute(
				"SELECT id, job_id, action, detail FROM history WHERE id = ?",
				(hist_id,),
			).fetchone()
			if not row:
				return srv._json_response({"error": "待回复记录不存在"}, 404)
			if row["action"] != "reply_pending":
				return srv._json_response({"error": "只能确认待回复记录"}, 400)

			from openjob.executor.monitor import _build_reply_resolution_detail, _parse_reply_detail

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
			return srv._json_response({"success": True, "message": "回复已记录，请在招聘平台手动发送。"})
		except IllegalJobStatusTransition as e:
			return srv._api_error("ILLEGAL_STATUS_TRANSITION", str(e), status_code=409)
		except Exception as e:
			return srv._json_response({"error": str(e)}, 500)
		finally:
			db.close()

	@app.route("/api/history/<history_id>/dismiss", method="POST")
	def api_history_dismiss(history_id):
		db = srv._get_web_db()
		try:
			row = db.execute(
				"SELECT id, job_id, action, detail FROM history WHERE id = ?",
				(history_id,),
			).fetchone()
			if not row:
				return srv._json_response({"error": "待回复记录不存在"}, 404)
			if row["action"] != "reply_pending":
				return srv._json_response({"error": "只能放弃待回复记录"}, 400)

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
			return srv._json_response({"success": True})
		finally:
			db.close()
