"""Statistics, reporting, and analytics API routes."""

from __future__ import annotations

import json
from urllib.parse import parse_qs

from bottle import request

from openjob.db import (
	get_daily_activity,
	get_funnel_stats,
	get_stats,
	get_top_companies,
)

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


def register(app, srv) -> None:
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
		db = srv._get_web_db()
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
		return srv._json_response(result)

	@app.route("/api/usage/summary")
	def api_usage_summary():
		days = request.params.get("days", "7")
		try:
			days = max(1, min(int(days), 90))
		except ValueError:
			days = 7
		from openjob.ai.usage import summarize_usage

		return srv._json_response(summarize_usage(days, usage_file=srv.DATA_DIR / "usage.jsonl"))

	@app.route("/api/funnel")
	def api_funnel():
		db = srv._get_web_db()
		try:
			return srv._json_response(get_funnel_stats(db))
		finally:
			db.close()

	@app.route("/api/stats")
	def api_stats():
		db = srv._get_web_db()
		try:
			return srv._json_response(get_stats(db))
		finally:
			db.close()

	@app.route("/api/hr-stats")
	def api_hr_stats():
		"""按 公司+HR 聚合本地会话台账（conversations）：近期沟通次数与最近时间。"""
		query_values = parse_qs(request.query_string or "", encoding="utf-8")
		company = str(query_values.get("company", [""])[0]).strip()
		hr_name = str(query_values.get("hr_name", [""])[0]).strip()
		if not company or not hr_name:
			return srv._json_response({"error": "company 与 hr_name 必填"}, 400)
		db = srv._get_web_db()
		try:
			row = db.execute(
				"SELECT COUNT(*) AS messages, MAX(updated_at) AS last_at FROM conversations "
				"WHERE company = ? AND hr_name = ?",
				(company, hr_name),
			).fetchone()
			return srv._json_response({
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
		db = srv._get_web_db()
		try:
			from openjob.db import get_weekly_trends

			return srv._json_response(get_weekly_trends(db, days))
		finally:
			db.close()

	@app.route("/api/activity")
	def api_activity():
		try:
			days = srv._integer_param("days", 7, minimum=1, maximum=365)
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		db = srv._get_web_db()
		try:
			return srv._json_response(get_daily_activity(db, days))
		finally:
			db.close()

	@app.route("/api/top-companies")
	def api_top_companies():
		try:
			limit = srv._integer_param("limit", 5, minimum=1, maximum=100)
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		db = srv._get_web_db()
		try:
			return srv._json_response(get_top_companies(db, limit))
		finally:
			db.close()

	@app.route("/api/errors/summary")
	def api_errors_summary():
		"""C2 错误归因：把 history 中的失败记录归类聚合，100% 可解释。"""
		days = request.params.get("days", "30")
		try:
			days = max(1, min(int(days), 365))
		except (TypeError, ValueError):
			days = 30
		db = srv._get_web_db()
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
			return srv._api_envelope({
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
			config = srv.load_config(srv.CONFIG_PATH)
			report = collect_weekly_stats(srv.DATA_DIR / "openjob.db")
			return srv._api_envelope({
				"report": report,
				"markdown": render_weekly_markdown(report, config),
				"target_dir": str((config.get("profile") or {}).get("weekly_report_dir") or srv.DATA_DIR / "weekly_reports"),
			})
		except Exception as e:
			return srv._api_error("WEEKLY_REPORT_FAILED", str(e), status_code=500)

	@app.route("/api/weekly-report/write", method="POST")
	def api_weekly_report_write():
		"""B3 周报写入：必须显式 confirm=true（未确认零写入）。"""
		try:
			data = request.json or {}
		except Exception:
			data = {}
		if not isinstance(data, dict) or data.get("confirm") is not True:
			return srv._api_error("CONFIRMATION_REQUIRED", "写入周报需要 confirm=true", status_code=400)
		from openjob.weekly_report import collect_weekly_stats, render_weekly_markdown, write_weekly_report

		try:
			config = srv.load_config(srv.CONFIG_PATH)
			report = collect_weekly_stats(srv.DATA_DIR / "openjob.db")
			path = write_weekly_report(render_weekly_markdown(report, config), config, srv.BASE_DIR)
			return srv._api_envelope({"path": str(path)})
		except Exception as e:
			return srv._api_error("WEEKLY_REPORT_FAILED", str(e), status_code=500)

	@app.route("/api/greeting-effectiveness")
	def api_greeting_effectiveness():
		"""B5 招呼语效果粗对比：按风格特征分组统计回复情况。"""
		db = srv._get_web_db()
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
			return srv._api_envelope({
				"total_with_style": total_with_style,
				"buckets": buckets,
				"note": "相关≠因果：回复率受岗位质量、时机等多因素影响，本数据只作参考，不做因果结论。",
			})
		finally:
			db.close()

	@app.route("/api/delivery-log")
	def api_delivery_log():
		"""投递记录：发送/失败台账 × 招呼语全文对照。"""
		days = request.params.get("days", "7")
		try:
			days = max(1, min(int(days), 90))
		except (TypeError, ValueError):
			days = 7
		db = srv._get_web_db()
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
			return srv._api_envelope({"days": days, "summary": summary, "items": items})
		finally:
			db.close()
