"""约面准备卡（Interview Prep Card）与离线演示模式（openjob web --demo）回归测试。"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openjob.ai.interview_prep import generate_or_load_interview_prep, render_interview_prep_markdown
from openjob.db import (
    SCHEMA_VERSION,
    get_db,
    get_interview_prep,
    insert_base_resume,
    insert_job,
    update_interview_prep_notes,
)
from openjob.web import server
from openjob.web.demo_seed import prepare_demo_workspace


def _wsgi_call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
    environ = {
        "REQUEST_METHOD": method.upper(),
        "PATH_INFO": path,
        "QUERY_STRING": "",
        "SERVER_NAME": "127.0.0.1",
        "SERVER_PORT": "8686",
        "HTTP_HOST": "127.0.0.1:8686",
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(raw_body)),
        "wsgi.version": (1, 0),
        "wsgi.url_scheme": "http",
        "wsgi.input": io.BytesIO(raw_body),
        "wsgi.errors": io.StringIO(),
        "wsgi.multithread": False,
        "wsgi.multiprocess": False,
        "wsgi.run_once": False,
    }
    captured: dict = {}

    def start_response(status, headers, exc_info=None):
        captured["status"] = int(status.split(" ", 1)[0])
        captured["headers"] = headers

    chunks = list(server.app(environ, start_response))
    payload = b"".join(chunks).decode("utf-8", errors="replace").strip()
    return captured["status"], json.loads(payload) if payload.startswith(("{", "[")) else {"raw": payload}


class InterviewPrepTests(unittest.TestCase):
    def test_rule_fallback_generates_persists_and_updates_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = get_db(Path(tmp) / "openjob.db")
            try:
                self.assertEqual(
                    int(db.execute("PRAGMA user_version").fetchone()[0]),
                    SCHEMA_VERSION,
                )
                insert_base_resume(
                    db,
                    base_id="base-1",
                    name="通用产品底稿",
                    direction="AI 产品",
                    content_md="# 演示候选人\n- 主导智能客服 Agent 评测体系搭建，准确率从 72% 提升至 88%。",
                    is_default=True,
                )
                job = {
                    "id": "job-prep-1",
                    "title": "AI 产品经理",
                    "company": "星河智算",
                    "salary": "22-35K",
                    "city": "杭州",
                    "jd": "负责大模型 Agent 编排、RAG 知识库评测与 SQL 指标归因。",
                    "score": 90,
                    "score_reason": "匹配度高；缺少大规模商业化定价经验。",
                }
                insert_job(db, job)

                prep, notice = generate_or_load_interview_prep(db, job, {"ai": {}})
                self.assertIsNone(notice)
                self.assertEqual(prep["source"], "rule")
                self.assertTrue(prep["opening_pitch"])
                self.assertGreaterEqual(len(prep["core_questions"]), 4)
                self.assertGreaterEqual(len(prep["gap_defenses"]), 1)
                self.assertEqual(len(prep["reverse_questions"]), 3)
                self.assertIn("# 面试准备卡 · 星河智算 - AI 产品经理", prep["markdown"])

                # 持久化命中
                fetched = get_interview_prep(db, "job-prep-1")
                self.assertIsNotNone(fetched)
                self.assertEqual(fetched["opening_pitch"], prep["opening_pitch"])

                # 更新用户笔记并刷新 Markdown
                new_notes = "周四 15:00 视频一面，重点复盘 RAG 召回指标。"
                refreshed_md = render_interview_prep_markdown(job, {**fetched, "notes": new_notes})
                updated = update_interview_prep_notes(db, "job-prep-1", new_notes, markdown=refreshed_md)
                self.assertIsNotNone(updated)
                self.assertEqual(updated["notes"], new_notes)
                self.assertIn("周四 15:00 视频一面", updated["markdown"])
            finally:
                db.close()

    def test_ai_engine_used_when_key_configured_and_valid_json_returned(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = get_db(Path(tmp) / "openjob.db")
            try:
                job = {
                    "id": "job-ai-1",
                    "title": "数据产品经理",
                    "company": "云帆数科",
                    "salary": "18-28K",
                    "city": "杭州",
                    "jd": "负责指标中台与 A/B 实验平台。",
                    "score": 86,
                    "score_reason": "SQL 能力突出",
                }
                insert_job(db, job)
                ai_json = json.dumps(
                    {
                        "opening_pitch": "面试官您好，我擅长用 SQL 搭建核心指标看板并推动 A/B 实验。",
                        "core_questions": [
                            {"question": "如何定义指标口径统一？", "focus": "数据治理", "angle": "举 12 个口径治理案例"}
                        ],
                        "gap_defenses": [
                            {"gap": "缺少超大规模数仓调优", "strategy": "展示学习曲线与业务指标抽象能力"}
                        ],
                        "reverse_questions": ["团队当前指标中台最大痛点是什么？"],
                    },
                    ensure_ascii=False,
                )
                with patch("openjob.ai.interview_prep.get_ai_api_key", return_value="sk-fake-test"), \
                     patch("openjob.ai.interview_prep.call_anthropic_text", return_value=f"```json\n{ai_json}\n```"):
                    prep, notice = generate_or_load_interview_prep(db, job, {"ai": {"api_key": "sk-fake-test"}})

                self.assertIsNone(notice)
                self.assertEqual(prep["source"], "ai")
                self.assertIn("SQL 搭建核心指标看板", prep["opening_pitch"])
                self.assertEqual(prep["core_questions"][0]["question"], "如何定义指标口径统一？")
            finally:
                db.close()


class DemoModeTests(unittest.TestCase):
    def test_demo_workspace_seed_and_http_guards(self):
        old_base = server.BASE_DIR
        old_demo = server.DEMO_MODE
        with tempfile.TemporaryDirectory() as tmp:
            demo_root = prepare_demo_workspace(Path(tmp) / "demo")
            try:
                server.set_base_dir(demo_root)
                server.set_demo_mode(True)

                status, health = _wsgi_call("GET", "/api/health")
                self.assertEqual(status, 200)
                self.assertTrue(health["demo_mode"])

                # 确认演示数据已就绪（岗位、回复会话、预置约面准备卡）
                status, jobs_res = _wsgi_call("GET", "/api/jobs")
                self.assertEqual(status, 200)
                jobs_list = jobs_res if isinstance(jobs_res, list) else (jobs_res.get("jobs") or jobs_res.get("items") or [])
                self.assertGreaterEqual(len(jobs_list), 8)

                status, inbox_res = _wsgi_call("GET", "/api/inbox")
                self.assertEqual(status, 200)
                self.assertGreaterEqual(len(inbox_res["data"]["conversations"]), 3)

                status, wb_res = _wsgi_call("GET", "/api/workbench")
                self.assertEqual(status, 200)
                self.assertGreaterEqual(len(wb_res.get("pending_confirmation") or []), 3)

                status, prep_res = _wsgi_call("GET", "/api/jobs/demo-job-1/interview-prep")
                self.assertEqual(status, 200)
                self.assertTrue(prep_res["data"]["exists"])
                self.assertEqual(prep_res["data"]["prep"]["source"], "demo")

                # 为尚未预置的演示岗位现场生成约面准备卡 & 保存笔记
                status, gen_res = _wsgi_call("POST", "/api/jobs/demo-job-2/interview-prep", {"regenerate": False})
                self.assertEqual(status, 200)
                self.assertTrue(gen_res["data"]["exists"])
                self.assertEqual(gen_res["data"]["prep"]["source"], "demo")

                status, note_res = _wsgi_call(
                    "PUT",
                    "/api/jobs/demo-job-2/interview-prep/notes",
                    {"notes": "准备一份口径治理对比图"},
                )
                self.assertEqual(status, 200)
                self.assertEqual(note_res["data"]["prep"]["notes"], "准备一份口径治理对比图")

                # 外部浏览器与真实外发在演示模式下必须被安全拦截
                for blocked_path in ("/api/workbench/task", "/api/workbench/deliver", "/api/browser/launch"):
                    b_status, b_body = _wsgi_call("POST", blocked_path, {})
                    self.assertEqual(b_status, 400, f"{blocked_path} should be blocked in demo mode")
                    self.assertTrue(b_body.get("demo_mode"))
                    self.assertIn("离线演示模式", b_body.get("error", ""))
            finally:
                server.set_demo_mode(old_demo)
                server.set_base_dir(old_base)


if __name__ == "__main__":
    unittest.main()
