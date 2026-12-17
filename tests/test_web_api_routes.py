import io
from io import BytesIO
import json
import tempfile
import time
import unittest
from socketserver import ThreadingMixIn
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from unittest.mock import patch
from wsgiref.simple_server import WSGIServer
from zipfile import ZipFile

import yaml
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from openjob.db import (
    add_history,
    get_db,
    insert_job,
    update_job_greeting,
    update_job_score,
    update_job_status,
)
from openjob.throttle import SendWindowChecker
from openjob.web import server
from threading import Event, Lock

from openjob.web.tasks import TaskAlreadyRunningError, WorkbenchTask, WorkbenchTaskRunner


def _job(job_id: str) -> dict:
    return {
        "id": job_id,
        "title": "Product Manager",
        "company": "Example",
        "salary": "20-30K",
        "city": "Shanghai",
        "experience": "1-3 years",
        "jd": "Build AI product features",
        "hr_name": "HR",
        "hr_title": "Recruiter",
        "hr_active": "",
        "company_size": "",
        "company_industry": "",
        "url": "https://example.com/job",
    }


class WebApiRouteTests(unittest.TestCase):
    def setUp(self):
        # Arrange
        self.original_base_dir = server.BASE_DIR

    def tearDown(self):
        # Cleanup
        server.set_base_dir(self.original_base_dir)

    def _request(self, path: str, method: str = "GET", json_body: dict | None = None):
        if "?" in path:
            path_info, query_string = path.split("?", 1)
        else:
            path_info, query_string = path, ""

        status_headers = {}

        def start_response(status, headers, exc_info=None):
            status_headers["status"] = status
            status_headers["headers"] = dict(headers)

        request_body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path_info,
            "QUERY_STRING": query_string,
            "SERVER_NAME": "127.0.0.1",
            "SERVER_PORT": "8686",
            "wsgi.version": (1, 0),
            "wsgi.url_scheme": "http",
            "wsgi.input": io.BytesIO(request_body),
            "wsgi.errors": io.StringIO(),
            "wsgi.multithread": False,
            "wsgi.multiprocess": False,
            "wsgi.run_once": False,
        }
        if json_body is not None:
            environ["CONTENT_LENGTH"] = str(len(request_body))
            environ["CONTENT_TYPE"] = "application/json"

        response_iter = server.app(environ, start_response)
        try:
            body = b"".join(
                chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
                for chunk in response_iter
            ).decode("utf-8")
        finally:
            close = getattr(response_iter, "close", None)
            if close:
                close()
        return status_headers["status"], status_headers["headers"], body

    def _upload_resume(self, filename: str, content: bytes, content_type: str):
        boundary = "----OpenJobResumeUpload"
        body = (
            (
                f'--{boundary}\r\n'
                f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode("utf-8")
            + content
            + f"\r\n--{boundary}--\r\n".encode("utf-8")
        )
        status_headers = {}

        def start_response(status, headers, exc_info=None):
            status_headers["status"] = status
            status_headers["headers"] = dict(headers)

        environ = {
            "REQUEST_METHOD": "POST",
            "PATH_INFO": "/api/resume/upload",
            "QUERY_STRING": "",
            "CONTENT_LENGTH": str(len(body)),
            "CONTENT_TYPE": f"multipart/form-data; boundary={boundary}",
            "SERVER_NAME": "127.0.0.1",
            "SERVER_PORT": "8686",
            "wsgi.version": (1, 0),
            "wsgi.url_scheme": "http",
            "wsgi.input": io.BytesIO(body),
            "wsgi.errors": io.StringIO(),
            "wsgi.multithread": False,
            "wsgi.multiprocess": False,
            "wsgi.run_once": False,
        }

        response_body = b"".join(
            chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
            for chunk in server.app(environ, start_response)
        ).decode("utf-8")
        return status_headers["status"], status_headers["headers"], response_body

    @patch("openjob.web.server.make_server")
    def test_run_server_serves_gzipped_threaded_wsgi(self, make_server):
        # Act
        server.run_server(open_browser=False)

        # Assert：仍使用线程化 WSGI 服务器，且 app 被 gzip 中间件包裹
        wrapped = make_server.call_args.args[2]
        self.assertIsInstance(wrapped, server._GzipMiddleware)
        self.assertTrue(issubclass(make_server.call_args.kwargs["server_class"], ThreadingMixIn))
        self.assertTrue(issubclass(make_server.call_args.kwargs["server_class"], WSGIServer))
        self.assertTrue(make_server.call_args.kwargs["server_class"].daemon_threads)

    def test_web_api_missing_api_route_returns_json_404_not_spa_html(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            server.set_base_dir(Path(tmp))

            # Act
            status, headers, body = self._request("/api/does-not-exist")

        # Assert
        self.assertTrue(status.startswith("404"))
        self.assertIn("application/json", headers["Content-Type"])
        self.assertEqual(json.loads(body), {"error": "Not found"})
        self.assertNotIn("<!doctype html", body.lower())

    def test_web_assets_serve_javascript_with_windows_safe_mime_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            frontend_dir = Path(tmp)
            assets_dir = frontend_dir / "assets"
            assets_dir.mkdir()
            (assets_dir / "app.js").write_text("console.log('ok')\n", encoding="utf-8")

            with patch.object(server, "FRONTEND_DIR", frontend_dir):
                status, headers, body = self._request("/assets/app.js")

        self.assertTrue(status.startswith("200"))
        self.assertTrue(headers["Content-Type"].startswith("application/javascript"))
        self.assertIn("console.log", body)

    def test_web_api_workbench_preflight_full_returns_json_payload(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            resume_path = base_dir / "resume.md"
            resume_path.write_text("# Resume", encoding="utf-8")
            (base_dir / "config.yaml").write_text(
                yaml.dump(
                    {
                        "profile": {"resume_path": str(resume_path)},
                        "search": {"keywords": ["AI产品经理"]},
                        "ai": {"api_key": "test-api-key"},
                    },
                    allow_unicode=True,
                    sort_keys=False,
                ),
                encoding="utf-8",
            )
            server.set_base_dir(base_dir)

            # Act
            ready_checks = [
                {
                    "id": "environment",
                    "title": "运行环境",
                    "status": "pass",
                    "message": "启动检查已通过",
                    "detail": "测试环境已就绪",
                    "action": "",
                }
            ]
            with patch.object(server, "collect_preflight_checks", return_value=ready_checks):
                status, headers, body = self._request("/api/workbench/preflight?mode=full")

        # Assert
        self.assertTrue(status.startswith("200"))
        self.assertIn("application/json", headers["Content-Type"])
        self.assertEqual(json.loads(body), {"ok": True, "messages": [], "checks": ready_checks})

    def test_collect_task_forwards_auto_score_progress_to_workbench(self):
        task = WorkbenchTask(id="collect-score-progress", mode="collect", label="单独采集")
        observed: dict[str, object] = {}

        class FakeOrchestrator:
            def __init__(self, config, **_kwargs):
                self.config = config

            def run(self, _options):
                self.config["_workbench_score_progress"]({
                    "completed": 2,
                    "total": 3,
                    "scored": 1,
                    "filtered": 1,
                    "failed": 0,
                })
                self.config["_workbench_log"]("AI 评分已开始")
                observed["metrics"] = dict(task.metrics)
                observed["logs"] = list(task.logs)
                return {"status": "completed", "platforms": {}, "collected_job_ids": ["new-1"]}

        with patch.object(server, "CollectionOrchestrator", FakeOrchestrator):
            server._execute_collect(task, {"_collection_options": {}})

        self.assertEqual(observed["metrics"], {
            "ai_completed": 2,
            "ai_total": 3,
            "ai_passed": 1,
            "ai_filtered": 1,
            "ai_failed": 0,
        })
        self.assertIn("AI 评分已开始", observed["logs"])

    def test_web_api_workbench_preflight_supports_rescore_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            resume_path = base_dir / "resume.md"
            resume_path.write_text("# Resume", encoding="utf-8")
            (base_dir / "config.yaml").write_text(
                yaml.dump(
                    {
                        "profile": {"resume_path": str(resume_path)},
                        "ai": {"api_key": "test-api-key"},
                    },
                    allow_unicode=True,
                    sort_keys=False,
                ),
                encoding="utf-8",
            )
            server.set_base_dir(base_dir)
            ready_checks = [
                {
                    "id": "ai_credentials",
                    "title": "AI API",
                    "status": "pass",
                    "message": "AI 已连接",
                    "detail": "",
                    "action": "",
                }
            ]

            with patch.object(server, "collect_preflight_checks", return_value=ready_checks) as collect:
                status, headers, body = self._request("/api/workbench/preflight?mode=rescore")

        self.assertTrue(status.startswith("200"))
        self.assertIn("application/json", headers["Content-Type"])
        self.assertTrue(json.loads(body)["ok"])
        self.assertEqual(collect.call_args.args[0], "rescore")

    def test_web_api_workbench_preflight_full_requires_ai_key(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            resume_path = base_dir / "resume.md"
            resume_path.write_text("# Resume", encoding="utf-8")
            (base_dir / "config.yaml").write_text(
                yaml.dump(
                    {
                        "profile": {"resume_path": str(resume_path)},
                        "search": {"keywords": ["AI产品经理"]},
                    },
                    allow_unicode=True,
                    sort_keys=False,
                ),
                encoding="utf-8",
            )
            server.set_base_dir(base_dir)

            # Act
            browser_ready = {
                "node": {"available": True, "version": "v22"},
                "runtime": True,
                "chrome": True,
                "targets": [],
                "boss_tab": None,
                "errors": [],
                "runtime_url": "http://127.0.0.1:3456",
                "health": {"runtime": "openjob"},
                "browser_product": "Chrome/138.0",
            }
            with (
                patch.dict("os.environ", {}, clear=True),
                patch("openjob.web.preflight.run_browser_diagnostics", return_value=browser_ready),
            ):
                status, headers, body = self._request("/api/workbench/preflight?mode=full")

        # Assert
        self.assertTrue(status.startswith("200"))
        self.assertIn("application/json", headers["Content-Type"])
        payload = json.loads(body)
        self.assertFalse(payload["ok"])
        self.assertTrue(any("尚未填写 AI API Key" in message for message in payload["messages"]))
        self.assertTrue(any(check["id"] == "ai_credentials" for check in payload["checks"]))

    def test_web_api_ai_diagnostics_returns_structured_feedback(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            (base_dir / "config.yaml").write_text("{}\n", encoding="utf-8")
            server.set_base_dir(base_dir)
            checks = [
                {
                    "id": "ai_credentials",
                    "title": "AI API Key",
                    "status": "error",
                    "message": "尚未填写 AI API Key",
                    "detail": "请填写 API Key。",
                    "action": "config",
                }
            ]

            # Act
            with patch.object(server, "check_ai_connection", return_value=checks):
                status, headers, body = self._request("/api/diagnostics/ai")

        # Assert
        payload = json.loads(body)
        self.assertTrue(status.startswith("200"), body)
        self.assertIn("application/json", headers["Content-Type"])
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["checks"], checks)
        self.assertIn("尚未填写 AI API Key", payload["messages"][0])

    def test_web_api_activity_returns_json_without_runtime_name_error(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            server.set_base_dir(Path(tmp))

            # Act
            status, headers, body = self._request("/api/activity?days=7")

        # Assert
        self.assertTrue(status.startswith("200"))
        self.assertIn("application/json", headers["Content-Type"])
        self.assertEqual(json.loads(body), [])

    def test_job_search_filters_keyword_score_salary_and_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                matching = _job("matching")
                matching.update({"title": "实施顾问", "salary": "5-8K", "jd": "负责 SQL 系统实施"})
                insert_job(db, matching)
                update_job_score(db, "matching", 82, "数据库技能匹配")
                update_job_status(db, "matching", "ready")

                wrong_status = _job("wrong-status")
                wrong_status.update({"title": "实施工程师", "salary": "8-13K", "jd": "需要 SQL"})
                insert_job(db, wrong_status)
                update_job_score(db, "wrong-status", 85, "数据库技能匹配")
                update_job_status(db, "wrong-status", "filtered")

                low_score = _job("low-score")
                low_score.update({"salary": "10-15K", "jd": "需要 SQL"})
                insert_job(db, low_score)
                update_job_score(db, "low-score", 60, "数据库技能匹配")
                update_job_status(db, "low-score", "ready")

                unrelated = _job("unrelated")
                unrelated.update({"salary": "10-15K", "jd": "负责客户培训"})
                insert_job(db, unrelated)
                update_job_score(db, "unrelated", 88, "沟通能力匹配")
                update_job_status(db, "unrelated", "ready")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, headers, body = self._request(
                "/api/jobs/search?q=SQL&min_score=71&salary_min=7&salary_max=13&status=ready&limit=15&offset=0"
            )

        payload = json.loads(body)
        self.assertTrue(status.startswith("200"), body)
        self.assertIn("application/json", headers["Content-Type"])
        self.assertEqual([job["id"] for job in payload["items"]], ["matching"])
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["all_total"], 4)
        self.assertEqual(payload["limit"], 15)
        self.assertEqual(payload["offset"], 0)

    def test_job_search_salary_overlap_excludes_unparseable_and_paginates(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                fixtures = [
                    ("high", "12K", 90),
                    ("middle", "10-15K", 85),
                    ("low", "5-8K", 80),
                    ("daily", "150-200元/天", 95),
                ]
                for job_id, salary, score in fixtures:
                    job = _job(job_id)
                    job["salary"] = salary
                    insert_job(db, job)
                    update_job_score(db, job_id, score, "匹配")
                    update_job_status(db, job_id, "ready")
                db.execute("UPDATE jobs SET created_at = '2026-01-01 00:00:00'")
                db.commit()
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request(
                "/api/jobs/search?salary_min=7&salary_max=13&limit=2&offset=1"
            )

        payload = json.loads(body)
        self.assertTrue(status.startswith("200"), body)
        self.assertEqual(payload["total"], 3)
        self.assertEqual([job["id"] for job in payload["items"]], ["middle", "low"])

    def test_job_search_supports_whitelisted_column_sorting(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                for job_id, score, education in (("low", 60, "本科"), ("high", 90, "博士")):
                    job = _job(job_id)
                    job["education"] = education
                    insert_job(db, job)
                    update_job_score(db, job_id, score, "评分")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request("/api/jobs/search?sort_by=score&sort_order=asc")
            invalid_sort_status, _, invalid_sort_body = self._request(
                "/api/jobs/search?sort_by=score%20DESC&sort_order=asc"
            )
            invalid_order_status, _, invalid_order_body = self._request(
                "/api/jobs/search?sort_by=score&sort_order=sideways"
            )

        self.assertTrue(status.startswith("200"), body)
        self.assertEqual([job["id"] for job in json.loads(body)["items"]], ["low", "high"])
        self.assertTrue(invalid_sort_status.startswith("400"), invalid_sort_body)
        self.assertTrue(invalid_order_status.startswith("400"), invalid_order_body)

    def test_job_search_decodes_chinese_keyword_as_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                job = _job("chinese-keyword")
                job["company"] = "网易"
                insert_job(db, job)
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request(f"/api/jobs/search?q={quote('网易')}")

        payload = json.loads(body)
        self.assertTrue(status.startswith("200"), body)
        self.assertEqual([job["id"] for job in payload["items"]], ["chinese-keyword"])

    def test_job_search_orders_newest_jobs_before_higher_scored_older_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("older-high-score"))
                update_job_score(db, "older-high-score", 95, "高分旧岗位")
                insert_job(db, _job("newer-low-score"))
                update_job_score(db, "newer-low-score", 60, "低分新岗位")
                now = datetime.now(UTC).replace(tzinfo=None)
                db.execute(
                    "UPDATE jobs SET created_at = ? WHERE id = ?",
                    ((now - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"), "older-high-score"),
                )
                db.execute(
                    "UPDATE jobs SET created_at = ? WHERE id = ?",
                    (now.strftime("%Y-%m-%d %H:%M:%S"), "newer-low-score"),
                )
                db.commit()
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request("/api/jobs/search")

        payload = json.loads(body)
        self.assertTrue(status.startswith("200"), body)
        self.assertEqual(
            [job["id"] for job in payload["items"]],
            ["newer-low-score", "older-high-score"],
        )

    def test_job_search_filters_jobs_by_collection_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                now = datetime.now(UTC).replace(tzinfo=None)
                fixtures = (
                    ("today", now),
                    ("recent", now - timedelta(days=2)),
                    ("older", now - timedelta(days=8)),
                )
                for job_id, created_at in fixtures:
                    insert_job(db, _job(job_id))
                    db.execute(
                        "UPDATE jobs SET created_at = ? WHERE id = ?",
                        (created_at.strftime("%Y-%m-%d %H:%M:%S"), job_id),
                    )
                db.commit()
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request("/api/jobs/search?created_within=3d")
            today_status, _, today_body = self._request("/api/jobs/search?created_within=today")

        payload = json.loads(body)
        self.assertTrue(status.startswith("200"), body)
        self.assertEqual([job["id"] for job in payload["items"]], ["today", "recent"])
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["all_total"], 3)
        today_payload = json.loads(today_body)
        self.assertTrue(today_status.startswith("200"), today_body)
        self.assertEqual([job["id"] for job in today_payload["items"]], ["today"])

    def test_job_search_rejects_invalid_numeric_ranges(self):
        with tempfile.TemporaryDirectory() as tmp:
            server.set_base_dir(Path(tmp))
            paths = [
                "/api/jobs/search?min_score=not-a-number",
                "/api/jobs/search?salary_min=14&salary_max=7",
                "/api/jobs/search?limit=0",
                "/api/jobs/search?created_within=30d",
            ]

            for path in paths:
                status, headers, body = self._request(path)
                self.assertTrue(status.startswith("400"), body)
                self.assertIn("application/json", headers["Content-Type"])
                self.assertIn("error", json.loads(body))

    def test_legacy_jobs_endpoint_still_returns_an_array(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("legacy"))
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request("/api/jobs?limit=100")

        self.assertTrue(status.startswith("200"), body)
        self.assertIsInstance(json.loads(body), list)

    def test_web_api_workbench_pending_confirmation_returns_ready_jobs(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("ready-job"))
                update_job_score(db, "ready-job", 82, "good match")
                update_job_status(db, "ready-job", "ready")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            # Act
            status, headers, body = self._request("/api/workbench")

        # Assert
        payload = json.loads(body)
        self.assertTrue(status.startswith("200"))
        self.assertIn("application/json", headers["Content-Type"])
        self.assertEqual([job["id"] for job in payload["pending_confirmation"]], ["ready-job"])

    def test_workbench_excludes_collection_only_platforms_from_automatic_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                external = _job("zhilian-ready")
                external.update({"source_platform": "zhilian", "source_job_id": "zhilian-ready"})
                insert_job(db, external)
                update_job_score(db, "zhilian-ready", 90, "匹配")
                update_job_status(db, "zhilian-ready", "ready")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request("/api/workbench")

        payload = json.loads(body)
        self.assertTrue(status.startswith("200"), body)
        self.assertEqual(payload["pending_confirmation"], [])

    def test_web_api_workbench_reports_daily_send_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("sent-today"))
                add_history(db, "sent-today", "sent", "已发送")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request("/api/workbench")

        payload = json.loads(body)
        self.assertTrue(status.startswith("200"), body)
        self.assertEqual(payload["send_quota"], {
            "daily_limit": 30,
            "sent": 1,
            "remaining": 29,
            "exhausted": False,
        })

    def test_web_api_workbench_shows_approved_job_when_greeting_was_interrupted(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("approved-without-greeting"))
                update_job_score(db, "approved-without-greeting", 84, "good match")
                update_job_status(db, "approved-without-greeting", "approved")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request("/api/workbench")

        payload = json.loads(body)
        self.assertTrue(status.startswith("200"), body)
        self.assertEqual(
            [job["id"] for job in payload["pending_confirmation"]],
            ["approved-without-greeting"],
        )

    def test_workbench_returns_today_and_cumulative_funnel_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                # Funnel "today" uses the machine's local calendar day. Keep fixtures
                # in the same clock so this remains stable around local midnight.
                now = datetime.now()
                fixtures = (
                    ("today-ready", "ready", now),
                    ("today-sent", "sent", now - timedelta(hours=1)),
                    ("older-sent", "sent", now - timedelta(days=2)),
                )
                for job_id, job_status, created_at in fixtures:
                    insert_job(db, _job(job_id))
                    update_job_score(db, job_id, 80, "匹配")
                    update_job_status(db, job_id, job_status)
                    db.execute(
                        "UPDATE jobs SET created_at = ? WHERE id = ?",
                        (created_at.strftime("%Y-%m-%d %H:%M:%S"), job_id),
                    )
                db.commit()
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request("/api/workbench")

        payload = json.loads(body)
        self.assertTrue(status.startswith("200"), body)
        self.assertEqual(payload["funnel"]["采集总数"], 3)
        self.assertEqual(payload["funnel"]["发送"], 2)
        self.assertEqual(payload["funnel_today"]["采集总数"], 2)
        self.assertEqual(payload["funnel_today"]["AI评分"], 2)
        self.assertEqual(payload["funnel_today"]["发送"], 1)
        self.assertEqual(len(payload["pending_confirmation"]), 1)

    def test_web_api_full_task_stays_running_while_waiting_for_frontend_confirmation(self):
        # Arrange
        confirmation_reached = False

        def fake_collect(task, config):
            nonlocal confirmation_reached
            confirmation_reached = True

        runner = WorkbenchTaskRunner()
        runner._executors["full"] = lambda task, config: server._execute_full(task, config)

        # Act
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("ready-job"))
                update_job_score(db, "ready-job", 82, "good match")
                update_job_status(db, "ready-job", "ready")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            with patch.object(server, "_execute_collect", side_effect=fake_collect):
                task = runner.start("full", {})
                for _ in range(20):
                    status = runner.status()
                    active = status["active"]
                    if active and "等待前端确认投递" in active["logs"]:
                        break
                    time.sleep(0.01)
                time.sleep(0.05)
                status = runner.status()
                active = status["active"]
                if active:
                    runner._tasks[task["id"]].stop_requested.set()
                    runner.wait(timeout=1)

        # Assert
        self.assertTrue(confirmation_reached)
        self.assertIsNotNone(active)
        self.assertEqual(active["id"], task["id"])
        self.assertEqual(active["status"], "running")
        self.assertIn("等待前端确认投递", active["logs"])

    def test_task_stop_keeps_active_slot_until_executor_really_returns(self):
        # Arrange
        started = Event()
        release = Event()

        def blocking_executor(task, config):
            started.set()
            release.wait(timeout=1)

        runner = WorkbenchTaskRunner({
            "collect": blocking_executor,
            "monitor": lambda task, config: None,
        })
        task = runner.start("collect", {})
        self.assertTrue(started.wait(timeout=1))

        try:
            # Act
            stopped = runner.stop(task["id"])
            status_after_stop = runner.status()
            with self.assertRaises(TaskAlreadyRunningError):
                runner.start("monitor", {})
            release.set()
            runner.wait(timeout=1)
            second_task = runner.start("monitor", {})
            runner.wait(timeout=1)
        finally:
            release.set()
            runner.wait(timeout=1)

        # Assert
        self.assertEqual(stopped["status"], "stopping")
        self.assertEqual(status_after_stop["active"]["id"], task["id"])
        self.assertEqual(status_after_stop["active"]["status"], "stopping")
        self.assertEqual(second_task["mode"], "monitor")

    def test_task_stop_wakes_monitor_interval_wait(self):
        # Arrange
        waiting = Event()
        release = Event()

        def monitor_executor(task, config):
            task.context["monitor_wakeup_event"] = release
            waiting.set()
            release.wait(timeout=1)

        runner = WorkbenchTaskRunner({"monitor": monitor_executor})
        task = runner.start("monitor", {})
        self.assertTrue(waiting.wait(timeout=1))

        # Act
        runner.stop(task["id"])
        runner.wait(timeout=0.5)
        result = runner.status()["last_task"]

        # Assert
        self.assertTrue(release.is_set())
        self.assertEqual(result["status"], "stopped")
        self.assertIsNone(runner.status()["active"])

    def test_task_runner_automatically_stops_at_send_window_deadline(self):
        # Arrange
        def wait_for_stop(task, config):
            task.stop_requested.wait(timeout=1)

        runner = WorkbenchTaskRunner({"monitor": wait_for_stop})
        deadline = datetime.now() + timedelta(milliseconds=50)

        # Act
        with patch("openjob.web.tasks._deadline_from_config", return_value=deadline):
            task = runner.start("monitor", {"throttle": {"send_windows": ["09:00-16:00"]}})
            runner.wait(timeout=1)
        result = runner.status()["last_task"]

        # Assert
        self.assertEqual(task["deadline_at"], deadline.isoformat(timespec="seconds"))
        self.assertEqual(result["status"], "stopped")
        self.assertTrue(result["stop_requested"])
        self.assertEqual(result["stop_reason"], "已到发送时间窗口截止时间，后台自动停止")
        self.assertIn(result["stop_reason"], result["logs"])

    def test_task_runner_does_not_start_after_today_deadline(self):
        # Arrange
        executed = Event()
        runner = WorkbenchTaskRunner({"monitor": lambda task, config: executed.set()})
        deadline = datetime.now() - timedelta(minutes=1)

        # Act
        with patch("openjob.web.tasks._deadline_from_config", return_value=deadline):
            task = runner.start("monitor", {"throttle": {"send_windows": ["09:00-16:00"]}})

        # Assert
        self.assertEqual(task["status"], "stopped")
        self.assertEqual(task["stop_reason"], "今日发送时间窗口已截止，后台未启动")
        self.assertFalse(executed.is_set())
        self.assertIsNone(runner.status()["active"])

    def test_send_window_checker_uses_last_window_end_as_daily_deadline(self):
        checker = SendWindowChecker(["09:00-12:00", "14:00-17:30", "99:00-100:00"])

        deadline = checker.latest_end_datetime(datetime(2026, 7, 28, 10, 15, 45))

        self.assertEqual(deadline, datetime(2026, 7, 28, 17, 30))

    def test_web_api_full_task_completes_when_no_jobs_need_confirmation(self):
        # Arrange
        calls = []

        def fake_collect(task, config):
            calls.append("collect")

        runner = WorkbenchTaskRunner()
        runner._executors["full"] = lambda task, config: server._execute_full(task, config)

        # Act
        with tempfile.TemporaryDirectory() as tmp:
            server.set_base_dir(Path(tmp))
            with patch.object(server, "_execute_collect", side_effect=fake_collect):
                task = runner.start("full", {})
                runner.wait(timeout=1)
                status = runner.status()
                last_task = status["last_task"]

        # Assert
        self.assertEqual(calls, ["collect"])
        self.assertIsNone(status["active"])
        self.assertEqual(last_task["id"], task["id"])
        self.assertEqual(last_task["status"], "completed")
        self.assertIn("没有待确认岗位，流程结束", last_task["logs"])

    def test_web_api_deliver_hands_selected_jobs_to_waiting_full_task(self):
        # Arrange
        confirmation_event = Event()
        full_task = WorkbenchTask(id="full-task", mode="full", label="运行全流程")
        full_task.context["waiting_confirmation"] = True
        full_task.context["confirmation_event"] = confirmation_event
        runner = WorkbenchTaskRunner()
        runner._tasks[full_task.id] = full_task

        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("ready-job"))
                update_job_status(db, "ready-job", "ready")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            body = json.dumps({"job_ids": ["ready-job"]}).encode("utf-8")
            status_headers = {}

            def start_response(status, headers, exc_info=None):
                status_headers["status"] = status
                status_headers["headers"] = dict(headers)

            environ = {
                "REQUEST_METHOD": "POST",
                "PATH_INFO": "/api/workbench/deliver",
                "QUERY_STRING": "",
                "CONTENT_LENGTH": str(len(body)),
                "CONTENT_TYPE": "application/json",
                "SERVER_NAME": "127.0.0.1",
                "SERVER_PORT": "8686",
                "wsgi.version": (1, 0),
                "wsgi.url_scheme": "http",
                "wsgi.input": io.BytesIO(body),
                "wsgi.errors": io.StringIO(),
                "wsgi.multithread": False,
                "wsgi.multiprocess": False,
                "wsgi.run_once": False,
            }

            # Act
            with patch.object(server, "task_runner", runner):
                response_body = b"".join(
                    chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
                    for chunk in server.app(environ, start_response)
                ).decode("utf-8")

        # Assert
        self.assertTrue(status_headers["status"].startswith("200"), response_body)
        self.assertTrue(confirmation_event.is_set())
        self.assertEqual(full_task.context["confirmed_job_ids"], ["ready-job"])
        self.assertEqual(json.loads(response_body)["id"], "full-task")

    def test_web_api_manual_sent_records_external_send_without_using_boss_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                external = _job("51job-manual")
                external.update({"source_platform": "51job", "source_job_id": "51job-manual"})
                insert_job(db, external)
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request(
                "/api/jobs/manual-sent",
                method="POST",
                json_body={"job_ids": ["51job-manual"], "confirmed": True},
            )
            workbench_status, _, workbench_body = self._request("/api/workbench")
            verify_db = get_db(base_dir / "data" / "openjob.db")
            try:
                row = verify_db.execute(
                    "SELECT status FROM jobs WHERE id = ?",
                    ("51job-manual",),
                ).fetchone()
                history = verify_db.execute(
                    "SELECT action FROM history WHERE job_id = ?",
                    ("51job-manual",),
                ).fetchall()
            finally:
                verify_db.close()

        self.assertTrue(status.startswith("200"), body)
        self.assertEqual(json.loads(body)["affected_count"], 1)
        self.assertTrue(workbench_status.startswith("200"), workbench_body)
        self.assertEqual(json.loads(workbench_body)["send_quota"]["sent"], 0)
        self.assertEqual(row["status"], "sent")
        self.assertEqual([item["action"] for item in history], ["manual_sent"])

    def test_web_api_deliver_rejects_already_sent_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("already-sent"))
                update_job_greeting(db, "already-sent", "已经发送过的招呼语")
                update_job_status(db, "already-sent", "sent")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request(
                "/api/workbench/deliver",
                method="POST",
                json_body={"job_ids": ["already-sent"]},
            )

        self.assertTrue(status.startswith("409"), body)
        self.assertEqual(json.loads(body)["invalid_ids"], ["already-sent"])

    def test_web_api_direct_send_requires_a_retryable_greeting(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("error-without-greeting"))
                update_job_status(db, "error-without-greeting", "error")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            status, _, body = self._request(
                "/api/workbench/deliver",
                method="POST",
                json_body={"job_ids": ["error-without-greeting"], "direct_send": True},
            )

        self.assertTrue(status.startswith("409"), body)
        self.assertEqual(json.loads(body)["invalid_ids"], ["error-without-greeting"])

    def test_web_api_deliver_queues_confirmation_before_full_task_event_exists(self):
        full_task = WorkbenchTask(id="full-before-event", mode="full", label="运行全流程")
        runner = WorkbenchTaskRunner()
        runner._tasks[full_task.id] = full_task

        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("ready-job"))
                update_job_status(db, "ready-job", "ready")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            with patch.object(server, "task_runner", runner):
                status, _, body = self._request(
                    "/api/workbench/deliver",
                    method="POST",
                    json_body={"job_ids": ["ready-job"]},
                )

            verify_db = get_db(base_dir / "data" / "openjob.db")
            try:
                job_status = verify_db.execute(
                    "SELECT status FROM jobs WHERE id = ?",
                    ("ready-job",),
                ).fetchone()["status"]
            finally:
                verify_db.close()

        self.assertTrue(status.startswith("200"), body)
        self.assertEqual(json.loads(body)["id"], "full-before-event")
        self.assertEqual(full_task.context["confirmed_job_ids"], ["ready-job"])
        self.assertTrue(full_task.context["delivery_requested"])
        self.assertEqual(job_status, "approved")

    def test_web_api_deliver_queues_jobs_while_full_task_is_monitoring(self):
        # Arrange
        wakeup_event = Event()
        full_task = WorkbenchTask(id="full-monitoring", mode="full", label="运行全流程")
        full_task.context.update({
            "monitoring": True,
            "monitor_queue_lock": Lock(),
            "monitor_wakeup_event": wakeup_event,
            "pending_deliveries": [],
        })
        runner = WorkbenchTaskRunner()
        runner._tasks[full_task.id] = full_task

        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("ready-job"))
                update_job_status(db, "ready-job", "ready")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            body = json.dumps({"job_ids": ["ready-job"]}).encode("utf-8")
            status_headers = {}

            def start_response(status, headers, exc_info=None):
                status_headers["status"] = status
                status_headers["headers"] = dict(headers)

            environ = {
                "REQUEST_METHOD": "POST",
                "PATH_INFO": "/api/workbench/deliver",
                "QUERY_STRING": "",
                "CONTENT_LENGTH": str(len(body)),
                "CONTENT_TYPE": "application/json",
                "SERVER_NAME": "127.0.0.1",
                "SERVER_PORT": "8686",
                "wsgi.version": (1, 0),
                "wsgi.url_scheme": "http",
                "wsgi.input": io.BytesIO(body),
                "wsgi.errors": io.StringIO(),
                "wsgi.multithread": False,
                "wsgi.multiprocess": False,
                "wsgi.run_once": False,
            }

            # Act
            with patch.object(server, "task_runner", runner):
                response_body = b"".join(
                    chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
                    for chunk in server.app(environ, start_response)
                ).decode("utf-8")

            verify_db = get_db(base_dir / "data" / "openjob.db")
            try:
                status = verify_db.execute(
                    "SELECT status FROM jobs WHERE id = ?",
                    ("ready-job",),
                ).fetchone()["status"]
            finally:
                verify_db.close()

        # Assert
        self.assertTrue(status_headers["status"].startswith("200"), response_body)
        self.assertEqual(json.loads(response_body)["id"], "full-monitoring")
        self.assertEqual(status, "approved")
        self.assertTrue(wakeup_event.is_set())
        self.assertEqual(
            full_task.context["pending_deliveries"],
            [{"job_ids": ["ready-job"], "direct_send": False}],
        )

    def test_web_api_deliver_reuses_active_delivery_queue_instead_of_conflict(self):
        active_task = WorkbenchTask(id="active-delivery", mode="deliver", label="确认投递")
        active_task.context.update({
            "delivering": True,
            "delivery_queue_lock": Lock(),
            "delivery_scheduled_ids": {"already-scheduled"},
            "pending_deliveries": [],
        })
        runner = WorkbenchTaskRunner()
        runner._tasks[active_task.id] = active_task

        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                for job_id in ("already-scheduled", "new-ready"):
                    insert_job(db, _job(job_id))
                    update_job_status(db, job_id, "ready")
                    update_job_greeting(db, job_id, f"{job_id} 的待发送招呼语", fact_status="verified", source_json="{}")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            with patch.object(server, "task_runner", runner):
                status, _, body = self._request(
                    "/api/workbench/deliver",
                    method="POST",
                    json_body={"job_ids": ["already-scheduled", "new-ready"], "direct_send": True},
                )

        payload = json.loads(body)
        self.assertTrue(status.startswith("200"), body)
        self.assertEqual(payload["id"], "active-delivery")
        self.assertEqual(payload["queued_count"], 1)
        self.assertEqual(payload["already_queued_count"], 1)
        self.assertEqual(
            active_task.context["pending_deliveries"],
            [{"job_ids": ["new-ready"], "direct_send": True}],
        )

    def test_execute_deliver_drains_batches_added_to_active_queue(self):
        task = WorkbenchTask(id="delivery-task", mode="deliver", label="确认投递")
        task.context["pending_deliveries"] = [
            {"job_ids": ["queued-job"], "direct_send": True}
        ]
        config = {"_workbench_job_ids": ["initial-job"], "throttle": {}}

        with patch.object(server, "_execute_deliver_batch") as execute_batch:
            server._execute_deliver(task, config)

        self.assertEqual(execute_batch.call_count, 2)
        self.assertEqual(execute_batch.call_args_list[0].args[1]["_workbench_job_ids"], ["initial-job"])
        self.assertEqual(execute_batch.call_args_list[1].args[1]["_workbench_job_ids"], ["queued-job"])
        self.assertTrue(execute_batch.call_args_list[1].args[1]["_workbench_skip_greeting"])

    def test_monitor_loop_processes_queued_delivery_before_next_check(self):
        # Arrange
        task = WorkbenchTask(id="monitoring-task", mode="full", label="运行全流程")
        task.context.update({
            "monitor_queue_lock": Lock(),
            "monitor_wakeup_event": Event(),
            "pending_deliveries": [
                {"job_ids": ["approved-a", "approved-b"], "direct_send": False}
            ],
        })

        def stop_after_monitor(_config):
            task.stop_requested.set()

        # Act
        with patch.object(server, "_execute_deliver") as execute_deliver, \
             patch(
                 "openjob.executor.monitor.monitor_and_send_resumes",
                 side_effect=stop_after_monitor,
             ):
            server._execute_monitor(task, {"monitor": {"interval": 30}})

        # Assert
        execute_deliver.assert_called_once()
        deliver_config = execute_deliver.call_args.args[1]
        self.assertEqual(
            deliver_config["_workbench_job_ids"],
            ["approved-a", "approved-b"],
        )

    def test_web_api_deliver_ignores_stale_stopped_full_task_waiting_context(self):
        # Arrange
        stale_event = Event()
        stale_task = WorkbenchTask(id="stale-full-task", mode="full", label="运行全流程", status="stopped")
        stale_task.context["waiting_confirmation"] = True
        stale_task.context["confirmation_event"] = stale_event

        active_event = Event()
        active_task = WorkbenchTask(id="active-full-task", mode="full", label="运行全流程")
        active_task.context["waiting_confirmation"] = True
        active_task.context["confirmation_event"] = active_event

        runner = WorkbenchTaskRunner()
        runner._tasks[stale_task.id] = stale_task
        runner._tasks[active_task.id] = active_task

        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("ready-job"))
                update_job_status(db, "ready-job", "ready")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            body = json.dumps({"job_ids": ["ready-job"]}).encode("utf-8")
            status_headers = {}

            def start_response(status, headers, exc_info=None):
                status_headers["status"] = status
                status_headers["headers"] = dict(headers)

            environ = {
                "REQUEST_METHOD": "POST",
                "PATH_INFO": "/api/workbench/deliver",
                "QUERY_STRING": "",
                "CONTENT_LENGTH": str(len(body)),
                "CONTENT_TYPE": "application/json",
                "SERVER_NAME": "127.0.0.1",
                "SERVER_PORT": "8686",
                "wsgi.version": (1, 0),
                "wsgi.url_scheme": "http",
                "wsgi.input": io.BytesIO(body),
                "wsgi.errors": io.StringIO(),
                "wsgi.multithread": False,
                "wsgi.multiprocess": False,
                "wsgi.run_once": False,
            }

            # Act
            with patch.object(server, "task_runner", runner):
                response_body = b"".join(
                    chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
                    for chunk in server.app(environ, start_response)
                ).decode("utf-8")

        # Assert
        self.assertTrue(status_headers["status"].startswith("200"), response_body)
        self.assertFalse(stale_event.is_set())
        self.assertTrue(active_event.is_set())
        self.assertNotIn("confirmed_job_ids", stale_task.context)
        self.assertEqual(active_task.context["confirmed_job_ids"], ["ready-job"])
        self.assertEqual(json.loads(response_body)["id"], "active-full-task")

    def test_web_api_deliver_conflict_does_not_change_job_or_history(self):
        active_task = WorkbenchTask(id="active-delivery", mode="deliver", label="确认投递")
        runner = WorkbenchTaskRunner()
        runner._tasks[active_task.id] = active_task

        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("ready-job"))
                update_job_status(db, "ready-job", "ready")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            with patch.object(server, "task_runner", runner):
                response_status, _, response_body = self._request(
                    "/api/workbench/deliver",
                    method="POST",
                    json_body={"job_ids": ["ready-job"]},
                )

            verify_db = get_db(base_dir / "data" / "openjob.db")
            try:
                job_status = verify_db.execute(
                    "SELECT status FROM jobs WHERE id = ?",
                    ("ready-job",),
                ).fetchone()["status"]
                approved_history = verify_db.execute(
                    "SELECT COUNT(*) FROM history WHERE job_id = ? AND action = ?",
                    ("ready-job", "approved"),
                ).fetchone()[0]
            finally:
                verify_db.close()

        self.assertTrue(response_status.startswith("409"), response_body)
        self.assertEqual(job_status, "ready")
        self.assertEqual(approved_history, 0)

    def test_web_api_full_task_continues_delivery_and_monitoring_after_confirmation(self):
        # Arrange
        calls = []

        def fake_collect(task, config):
            calls.append("collect")

        def fake_deliver(task, config):
            calls.append((
                "deliver",
                config.get("_workbench_job_ids"),
                config.get("throttle", {}).get("daily_limit"),
            ))

        def fake_monitor(task, config, **kwargs):
            calls.append("monitor")

        runner = WorkbenchTaskRunner()
        runner._executors["full"] = lambda task, config: server._execute_full(task, config)

        # Act
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("ready-a"))
                update_job_score(db, "ready-a", 88, "good match")
                update_job_status(db, "ready-a", "ready")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            with patch.object(server, "_execute_collect", side_effect=fake_collect), \
                 patch.object(server, "_execute_deliver", side_effect=fake_deliver), \
                 patch.object(server, "_execute_monitor", side_effect=fake_monitor), \
                 patch.object(server, "load_config", return_value={"throttle": {"daily_limit": 40}}):
                task = runner.start("full", {})
                for _ in range(50):
                    running_task = runner._tasks[task["id"]]
                    confirmation_event = running_task.context.get("confirmation_event")
                    if isinstance(confirmation_event, Event):
                        running_task.context["confirmed_job_ids"] = ["ready-a", "ready-b"]
                        confirmation_event.set()
                        break
                    time.sleep(0.01)
                runner.wait(timeout=1)

        # Assert
        self.assertEqual(
            calls,
            ["collect", ("deliver", ["ready-a", "ready-b"], 40), "monitor"],
        )

    def test_full_task_consumes_confirmation_queued_before_event_creation(self):
        calls = []
        task = WorkbenchTask(id="queued-before-event", mode="full", label="运行全流程")
        task.context.update({
            "confirmed_job_ids": ["approved-a"],
            "delivery_requested": True,
        })

        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("approved-a"))
                update_job_score(db, "approved-a", 88, "good match")
                update_job_status(db, "approved-a", "approved")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            with patch.object(server, "_execute_collect", side_effect=lambda *_: calls.append("collect")), \
                 patch.object(
                     server,
                     "_execute_deliver",
                     side_effect=lambda _task, config: calls.append(("deliver", config["_workbench_job_ids"])),
                 ), \
                 patch.object(server, "_execute_monitor", side_effect=lambda *_, **__: calls.append("monitor")), \
                 patch.object(server, "load_config", return_value={}):
                server._execute_full(task, {})

        self.assertEqual(calls, ["collect", ("deliver", ["approved-a"]), "monitor"])
        self.assertFalse(task.context["waiting_confirmation"])
        self.assertTrue(task.context["confirmation_complete"])

    def test_full_task_sends_previous_confirmed_backlog_before_collecting(self):
        # Arrange
        calls = []
        task = WorkbenchTask(id="backlog-first", mode="full", label="运行全流程")

        def fake_deliver(_task, deliver_config):
            calls.append((
                "deliver",
                deliver_config.get("_workbench_job_ids"),
                deliver_config.get("_workbench_skip_greeting"),
                deliver_config.get("throttle", {}).get("daily_limit"),
            ))

        def fake_collect(_task, _config):
            calls.append("collect")

        # Act
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("deferred-ready"))
                update_job_status(db, "deferred-ready", "ready")
                update_job_greeting(db, "deferred-ready", "您好，我对这个岗位很感兴趣。")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            with patch.object(server, "_execute_deliver", side_effect=fake_deliver), \
                 patch.object(server, "_execute_collect", side_effect=fake_collect), \
                 patch.object(server, "load_config", return_value={"throttle": {"daily_limit": 40}}):
                server._execute_full(task, {})

        # Assert
        self.assertEqual(
            calls,
            [("deliver", ["deferred-ready"], True, 40), "collect"],
        )
        self.assertIn("优先续发上次已确认但未完成的 1 个岗位", task.logs)

    def test_deliver_keeps_partial_result_and_continues_after_single_failure(self):
        # Arrange
        task = WorkbenchTask(id="partial-delivery", mode="full", label="运行全流程")
        config = {"_workbench_job_ids": ["job-a", "job-b", "job-c"]}

        def fake_send(send_config, force=False):
            send_config["_workbench_send_report"] = {
                "sent_count": 1,
                "failed_count": 1,
                "deferred_count": 1,
                "quota_deferred_count": 1,
                "stop_reason": "daily_limit",
            }
            return 1

        # Act: a partial result must not raise and abort the full workflow.
        with patch("openjob.ai.greeter.generate_greetings", return_value=3), \
             patch("openjob.executor.sender.send_greetings", side_effect=fake_send):
            server._execute_deliver(task, config)

        # Assert
        self.assertIn("招呼语发送结果：成功 1，失败 1，待下次发送 1（共 3）", task.logs)
        self.assertIn("1 个岗位发送失败已单独记录，继续后续流程", task.logs)
        self.assertIn("1 个岗位因今日发送额度未执行，已保留在“待发送招呼语”", task.logs)
        self.assertEqual(task.stop_reason, "daily_limit")
        self.assertEqual(task.metrics["send_success"], 1)
        self.assertEqual(task.metrics["send_deferred"], 1)

    def test_deliver_still_stops_on_account_risk_signal(self):
        # Arrange
        task = WorkbenchTask(id="risk-delivery", mode="full", label="运行全流程")
        config = {"_workbench_job_ids": ["job-a", "job-b"]}

        def fake_send(send_config, force=False):
            send_config["_workbench_send_report"] = {
                "sent_count": 0,
                "failed_count": 1,
                "deferred_count": 1,
                "quota_deferred_count": 0,
                "stop_reason": "captcha",
            }
            return 0

        # Act / Assert
        with patch("openjob.ai.greeter.generate_greetings", return_value=2), \
             patch("openjob.executor.sender.send_greetings", side_effect=fake_send), \
             self.assertRaisesRegex(RuntimeError, "验证码"):
            server._execute_deliver(task, config)

    def test_web_api_workbench_reject_marks_selected_ready_jobs_rejected(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("reject-a"))
                update_job_score(db, "reject-a", 82, "good match")
                update_job_status(db, "reject-a", "ready")

                insert_job(db, _job("reject-b"))
                update_job_score(db, "reject-b", 72, "ok match")
                update_job_status(db, "reject-b", "ready")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            body = json.dumps({"job_ids": ["reject-a", "reject-b"]}).encode("utf-8")
            status_headers = {}

            def start_response(status, headers, exc_info=None):
                status_headers["status"] = status
                status_headers["headers"] = dict(headers)

            environ = {
                "REQUEST_METHOD": "POST",
                "PATH_INFO": "/api/workbench/reject",
                "QUERY_STRING": "",
                "CONTENT_LENGTH": str(len(body)),
                "CONTENT_TYPE": "application/json",
                "SERVER_NAME": "127.0.0.1",
                "SERVER_PORT": "8686",
                "wsgi.version": (1, 0),
                "wsgi.url_scheme": "http",
                "wsgi.input": io.BytesIO(body),
                "wsgi.errors": io.StringIO(),
                "wsgi.multithread": False,
                "wsgi.multiprocess": False,
                "wsgi.run_once": False,
            }

            # Act
            response_body = b"".join(
                chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
                for chunk in server.app(environ, start_response)
            ).decode("utf-8")

            verify_db = get_db(base_dir / "data" / "openjob.db")
            try:
                statuses = {
                    row["id"]: row["status"]
                    for row in verify_db.execute(
                        "SELECT id, status FROM jobs WHERE id IN ('reject-a', 'reject-b')"
                    ).fetchall()
                }
                history_actions = [
                    dict(row)
                    for row in verify_db.execute(
                        "SELECT job_id, action, detail FROM history ORDER BY id"
                    ).fetchall()
                ]
            finally:
                verify_db.close()

        # Assert
        self.assertTrue(status_headers["status"].startswith("200"), response_body)
        payload = json.loads(response_body)
        self.assertTrue(payload["success"])
        self.assertEqual(payload["count"], 2)
        self.assertEqual(payload["blocked_companies"], [])  # 未请求拉黑时不改黑名单
        self.assertEqual(statuses, {"reject-a": "rejected", "reject-b": "rejected"})
        self.assertEqual(
            history_actions,
            [
                {"job_id": "reject-a", "action": "rejected", "detail": "Web Dashboard 放弃投递"},
                {"job_id": "reject-b", "action": "rejected", "detail": "Web Dashboard 放弃投递"},
            ],
        )

    def test_web_api_workbench_reject_removes_jobs_from_pending_confirmation(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("reject-visible"))
                update_job_score(db, "reject-visible", 82, "good match")
                update_job_status(db, "reject-visible", "ready")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            body = json.dumps({"job_ids": ["reject-visible"]}).encode("utf-8")
            status_headers = {}

            def start_response(status, headers, exc_info=None):
                status_headers["status"] = status
                status_headers["headers"] = dict(headers)

            environ = {
                "REQUEST_METHOD": "POST",
                "PATH_INFO": "/api/workbench/reject",
                "QUERY_STRING": "",
                "CONTENT_LENGTH": str(len(body)),
                "CONTENT_TYPE": "application/json",
                "SERVER_NAME": "127.0.0.1",
                "SERVER_PORT": "8686",
                "wsgi.version": (1, 0),
                "wsgi.url_scheme": "http",
                "wsgi.input": io.BytesIO(body),
                "wsgi.errors": io.StringIO(),
                "wsgi.multithread": False,
                "wsgi.multiprocess": False,
                "wsgi.run_once": False,
            }

            # Act
            response_body = b"".join(
                chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
                for chunk in server.app(environ, start_response)
            ).decode("utf-8")
            workbench_status, _, workbench_body = self._request("/api/workbench")

        # Assert
        self.assertTrue(status_headers["status"].startswith("200"), response_body)
        self.assertTrue(workbench_status.startswith("200"), workbench_body)
        self.assertEqual(json.loads(workbench_body)["pending_confirmation"], [])

    def test_web_api_resume_delete_only_detaches_config_and_keeps_master_resume_file(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            resume_path = base_dir / "data" / "resumes" / "_AI_Homepage.md"
            resume_path.parent.mkdir(parents=True, exist_ok=True)
            resume_path.write_text("# 主简历\n\n完整事实库，不能删减。\n", encoding="utf-8")
            (base_dir / "config.yaml").write_text(
                yaml.dump({"profile": {"resume_path": str(resume_path)}}, allow_unicode=True),
                encoding="utf-8",
            )
            server.set_base_dir(base_dir)

            # Act
            status, _, body = self._request("/api/resume", method="DELETE")
            config = yaml.safe_load((base_dir / "config.yaml").read_text(encoding="utf-8"))

            # Assert
            self.assertTrue(status.startswith("200"), body)
            self.assertEqual(json.loads(body), {"success": True})
            self.assertTrue(resume_path.exists())
            self.assertEqual(config["profile"]["resume_path"], "")

    def test_web_api_resume_upload_preserves_chinese_markdown_filename(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            (base_dir / "config.yaml").write_text("{}\n", encoding="utf-8")
            server.set_base_dir(base_dir)
            content = "# 张三\n\n产品经理\n".encode("utf-8")

            # Act
            status, _, body = self._upload_resume("张三的中文简历.md", content, "text/markdown")
            payload = json.loads(body)
            stored_path = Path(payload["path"])
            config = yaml.safe_load((base_dir / "config.yaml").read_text(encoding="utf-8"))

            # Assert
            self.assertTrue(status.startswith("200"), body)
            self.assertEqual(payload["filename"], "张三的中文简历.md")
            self.assertEqual(stored_path.read_bytes(), content)
            self.assertEqual(config["profile"]["resume_path"], str(stored_path))

    def test_web_api_resume_upload_converts_docx_to_markdown(self):
        # Arrange
        document_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body>
            <w:p>
              <w:pPr><w:pStyle w:val="Title"/></w:pPr>
              <w:r><w:t>李雷</w:t></w:r>
            </w:p>
            <w:p>
              <w:pPr><w:numPr><w:ilvl w:val="0"/></w:numPr></w:pPr>
              <w:r><w:t>5 年产品经验</w:t></w:r>
            </w:p>
          </w:body>
        </w:document>"""
        docx_buffer = io.BytesIO()
        with ZipFile(docx_buffer, "w") as archive:
            archive.writestr("word/document.xml", document_xml)

        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            (base_dir / "config.yaml").write_text("{}\n", encoding="utf-8")
            server.set_base_dir(base_dir)

            # Act
            status, _, body = self._upload_resume(
                "李雷简历.docx",
                docx_buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
            payload = json.loads(body)
            stored_path = Path(payload["path"])
            stored_content = stored_path.read_text(encoding="utf-8")

            # Assert
            self.assertTrue(status.startswith("200"), body)
            self.assertEqual(payload["filename"], "李雷简历.md")
            self.assertEqual(stored_path.suffix, ".md")
            self.assertIn("# 李雷", stored_content)
            self.assertIn("- 5 年产品经验", stored_content)

    def test_web_api_resume_upload_extracts_text_layer_from_pdf(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        contents = DecodedStreamObject()
        contents.set_data(b"BT /F1 12 Tf 72 720 Td (Jane Resume - Product Manager) Tj ET")
        page[NameObject("/Contents")] = contents
        pdf = io.BytesIO()
        writer.write(pdf)

        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            (base_dir / "config.yaml").write_text("{}\n", encoding="utf-8")
            server.set_base_dir(base_dir)

            status, _, body = self._upload_resume("resume.pdf", pdf.getvalue(), "application/pdf")
            payload = json.loads(body)
            stored_path = Path(payload["path"])
            stored_text = stored_path.read_text(encoding="utf-8")

        self.assertTrue(status.startswith("200"), body)
        self.assertEqual(payload["filename"], "resume.md")
        self.assertIn("Jane Resume - Product Manager", stored_text)

    def test_web_api_resume_upload_rejects_encrypted_pdf(self):
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        writer.encrypt("secret")
        pdf = io.BytesIO()
        writer.write(pdf)

        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            (base_dir / "config.yaml").write_text("{}\n", encoding="utf-8")
            server.set_base_dir(base_dir)
            status, _, body = self._upload_resume("encrypted.pdf", pdf.getvalue(), "application/pdf")

        self.assertTrue(status.startswith("400"), body)
        self.assertEqual(json.loads(body), {"error": "PDF 已加密，请上传未加密的简历"})

    def test_web_api_resume_upload_rejects_damaged_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            (base_dir / "config.yaml").write_text("{}\n", encoding="utf-8")
            server.set_base_dir(base_dir)
            status, _, body = self._upload_resume("damaged.pdf", b"%PDF-1.7\nbroken", "application/pdf")

        self.assertTrue(status.startswith("400"), body)
        self.assertEqual(json.loads(body), {"error": "PDF 文件无效或已损坏"})

    def test_web_api_resume_upload_rejects_scanned_pdf_without_text_layer(self):
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        pdf = io.BytesIO()
        writer.write(pdf)

        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            (base_dir / "config.yaml").write_text("{}\n", encoding="utf-8")
            server.set_base_dir(base_dir)
            status, _, body = self._upload_resume("scanned.pdf", pdf.getvalue(), "application/pdf")

        self.assertTrue(status.startswith("400"), body)
        self.assertIn("扫描版或无文字层", json.loads(body)["error"])

    def test_web_api_resume_upload_rejects_legacy_doc_format(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            (base_dir / "config.yaml").write_text("{}\n", encoding="utf-8")
            server.set_base_dir(base_dir)

            # Act
            status, _, body = self._upload_resume("旧版简历.doc", b"not-a-word-file", "application/msword")

            # Assert
            self.assertTrue(status.startswith("400"), body)
            self.assertEqual(json.loads(body), {"error": "仅支持 .md、.docx 或 .pdf 格式"})

    def test_web_api_history_dismiss_reply_adds_dismissed_history_without_rejecting_job(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("reply-dismiss"))
                update_job_status(db, "reply-dismiss", "sent")
                add_history(db, "reply-dismiss", "reply_pending", "AI建议回复")
                history_id = db.execute(
                    "SELECT id FROM history WHERE job_id = ? AND action = ?",
                    ("reply-dismiss", "reply_pending"),
                ).fetchone()["id"]
            finally:
                db.close()
            server.set_base_dir(base_dir)

            body = b"{}"
            status_headers = {}

            def start_response(status, headers, exc_info=None):
                status_headers["status"] = status
                status_headers["headers"] = dict(headers)

            environ = {
                "REQUEST_METHOD": "POST",
                "PATH_INFO": f"/api/history/{history_id}/dismiss",
                "QUERY_STRING": "",
                "CONTENT_LENGTH": str(len(body)),
                "CONTENT_TYPE": "application/json",
                "SERVER_NAME": "127.0.0.1",
                "SERVER_PORT": "8686",
                "wsgi.version": (1, 0),
                "wsgi.url_scheme": "http",
                "wsgi.input": io.BytesIO(body),
                "wsgi.errors": io.StringIO(),
                "wsgi.multithread": False,
                "wsgi.multiprocess": False,
                "wsgi.run_once": False,
            }

            # Act
            response_body = b"".join(
                chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
                for chunk in server.app(environ, start_response)
            ).decode("utf-8")

            verify_db = get_db(base_dir / "data" / "openjob.db")
            try:
                job_status = verify_db.execute(
                    "SELECT status FROM jobs WHERE id = ?", ("reply-dismiss",)
                ).fetchone()["status"]
                history_actions = [
                    dict(row)
                    for row in verify_db.execute(
                        "SELECT job_id, action, detail FROM history ORDER BY id"
                    ).fetchall()
                ]
            finally:
                verify_db.close()

        # Assert
        self.assertTrue(status_headers["status"].startswith("200"), response_body)
        self.assertEqual(json.loads(response_body), {"success": True})
        self.assertEqual(job_status, "sent")
        self.assertEqual(history_actions[0], {"job_id": "reply-dismiss", "action": "reply_pending", "detail": "AI建议回复"})
        self.assertEqual(history_actions[1]["job_id"], "reply-dismiss")
        self.assertEqual(history_actions[1]["action"], "reply_dismissed")
        self.assertIn("Web Dashboard 放弃回复建议", history_actions[1]["detail"])

    def test_web_api_history_reply_records_resolution_history(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("reply-confirm"))
                update_job_status(db, "reply-confirm", "sent")
                add_history(db, "reply-confirm", "reply_pending", "AI建议回复")
                history_id = db.execute(
                    "SELECT id FROM history WHERE job_id = ? AND action = ?",
                    ("reply-confirm", "reply_pending"),
                ).fetchone()["id"]
            finally:
                db.close()
            server.set_base_dir(base_dir)

            body = json.dumps({"message": "已手动回复 HR"}).encode("utf-8")
            status_headers = {}

            def start_response(status, headers, exc_info=None):
                status_headers["status"] = status
                status_headers["headers"] = dict(headers)

            environ = {
                "REQUEST_METHOD": "POST",
                "PATH_INFO": f"/api/history/{history_id}/reply",
                "QUERY_STRING": "",
                "CONTENT_LENGTH": str(len(body)),
                "CONTENT_TYPE": "application/json",
                "SERVER_NAME": "127.0.0.1",
                "SERVER_PORT": "8686",
                "wsgi.version": (1, 0),
                "wsgi.url_scheme": "http",
                "wsgi.input": io.BytesIO(body),
                "wsgi.errors": io.StringIO(),
                "wsgi.multithread": False,
                "wsgi.multiprocess": False,
                "wsgi.run_once": False,
            }

            # Act
            response_body = b"".join(
                chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
                for chunk in server.app(environ, start_response)
            ).decode("utf-8")

            verify_db = get_db(base_dir / "data" / "openjob.db")
            try:
                history_actions = [
                    dict(row)
                    for row in verify_db.execute(
                        "SELECT job_id, action, detail FROM history ORDER BY id"
                    ).fetchall()
                ]
                job_status = verify_db.execute(
                    "SELECT status FROM jobs WHERE id = ?", ("reply-confirm",)
                ).fetchone()["status"]
            finally:
                verify_db.close()

        # Assert
        self.assertTrue(status_headers["status"].startswith("200"), response_body)
        self.assertEqual(json.loads(response_body)["success"], True)
        self.assertEqual(job_status, "replied")
        self.assertEqual(history_actions[0], {"job_id": "reply-confirm", "action": "reply_pending", "detail": "AI建议回复"})
        self.assertEqual(history_actions[1]["job_id"], "reply-confirm")
        self.assertEqual(history_actions[1]["action"], "replied")
        self.assertIn("已手动回复 HR", history_actions[1]["detail"])

    def test_web_api_unresolved_count_includes_resume_failures_and_excludes_resolved_rows(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("reply-open"))
                insert_job(db, _job("reply-closed"))
                insert_job(db, _job("resume-failed-open"))
                insert_job(db, _job("resume-failed-resolved"))
                add_history(db, "reply-open", "reply_pending", "AI建议回复")
                add_history(db, "reply-closed", "reply_pending", "AI建议回复")
                add_history(db, "reply-closed", "reply_dismissed", "Web Dashboard 放弃回复建议")
                add_history(db, "resume-failed-open", "resume_failed", "定制简历生成失败")
                add_history(db, "resume-failed-resolved", "resume_failed", "定制简历生成失败")
                add_history(db, "resume-failed-resolved", "needs_resume", "后来已成功生成")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            # Act
            status, _, body = self._request("/api/history/unresolved-replies/count")

        # Assert
        self.assertTrue(status.startswith("200"), body)
        self.assertEqual(json.loads(body), {"count": 2})

    def test_web_api_history_can_include_unresolved_resume_failures_outside_recent_limit(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("resume-failed-open"))
                insert_job(db, _job("resume-failed-resolved"))
                insert_job(db, _job("recent-job"))
                add_history(db, "resume-failed-open", "resume_failed", "仍需处理")
                add_history(db, "resume-failed-resolved", "resume_failed", "旧失败")
                add_history(db, "resume-failed-resolved", "resume_sent", "后来已成功")
                add_history(db, "recent-job", "sent", "最近记录")
            finally:
                db.close()
            server.set_base_dir(base_dir)

            # Act
            status, _, body = self._request("/api/history?limit=1&include_unresolved=1")

        # Assert
        self.assertTrue(status.startswith("200"), body)
        payload = json.loads(body)
        self.assertEqual(
            {(item["job_id"], item["action"]) for item in payload},
            {("recent-job", "sent"), ("resume-failed-open", "resume_failed")},
        )

    def test_web_api_history_exposes_structured_failure_reason_and_resolution_state(self):
        # Arrange
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            db = get_db(base_dir / "data" / "openjob.db")
            try:
                insert_job(db, _job("resume-failed-detail"))
                add_history(
                    db,
                    "resume-failed-detail",
                    "resume_failed",
                    json.dumps(
                        {
                            "schema": "resume_failed.v2",
                            "hr_question": "请发一份简历。",
                            "ai_reply": "",
                            "system_reason": "事实完整性校验失败：新增了 50%",
                            "conversation_tail": [],
                        },
                        ensure_ascii=False,
                    ),
                )
            finally:
                db.close()
            server.set_base_dir(base_dir)

            # Act
            status, _, body = self._request("/api/history?limit=10&include_unresolved=1")
            unresolved_item = json.loads(body)[0]

            db = get_db(base_dir / "data" / "openjob.db")
            try:
                db.execute(
                    "UPDATE jobs SET resume_path = ? WHERE id = ?",
                    ("/tmp/generated.md", "resume-failed-detail"),
                )
                db.commit()
            finally:
                db.close()
            _, _, resolved_body = self._request("/api/history?limit=10&include_unresolved=1")
            resolved_item = json.loads(resolved_body)[0]

        # Assert
        self.assertTrue(status.startswith("200"), body)
        self.assertEqual(unresolved_item["detail_payload"]["hr_question"], "请发一份简历。")
        self.assertEqual(
            unresolved_item["detail_payload"]["system_reason"],
            "事实完整性校验失败：新增了 50%",
        )
        self.assertFalse(unresolved_item["resolved"])
        self.assertTrue(resolved_item["resolved"])
        self.assertEqual(resolved_item["resume_path"], "/tmp/generated.md")

    def test_full_task_receives_global_boss_collection_options(self):
        config = {
            "search": {"keywords": ["旧关键词"], "cities": ["北京"]},
            "profile": {"target_cities": ["北京"]},
            "collection": {"default_order": ["boss"]},
            "platforms": {
                "boss": {"enabled": True, "search": {"keywords": ["全局关键词"], "cities": ["上海"], "max_pages": 2, "sort": "newest", "target_count": 4}},
                "zhilian": {"enabled": False, "search": {}},
            },
        }
        with patch.object(server, "load_config", return_value=config), patch.object(server, "_preflight_messages", return_value=[]), patch.object(
            server, "_write_config"
        ), patch.object(server.task_runner, "start", return_value={"id": "full-global-config"}) as start:
            status, _, body = self._request("/api/workbench/task", method="POST", json_body={"mode": "full"})

        self.assertTrue(status.startswith("200"), body)
        task_config = start.call_args.args[1]
        self.assertEqual(task_config["_collection_options"]["platforms"]["boss"]["keywords"], ["全局关键词"])
        self.assertEqual(task_config["_collection_options"]["platforms"]["boss"]["cities"], ["上海"])
        self.assertNotIn("target_count", task_config["_collection_options"]["platforms"]["boss"])
        self.assertTrue(task_config["_collection_options"]["auto_score"])

    def test_full_task_rejects_collection_only_platform_from_saved_config(self):
        config = {
            "search": {"keywords": ["人力"], "cities": ["深圳"]},
            "profile": {"resume_path": "C:/resume.md"},
            "ai": {"api_key": "test-key"},
            "collection": {"default_order": ["boss", "zhilian"]},
            "platforms": {
                "boss": {"enabled": True, "search": {"keywords": ["人力"], "cities": ["深圳"]}},
                "zhilian": {"enabled": True, "search": {"keywords": ["人力"], "cities": ["深圳"]}},
            },
        }
        with patch.object(server, "load_config", return_value=config), patch.object(server, "_preflight_messages", return_value=[]), patch.object(
            server.task_runner, "start", return_value={"id": "full-with-zhilian"}
        ) as start:
            status, _, body = self._request("/api/workbench/task", method="POST", json_body={"mode": "full"})

        self.assertTrue(status.startswith("400"), body)
        self.assertEqual(json.loads(body)["collection_only_platforms"], ["zhilian"])
        start.assert_not_called()

    def test_full_task_rejects_collection_only_platform_from_dialog(self):
        config = {
            "profile": {"resume_path": "C:/resume.md"},
            "ai": {"api_key": "test-key"},
            "collection": {"default_order": ["boss"]},
            "platforms": {
                "boss": {"enabled": True, "search": {}},
                "zhilian": {"enabled": False, "search": {}},
            },
        }
        options = {
            "platform_order": ["zhilian"],
            "auto_score": False,
            "platforms": {
                "zhilian": {
                    "keywords": ["人力"],
                    "cities": ["深圳"],
                    "city_codes": {"深圳": "765"},
                    "max_pages": 3,
                    "sort": "default",
                    "target_count": 3,
                },
            },
        }
        with patch.object(server, "load_config", return_value=config), patch.object(server, "_preflight_messages", return_value=[]), patch.object(
            server, "_write_config"
        ) as write_config, patch.object(server.task_runner, "start", return_value={"id": "full-dialog-options"}) as start:
            status, _, body = self._request(
                "/api/workbench/task",
                method="POST",
                json_body={"mode": "full", "options": options},
            )

        self.assertTrue(status.startswith("400"), body)
        self.assertEqual(json.loads(body)["collection_only_platforms"], ["zhilian"])
        start.assert_not_called()
        write_config.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class MaterialPatchAuditTests(unittest.TestCase):
    """PATCH material_ids 必须是本版本选中素材子集（防伪造素材引用）。"""

    def setUp(self):
        import tempfile

        self.original_base_dir = server.BASE_DIR
        self._tmp = tempfile.TemporaryDirectory()
        server.set_base_dir(self._tmp.name)
        self.data_dir = Path(self._tmp.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "openjob.db"
        self._engine = None

        from openjob.db import _init_tables, get_db, insert_job

        conn = get_db(self.db_path)
        try:
            _init_tables(conn)
            conn.commit()
            conn.execute(
                "INSERT INTO resumes (id, job_id, version, status, base_md, content_md, material_library_sha256, material_selection_json)"
                " VALUES (?, ?, 1, 'review', ?, ?, ?, ?)",
                (
                    "resume-mat", "job-mat",
                    "三年新媒体运营经验，熟悉数据驱动增长。",
                    "三年新媒体运营经验，熟悉数据驱动增长。",
                    "sha-abc123",
                    json.dumps([{"id": "m1", "type": "project", "title": "增长看板", "description": "SQL 看板"}], ensure_ascii=False),
                ),
            )
            insert_job(conn, {
                "id": "job-mat", "title": "运营", "company": "示例", "salary": "", "city": "",
                "experience": "", "education": "", "jd": "", "hr_name": "", "hr_title": "",
                "hr_active": "", "company_size": "", "company_industry": "", "url": "",
            })
            conn.commit()
        finally:
            conn.close()
        self.original_data_dir = server.DATA_DIR
        server.DATA_DIR = self.data_dir

    def tearDown(self):
        server.DATA_DIR = self.original_data_dir
        server.set_base_dir(self.original_base_dir)
        self._tmp.cleanup()

    def _request_json(self, path, method="GET", json_body=None):
        status_headers = {}

        def start_response(status, headers, exc_info=None):
            status_headers["status"] = status
            status_headers["headers"] = dict(headers)

        request_body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": "",
            "SERVER_NAME": "127.0.0.1",
            "SERVER_PORT": "8686",
            "wsgi.version": (1, 0),
            "wsgi.url_scheme": "http",
            "wsgi.input": io.BytesIO(request_body),
            "wsgi.errors": io.StringIO(),
            "wsgi.multithread": False,
            "wsgi.multiprocess": False,
            "wsgi.run_once": False,
        }
        if json_body is not None:
            environ["CONTENT_LENGTH"] = str(len(request_body))
            environ["CONTENT_TYPE"] = "application/json"
        response_iter = server.app(environ, start_response)
        body = b"".join(response_iter)
        close = getattr(response_iter, "close", None)
        if close:
            close()
        return status_headers["status"], body

    def test_patch_rejects_material_id_outside_selection(self):
        status, body = self._request_json(
            "/api/resume/version/resume-mat",
            method="PATCH",
            json_body={"diff": [{
                "section": "个人优势",
                "before": "三年新媒体运营经验，熟悉数据驱动增长。",
                "after": "改写内容引用了未审计素材 m2。",
                "reason": "r",
                "risk": "",
                "adopted": True,
                "material_ids": ["m2"],
            }]},
        )
        self.assertIn("400", status)
        self.assertIn("本版本选中素材", body.decode("utf-8"))

    def test_patch_accepts_audited_material_id(self):
        status, body = self._request_json(
            "/api/resume/version/resume-mat",
            method="PATCH",
            json_body={"diff": [{
                "section": "个人优势",
                    "before": "三年新媒体运营经验，熟悉数据驱动增长。",
                    "after": "三年新媒体运营经验，数据看板驱动增长。",
                "reason": "r",
                "risk": "",
                "adopted": True,
                "material_ids": ["m1"],
            }]},
        )
        self.assertIn("200", status)
        from openjob.db import get_db

        conn = get_db(server.DATA_DIR / "openjob.db")
        try:
            diff = json.loads(conn.execute(
                "SELECT diff_json FROM resumes WHERE id = 'resume-mat'"
            ).fetchone()[0])
        finally:
            conn.close()
        self.assertEqual(diff[0]["material_ids"], ["m1"])

    def test_patch_legacy_version_only_allows_empty_material_ids(self):
        from pathlib import Path as P

        from openjob.db import get_db, insert_job

        legacy_db = P(self._tmp.name) / "legacy" / "openjob.db"
        legacy_db.parent.mkdir(parents=True, exist_ok=True)
        conn = get_db(legacy_db)
        try:
            conn.execute(
                "INSERT INTO resumes (id, job_id, version, status, base_md, content_md)"
                " VALUES ('resume-legacy', 'job-legacy', 1, 'review', ?, ?)",
                ("三年新媒体运营经验。", "三年新媒体运营经验。"),
            )
            insert_job(conn, {
                "id": "job-legacy", "title": "运营", "company": "示例", "salary": "", "city": "",
                "experience": "", "education": "", "jd": "", "hr_name": "", "hr_title": "",
                "hr_active": "", "company_size": "", "company_industry": "", "url": "",
            })
            conn.commit()
        finally:
            conn.close()

        original_data_dir = server.DATA_DIR
        server.DATA_DIR = legacy_db.parent
        try:
            status, body = self._request_json(
                "/api/resume/version/resume-legacy",
                method="PATCH",
                json_body={"diff": [{
                    "section": "个人优势",
                    "before": "三年新媒体运营经验。",
                    "after": "改写并引用 m1。",
                    "reason": "r",
                    "risk": "",
                    "adopted": True,
                    "material_ids": ["m1"],
                }]},
            )
        finally:
            server.DATA_DIR = original_data_dir
        self.assertIn("400", status)
        self.assertIn("本版本选中素材", body.decode("utf-8"))


class MaterialsApiTests(unittest.TestCase):
    """素材库 API：上传/替换/预览/模板/删除 + 损坏文件保护。"""

    ALL_HEADERS = [
        "id", "type", "title", "organization", "role", "start_date", "end_date",
        "description", "achievements", "skills", "keywords", "target_directions",
        "source", "resume_allowed", "priority", "notes",
    ]

    def setUp(self):
        self.original_base_dir = server.BASE_DIR
        self._tmp = tempfile.TemporaryDirectory()
        server.set_base_dir(self._tmp.name)

    def tearDown(self):
        server.set_base_dir(self.original_base_dir)
        self._tmp.cleanup()

    def _request(self, path, method="GET", body=None, content_type=None):
        if "?" in path:
            path, query = path.split("?", 1)
        else:
            query = ""
        status_headers = {}

        def start_response(status, headers, exc_info=None):
            status_headers["status"] = status
            status_headers["headers"] = dict(headers)

        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "SERVER_NAME": "127.0.0.1",
            "SERVER_PORT": "8686",
            "wsgi.version": (1, 0),
            "wsgi.url_scheme": "http",
            "wsgi.input": io.BytesIO(body or b""),
            "wsgi.errors": io.StringIO(),
            "wsgi.multithread": False,
            "wsgi.multiprocess": False,
            "wsgi.run_once": False,
        }
        if body is not None:
            environ["CONTENT_LENGTH"] = str(len(body))
        if content_type:
            environ["CONTENT_TYPE"] = content_type
        response_iter = server.app(environ, start_response)
        payload = b"".join(response_iter)
        close = getattr(response_iter, "close", None)
        if close:
            close()
        return status_headers["status"], payload

    def _json(self, status_payload_pair):
        status, body = status_payload_pair
        try:
            return status, json.loads(body)
        except (json.JSONDecodeError, TypeError):
            return status, body

    def _build_xlsx(self, rows, headers=None):
        from openpyxl import Workbook

        headers = headers or self.ALL_HEADERS
        wb = Workbook()
        ws = wb.active
        ws.title = "素材库"
        ws.append(headers)
        for row in rows:
            ws.append([row.get(h, "") for h in headers])
        buf = BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _upload_xlsx(self, content, filename="materials.xlsx"):
        boundary = "----OpenJobMaterials"
        crlf = "\r\n"
        disposition = (
            f"--{boundary}{crlf}"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"{crlf}'
            f"Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet{crlf}{crlf}"
        )
        body = disposition.encode("utf-8") + content + (crlf + f"--{boundary}--" + crlf).encode("utf-8")
        return self._request(
            "/api/resume/materials/upload",
            method="POST",
            body=body,
            content_type=f"multipart/form-data; boundary={boundary}",
        )

    def test_materials_upload_status_preview_and_replace(self):
        content = self._build_xlsx([
            {"id": "m1", "type": "award", "title": "一等奖", "description": "市级调研作品", "resume_allowed": "是"},
            {"id": "m2", "type": "experience", "title": "运营实习", "description": "公众号运营", "resume_allowed": "是"},
        ])
        status, data = self._json(self._upload_xlsx(content))
        self.assertEqual(status, "200 OK")
        self.assertTrue(data["success"])
        self.assertEqual(data["count"], 2)

        status, payload = self._json(self._request("/api/resume/materials/status"))
        self.assertTrue(payload["valid"])
        self.assertEqual(payload["count"], 2)
        self.assertTrue(payload["sha256"])

        status, payload = self._json(self._request("/api/resume/materials?type=award&q=" + quote("一等奖")))
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["items"][0]["id"], "m1")
        self.assertNotIn("source", payload["items"][0])
        self.assertNotIn("notes", payload["items"][0])

        new_content = self._build_xlsx([
            {"id": "n1", "type": "project", "title": "新项目", "description": "新描述", "resume_allowed": "是"},
        ])
        status, data = self._json(self._upload_xlsx(new_content))
        self.assertEqual(data["count"], 1)
        status, payload = self._json(self._request("/api/resume/materials/status"))
        self.assertEqual(payload["count"], 1)
        self.assertNotIn("m1", json.dumps(payload))

    def test_materials_upload_rejects_bad_workbook_without_replacing_existing_file(self):
        good = self._build_xlsx([
            {"id": "m1", "type": "award", "title": "一等奖", "description": "市级", "resume_allowed": "是"},
        ])
        status, data = self._json(self._upload_xlsx(good))
        self.assertTrue(data["success"])
        _, payload = self._json(self._request("/api/resume/materials/status"))
        first_hash = payload["sha256"]

        bad = self._build_xlsx([], headers=["id", "title"])
        status, body = self._request(
            "/api/resume/materials/upload",
            method="POST",
            body=None,
        )
        # 用坏文件重传（复用上传 helper 的 multipart 构造，仅替换内容）
        boundary = "----OpenJobMaterials"
        crlf = "\r\n"
        disposition = (
            f"--{boundary}{crlf}"
            f'Content-Disposition: form-data; name="file"; filename="bad.xlsx"{crlf}'
            f"Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet{crlf}{crlf}"
        )
        multipart = disposition.encode("utf-8") + bad + (crlf + f"--{boundary}--" + crlf).encode("utf-8")
        status, body = self._request(
            "/api/resume/materials/upload",
            method="POST",
            body=multipart,
            content_type=f"multipart/form-data; boundary={boundary}",
        )
        self.assertIn("400", status)
        self.assertIn("缺少必需列", body.decode("utf-8"))

        status, payload = self._json(self._request("/api/resume/materials/status"))
        self.assertTrue(payload["valid"])
        self.assertEqual(payload["sha256"], first_hash)

    def test_materials_template_and_delete(self):
        from openpyxl import load_workbook

        status, body = self._request("/api/resume/materials/template")
        self.assertEqual(status, "200 OK")
        self.assertTrue(body.startswith(b"PK"))
        self.assertIn("素材库", load_workbook(BytesIO(body)).sheetnames)

        good = self._build_xlsx([
            {"id": "m1", "type": "award", "title": "一等奖", "description": "市级", "resume_allowed": "是"},
        ])
        self._upload_xlsx(good)
        status, payload = self._json(self._request("/api/resume/materials", method="DELETE"))
        self.assertTrue(payload["success"])
        status, payload = self._json(self._request("/api/resume/materials/status"))
        self.assertFalse(payload["valid"])
        self.assertEqual(payload["count"], 0)


class MaterialImportFlowTests(unittest.TestCase):
    """智能导入 API：analyze → confirm 全流程 + hash/越界防护。"""

    ALL_HEADERS = [
        "id", "type", "title", "organization", "role", "start_date", "end_date",
        "description", "achievements", "skills", "keywords", "target_directions",
        "source", "resume_allowed", "priority", "notes",
    ]

    def setUp(self):
        self.original_base_dir = server.BASE_DIR
        self._tmp = tempfile.TemporaryDirectory()
        server.set_base_dir(self._tmp.name)

    def tearDown(self):
        server.set_base_dir(self.original_base_dir)
        self._tmp.cleanup()

    def _request(self, path, method="GET", json_body=None, body=None, content_type=None):
        status_headers = {}

        def start_response(status, headers, exc_info=None):
            status_headers["status"] = status
            status_headers["headers"] = dict(headers)

        request_body = json.dumps(json_body).encode("utf-8") if json_body is not None else (body or b"")
        path_info, _, query = (path.partition("?"))
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path_info,
            "QUERY_STRING": query,
            "SERVER_NAME": "127.0.0.1",
            "SERVER_PORT": "8686",
            "wsgi.version": (1, 0),
            "wsgi.url_scheme": "http",
            "wsgi.input": io.BytesIO(request_body),
            "wsgi.errors": io.StringIO(),
            "wsgi.multithread": False,
            "wsgi.multiprocess": False,
            "wsgi.run_once": False,
            "CONTENT_LENGTH": str(len(request_body)),
        }
        if json_body is not None:
            environ["CONTENT_TYPE"] = "application/json"
        elif content_type:
            environ["CONTENT_TYPE"] = content_type
        response_iter = server.app(environ, start_response)
        payload = b"".join(response_iter)
        close = getattr(response_iter, "close", None)
        if close:
            close()
        try:
            return status_headers["status"], json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return status_headers["status"], payload

    def _nonstandard_xlsx(self):
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.create_sheet("项目经历")
        ws.append(["项目名称", "项目内容", "成果"])
        ws.append(["电商分析框架", "SQL 与 Python 驱动增长分析", "GitHub 开源"])
        buf = BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _multipart(self, content, filename="wode-jingli.xlsx"):
        boundary = "----OJImport"
        parts = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n"
        ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
        return parts, f"multipart/form-data; boundary={boundary}"

    def test_analyze_nonstandard_chinese_workbook(self):
        content = self._nonstandard_xlsx()
        parts, ctype = self._multipart(content)
        status, data = self._request("/api/resume/materials/analyze", method="POST", body=parts, content_type=ctype)
        self.assertIn("200", status)
        self.assertTrue(data["success"])
        self.assertTrue(data["requires_confirmation"])
        sheet = next(s for s in data["sheets"] if s["name"] == "项目经历")
        self.assertEqual(sheet["row_count"], 1)
        self.assertEqual(sheet["inferred_type"], "project")
        targets = {m["source_column"]: m["target_field"] for m in sheet["mapping"]}
        self.assertEqual(targets["项目名称"], "title")
        self.assertEqual(targets["项目内容"], "description")

    def test_confirm_imports_and_replaces_library(self):
        content = self._nonstandard_xlsx()
        parts, ctype = self._multipart(content)
        status, data = self._request("/api/resume/materials/analyze", method="POST", body=parts, content_type=ctype)
        sheet = next(s for s in data["sheets"] if s["name"] == "项目经历")

        confirm = {
            "import_id": data["import_id"],
            "source_sha256": data["source_sha256"],
            "sheets": [{
                "name": "项目经历",
                "include": True,
                "header_row": sheet["header_row"],
                "field_mapping": {
                    "项目名称": "title",
                    "项目内容": "description",
                    "成果": "achievements",
                },
                "type_override": "project",
                "excluded_rows": [],
            }],
            "defaults": {"resume_allowed": True, "priority": 3},
        }
        status, data = self._request("/api/resume/materials/confirm", method="POST", json_body=confirm)
        self.assertIn("200", status)
        self.assertTrue(data["success"])
        self.assertEqual(data["count"], 1)

        status, payload = self._request("/api/resume/materials")
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["items"][0]["title"], "电商分析框架")
        self.assertNotIn("source", payload["items"][0])

    def test_confirm_hash_mismatch_rejected(self):
        content = self._nonstandard_xlsx()
        parts, ctype = self._multipart(content)
        _, data = self._request("/api/resume/materials/analyze", method="POST", body=parts, content_type=ctype)
        confirm = {
            "import_id": data["import_id"],
            "source_sha256": "0" * 12,
            "sheets": data["sheets"],
            "defaults": {"resume_allowed": True, "priority": 3},
        }
        status, data = self._request("/api/resume/materials/confirm", method="POST", json_body=confirm)
        self.assertIn("400", status)
        self.assertIn("source_sha256", data["error"])

    def test_preview_and_confirm_require_a_complete_source_hash(self):
        content = self._nonstandard_xlsx()
        parts, ctype = self._multipart(content)
        _, analyzed = self._request("/api/resume/materials/analyze", method="POST", body=parts, content_type=ctype)
        sheet = next(s for s in analyzed["sheets"] if s["name"] == "项目经历")
        payload = {
            "import_id": analyzed["import_id"],
            "sheets": [],
            "defaults": {"resume_allowed": True, "priority": 3},
        }
        for bad_hash in (None, "", "0" * 63, "g" * 64):
            payload["source_sha256"] = bad_hash
            status, response = self._request("/api/resume/materials/confirm", method="POST", json_body=payload)
            self.assertIn("400", status)
            self.assertIn("source_sha256", response["error"])

        status, response = self._request("/api/resume/materials/preview", method="POST", json_body={
            "import_id": analyzed["import_id"], "source_sha256": "", "sheet": {
                "name": sheet["name"], "header_row": sheet["header_row"], "field_mapping": {},
                "type_override": None, "excluded_rows": [],
            },
        })
        self.assertIn("400", status)
        self.assertIn("source_sha256", response["error"])

    def test_confirm_rejects_replaced_staged_source_and_duplicate_sheet_config(self):
        content = self._nonstandard_xlsx()
        parts, ctype = self._multipart(content)
        _, analyzed = self._request("/api/resume/materials/analyze", method="POST", body=parts, content_type=ctype)
        sheet = next(s for s in analyzed["sheets"] if s["name"] == "项目经历")
        config = {
            "name": sheet["name"], "include": True, "header_row": sheet["header_row"],
            "field_mapping": {"项目名称": "title", "项目内容": "description"},
            "type_override": None, "excluded_rows": [],
        }
        payload = {"import_id": analyzed["import_id"], "source_sha256": analyzed["source_sha256"],
                   "sheets": [config, dict(config)], "defaults": {"resume_allowed": True, "priority": 3}}
        status, response = self._request("/api/resume/materials/confirm", method="POST", json_body=payload)
        self.assertIn("400", status)
        self.assertIn("重复", response["error"])

        staged = server.DATA_DIR / "resume_material_imports" / analyzed["import_id"] / "source.xlsx"
        staged.write_bytes(self._nonstandard_xlsx() + b"changed")
        payload["sheets"] = [config]
        status, response = self._request("/api/resume/materials/confirm", method="POST", json_body=payload)
        self.assertIn("400", status)
        self.assertIn("变化", response["error"])

    def test_cancel_removes_session(self):
        content = self._nonstandard_xlsx()
        parts, ctype = self._multipart(content)
        _, data = self._request("/api/resume/materials/analyze", method="POST", body=parts, content_type=ctype)
        import_id = data["import_id"]
        status, data = self._request(f"/api/resume/materials/import/{import_id}", method="DELETE")
        self.assertTrue(data["success"])
        # 确认时 session 已不存在
        confirm = {
            "import_id": import_id, "source_sha256": data.get("source_sha256", ""),
            "sheets": [], "defaults": {},
        }
        status, data = self._request("/api/resume/materials/confirm", method="POST", json_body=confirm)
        self.assertIn("404", status)

    def test_status_reports_import_in_progress(self):
        content = self._nonstandard_xlsx()
        parts, ctype = self._multipart(content)
        _, data = self._request("/api/resume/materials/analyze", method="POST", body=parts, content_type=ctype)
        status, payload = self._request("/api/resume/materials/status")
        self.assertTrue(payload["import_in_progress"])


class JobSourceLabelApiTests(unittest.TestCase):
    def setUp(self):
        self.original_base_dir = server.BASE_DIR

    def tearDown(self):
        server.set_base_dir(self.original_base_dir)

    def _request(self, path, method="GET", json_body=None):
        captured = {}

        def start_response(status, headers, exc_info=None):
            captured["status"] = status

        body_bytes = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
        environ = {
            "REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": "",
            "SERVER_NAME": "localhost", "SERVER_PORT": "8686", "SERVER_PROTOCOL": "HTTP/1.1",
            "CONTENT_LENGTH": str(len(body_bytes)),
            "CONTENT_TYPE": "application/json" if body_bytes else "",
            "wsgi.version": (1, 0), "wsgi.url_scheme": "http",
            "wsgi.input": io.BytesIO(body_bytes), "wsgi.errors": io.StringIO(),
            "wsgi.multithread": False, "wsgi.multiprocess": False, "wsgi.run_once": False,
        }
        chunks = server.app(environ, start_response)
        return captured["status"], {}, b"".join(chunks).decode("utf-8")

    def _seed(self, tmp):
        import yaml as _yaml

        base = Path(tmp)
        (base / "config.yaml").write_text(_yaml.dump({"profile": {}}, allow_unicode=True), encoding="utf-8")
        db = get_db(base / "data" / "openjob.db")
        insert_job(db, _job("src-1"))
        update_job_status(db, "src-1", "ready")
        update_job_score(db, "src-1", 80, "种子")
        add_history(db, "src-1", "approved", "来源徽标测试台账")
        from openjob.db import record_job_source_observation

        # 责任层唯一化后：search 与 recommendation 观察都由显式调用记录
        record_job_source_observation(
            db, job_id="src-1", source_platform="boss", source_channel="search",
            source_keyword="", source_city="Shanghai",
        )
        record_job_source_observation(
            db, job_id="src-1", source_platform="boss", source_channel="recommendation",
            source_keyword="", source_city="",
        )
        db.close()
        server.set_base_dir(base)

    def test_jobs_list_returns_source_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._seed(tmp)
            status, _, body = self._request("/api/jobs")
            payload = json.loads(body)
            self.assertTrue(status.startswith("200"), body)
            target = next(job for job in payload if job["id"] == "src-1")
            self.assertEqual(target["source_channels"], ["search", "recommendation"])
            self.assertEqual(target["source_labels"], ["搜索流", "推荐页"])
            # 入库自动记 search 观察 + 种子补推荐来源 = 两行
            self.assertEqual(len(target["source_observations"]), 2)
            self.assertEqual({o["channel"] for o in target["source_observations"]}, {"search", "recommendation"})

    def test_job_detail_returns_source_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._seed(tmp)
            status, _, body = self._request("/api/jobs/src-1")
            payload = json.loads(body)
            self.assertTrue(status.startswith("200"), body)
            self.assertEqual(payload["source_labels"], ["搜索流", "推荐页"])
            self.assertEqual(payload["source_channels"], ["search", "recommendation"])
            self.assertTrue(payload["history"])
