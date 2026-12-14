"""Tests for the one-click browser launcher."""

from __future__ import annotations

from pathlib import Path

from openjob.web import browser_launch


def test_launch_uses_dedicated_profile(monkeypatch, tmp_path: Path):
    calls: dict = {}
    monkeypatch.setattr(
        browser_launch,
        "find_browser_executable",
        lambda engine: (r"C:\Program Files\Google\Chrome\Application\chrome.exe", "chrome"),
    )
    responses = iter([None, {"Browser": "Chrome/126.0.0.0"}])
    monkeypatch.setattr(
        browser_launch,
        "debugger_info",
        lambda port=9222, timeout=0.8: next(responses),
    )

    def fake_popen(args, **kwargs):
        calls["args"] = args
        calls["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(browser_launch.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(browser_launch.time, "sleep", lambda _seconds: None)

    result = browser_launch.launch_browser("chrome", tmp_path)

    assert result["ok"] is True
    assert result["already_running"] is False
    assert any(arg.startswith("--remote-debugging-port=") for arg in calls["args"])
    assert any("browser-profiles" in arg for arg in calls["args"])
    assert str(tmp_path) in calls["args"][2]


def test_launch_refuses_wrong_engine_when_port_taken(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        browser_launch,
        "debugger_info",
        lambda port=9222, timeout=0.8: {"Browser": "Edg/126.0.0.0"},
    )
    result = browser_launch.launch_browser("chrome", tmp_path)
    assert result["ok"] is False
    assert "占用" in result["error"]


def test_launch_reports_missing_browser(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(browser_launch, "debugger_info", lambda port=9222, timeout=0.8: None)
    monkeypatch.setattr(browser_launch, "find_browser_executable", lambda engine: None)
    result = browser_launch.launch_browser("edge", tmp_path)
    assert result["ok"] is False
    assert "没有找到" in result["error"]
