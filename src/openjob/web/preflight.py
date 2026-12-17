"""Structured, user-facing checks before starting a workbench task."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from typing import Any

import httpx

from openjob.ai.credentials import (
	get_ai_api_key,
	get_ai_base_url,
	get_ai_key_source,
	get_ai_service,
)
from openjob.browser.diagnostics import run_browser_diagnostics
from openjob.collection.orchestrator import normalize_collection_options


VALID_MODES = {"full", "collect", "rescore", "monitor"}
SUPPORTED_BROWSER_ENGINES = {"auto", "chrome", "edge"}
_BROWSER_ENGINE_LABELS = {
	"auto": "Chrome 或 Edge",
	"chrome": "Google Chrome",
	"edge": "Microsoft Edge",
}
_BROWSER_KIND_LABELS = {
	"chrome": "Google Chrome",
	"edge": "Microsoft Edge",
	"chromium": "Chromium",
	"unknown": "未知浏览器",
}
_BROWSER_ENGINE_MISSING_MESSAGES = {
	"auto": (
		"没有连接到开启远程调试的浏览器（Chrome / Edge）",
		"请启动 Chrome 或 Edge 的专用窗口并开启远程调试端口 9222，登录招聘平台后重新检测。"
		"Windows 可用 scripts/windows/start_openjob.ps1 -Browser Auto|Chrome|Edge 一键启动。",
	),
	"chrome": (
		"没有连接到开启远程调试的 Google Chrome",
		"请打开 Chrome，访问 chrome://inspect/#remote-debugging 并开启 Allow remote debugging，"
		"或运行 scripts/windows/start_openjob.ps1 -Browser Chrome，然后重新检测。",
	),
	"edge": (
		"没有连接到开启远程调试的 Microsoft Edge",
		"请运行 scripts/windows/start_openjob.ps1 -Browser Edge，或用 "
		"msedge.exe --remote-debugging-port=9222 --user-data-dir=<专用目录> 启动 Edge 后重新检测。",
	),
}


def _browser_engine(config: dict) -> str:
	"""Return the configured engine, defaulting to auto for partial configs."""
	browser = config.get("browser") if isinstance(config, dict) else None
	engine = str((browser or {}).get("engine") or "auto").strip().lower()
	return engine if engine in SUPPORTED_BROWSER_ENGINES else "auto"


def _browser_kind(browser_name: str, product: str) -> str:
	"""Map a CDP browser identity to chrome, edge, chromium or unknown."""
	name = browser_name.lower()
	product = product.lower()
	if "edge" in name or product.startswith("edg/"):
		return "edge"
	if "chromium" in name or product.startswith("chromium/"):
		return "chromium"
	if "chrome" in name or product.startswith("chrome/"):
		return "chrome"
	return "unknown"


def _engine_accepts(engine: str, kind: str) -> bool:
	"""Only Chrome and Edge are supported; generic Chromium builds stay rejected."""
	if engine == "chrome":
		return kind == "chrome"
	if engine == "edge":
		return kind == "edge"
	return kind in {"chrome", "edge"}


def browser_connection_state(config: dict) -> dict[str, Any]:
	"""Return a compact browser status for the workbench settings page."""
	result = run_browser_diagnostics(config)
	engine = _browser_engine(config)
	product = str(result.get("browser_product") or "").strip()
	name = str(result.get("browser_name") or "").strip()
	connected = bool(result.get("chrome"))
	kind = _browser_kind(name, product) if connected else ""
	accepted = connected and _engine_accepts(engine, kind)
	return {
		"ok": bool(result.get("runtime")) and accepted,
		"runtime": bool(result.get("runtime")),
		"connected": connected,
		"accepted": accepted,
		"engine": engine,
		"browser_name": name or _BROWSER_KIND_LABELS.get(kind, ""),
		"browser_product": product,
		"error": str((result.get("errors") or [""])[0]),
	}


def collect_preflight_checks(mode: str, config: dict, options: dict | None = None) -> list[dict[str, str]]:
	"""Collect configuration, AI connectivity, and browser readiness checks."""
	collection_options = None
	if mode == "collect":
		try:
			collection_options = normalize_collection_options(config, options)
		except ValueError as exc:
			collection_options = None
			checks = [_check("collection_options", "采集参数", "error", str(exc), "请在岗位采集窗口修正平台、关键词、城市或目标数量。", "config")]
		else:
			checks = _configuration_checks(mode, config, collection_options)
	elif mode == "full":
		try:
			collection_options = normalize_collection_options(config, options)
		except ValueError:
			collection_options = None
		checks = _configuration_checks(mode, config, collection_options or options)
	else:
		checks = _configuration_checks(mode, config, options)
	if mode not in VALID_MODES:
		return checks
	ai_required = mode in {"full", "rescore"} or (
		mode == "collect" and bool(collection_options and collection_options.get("auto_score"))
	)

	if not ai_required:
		# Pure collection must not perform an AI connectivity request. This keeps
		# ``auto_score=false`` genuinely AI-free even when credentials are saved.
		checks.append(_check("ai_connection", "AI 接口连接", "pass", "纯采集不需要 AI", "关闭“采集后自动评分”时不会调用 AI。"))
		try:
			checks.extend(check_browser_connection(deepcopy(config), collection_options))
		except Exception:
			checks.append(_check("browser_runtime", "浏览器连接", "error", "浏览器连接检测失败", "请重新启动 OpenJob 后再试。", "browser"))
		return checks

	with ThreadPoolExecutor(max_workers=2) as executor:
		ai_future = executor.submit(check_ai_connection, deepcopy(config), True)
		browser_future = executor.submit(check_browser_connection, deepcopy(config), collection_options)
		for future, fallback in (
			(ai_future, _check("ai_connection", "AI 接口连接", "error", "AI 接口检测失败", "请检查 AI 设置后重试。", "config")),
			(
				browser_future,
				_check(
					"browser_runtime",
					"浏览器连接",
					"error",
					"浏览器连接检测失败",
					"请重新启动 OpenJob 后再试。",
					"browser",
				),
			),
		):
			try:
				checks.extend(future.result())
			except Exception:
				checks.append(fallback)
	if mode == "full":
		try:
			full_options = normalize_collection_options(config, options)
		except ValueError as exc:
			checks.append(
				_check(
					"full_flow_platform",
					"全流程采集设置",
					"error",
					str(exc),
					"请在全流程采集设置中选择平台并填写关键词、城市和目标数量。",
					"config",
				)
			)
		else:
			checks.append(
				_check(
					"full_flow_platform",
					"全流程平台能力",
					"pass",
					"已选择的平台均接入全流程",
					f"执行顺序：{' → '.join(full_options.get('platform_order', []))}；只有支持投递的平台可进入全流程。",
				)
			)
	return checks


def check_ai_connection(config: dict, required: bool = True) -> list[dict[str, str]]:
	"""Validate AI credentials and perform a no-token model-list request."""
	ai_cfg = config.get("ai", {}) if isinstance(config.get("ai"), dict) else {}
	severity = "error" if required else "warning"
	provider = str(ai_cfg.get("provider") or "anthropic")
	service = get_ai_service(config)
	credential = get_ai_api_key(config)
	key_source = get_ai_key_source(config)
	base_url_value = get_ai_base_url(config)
	model = str(ai_cfg.get("model") or "").strip()
	if not credential:
		return [
			_check(
				"ai_credentials",
				"AI API Key",
				severity,
				"尚未填写 AI API Key",
				"打开“配置 → AI 设置”，填写 API Key 并保存。单独监测仍可启动，但无法生成 AI 回复或定制简历。",
				"config",
			)
		]
	if not model:
		return [
			_check(
				"ai_model",
				"AI 模型",
				severity,
				"尚未填写模型名称",
				"打开“配置 → AI 设置”，填写接口支持的模型名称。",
				"config",
			)
		]

	base_url = str(base_url_value or "").strip()
	if service == "custom" and provider == "openai_compatible" and not base_url:
		return [
			_check(
				"ai_base_url",
				"AI Base URL",
				severity,
				"兼容 API 缺少 Base URL",
				"打开“配置 → AI 设置”，填写服务商提供的 Base URL。",
				"config",
			)
		]

	if provider == "openai_compatible":
		models_url = f"{base_url.rstrip('/')}/models"
		headers = {"Authorization": f"Bearer {credential}"}
	else:
		models_url = (
			f"{base_url.rstrip('/')}/v1/models"
			if base_url
			else "https://api.anthropic.com/v1/models"
		)
		auth_token = os.environ.get("ANTHROPIC_AUTH_TOKEN") or ai_cfg.get("auth_token")
		headers = (
			{"Authorization": f"Bearer {auth_token}"}
			if auth_token
			else {"x-api-key": str(credential)}
		)
		headers["anthropic-version"] = "2023-06-01"

	try:
		result = httpx.get(models_url, headers=headers, timeout=8, follow_redirects=True)
	except httpx.TimeoutException:
		return [
			_check(
				"ai_connection",
				"AI 接口连接",
				severity,
				"AI 接口连接超时",
				"请检查 Base URL、网络或代理设置，然后重新检测。",
				"config",
			)
		]
	except httpx.HTTPError:
		return [
			_check(
				"ai_connection",
				"AI 接口连接",
				severity,
				"无法连接 AI 接口",
				"请检查 Base URL、网络或代理设置，然后重新检测。",
				"config",
			)
		]
	except (ValueError, UnicodeEncodeError):
		return [
			_check(
				"ai_connection",
				"AI 接口连接",
				severity,
				"API Key 或 Base URL 格式无效",
				"请确认 API Key 与 Base URL 不含中文、空格或换行等非法字符。",
				"config",
			)
		]

	if result.status_code in {401, 403}:
		return [
			_check(
				"ai_connection",
				"AI 接口连接",
				severity,
				"API Key 验证失败",
				"服务商拒绝了当前凭证，请核对 API Key 是否正确、有效且有权限。",
				"config",
			)
		]
	if result.status_code in {404, 405}:
		return [
			_check(
				"ai_connection",
				"AI 接口连接",
				"warning",
				"接口可访问，但无法自动验证模型",
				"该兼容服务未提供模型列表接口；OpenJob 启动时仍会尝试消息接口。",
				"config",
			)
		]
	if result.status_code == 429:
		return [
			_check(
				"ai_connection",
				"AI 接口连接",
				"warning",
				"AI 接口已连接，但当前被限流",
				"请检查额度或稍后重试。",
				"config",
			)
		]
	if result.status_code >= 400:
		return [
			_check(
				"ai_connection",
				"AI 接口连接",
				severity,
				f"AI 接口返回异常状态 {result.status_code}",
				"请检查 Base URL、API Key 和服务商状态。",
				"config",
			)
		]

	return [
		_check(
			"ai_connection",
			"AI 接口连接",
			"pass",
			"AI 接口连接正常",
			f"已验证凭证和服务地址，当前模型：{model}；Key 来源：{key_source or '未知'}。",
		)
	]


def check_browser_connection(config: dict, collection_options: dict | None = None) -> list[dict[str, str]]:
	"""Translate Browser Runtime diagnostics into actionable checks."""
	result = run_browser_diagnostics(config)
	checks: list[dict[str, str]] = []
	node = result.get("node") or {}
	errors = [str(error) for error in result.get("errors") or []]

	if result.get("runtime"):
		checks.append(
			_check(
				"browser_runtime",
				"浏览器运行组件",
				"pass",
				"OpenJob 浏览器运行组件正常",
				f"本地连接地址：{result.get('runtime_url') or '已就绪'}。",
			)
		)
	elif not node.get("available"):
		checks.append(
			_check(
				"browser_runtime",
				"浏览器运行组件",
				"error",
				"缺少可用的 Node.js",
				"OpenJob 无法启动浏览器连接组件，请安装 Node.js 22+ 后重启。",
				"browser",
			)
		)
	else:
		if any("non-OpenJob" in error for error in errors):
			message = "浏览器连接端口被其他程序占用"
			detail = "请停止占用本地 Runtime 端口的程序，或修改 browser.proxy_port 后重启。"
		else:
			message = "OpenJob 浏览器运行组件未启动"
			detail = "请重新启动 OpenJob；若仍失败，运行 openjob connect 查看终端诊断。"
		checks.append(_check("browser_runtime", "浏览器运行组件", "error", message, detail, "browser"))

	if result.get("runtime") and not result.get("chrome"):
		engine = _browser_engine(config)
		checks.append(
			_check(
				"chrome_connection",
				"浏览器远程调试",
				"error",
				_BROWSER_ENGINE_MISSING_MESSAGES[engine][0],
				_BROWSER_ENGINE_MISSING_MESSAGES[engine][1],
				"browser",
			)
		)
	elif result.get("chrome"):
		product = str(result.get("browser_product") or "").strip()
		browser_name = str(result.get("browser_name") or "").strip()
		kind = _browser_kind(browser_name, product)
		engine = _browser_engine(config)
		detected_browser = browser_name or product or "未知浏览器"
		if not _engine_accepts(engine, kind):
			expected = _BROWSER_ENGINE_LABELS[engine]
			checks.append(
				_check(
					"chrome_product",
					"浏览器类型",
					"error",
					f"当前连接的是 {detected_browser}，不在 browser.engine={engine} 允许范围内",
					f"请改用 {expected} 开启远程调试；或将 config.yaml 中的 browser.engine 改为 auto，让 OpenJob 接受 Chrome 或 Edge。",
					"browser",
				)
			)
		else:
			browser_text = browser_name or _BROWSER_KIND_LABELS.get(kind) or product
			product_text = f"（{product}）" if product and product != browser_text else ""
			checks.append(
				_check(
					"chrome_connection",
					"浏览器远程调试",
					"pass",
					f"{browser_text} 已连接{product_text}",
					"远程调试连接正常。",
				)
			)

	if result.get("chrome"):
		selected_platforms = set(collection_options.get("platform_order", [])) if collection_options else {"boss"}
		if "boss" in selected_platforms:
			boss_tab = result.get("boss_tab")
			if boss_tab:
				url = str(boss_tab.get("url") or "")
				if any(marker in url.lower() for marker in ("/login", "/user/", "signin")):
					checks.append(
						_check(
							"boss_login",
							"BOSS 直聘登录",
							"warning",
							"BOSS 直聘可能尚未登录",
							"请在已连接的浏览器中完成登录，再开始任务。",
							"browser",
						)
					)
				else:
					checks.append(
						_check(
							"boss_tab",
							"BOSS 直聘页面",
							"pass",
							"已发现 BOSS 直聘页面",
							"请确认该页面已登录招聘平台账号。",
						)
					)
			else:
				checks.append(
					_check(
						"boss_tab",
						"BOSS 直聘页面",
						"warning",
						"未发现已打开的 BOSS 直聘页面",
						"请在已连接的浏览器中打开 www.zhipin.com 并确认已经登录。",
						"browser",
					)
				)
		if "zhilian" in selected_platforms:
			zhilian_tab = result.get("zhilian_tab")
			page_state = result.get("zhilian_page") or {}
			state = str(page_state.get("status") or "unknown") if zhilian_tab else "missing"
			if state == "ready":
				checks.append(_check("zhilian_tab", "智联招聘页面", "pass", "智联搜索页可用，未发现登录墙", "采集不会点击投递或申请按钮。"))
			elif state == "login_required":
				checks.append(_check("zhilian_login", "智联招聘登录", "error", "智联页面要求登录", "请在已连接的浏览器中完成智联登录后重新检查。", "browser"))
			elif state == "blocked":
				checks.append(_check("zhilian_blocked", "智联页面状态", "error", "智联页面受到拦截", str(page_state.get("message") or "请人工处理验证码、频率限制或账号异常。"), "browser"))
			elif state == "missing":
				checks.append(_check("zhilian_tab", "智联招聘页面", "error", "未发现已打开的智联招聘页面", "请在已连接的浏览器中打开已登录的智联职位页后重新检查。", "browser"))
			else:
				checks.append(_check("zhilian_page", "智联页面结构", "error", "未识别到智联搜索页", str(page_state.get("message") or "请打开智联职位搜索页后重新检查。"), "browser"))
	return checks


def error_messages(checks: list[dict[str, str]]) -> list[str]:
	"""Return backward-compatible blocker messages from structured checks."""
	return [
		f"{check['message']}：{check['detail']}"
		for check in checks
		if check.get("status") == "error"
	]


def _configuration_checks(mode: str, config: dict, options: dict | None = None) -> list[dict[str, str]]:
	checks: list[dict[str, str]] = []
	if mode not in VALID_MODES:
		checks.append(
			_check(
				"task_mode",
				"任务模式",
				"error",
				f"不支持的任务模式：{mode}",
				"请刷新页面后重试。",
			)
		)
		return checks

	ai_required = mode in {"full", "rescore"} or (mode == "collect" and bool(options and options.get("auto_score")))
	if ai_required:
		resume_path = config.get("profile", {}).get("resume_path", "")
		resume_file = Path(str(resume_path)) if resume_path else None
		has_file = bool(resume_file and resume_file.is_file())
		has_base_resume = False
		if not has_file:
			try:
				from openjob.ai.fact_policy import TEMPLATE_RESUME_MARKERS
				from openjob.db import DB_PATH, get_db

				if DB_PATH.exists():
					db = get_db(DB_PATH)
					try:
						rows = db.execute("SELECT content_md FROM base_resumes").fetchall()
						has_base_resume = any(
							bool(str(row["content_md"] or "").strip())
							and not any(marker in str(row["content_md"] or "") for marker in TEMPLATE_RESUME_MARKERS)
							for row in rows
						)
					finally:
						db.close()
			except Exception:
				has_base_resume = False
		if not has_file and not has_base_resume:
			checks.append(
				_check(
					"resume",
					"简历文件",
					"error",
					"尚未配置有效简历",
					"打开“配置 → 个人信息”，上传 .md、.docx 或 .pdf 简历，或上传至少一份多方向底稿。",
					"config",
				)
			)
		else:
			detail = resume_file.name if (has_file and resume_file) else "已配置多方向简历底稿"
			checks.append(_check("resume", "简历文件", "pass", "简历文件已就绪", detail))

	if mode in {"full", "collect"}:
		if options:
			platforms = options.get("platforms", {})
			keywords = [
				f"{platform}：{', '.join(value.get('keywords', []))}"
				for platform, value in platforms.items()
				if isinstance(value, dict) and value.get("keywords")
			]
		else:
			keywords = config.get("search", {}).get("keywords") or []
		if not keywords:
			checks.append(
				_check(
					"search_keywords",
					"搜索关键词",
					"error",
					"尚未填写搜索关键词",
					"打开“配置 → 搜索设置”，至少添加一个岗位关键词。",
					"config",
				)
			)
		else:
			checks.append(
				_check(
					"search_keywords",
					"搜索关键词",
					"pass",
					"搜索关键词已配置",
					"、".join(str(keyword) for keyword in keywords[:3]),
				)
			)
	return checks


def _check(
	check_id: str,
	title: str,
	status: str,
	message: str,
	detail: str,
	action: str = "",
) -> dict[str, str]:
	return {
		"id": check_id,
		"title": title,
		"status": status,
		"message": message,
		"detail": detail,
		"action": action,
	}
