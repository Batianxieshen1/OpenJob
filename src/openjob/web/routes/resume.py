"""Resume base, tailored version, and material library API routes."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from pathlib import Path
from threading import Lock
from uuid import uuid4

from bottle import request, response, static_file

from openjob.ai.fact_policy import TEMPLATE_RESUME_MARKERS
from openjob.ai.resume_engine.materials import MAX_MATERIAL_BACKED_CHANGES, MAX_SELECTED_MATERIALS
from openjob.cancellation import OperationCancelled
from openjob.db import (
	delete_base_resume,
	insert_base_resume,
	list_base_resumes,
	set_job_resume_pointer,
	update_base_resume,
	update_resume_version,
)
from openjob.web.resume_upload import ResumeUploadError, prepare_resume_content

material_library_lock = Lock()


def _materials_paths(srv):
	from openjob.resume_materials import resolve_library_paths

	config = srv.load_config(srv.CONFIG_PATH)
	enabled = bool((config.get("profile") or {}).get("resume_materials_enabled", True))
	xlsx_path, index_path = resolve_library_paths(config, srv.DATA_DIR)
	return enabled, xlsx_path, index_path


def _materials_import_in_progress(srv) -> bool:
	from openjob.resume_materials_import import cleanup_expired_import_sessions

	base = srv.DATA_DIR / "resume_material_imports"
	cleanup_expired_import_sessions(base)
	return base.exists() and any(p.is_dir() for p in base.iterdir())


def _load_material_import_session(srv, data: dict):
	"""加载并校验服务端暂存导入会话，绝不信任客户端的文件或 hash。"""
	from openjob.resume_materials_import import IMPORT_ID_PATTERN, ImportSession

	import_id = data.get("import_id")
	if not isinstance(import_id, str) or not IMPORT_ID_PATTERN.fullmatch(import_id):
		raise ValueError("import_id 必须是 32 位小写十六进制")
	imports_base = (srv.DATA_DIR / "resume_material_imports").resolve()
	session_dir = (imports_base / import_id).resolve()
	try:
		session_dir.relative_to(imports_base)
	except ValueError as exc:
		raise ValueError("非法 import_id") from exc
	staged = session_dir / "source.xlsx"
	analysis_path = session_dir / "analysis.json"
	if not staged.is_file() or not analysis_path.is_file():
		raise FileNotFoundError("导入会话不存在或已过期，请重新分析")
	client_hash = data.get("source_sha256")
	if not isinstance(client_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", client_hash):
		raise ValueError("source_sha256 必须是完整的 64 位小写十六进制 SHA-256")
	try:
		stored = json.loads(analysis_path.read_text(encoding="utf-8"))
		if not isinstance(stored, dict):
			raise ValueError("analysis.json 不是对象")
		session = ImportSession.from_storage_dict(stored)
	except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
		raise ValueError("导入会话数据已损坏，请重新分析") from exc

	if session.import_id != import_id or not re.fullmatch(r"[0-9a-f]{64}", session.source_sha256):
		raise ValueError("导入会话完整性校验失败，请重新分析")
	source_content = staged.read_bytes()
	staged_hash = hashlib.sha256(source_content).hexdigest()
	if client_hash != session.source_sha256 or staged_hash != session.source_sha256:
		raise ValueError("源文件在分析后已变化，请重新分析")
	return session_dir, session, source_content


def _materials_status_payload(srv) -> dict:
	enabled, xlsx_path, index_path = _materials_paths(srv)
	payload = {
		"enabled": enabled, "valid": False, "stale": False, "source_sha256": "",
		"import_in_progress": _materials_import_in_progress(srv),
		"filename": xlsx_path.name, "count": 0, "sha256": "", "updated_at": "", "errors": [],
	}
	if not xlsx_path.exists() or not index_path.exists():
		return payload
	try:
		from openjob.resume_materials import load_index

		library = load_index(index_path)
		source_sha = hashlib.sha256(xlsx_path.read_bytes()).hexdigest()
		stale = source_sha != library.sha256
		payload.update(
			valid=True, stale=stale, count=library.count,
			sha256=library.sha256[:12], source_sha256=source_sha[:12],
			updated_at=library.updated_at,
		)
	except Exception as exc:
		payload["errors"] = [str(exc)]
	return payload


def register(app, srv) -> None:
	@app.route("/api/resume/version/<resume_id>/download")
	def api_resume_version_download(resume_id):
		"""下载定制简历版本文件（?format=docx|pdf|md，默认 pdf）。"""
		format_requested = request.params.get("format", "pdf").strip().lower()
		db = srv._get_web_db()
		try:
			row = db.execute(
				"SELECT pdf_path, docx_path, content_md FROM resumes WHERE id = ?", (resume_id,)
			).fetchone()
		finally:
			db.close()
		if not row:
			return srv._json_response({"error": "简历版本不存在"}, 404)

		from openjob.ai.resume_engine.exporter import save_markdown

		path: Path | None = None
		if format_requested == "docx":
			path = Path(row["docx_path"]) if row["docx_path"] else None
		elif format_requested == "md":
			if row["content_md"]:
				path = save_markdown(row["content_md"], srv.RESUME_DIR / f"resume_{resume_id}.md")
		else:
			path = Path(row["pdf_path"]) if row["pdf_path"] else None

		if not path or not path.is_file():
			return srv._json_response({"error": f"{format_requested.upper()} 文件不存在（可能未导出）"}, 404)
		config = srv.load_config(srv.CONFIG_PATH)
		custom_out = str((config.get("profile") or {}).get("resume_output_dir") or "").strip()
		allowed_roots = [srv.DATA_DIR, srv.BASE_DIR]
		if custom_out:
			allowed_roots.append(Path(custom_out))
		if not any(srv._is_path_within(path, root) for root in allowed_roots):
			return srv._json_response({"error": "简历文件路径越界，拒绝下载"}, 403)
		return static_file(path.name, root=str(path.parent), download=path.name)

	@app.route("/api/resume/materials/status")
	def api_materials_status():
		from openjob.resume_materials import MaterialLibraryError

		try:
			return srv._json_response(_materials_status_payload(srv))
		except MaterialLibraryError as exc:
			return srv._json_response({"error": str(exc)}, 400)

	@app.route("/api/resume/materials")
	def api_materials_list():
		from openjob.resume_materials import MaterialLibraryError, load_index

		def _fix_query_mojibake(value: str) -> str:
			try:
				return value.encode("latin-1").decode("utf-8")
			except (UnicodeEncodeError, UnicodeDecodeError):
				return value

		try:
			payload = _materials_status_payload(srv)
		except MaterialLibraryError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		if not payload["valid"]:
			return srv._json_response({"items": [], "total": 0, **payload})

		_, _, index_path = _materials_paths(srv)
		library = load_index(index_path)
		type_filter = _fix_query_mojibake(request.params.get("type", "")).strip().lower()
		query = _fix_query_mojibake(request.params.get("q", "")).strip().lower()
		try:
			limit = max(1, min(200, int(request.params.get("limit", "50"))))
		except ValueError:
			limit = 50
		items = []
		for item in library.items:
			if type_filter and item.get("type") != type_filter:
				continue
			blob = " ".join(str(item.get(k) or "") for k in ("title", "organization", "role", "description", "skills", "keywords")).lower()
			if query and query not in blob:
				continue
			items.append({k: v for k, v in item.items() if k not in ("source", "notes")})
		return srv._json_response({"items": items[:limit], "total": len(items), **payload})

	@app.route("/api/resume/materials/analyze", method="POST")
	def api_materials_analyze():
		"""智能导入第一步：扫描任意 Excel，生成导入会话（不覆盖正式库）。"""
		from openjob.resume_materials_import import analyze_workbook, cleanup_expired_import_sessions

		cleanup_expired_import_sessions(srv.DATA_DIR / "resume_material_imports")
		upload = request.files.get("file")
		raw_name = srv._upload_filename(upload) if upload is not None else ""
		if upload is None or not raw_name:
			return srv._json_response({"error": "请选择 .xlsx 文件"}, 400)
		try:
			content = srv._read_upload_bytes(upload)
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)

		imports_dir = srv.DATA_DIR / "resume_material_imports"
		try:
			session = analyze_workbook(content, filename=raw_name, imports_dir=imports_dir)
		except Exception as exc:
			message = str(exc)
			if "10MB" in message or "xlsx" in message or "XLSX" in message or "ZIP" in message:
				return srv._json_response({"error": message}, 400)
			return srv._json_response({"error": f"分析失败：{message}"}, 400)
		return srv._json_response({"success": True, **session.to_public_dict(), "requires_confirmation": True})

	@app.route("/api/resume/materials/preview", method="POST")
	def api_materials_preview():
		"""确认前预览：重新读取暂存文件，返回行级验证结果（分页）。"""
		from openjob.resume_materials import MaterialLibraryError
		from openjob.resume_materials_import import validate_import_sheet

		try:
			data = srv._parse_json_object(allow_empty=False)
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		if not data.get("import_id"):
			return srv._json_response({"error": "缺少 import_id"}, 400)

		try:
			_, session, source_content = _load_material_import_session(srv, data)
		except FileNotFoundError as exc:
			return srv._json_response({"error": str(exc)}, 404)
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)

		raw_sheet = data.get("sheet")
		if not isinstance(raw_sheet, dict):
			return srv._json_response({"error": "sheet 必须是对象"}, 400)
		sheet_config = dict(raw_sheet)
		name = str(sheet_config.get("name") or "")
		if not name:
			return srv._json_response({"error": "缺少 sheet.name"}, 400)

		raw_defaults = data.get("defaults")
		if raw_defaults is not None and not isinstance(raw_defaults, dict):
			return srv._json_response({"error": "defaults 必须是对象"}, 400)
		defaults = raw_defaults or {"resume_allowed": True, "priority": 3}
		try:
			result = validate_import_sheet(
				source_content, session=session, sheet_config=sheet_config, defaults=defaults,
			)
		except (ValueError, MaterialLibraryError) as exc:
			return srv._json_response({"error": str(exc)}, 400)

		try:
			page = max(1, int(data.get("page", 1)))
			page_size = max(1, min(200, int(data.get("page_size", 50))))
		except (TypeError, ValueError):
			page, page_size = 1, 50

		rows_payload = [
			{
				"excel_row": row.excel_row,
				"generated_id": row.generated_id,
				"type": row.material.get("type", "other"),
				"title": row.material.get("title", ""),
				"description": (row.material.get("description") or "")[:80],
				"status": row.status,
				"issues": list(row.issues),
				"excluded": row.excluded,
			}
			for row in result.rows
		]
		total_rows = len(rows_payload)
		total_pages = max(1, -(-total_rows // page_size))
		page = min(max(1, page), total_pages)
		paged = rows_payload[(page - 1) * page_size : page * page_size]

		return srv._json_response({
			"success": True,
			"sheet": {
				"name": result.name,
				"columns": list(result.columns),
				"mapping": [dict(m) for m in result.mapping],
				"total_rows": total_rows,
				"valid_rows": len(result.valid_rows),
				"invalid_rows": len(result.invalid_rows),
				"blank_rows": len(result.blank_rows),
				"excluded_rows": sum(1 for r in result.rows if r.excluded),
			},
			"rows": paged,
			"page": page,
			"page_size": page_size,
			"total_pages": total_pages,
		})

	@app.route("/api/resume/materials/confirm", method="POST")
	def api_materials_confirm():
		"""智能导入第二步：按用户确认的映射严格转换并原子落盘。"""
		try:
			data = request.json
		except Exception:
			return srv._json_response({"error": "请求体必须是 JSON"}, 400)
		if not isinstance(data, dict) or not data.get("import_id"):
			return srv._json_response({"error": "缺少 import_id"}, 400)

		try:
			session_dir, session, source_content = _load_material_import_session(srv, data)
		except FileNotFoundError as exc:
			return srv._json_response({"error": str(exc)}, 404)
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)

		sheets = data.get("sheets")
		if not isinstance(sheets, list):
			return srv._json_response({"error": "sheets 必须是数组"}, 400)
		included_names: set[str] = set()
		for sheet_conf in sheets:
			if not isinstance(sheet_conf, dict):
				return srv._json_response({"error": "sheets 的每项必须是对象"}, 400)
			name = str(sheet_conf.get("name") or "")
			if name in included_names:
				return srv._json_response({"error": f"Sheet「{name}」重复提交"}, 400)
			included_names.add(name)

		_, official_xlsx, official_index = _materials_paths(srv)
		defaults = data.get("defaults") or {"resume_allowed": True, "priority": 3}
		from openjob.resume_materials import MaterialLibraryError
		from openjob.resume_materials_import import cleanup_expired_import_sessions, commit_import, validate_import_sheet

		cleanup_expired_import_sessions(srv.DATA_DIR / "resume_material_imports")

		warnings: list = []
		invalid_summary: list[dict] = []
		excluded_total = 0
		ignored_total = 0
		all_items: list[dict] = []
		seen_item_ids: dict[str, tuple[str, int]] = {}
		try:
			for sheet_conf in sheets:
				if not sheet_conf.get("include", True):
					if not any(s.get("name") == sheet_conf.get("name") for s in session.sheets):
						raise ValueError(f"Sheet「{sheet_conf.get('name')}」不在分析会话中")
					warnings.append(f"Sheet「{sheet_conf.get('name')}」已按你的选择跳过")
					continue
				result = validate_import_sheet(
					source_content, session=session, sheet_config=sheet_conf, defaults=defaults,
				)
				for row in result.rows:
					if row.status == "example":
						excluded_total += 1
						warnings.append(f"Sheet「{result.name}」第 {row.excel_row} 行为模板示例行，已忽略")
						continue
					if row.status == "blank":
						ignored_total += 1
						continue
					if row.excluded:
						excluded_total += 1
						warnings.append(f"Sheet「{result.name}」第 {row.excel_row} 行已按你的选择排除")
						continue
					if row.status == "invalid":
						invalid_summary.append({
							"sheet": result.name, "excel_row": row.excel_row,
							"issues": list(row.issues),
						})
						continue
					previous = seen_item_ids.get(row.generated_id)
					if previous:
						invalid_summary.append({
							"sheet": result.name, "excel_row": row.excel_row,
							"issues": [
								f"id「{row.generated_id}」与 Sheet「{previous[0]}」第 {previous[1]} 行重复"
							],
						})
						continue
					seen_item_ids[row.generated_id] = (result.name, row.excel_row)
					all_items.append(row.material)
			if invalid_summary:
				return srv._json_response({
					"error": f"仍有 {len(invalid_summary)} 个未排除的错误行，请先在预览中排除或修正映射",
					"invalid_rows": invalid_summary,
					"warnings": warnings,
				}, 422)
			if not all_items:
				return srv._json_response({"error": "没有可导入的有效素材行", "warnings": warnings}, 400)
		except (ValueError, MaterialLibraryError) as exc:
			return srv._json_response({"error": str(exc), "warnings": warnings}, 400)
		except Exception as exc:
			return srv._json_response({"error": f"导入失败：{exc}", "warnings": warnings}, 400)

		with material_library_lock:
			try:
				library = commit_import(source_content, all_items, xlsx_path=official_xlsx, index_path=official_index)
			except MaterialLibraryError as exc:
				return srv._json_response({"error": str(exc), "warnings": warnings}, 400)
			except Exception as exc:
				return srv._json_response({"error": f"写入正式库失败：{exc}", "warnings": warnings}, 400)

		shutil.rmtree(session_dir, ignore_errors=True)
		return srv._json_response({
			"success": True,
			"count": library.count,
			"sha256": library.sha256[:12],
			"warnings": warnings,
			"excluded_rows": excluded_total,
			"ignored_rows": ignored_total,
		})

	@app.route("/api/resume/materials/import/<import_id>", method="DELETE")
	def api_materials_import_cancel(import_id):
		"""取消并删除暂存导入会话；不影响正式素材库。"""
		from openjob.resume_materials_import import IMPORT_ID_PATTERN, cleanup_expired_import_sessions

		if not IMPORT_ID_PATTERN.fullmatch(import_id):
			return srv._json_response({"error": "import_id 必须是 32 位小写十六进制"}, 400)
		base = (srv.DATA_DIR / "resume_material_imports").resolve()
		cleanup_expired_import_sessions(base)
		if not base.exists():
			return srv._json_response({"error": "导入会话不存在"}, 404)
		target = (base / import_id).resolve()
		try:
			target.relative_to(base)
		except ValueError:
			return srv._json_response({"error": "非法 import_id"}, 400)
		if not target.is_dir():
			return srv._json_response({"error": "导入会话不存在"}, 404)
		shutil.rmtree(target, ignore_errors=True)
		return srv._json_response({"success": True})

	@app.route("/api/resume/materials/upload", method="POST")
	def api_materials_upload():
		upload = request.files.get("file")
		raw_name = srv._upload_filename(upload) if upload is not None else ""
		if upload is None or not raw_name:
			return srv._json_response({"error": "请选择 .xlsx 素材文件"}, 400)
		try:
			content = srv._read_upload_bytes(upload)
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		from openjob.resume_materials import MaterialLibraryError, parse_workbook, save_library_atomically

		try:
			library = parse_workbook(content, filename=raw_name)
		except MaterialLibraryError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		except Exception as exc:
			return srv._json_response({"error": f"素材文件处理失败：{exc}"}, 500)

		try:
			_, xlsx_path, index_path = _materials_paths(srv)
		except MaterialLibraryError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		try:
			with material_library_lock:
				save_library_atomically(library, content, xlsx_path=xlsx_path, index_path=index_path)
		except OSError as exc:
			return srv._json_response({"error": f"保存失败：{exc}"}, 500)
		return srv._json_response({"success": True, "filename": raw_name, "count": library.count, "sha256": library.sha256[:12]})

	@app.route("/api/resume/materials/refresh", method="POST")
	def api_materials_refresh():
		from openjob.resume_materials import MaterialLibraryError, load_or_refresh_library

		try:
			_, xlsx_path, index_path = _materials_paths(srv)
		except MaterialLibraryError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		if not xlsx_path.exists():
			return srv._json_response({"error": "未找到素材库文件，请先上传"}, 400)
		try:
			with material_library_lock:
				library = load_or_refresh_library(xlsx_path, index_path)
		except MaterialLibraryError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		return srv._json_response({"success": True, "count": library.count, "sha256": library.sha256[:12]})

	@app.route("/api/resume/materials/template")
	def api_materials_template():
		from openjob.resume_materials import build_template_workbook

		content = build_template_workbook()
		response.set_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
		response.set_header("Content-Disposition", 'attachment; filename="openjob-resume-materials-template.xlsx"')
		return content

	@app.route("/api/resume/materials", method="DELETE")
	def api_materials_delete():
		from openjob.resume_materials import MaterialLibraryError

		try:
			_, xlsx_path, index_path = _materials_paths(srv)
		except MaterialLibraryError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		with material_library_lock:
			for path in (xlsx_path, index_path):
				if not path.exists():
					continue
				try:
					path.resolve().relative_to(srv.DATA_DIR.resolve())
				except ValueError:
					return srv._json_response({"error": "素材库路径越界，拒绝删除"}, 400)
				path.unlink()
		return srv._json_response({"success": True})

	@app.route("/api/resume/bases")
	def api_resume_bases_list():
		db = srv._get_web_db()
		try:
			return srv._json_response({"bases": list_base_resumes(db)})
		finally:
			db.close()

	@app.route("/api/resume/bases", method="POST")
	def api_resume_bases_upload():
		"""上传一份底稿：multipart(file, name, direction, is_default)。"""
		try:
			upload = request.files.get("file")
		except Exception:
			upload = None
		raw_name = srv._upload_filename(upload) if upload is not None else ""
		if upload is None or not raw_name:
			return srv._json_response({"error": "请选择简历文件（md/docx/带文字层 pdf）"}, 400)

		name = (request.forms.get("name") or "").strip()
		direction = (request.forms.get("direction") or "").strip()
		is_default_raw = request.forms.get("is_default")
		is_default = str(is_default_raw or "").lower() in {"1", "true", "yes"}

		try:
			original_bytes = srv._read_upload_bytes(upload)
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		try:
			_, content = prepare_resume_content(raw_name, original_bytes)
		except ResumeUploadError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		if isinstance(content, bytes):
			content = content.decode("utf-8", errors="replace")
		if not content.strip():
			return srv._json_response({"error": "解析出的简历内容为空"}, 400)
		content_text = str(content)
		if any(marker in content_text for marker in TEMPLATE_RESUME_MARKERS):
			return srv._json_response({"error": "检测到示例/占位身份信息，请上传真实简历底稿"}, 400)

		display_name = name or Path(raw_name).stem
		upload_is_docx = Path(raw_name).suffix.lower() == ".docx"
		existing = None
		if upload_is_docx:
			template_dir = srv.RESUME_DIR / "templates"
			template_dir.mkdir(parents=True, exist_ok=True)
			db = srv._get_web_db()
			try:
				existing = db.execute(
					"SELECT id FROM base_resumes WHERE name = ? OR (direction != '' AND direction = ?) LIMIT 1",
					(display_name, direction),
				).fetchone()
			finally:
				db.close()

		db = srv._get_web_db()
		try:
			if upload_is_docx and existing:
				base_id = str(existing["id"])
				template_path = srv.RESUME_DIR / "templates" / f"{base_id}.docx"
				template_path.parent.mkdir(parents=True, exist_ok=True)
				template_path.write_bytes(original_bytes)
				update_base_resume(
					db,
					base_id,
					name=display_name if name else None,
					direction=direction if direction else None,
					is_default=True if is_default else None,
					content_md=content_text,
					template_path=str(template_path),
				)
				return srv._json_response({"success": True, "id": base_id, "name": display_name, "updated": True})

			base_id = str(uuid4())
			insert_base_resume(
				db,
				base_id=base_id,
				name=display_name,
				direction=direction,
				content_md=content_text,
				is_default=is_default,
			)
			if upload_is_docx:
				template_path = srv.RESUME_DIR / "templates" / f"{base_id}.docx"
				template_path.parent.mkdir(parents=True, exist_ok=True)
				template_path.write_bytes(original_bytes)
				update_base_resume(db, base_id, template_path=str(template_path))
			return srv._json_response({"success": True, "id": base_id, "name": display_name})
		finally:
			db.close()

	@app.route("/api/resume/bases/<base_id>", method="PATCH")
	def api_resume_bases_update(base_id):
		try:
			data = request.json
		except Exception:
			return srv._json_response({"error": "请求体必须是 JSON"}, 400)
		if not isinstance(data, dict):
			return srv._json_response({"error": "请求体必须是 JSON"}, 400)

		db = srv._get_web_db()
		try:
			updated = update_base_resume(
				db,
				base_id,
				name=(str(data["name"]).strip() or None) if "name" in data else None,
				direction=(str(data["direction"]).strip()) if "direction" in data else None,
				is_default=bool(data["is_default"]) if "is_default" in data else None,
			)
			if not updated:
				return srv._json_response({"error": "底稿不存在"}, 404)
			return srv._json_response({"success": True})
		finally:
			db.close()

	@app.route("/api/resume/bases/<base_id>", method="DELETE")
	def api_resume_bases_delete(base_id):
		db = srv._get_web_db()
		try:
			if not delete_base_resume(db, base_id):
				return srv._json_response({"error": "底稿不存在"}, 404)
			return srv._json_response({"success": True})
		finally:
			db.close()

	@app.route("/api/resume/jobs-with-versions")
	def api_resume_jobs_with_versions():
		"""有定制简历版本的岗位列表（供简历工作台下拉置顶）。"""
		db = srv._get_web_db()
		try:
			rows = db.execute(
				"SELECT DISTINCT j.id, j.title, j.company, COUNT(r.id) AS version_count "
				"FROM resumes r JOIN jobs j ON j.id = r.job_id "
				"WHERE j.deleted_at IS NULL "
				"GROUP BY j.id, j.title, j.company ORDER BY version_count DESC, j.created_at DESC"
			).fetchall()
		finally:
			db.close()
		return srv._json_response({"jobs": [dict(r) for r in rows]})

	@app.route("/api/resume/generate", method="POST")
	def api_resume_generate():
		"""触发定制简历生成（幂等：已有 review 版返回既有；重新生成需 confirm）。"""
		try:
			data = request.json
		except Exception:
			return srv._json_response({"error": "请求体必须是 JSON"}, 400)
		if not isinstance(data, dict) or not str(data.get("job_id") or "").strip():
			return srv._json_response({"error": "缺少 job_id"}, 400)

		job_id = str(data["job_id"]).strip()
		confirm = bool(data.get("confirm_regenerate"))
		config = srv.load_config(srv.CONFIG_PATH)

		from openjob.ai.resume_engine import generate_resume

		try:
			result = generate_resume(job_id, config, confirm_regenerate=confirm)
		except OperationCancelled:
			return srv._json_response({"error": "任务已取消"}, 409)
		except Exception as exc:
			reason = getattr(exc, "user_message", None) or getattr(exc, "reason", None) or str(exc)
			return srv._json_response({"error": reason}, 400)
		if not result.ok:
			return srv._json_response({"error": result.reason or "生成失败"}, 400)
		return srv._json_response({
			"success": True,
			"resume_id": result.resume_id,
			"reused": result.reused,
			"content_md": result.content_md,
		})

	@app.route("/api/resume/<job_id>/versions")
	def api_resume_versions(job_id):
		db = srv._get_web_db()
		try:
			row = db.execute("SELECT 1 FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)).fetchone()
			if not row:
				return srv._json_response({"error": "岗位不存在"}, 404)
			rows = db.execute(
				"SELECT id, version, status, pdf_path, risk_flags_json, error, created_at, updated_at "
				"FROM resumes WHERE job_id = ? ORDER BY version DESC",
				(job_id,),
			).fetchall()
			return srv._json_response({"versions": [dict(r) for r in rows]})
		finally:
			db.close()

	@app.route("/api/resume/version/<resume_id>")
	def api_resume_version_detail(resume_id):
		db = srv._get_web_db()
		try:
			row = db.execute("SELECT * FROM resumes WHERE id = ?", (resume_id,)).fetchone()
			if not row:
				return srv._json_response({"error": "简历版本不存在"}, 404)
			return srv._json_response(dict(row))
		finally:
			db.close()

	@app.route("/api/resume/version/<resume_id>", method="PATCH")
	def api_resume_version_patch(resume_id):
		"""逐块采纳/撤销/手改：提交完整 diff，服务端基于 base_md 重新合成。"""
		try:
			data = request.json
		except Exception:
			return srv._json_response({"error": "请求体必须是 JSON"}, 400)
		if not isinstance(data, dict) or not isinstance(data.get("diff"), list):
			return srv._json_response({"error": "缺少 diff 数组"}, 400)

		db = srv._get_web_db()
		try:
			record = db.execute("SELECT * FROM resumes WHERE id = ?", (resume_id,)).fetchone()
			if not record:
				return srv._json_response({"error": "简历版本不存在"}, 404)
			if record["status"] not in ("review", "exported"):
				return srv._json_response({"error": f"当前状态 {record['status']} 不可编辑"}, 409)

			base_md = record["base_md"] or ""
			allowed_material_ids: set[str] = set()
			if record["material_selection_json"]:
				try:
					selection = json.loads(record["material_selection_json"])
					allowed_material_ids = {str(m.get("id")) for m in selection if isinstance(m, dict)}
				except (json.JSONDecodeError, TypeError):
					allowed_material_ids = set()

			diff = []
			used_material_ids: list[str] = []
			material_backed_changes = 0
			for item in data["diff"]:
				if not isinstance(item, dict):
					return srv._json_response({"error": "diff 项必须是对象"}, 400)
				material_ids_raw = item.get("material_ids", [])
				if not isinstance(material_ids_raw, list):
					return srv._json_response({"error": "material_ids 必须是字符串数组"}, 400)
				material_ids = []
				for raw_id in material_ids_raw:
					value = str(raw_id or "").strip()
					if not value:
						continue
					if value not in allowed_material_ids:
						return srv._json_response({"error": f"material_ids 引用了本版本选中素材之外的素材：{value}"}, 400)
					if value not in material_ids:
						material_ids.append(value)
					if value not in used_material_ids:
						used_material_ids.append(value)
				if material_ids:
					material_backed_changes += 1
				if len(used_material_ids) > MAX_SELECTED_MATERIALS:
					return srv._json_response({"error": f"本次改写最多只能引用 {MAX_SELECTED_MATERIALS} 条素材"}, 400)
				if material_backed_changes > MAX_MATERIAL_BACKED_CHANGES:
					return srv._json_response({"error": f"本次改写最多只能让 {MAX_MATERIAL_BACKED_CHANGES} 个简历变量行使用新增素材"}, 400)
				diff.append({
					"section": str(item.get("section") or ""),
					"before": str(item.get("before") or ""),
					"after": str(item.get("after") or ""),
					"reason": str(item.get("reason") or ""),
					"risk": str(item.get("risk") or ""),
					"adopted": bool(item.get("adopted", True)),
					"material_ids": material_ids,
				})

			from openjob.ai.resume_engine import reassemble_from_diff
			from openjob.ai.resume_engine.optimizer import validate_assembled

			assembled = reassemble_from_diff(base_md, diff)
			blocking, warnings = validate_assembled(base_md, assembled)
			if blocking:
				return srv._json_response({"error": "；".join(blocking), "blocking": blocking}, 400)

			risk_flags = sorted({item["risk"] for item in diff if item["adopted"] and item["risk"]} | set(warnings))
			update_resume_version(
				db,
				resume_id,
				diff_json=json.dumps(diff, ensure_ascii=False),
				content_md=assembled,
				risk_flags_json=json.dumps(risk_flags, ensure_ascii=False),
				status="review",
			)
			set_job_resume_pointer(db, record["job_id"], resume_id=resume_id, resume_status="review")
			return srv._json_response({"success": True, "content_md": assembled, "risk_flags": risk_flags})
		finally:
			db.close()

	@app.route("/api/resume/version/<resume_id>/export", method="POST")
	def api_resume_version_export(resume_id):
		try:
			body = srv._parse_json_object()
		except ValueError as exc:
			return srv._json_response({"error": str(exc)}, 400)
		fmt = str(body.get("format") or "both").strip().lower()
		if fmt not in {"pdf", "docx", "md", "both"}:
			return srv._json_response({"error": "format 只支持 pdf / docx / md / both"}, 400)

		db = srv._get_web_db()
		try:
			record = db.execute("SELECT status FROM resumes WHERE id = ?", (resume_id,)).fetchone()
			if not record:
				return srv._json_response({"error": "简历版本不存在"}, 404)
			if record["status"] not in ("review", "exported"):
				return srv._json_response({"error": f"当前状态 {record['status']} 不可导出"}, 409)
		finally:
			db.close()

		from openjob.ai.resume_engine import export_resume_pdf

		try:
			path = export_resume_pdf(resume_id, srv.load_config(srv.CONFIG_PATH), fmt=fmt)
		except Exception as exc:
			return srv._json_response({"error": f"导出失败：{exc}"}, 500)
		if path is None:
			return srv._json_response({"error": "导出失败：缺少简历内容"}, 400)
		return srv._json_response({"success": True, "path": str(path)})

	@app.route("/api/resume/version/<resume_id>/mark-sent", method="POST")
	def api_resume_version_mark_sent(resume_id):
		try:
			data = request.json
		except Exception:
			data = {}
		if not isinstance(data, dict):
			data = {}
		job_id = str(data.get("job_id") or "").strip()
		if not job_id:
			return srv._json_response({"error": "缺少 job_id"}, 400)

		db = srv._get_web_db()
		try:
			from openjob.ai.resume_engine import mark_resume_sent

			if not mark_resume_sent(resume_id, job_id, "Web Dashboard 标记定制简历已发送"):
				return srv._json_response({"error": "简历版本与岗位不匹配"}, 404)
			return srv._json_response({"success": True})
		finally:
			db.close()

	@app.route("/api/resume")
	def api_resume_get():
		try:
			config = srv.load_config(srv.CONFIG_PATH)
			resume_path = config.get("profile", {}).get("resume_path", "")
			if resume_path and Path(resume_path).exists():
				p = Path(resume_path)
				stat = p.stat()
				return srv._json_response({
					"filename": p.name,
					"size": stat.st_size,
					"uploaded_at": time.strftime("%Y-%m-%d %H:%M", time.localtime(stat.st_mtime)),
					"path": str(p),
				})
			return srv._json_response(None)
		except Exception as e:
			return srv._json_response({"error": str(e)}, 500)

	@app.route("/api/resume/upload", method="POST")
	def api_resume_upload():
		try:
			upload = request.files.get("file")
			if not upload:
				return srv._json_response({"error": "No file uploaded"}, 400)

			try:
				content = srv._read_upload_bytes(upload)
			except ValueError as exc:
				return srv._json_response({"error": str(exc)}, 400)

			raw_name = srv._upload_filename(upload)
			safe_name, stored_content = prepare_resume_content(raw_name, content)
			srv.RESUME_DIR.mkdir(parents=True, exist_ok=True)
			dest = srv.RESUME_DIR / safe_name
			dest.write_bytes(stored_content)

			with srv.config_lock:
				config = srv.load_config(srv.CONFIG_PATH)
				config.setdefault("profile", {})["resume_path"] = str(dest)
				srv._write_config(config)

			return srv._json_response({
				"success": True,
				"filename": safe_name,
				"size": len(stored_content),
				"path": str(dest),
			})
		except ResumeUploadError as e:
			return srv._json_response({"error": str(e)}, 400)
		except Exception as e:
			return srv._json_response({"error": str(e)}, 500)

	@app.route("/api/resume", method="DELETE")
	def api_resume_delete():
		try:
			with srv.config_lock:
				config = srv.load_config(srv.CONFIG_PATH)
				config.setdefault("profile", {})["resume_path"] = ""
				srv._write_config(config)

			return srv._json_response({"success": True})
		except Exception as e:
			return srv._json_response({"error": str(e)}, 500)
