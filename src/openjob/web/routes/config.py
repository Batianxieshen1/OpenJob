"""Configuration and city directory API routes."""

from __future__ import annotations

import json

from bottle import abort, request, response

from openjob.cities import CityRefreshError, get_city_map, load_city_snapshot, refresh_city_cache
from openjob.collection.platforms.job51 import load_51job_city_snapshot
from openjob.collection.platforms.zhilian import load_zhilian_city_snapshot
from openjob.web.city_lookup import CityLookupError, lookup_city
from openjob.web.scheduled_collection import normalize_schedule_config


def register(app, srv) -> None:
	@app.route("/api/config")
	def api_config_get():
		try:
			config = srv._redact_config_for_response(srv.load_config(srv.CONFIG_PATH))
			return srv._json_response(config)
		except Exception as e:
			return srv._json_response({"error": str(e)}, 500)

	@app.route("/api/config", method="POST")
	def api_config_post():
		try:
			data = srv._parse_json_object(allow_empty=False)
			if not data:
				return srv._json_response({"error": "Empty body"}, 400)
			with srv.config_lock:
				data = srv._sanitize_config_for_write(data)
				normalize_schedule_config(data)

				profile = data.get("profile", {})
				if profile is None:
					profile = {}
				if not isinstance(profile, dict):
					return srv._json_response({"error": "profile 必须是对象"}, 400)
				try:
					sal_min = float(profile.get("salary_min", 0) or 0)
					sal_max = float(profile.get("salary_max", 0) or 0)
				except (TypeError, ValueError):
					return srv._json_response({"error": "薪资上下限必须是数字"}, 400)
				if sal_min > sal_max and sal_max > 0:
					return srv._json_response({"error": "salary_min must be <= salary_max"}, 400)

				srv._write_config(data)

			return srv._json_response({"success": True, "message": "配置已保存"})
		except ValueError as e:
			return srv._json_response({"error": str(e)}, 400)
		except Exception as e:
			return srv._json_response({"error": str(e)}, 500)

	@app.route("/api/config/schema")
	def api_config_schema():
		try:
			with open(srv.SCHEMA_PATH, "r", encoding="utf-8") as f:
				schema = json.load(f)
			return srv._json_response(schema)
		except Exception as e:
			return srv._json_response({"error": str(e)}, 500)

	@app.route("/api/config/download")
	def api_config_download():
		if srv.CONFIG_PATH.exists():
			response.content_type = "application/x-yaml; charset=utf-8"
			response.headers["Content-Disposition"] = "attachment; filename=config.yaml"
			return srv._config_download_payload(srv.load_config(srv.CONFIG_PATH))
		abort(404, "config.yaml not found")

	@app.route("/api/config/cities")
	def api_cities():
		return srv._json_response(get_city_map(srv.BASE_DIR))

	@app.route("/api/config/cities/lookup", method="POST")
	def api_city_lookup():
		try:
			body = srv._parse_json_object()
			city = str(body.get("city") or "").strip()
			city_code = get_city_map(srv.BASE_DIR).get(city)
			if city_code:
				return srv._json_response({"name": city, "code": city_code})
			return srv._json_response(lookup_city(city))
		except (CityLookupError, ValueError) as exc:
			return srv._json_response({"error": str(exc)}, 400)

	@app.route("/api/cities")
	def api_city_snapshot():
		platform = request.params.get("platform", "").strip().lower()
		if platform == "zhilian":
			snapshot = load_zhilian_city_snapshot()
			return srv._json_response({
				"ok": True,
				"source": snapshot["source"],
				"count": len(snapshot["cities"]),
				"updated_at": snapshot.get("fetched_at"),
				"note": snapshot.get("note", ""),
				"cities": snapshot["cities"],
			})
		if platform == "51job":
			snapshot = load_51job_city_snapshot()
			return srv._json_response({
				"ok": True,
				"source": snapshot["source"],
				"count": len(snapshot["cities"]),
				"note": snapshot.get("note", ""),
				"cities": snapshot["cities"],
			})
		try:
			snapshot = load_city_snapshot(srv.BASE_DIR)
			return srv._json_response({
				"ok": True,
				"source": snapshot.get("source", "bundled"),
				"count": len(snapshot.get("cities", [])),
				"updated_at": snapshot.get("fetched_at"),
				"cities": snapshot.get("cities", []),
			})
		except Exception:
			return srv._json_response({
				"ok": False,
				"source": "bundled",
				"count": 0,
				"cities": [],
				"error": "本地城市列表不可用",
			}, 500)

	@app.route("/api/cities/refresh", method="POST")
	def api_city_refresh():
		platform = request.params.get("platform", "").strip().lower()
		if platform in {"zhilian", "51job"}:
			label = "智联" if platform == "zhilian" else "51job"
			return srv._json_response({
				"ok": False,
				"source": "local",
				"using_local_data": True,
				"error": f"{label}使用内置城市目录，不执行联网刷新；岗位采集窗口会根据城市名称自动匹配编码。",
			}, 409)
		try:
			snapshot = refresh_city_cache(srv.DATA_DIR / "cities.cache.json")
			return srv._json_response({
				"ok": True,
				"source": "cache",
				"count": len(snapshot.get("cities", [])),
				"updated_at": snapshot.get("fetched_at"),
				"cities": snapshot.get("cities", []),
			})
		except CityRefreshError as exc:
			return srv._json_response({
				"ok": False,
				"source": "local",
				"using_local_data": True,
				"error": str(exc),
			}, 502)
