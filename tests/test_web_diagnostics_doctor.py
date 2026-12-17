"""Web 端系统体检（/api/diagnostics/doctor）与脱敏诊断包导出测试。"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from openjob.web import server


class WebDoctorRoutesTests(unittest.TestCase):
    def setUp(self):
        self.original_base_dir = server.BASE_DIR

    def tearDown(self):
        server.set_base_dir(self.original_base_dir)

    def _call(self, path: str, method: str = "GET", json_body: dict | None = None):
        status_headers: dict = {}

        def start_response(status, headers, exc_info=None):
            status_headers["status"] = status
            status_headers["headers"] = dict(headers)

        raw = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": "",
            "SERVER_NAME": "127.0.0.1",
            "SERVER_PORT": "8686",
            "wsgi.version": (1, 0),
            "wsgi.url_scheme": "http",
            "wsgi.input": io.BytesIO(raw),
            "wsgi.errors": io.StringIO(),
            "wsgi.multithread": False,
            "wsgi.multiprocess": False,
            "wsgi.run_once": False,
        }
        if json_body is not None:
            environ["CONTENT_LENGTH"] = str(len(raw))
            environ["CONTENT_TYPE"] = "application/json"

        resp_iter = server.app(environ, start_response)
        try:
            payload = b"".join(
                chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
                for chunk in resp_iter
            )
        finally:
            close = getattr(resp_iter, "close", None)
            if close:
                close()
        return status_headers["status"], status_headers["headers"], payload

    def test_doctor_endpoint_returns_summary_and_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            server.set_base_dir(Path(tmp))
            fake_items = [
                {"item": "Chrome 调试连接", "status": "pass", "summary": "OK", "fix": ""},
                {"item": "备份新鲜度", "status": "warn", "summary": "偏旧", "fix": "备份一下"},
                {"item": "AI 配置", "status": "fail", "summary": "未配置", "fix": "填 Key"},
            ]
            with patch("openjob.diagnostics.run_doctor", return_value=fake_items):
                status, _headers, body = self._call("/api/diagnostics/doctor")

        self.assertTrue(status.startswith("200"))
        parsed = json.loads(body.decode("utf-8"))
        self.assertTrue(parsed["success"])
        data = parsed["data"]
        self.assertEqual(data["summary"], {"total": 3, "pass": 1, "warn": 1, "fail": 1})
        self.assertEqual(len(data["items"]), 3)

    def test_diagnostic_package_returns_zip_without_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "config.yaml").write_text(
                "ai:\n  provider: openai_compatible\n  api_key: sk-supersecret1234567890\n",
                encoding="utf-8",
            )
            server.set_base_dir(base)
            with patch("openjob.diagnostics.check_chrome", return_value={"item": "Chrome", "status": "pass", "summary": "OK", "fix": ""}):
                status, headers, body = self._call(
                    "/api/diagnostics/package",
                    method="POST",
                    json_body={"include_logs": False},
                )

        self.assertTrue(status.startswith("200"))
        self.assertEqual(headers.get("Content-Type"), "application/zip")
        self.assertIn("openjob-diagnostic-", headers.get("Content-Disposition", ""))
        with ZipFile(io.BytesIO(body)) as zf:
            names = zf.namelist()
            self.assertIn("doctor.json", names)
            doctor_text = zf.read("doctor.json").decode("utf-8")
            self.assertNotIn("sk-supersecret1234567890", doctor_text)
