"""Launch a dedicated Chrome/Edge window with CDP remote debugging enabled.

The workbench never starts a headless browser. This helper only opens a normal
browser window with the remote-debugging port, using an OpenJob-owned profile
directory so the user's daily browser session stays untouched.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

SUPPORTED_ENGINES = {"auto", "chrome", "edge"}
_ENGINE_LABELS = {"auto": "浏览器", "chrome": "Google Chrome", "edge": "Microsoft Edge"}

_CHROME_LINUX = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
_EDGE_LINUX = ("microsoft-edge", "microsoft-edge-stable")


def _windows_candidates(engine: str) -> list[Path]:
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    chrome_roots = [program_files, program_files_x86, local_app_data]
    edge_roots = [program_files_x86, program_files, local_app_data]
    candidates: list[Path] = []
    if engine in {"auto", "chrome"}:
        candidates.extend(Path(root) / "Google/Chrome/Application/chrome.exe" for root in chrome_roots if root)
    if engine in {"auto", "edge"}:
        candidates.extend(Path(root) / "Microsoft/Edge/Application/msedge.exe" for root in edge_roots if root)
    return candidates


def _mac_candidates(engine: str) -> list[Path]:
    candidates: list[Path] = []
    if engine in {"auto", "chrome"}:
        candidates.append(Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
    if engine in {"auto", "edge"}:
        candidates.append(Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"))
    return candidates


def _which_candidates(engine: str) -> list[str]:
    names: tuple[str, ...] = ()
    if engine in {"auto", "chrome"}:
        names += _CHROME_LINUX
    if engine in {"auto", "edge"}:
        names += _EDGE_LINUX
    found: list[str] = []
    for name in names:
        resolved = shutil.which(name)
        if resolved:
            found.append(resolved)
    return found


def find_browser_executable(engine: str) -> tuple[str, str] | None:
    """Return ``(executable_path, engine_kind)`` for the requested engine."""
    engine = (engine or "auto").strip().lower()
    if engine not in SUPPORTED_ENGINES:
        raise ValueError("浏览器只支持 auto、chrome 或 edge。")
    if sys.platform == "win32":
        candidates = [str(path) for path in _windows_candidates(engine)]
    elif sys.platform == "darwin":
        candidates = [str(path) for path in _mac_candidates(engine)]
    else:
        candidates = _which_candidates(engine)
    for candidate in candidates:
        if Path(candidate).is_file():
            exe_name = Path(candidate).name.lower()
            kind = "edge" if ("msedge" in exe_name or "edge" in exe_name) else "chrome"
            return candidate, kind
    return None


def debugger_info(port: int = 9222, timeout: float = 0.8) -> dict | None:
    """Return the CDP ``/json/version`` payload when a browser is already listening."""
    try:
        with urlopen(f"http://127.0.0.1:{port}/json/version", timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
        return payload if isinstance(payload, dict) else None
    except Exception:
        return None


def launch_browser(engine: str, data_dir: Path, port: int = 9222) -> dict:
    """Launch a dedicated browser window and wait for its debugging port.

    The returned dict always contains ``ok`` and ``engine``. When a browser is
    already listening on the port, it reports ``already_running`` instead of
    starting a second instance (the profile would conflict).
    """
    engine = (engine or "auto").strip().lower()
    if engine not in SUPPORTED_ENGINES:
        raise ValueError("浏览器只支持 auto、chrome 或 edge。")

    existing = debugger_info(port)
    if existing:
        existing_name = str(existing.get("Browser") or "")
        lower_name = existing_name.lower()
        if "edge" in lower_name or lower_name.startswith("edg/"):
            existing_kind = "edge"
        elif "chromium" in lower_name or lower_name.startswith("chromium/"):
            existing_kind = "chromium"
        elif "chrome" in lower_name or lower_name.startswith("chrome/"):
            existing_kind = "chrome"
        else:
            existing_kind = "unknown"
        if (engine != "auto" and engine != existing_kind) or existing_kind not in {"chrome", "edge"}:
            return {
                "ok": False,
                "engine": engine,
                "error": f"{port} 端口已被 {existing_name or '其他浏览器'} 占用；请先关闭它，再启动 {_ENGINE_LABELS[engine]}。",
            }
        return {
            "ok": True,
            "already_running": True,
            "engine": engine,
            "browser": existing_name,
            "product": existing_name,
        }

    found = find_browser_executable(engine)
    if not found:
        return {
            "ok": False,
            "engine": engine,
            "error": "没有找到 Chrome 或 Edge。请先安装浏览器，或按手动命令启动。",
        }
    executable, kind = found
    profile_dir = Path(data_dir) / "browser-profiles" / kind
    profile_dir.mkdir(parents=True, exist_ok=True)

    args = [
        executable,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "https://www.zhipin.com",
    ]
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        if flags:
            kwargs["creationflags"] = flags
    else:
        kwargs["start_new_session"] = True

    subprocess.Popen(args, **kwargs)

    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        info = debugger_info(port, timeout=0.6)
        if info:
            return {
                "ok": True,
                "already_running": False,
                "engine": engine,
                "kind": kind,
                "executable": executable,
                "profile": str(profile_dir),
                "browser": str(info.get("Browser") or ""),
                "product": str(info.get("Browser") or ""),
            }
        time.sleep(0.4)

    return {
        "ok": False,
        "engine": engine,
        "kind": kind,
        "executable": executable,
        "profile": str(profile_dir),
        "error": "浏览器已启动，但调试端口暂时没有响应。请稍等几秒后再点“检测连接”。",
    }
