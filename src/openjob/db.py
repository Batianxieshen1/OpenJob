"""Database module - SQLite storage for jobs, history and state tracking."""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from openjob.contracts import GREETING_FACT_STATUSES, validate_job_status_transition


DB_PATH = Path("./data/openjob.db")
MAX_JOB_IDS = 1000
# C4：schema 版本号写入 PRAGMA user_version；版本变化时迁移前先自动备份。
# 有意新增迁移时上调此数字并同步 _MIGRATIONS。
SCHEMA_VERSION = 13
_MIGRATIONS = (
    "_migrate_v1_1", "_migrate_v1_2", "_migrate_v1_3", "_migrate_v1_4",
    "_migrate_platform_access_events", "_init_scoring_runs",
    "_init_collection_runs", "_init_scheduled_collection_runs",
    "_migrate_v2_0", "_migrate_v2_1", "_migrate_v2_2", "_migrate_v2_3",
    "_migrate_v2_4", "_migrate_v2_5", "_migrate_v2_6", "_migrate_v2_7",
    "_migrate_v2_8",
    "_migrate_v2_9",
    "_migrate_v2_10",
    "_migrate_v2_11",
    "_migrate_v2_12",
    "_migrate_v2_13",
)
DELETION_PROTECTED_STATUSES = {
    "sent", "replied", "resume_sent", "needs_resume", "follow_up_sent",
    "interview", "offer", "hr_rejected", "closed",
}
DELETION_PROTECTED_HISTORY_ACTIONS = {
    "sent", "manual_sent", "replied", "resume_sent", "needs_resume", "follow_up_sent", "reply_pending", "auto_replied",
}
EXTERNAL_MANUAL_SEND_PLATFORMS = {"zhilian", "51job"}


class JobDeletionConfirmationError(ValueError):
    code = "confirmation_required"


class JobDeletionConflictError(ValueError):
    code = "deletion_conflict"

    def __init__(self, message: str, *, blocked: list[dict[str, Any]] | None = None, not_found: list[str] | None = None):
        super().__init__(message)
        self.blocked = blocked or []
        self.not_found = not_found or []


class JobManualSentConflictError(ValueError):
    code = "manual_sent_conflict"

    def __init__(self, message: str, *, blocked: list[dict[str, Any]] | None = None, not_found: list[str] | None = None):
        super().__init__(message)
        self.blocked = blocked or []
        self.not_found = not_found or []


def _sqlite_readonly_uri(path: Path) -> str:
    """Build a percent-encoded SQLite read-only URI safe for '#', '?', '%' and CJK paths."""
    return f"{path.resolve().as_uri()}?mode=ro"


def get_db(db_path: Path | None = None) -> sqlite3.Connection:
    """Get a database connection, creating tables and migrating only when schema is stale.

    C4：若已有库的 schema 版本落后于当前代码（即将发生迁移），迁移前先自动备份一份。
    已追平 SCHEMA_VERSION 的库走零写锁快路径，避免每次请求重复全表扫描与写事务。
    """
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=15000")
        stored = int(conn.execute("PRAGMA user_version").fetchone()[0] or 0)
        if stored >= SCHEMA_VERSION:
            return conn
        has_jobs = bool(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs' LIMIT 1"
            ).fetchone()
        )
        if has_jobs:
            backup_database(backup_dir=path.parent / "backups", source=path)
        conn.execute("PRAGMA journal_mode=WAL")
        _init_tables(conn)
        return conn
    except Exception:
        conn.close()
        raise


def _backup_if_schema_stale(path: Path) -> None:
    """版本落后的旧库在升级前自动备份一次（失败静默，绝不阻塞启动）。"""
    if not path.exists():
        return
    try:
        probe = sqlite3.connect(_sqlite_readonly_uri(path), uri=True, timeout=15.0)
        try:
            stored = int(probe.execute("PRAGMA user_version").fetchone()[0] or 0)
            has_jobs = bool(
                probe.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs' LIMIT 1"
                ).fetchone()
            )
        finally:
            probe.close()
    except sqlite3.Error:
        return
    # 老库（有表但从未记录版本号，或版本落后）：备份后再交给 _init_tables 迁移。
    # stored==0 且尚无 jobs 表 = 全新库，无需备份；已追平版本也不重复备份。
    if has_jobs and stored < SCHEMA_VERSION:
        backup_database(backup_dir=path.parent / "backups", source=path)


def _init_tables(conn: sqlite3.Connection) -> None:
    """Create tables if they don't exist."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            company TEXT NOT NULL,
            salary TEXT,
            city TEXT,
            experience TEXT,
            education TEXT,
            recruitment_type TEXT DEFAULT 'unknown',
            jd TEXT,
            hr_name TEXT,
            hr_title TEXT,
            hr_active TEXT,
            company_size TEXT,
            company_industry TEXT,
            url TEXT,
            score INTEGER DEFAULT 0,
            score_reason TEXT,
            greeting TEXT,
            status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            action TEXT NOT NULL,
            detail TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (job_id) REFERENCES jobs(id)
        );

        CREATE TABLE IF NOT EXISTS risk_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            detail TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS platform_access_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            platform TEXT NOT NULL DEFAULT 'boss',
            stage TEXT NOT NULL,
            action TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS platform_safety_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            reason TEXT NOT NULL,
            locked_until TEXT NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
        CREATE INDEX IF NOT EXISTS idx_jobs_score ON jobs(score);
        CREATE INDEX IF NOT EXISTS idx_history_job_id ON history(job_id);
        CREATE INDEX IF NOT EXISTS idx_risk_events_type ON risk_events(event_type);
        CREATE INDEX IF NOT EXISTS idx_platform_access_stage_action
            ON platform_access_events(stage, action, created_at);
    """)
    conn.commit()
    _migrate_v1_1(conn)
    _migrate_v1_2(conn)
    _migrate_v1_3(conn)
    _migrate_v1_4(conn)
    _migrate_platform_access_events(conn)
    _init_scoring_runs(conn)
    _init_collection_runs(conn)
    _init_scheduled_collection_runs(conn)
    _migrate_v2_0(conn)
    _migrate_v2_1(conn)
    _migrate_v2_2(conn)
    _migrate_v2_3(conn)
    _migrate_v2_4(conn)
    _migrate_v2_5(conn)
    _migrate_v2_6(conn)
    _migrate_v2_7(conn)
    _migrate_v2_8(conn)
    _migrate_v2_9(conn)
    _migrate_v2_10(conn)
    _migrate_v2_11(conn)
    _migrate_v2_12(conn)
    _migrate_v2_13(conn)
    _stamp_schema_version(conn)


def _stamp_schema_version(conn: sqlite3.Connection) -> None:
    """C4：把当前 schema 版本号写入 PRAGMA user_version（幂等）。"""
    current = int(conn.execute("PRAGMA user_version").fetchone()[0] or 0)
    if current < SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.commit()


def job_exists(conn: sqlite3.Connection, job_id: str) -> bool:
    """Check if a job already exists in the database."""
    row = conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return row is not None


def job_identity_exists(
    conn: sqlite3.Connection,
    source_platform: str,
    source_job_id: str,
    *,
    legacy_job_id: str | None = None,
) -> bool:
    """Check a platform identity while retaining old BOSS id compatibility."""
    source_platform = str(source_platform or "boss").strip() or "boss"
    source_job_id = str(source_job_id or "").strip()
    if not source_job_id:
        return bool(legacy_job_id and job_exists(conn, str(legacy_job_id)))
    row = conn.execute(
        "SELECT 1 FROM jobs WHERE source_platform = ? AND source_job_id = ? LIMIT 1",
        (source_platform, source_job_id),
    ).fetchone()
    if row is not None:
        return True
    if source_platform == "boss":
        fallback_id = str(legacy_job_id or source_job_id)
        return job_exists(conn, fallback_id)
    return False


def _normalize_job_ids(job_ids: Any, *, required: bool = False) -> list[str]:
    if isinstance(job_ids, (str, bytes, dict)) or job_ids is None:
        values = [] if job_ids is None else None
    else:
        try:
            values = list(job_ids)
        except TypeError:
            values = None
    if values is None:
        raise ValueError("岗位 ID 必须是数组")
    normalized: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError("岗位 ID 必须是字符串")
        job_id = value.strip()
        if job_id and job_id not in normalized:
            normalized.append(job_id)
    if len(normalized) > MAX_JOB_IDS:
        raise ValueError(f"一次最多处理 {MAX_JOB_IDS} 个岗位")
    if required and not normalized:
        raise ValueError("岗位 ID 不能为空")
    return normalized


def query_jobs(
    conn: sqlite3.Connection,
    *,
    deleted: str = "active",
    job_ids: Any = None,
    limit: int | None = None,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Query jobs with a single active/recycle-bin semantic."""
    if deleted not in {"active", "only", "all"}:
        raise ValueError("deleted 参数无效")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500):
        raise ValueError("limit 参数无效")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset 参数无效")
    ids = None if job_ids is None else _normalize_job_ids(job_ids, required=True)
    conditions: list[str] = []
    params: list[Any] = []
    if deleted == "active":
        conditions.append("deleted_at IS NULL")
    elif deleted == "only":
        conditions.append("deleted_at IS NOT NULL")
    if ids is not None:
        conditions.append(f"id IN ({','.join('?' for _ in ids)})")
        params.extend(ids)
    where_sql = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    total = int(conn.execute(f"SELECT COUNT(*) AS cnt FROM jobs{where_sql}", params).fetchone()["cnt"])
    query_params = list(params)
    pagination = ""
    if limit is not None:
        pagination = " LIMIT ? OFFSET ?"
        query_params.extend([limit, offset])
    rows = conn.execute(
        f"SELECT * FROM jobs{where_sql} ORDER BY score DESC, created_at DESC{pagination}",
        query_params,
    ).fetchall()
    return [dict(row) for row in rows], total


def _job_rows_by_ids(conn: sqlite3.Connection, job_ids: list[str]) -> list[dict[str, Any]]:
    placeholders = ",".join("?" for _ in job_ids)
    return [dict(row) for row in conn.execute(f"SELECT * FROM jobs WHERE id IN ({placeholders})", job_ids).fetchall()]


def _history_protection_reasons(conn: sqlite3.Connection, job_id: str) -> list[str]:
    actions = {
        str(row["action"] or "").strip().lower()
        for row in conn.execute("SELECT action FROM history WHERE job_id = ?", (job_id,)).fetchall()
    }
    return ["历史中存在发送或回复证据"] if actions & DELETION_PROTECTED_HISTORY_ACTIONS else []


def _scoring_run_conflicts(conn: sqlite3.Connection, job_ids: set[str]) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    rows = conn.execute(
        "SELECT id, status, remaining_job_ids_json FROM scoring_runs WHERE status IN ('running', 'paused')"
    ).fetchall()
    for row in rows:
        try:
            remaining = json.loads(row["remaining_job_ids_json"] or "[]")
        except (TypeError, json.JSONDecodeError):
            remaining = []
        for job_id in sorted(job_ids & {str(value) for value in remaining if str(value)}):
            conflicts.append({
                "job_id": job_id,
                "reasons": ["独立评分任务仍在运行或等待恢复"],
                "scoring_run_id": str(row["id"]),
                "run_status": str(row["status"]),
            })
    return conflicts


def soft_delete_jobs(
    conn: sqlite3.Connection,
    job_ids: Any,
    *,
    confirmed: bool = False,
    reason: str = "用户移入回收站",
) -> dict[str, Any]:
    if confirmed is not True:
        raise JobDeletionConfirmationError("移入回收站需要 confirmed=true")
    ids = _normalize_job_ids(job_ids, required=True)
    run_conflicts = _scoring_run_conflicts(conn, set(ids))
    if run_conflicts:
        raise JobDeletionConflictError("岗位仍被评分任务引用，请先结束该评分任务", blocked=run_conflicts)
    rows = _job_rows_by_ids(conn, ids)
    found_ids = {str(row["id"]) for row in rows}
    active_rows = [row for row in rows if row.get("deleted_at") is None]
    delete_reason = str(reason or "用户移入回收站").strip()[:240]
    with conn:
        for row in active_rows:
            job_id = str(row["id"])
            conn.execute(
                "UPDATE jobs SET deleted_at = CURRENT_TIMESTAMP, deleted_reason = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND deleted_at IS NULL",
                (delete_reason, job_id),
            )
            conn.execute(
                "INSERT INTO history (job_id, action, detail) VALUES (?, 'soft_deleted', ?)",
                (job_id, delete_reason),
            )
    return {
        "requested_count": len(ids),
        "affected_count": len(active_rows),
        "not_found": [job_id for job_id in ids if job_id not in found_ids],
    }


def restore_jobs(conn: sqlite3.Connection, job_ids: Any, *, confirmed: bool = False) -> dict[str, Any]:
    if confirmed is not True:
        raise JobDeletionConfirmationError("恢复岗位需要 confirmed=true")
    ids = _normalize_job_ids(job_ids, required=True)
    rows = _job_rows_by_ids(conn, ids)
    found_ids = {str(row["id"]) for row in rows}
    deleted_rows = [row for row in rows if row.get("deleted_at") is not None]
    with conn:
        for row in deleted_rows:
            job_id = str(row["id"])
            conn.execute(
                "UPDATE jobs SET deleted_at = NULL, deleted_reason = NULL, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND deleted_at IS NOT NULL",
                (job_id,),
            )
            conn.execute(
                "INSERT INTO history (job_id, action, detail) VALUES (?, 'restored', ?)",
                (job_id, "用户从回收站恢复岗位"),
            )
    return {
        "requested_count": len(ids),
        "affected_count": len(deleted_rows),
        "not_found": [job_id for job_id in ids if job_id not in found_ids],
        "already_active": [str(row["id"]) for row in rows if row.get("deleted_at") is None],
    }


def mark_external_jobs_sent(conn: sqlite3.Connection, job_ids: Any, *, confirmed: bool = False) -> dict[str, Any]:
    """Record user-confirmed sends for collection-only platforms without automating them."""
    if confirmed is not True:
        raise JobDeletionConfirmationError("标记已发送需要 confirmed=true")
    ids = _normalize_job_ids(job_ids, required=True)
    rows = _job_rows_by_ids(conn, ids)
    found_ids = {str(row["id"]) for row in rows}
    not_found = [job_id for job_id in ids if job_id not in found_ids]
    if not_found:
        raise JobManualSentConflictError("存在不存在的岗位，未执行标记", not_found=not_found)

    completed_statuses = {
        "sent", "replied", "resume_sent", "needs_resume", "follow_up_sent",
        "interview", "offer", "hr_rejected", "closed",
    }
    already_sent: list[str] = []
    blocked: list[dict[str, Any]] = []
    pending_rows: list[dict[str, Any]] = []
    for row in rows:
        job_id = str(row["id"])
        reasons: list[str] = []
        platform = str(row.get("source_platform") or "boss")
        current_status = str(row.get("status") or "")
        if row.get("deleted_at") is not None:
            reasons.append("岗位已进入回收站")
        if platform not in EXTERNAL_MANUAL_SEND_PLATFORMS:
            reasons.append("仅智联招聘和前程无忧支持手动标记已发送")
        if not reasons and current_status in completed_statuses:
            already_sent.append(job_id)
            continue
        if not reasons:
            try:
                validate_job_status_transition(current_status, "sent", via="manual_external")
            except ValueError as exc:
                reasons.append(str(exc))
        if reasons:
            blocked.append({"job_id": job_id, "reasons": reasons})
        else:
            pending_rows.append(row)
    if blocked:
        raise JobManualSentConflictError("存在不允许手动标记的岗位，批量操作已整体拒绝", blocked=blocked)

    platform_labels = {"zhilian": "智联招聘", "51job": "前程无忧"}
    with conn:
        for row in pending_rows:
            job_id = str(row["id"])
            platform = str(row.get("source_platform") or "")
            detail = f"用户在{platform_labels[platform]}完成投递后手动标记"
            conn.execute(
                "UPDATE jobs SET status = 'sent', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND deleted_at IS NULL",
                (job_id,),
            )
            conn.execute(
                "INSERT INTO history (job_id, action, detail) VALUES (?, 'manual_sent', ?)",
                (job_id, detail),
            )
    return {
        "requested_count": len(ids),
        "affected_count": len(pending_rows),
        "already_sent": already_sent,
    }


def permanent_delete_jobs(
    conn: sqlite3.Connection,
    job_ids: Any,
    *,
    confirmed: bool = False,
    confirmation: str = "",
) -> dict[str, Any]:
    if confirmed is not True or confirmation != "PERMANENT_DELETE":
        raise JobDeletionConfirmationError("永久删除需要 confirmed=true 和 confirmation=PERMANENT_DELETE")
    ids = _normalize_job_ids(job_ids, required=True)
    run_conflicts = _scoring_run_conflicts(conn, set(ids))
    if run_conflicts:
        raise JobDeletionConflictError("岗位仍被评分任务引用，请先结束该评分任务", blocked=run_conflicts)
    rows = _job_rows_by_ids(conn, ids)
    found_ids = {str(row["id"]) for row in rows}
    not_found = [job_id for job_id in ids if job_id not in found_ids]
    if not_found:
        raise JobDeletionConflictError("存在不存在的岗位，未执行永久删除", not_found=not_found)
    not_deleted = [str(row["id"]) for row in rows if row.get("deleted_at") is None]
    if not_deleted:
        raise JobDeletionConflictError(
            "只能永久删除回收站中的岗位",
            blocked=[{"job_id": job_id, "reasons": ["岗位不在回收站"]} for job_id in not_deleted],
        )
    blocked: list[dict[str, Any]] = []
    for row in rows:
        reasons: list[str] = []
        if str(row.get("status") or "") in DELETION_PROTECTED_STATUSES:
            reasons.append(f"当前状态为 {row['status']}")
        reasons.extend(_history_protection_reasons(conn, str(row["id"])))
        if reasons:
            blocked.append({"job_id": str(row["id"]), "reasons": reasons})
    if blocked:
        raise JobDeletionConflictError("存在受保护岗位，批量永久删除已整体拒绝", blocked=blocked)
    with conn:
        placeholders = ",".join("?" for _ in ids)
        conn.execute(f"DELETE FROM history WHERE job_id IN ({placeholders})", ids)
        # 收尾 Batch B：同步清理来源观察、简历版本与会话关联，避免孤儿记录（软删除/恢复不受影响）
        conn.execute(f"DELETE FROM job_source_observations WHERE job_id IN ({placeholders})", ids)
        conn.execute(f"DELETE FROM resumes WHERE job_id IN ({placeholders})", ids)
        conn.execute(f"UPDATE conversations SET job_id = NULL, match_status = 'unmatched' WHERE job_id IN ({placeholders})", ids)
        cursor = conn.execute(f"DELETE FROM jobs WHERE id IN ({placeholders}) AND deleted_at IS NOT NULL", ids)
        if cursor.rowcount != len(ids):
            raise JobDeletionConflictError("永久删除数量校验失败，事务已回滚")
    return {"requested_count": len(ids), "affected_count": len(ids)}


def _migrate_v2_9(conn: sqlite3.Connection) -> None:
    """推荐页来源追踪（推荐计划 Batch C，幂等）：

    - jobs.source_channel：岗位主来源/首次来源（默认 search，兼容旧查询）；
    - job_source_observations：全部来源观察（同一岗位可同时来自搜索流与推荐页）。
    回填：现有岗位统一 source_channel='search'，并各建一条 search observation。
    """
    cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "source_channel" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN source_channel TEXT NOT NULL DEFAULT 'search'")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS job_source_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            source_platform TEXT NOT NULL,
            source_channel TEXT NOT NULL,
            source_label TEXT NOT NULL,
            source_keyword TEXT NOT NULL DEFAULT '',
            source_city TEXT NOT NULL DEFAULT '',
            source_city_code TEXT NOT NULL DEFAULT '',
            collection_run_id TEXT NOT NULL DEFAULT '',
            first_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            seen_count INTEGER NOT NULL DEFAULT 1,
            UNIQUE(job_id, source_platform, source_channel, source_keyword, source_city),
            FOREIGN KEY (job_id) REFERENCES jobs(id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_job_source_observations_job ON job_source_observations(job_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_job_source_observations_channel "
        "ON job_source_observations(source_platform, source_channel, last_seen_at)"
    )
    # 回填旧岗位：source_channel 统一 search（不猜成推荐来源）
    conn.execute(
        "UPDATE jobs SET source_channel = 'search' WHERE source_channel IS NULL OR source_channel = ''"
    )
    # 旧岗位逐行幂等回填 search observation（部分回填中断后重启可补齐；
    # 不覆盖已有任何 observation，包括 recommendation）
    conn.execute(
        """
        INSERT OR IGNORE INTO job_source_observations
            (job_id, source_platform, source_channel, source_label,
             source_keyword, source_city, source_city_code)
        SELECT
            id,
            COALESCE(source_platform, 'boss'),
            'search',
            '搜索流',
            COALESCE(source_keyword, ''),
            COALESCE(city, ''),
            COALESCE(source_city_code, '')
        FROM jobs
        """
    )
    conn.commit()


def _migrate_v2_10(conn: sqlite3.Connection) -> None:
    """评分可观测性（评分事故后续，幂等）：

    - scoring_runs.resume_source / resume_sha256：记录每次评分用的简历来源与内容
      指纹，使"这次评分用的是哪份简历"可审计（2026-09 模板污染事故藏 29 天的根因）；
    - jobs.scored_at：岗位最后一次被评分的时间。
    均可空/带默认值，旧数据不回填（无法追认）。
    """
    run_cols = {row[1] for row in conn.execute("PRAGMA table_info(scoring_runs)").fetchall()}
    if "resume_source" not in run_cols:
        conn.execute("ALTER TABLE scoring_runs ADD COLUMN resume_source TEXT NOT NULL DEFAULT ''")
    if "resume_sha256" not in run_cols:
        conn.execute("ALTER TABLE scoring_runs ADD COLUMN resume_sha256 TEXT NOT NULL DEFAULT ''")
    job_cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "scored_at" not in job_cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN scored_at TIMESTAMP")
    conn.commit()


def _migrate_v2_11(conn: sqlite3.Connection) -> None:
    """公司画像字段（公司形象增强方案，幂等）：

    - jobs.company_logo_path / company_logo_url：公司 Logo 本地落盘路径（data/assets/logos/，
      按公司名 hash 去重）与 BOSS 图床原始 URL 留档；
    - jobs.company_intro / company_intro_url：BOSS 公司主页的公司简介文本与主页链接。
    均可空，旧数据不回填（由 company-enrich 命令按需补抓）。
    """
    job_cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    for column in ("company_logo_path", "company_logo_url", "company_intro", "company_intro_url"):
        if column not in job_cols:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {column} TEXT")
    conn.commit()


def _migrate_v2_12(conn: sqlite3.Connection) -> None:
    """HR 画像字段（招聘者形象方案，幂等）：

    - jobs.hr_avatar_path / hr_avatar_url：HR 头像本地落盘路径与 BOSS 图床 URL 留档。
    hr_name/hr_title/hr_active 列 v1 起已存在，无需迁移。旧数据不回填
    （company-enrich 样本页顺路补少量，新采集自动带）。
    """
    job_cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    for column in ("hr_avatar_path", "hr_avatar_url"):
        if column not in job_cols:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {column} TEXT")
    conn.commit()


def _migrate_v2_13(conn: sqlite3.Connection) -> None:
    """约面准备卡（Interview Prep Card，幂等）：按岗位持久化备考提纲与用户面试笔记。"""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS interview_preps (
            job_id TEXT PRIMARY KEY REFERENCES jobs(id),
            source TEXT NOT NULL DEFAULT 'rule',
            opening_pitch TEXT DEFAULT '',
            core_questions_json TEXT DEFAULT '[]',
            gap_defenses_json TEXT DEFAULT '[]',
            reverse_questions_json TEXT DEFAULT '[]',
            notes TEXT DEFAULT '',
            markdown TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    conn.commit()


def record_job_source_observation(
    conn: sqlite3.Connection,
    *,
    job_id: str,
    source_platform: str,
    source_channel: str,
    source_label: str = "",
    source_keyword: str = "",
    source_city: str = "",
    source_city_code: str = "",
    collection_run_id: str = "",
) -> None:
    """Insert or update one logical source observation without changing job status.

    重复观察更新 last_seen_at/seen_count/collection_run_id；不触碰岗位状态、
    评分、招呼语或简历字段。失败由调用方降级为 warning，不阻断采集。
    """
    from openjob.collection.models import COLLECTION_CHANNEL_LABELS

    label = source_label or COLLECTION_CHANNEL_LABELS.get(source_channel, source_channel)
    conn.execute(
        """
        INSERT INTO job_source_observations
            (job_id, source_platform, source_channel, source_label,
             source_keyword, source_city, source_city_code, collection_run_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(job_id, source_platform, source_channel, source_keyword, source_city)
        DO UPDATE SET
            last_seen_at = CURRENT_TIMESTAMP,
            seen_count = seen_count + 1,
            collection_run_id = excluded.collection_run_id
        """,
        (str(job_id), str(source_platform), str(source_channel), str(label),
         str(source_keyword or ""), str(source_city or ""), str(source_city_code or ""),
         str(collection_run_id or "")),
    )
    conn.commit()


def get_job_source_summaries(
    conn: sqlite3.Connection,
    job_ids: list[str],
) -> dict[str, dict[str, Any]]:
    """Return channel labels and latest observation metadata keyed by job id."""
    if not job_ids:
        return {}
    placeholders = ",".join("?" for _ in job_ids)
    rows = conn.execute(
        f"""
        SELECT job_id, source_platform, source_channel, source_label,
               source_keyword, source_city, source_city_code,
               first_seen_at, last_seen_at, seen_count
        FROM job_source_observations
        WHERE job_id IN ({placeholders})
        ORDER BY first_seen_at ASC, id ASC
        """,
        [str(job_id) for job_id in job_ids],
    ).fetchall()
    summaries: dict[str, dict[str, Any]] = {}
    for row in rows:
        job_id = str(row["job_id"])
        summary = summaries.setdefault(job_id, {
            "source_channels": [],
            "source_labels": [],
            "source_observations": [],
        })
        if row["source_channel"] not in summary["source_channels"]:
            summary["source_channels"].append(row["source_channel"])
            summary["source_labels"].append(row["source_label"])
        summary["source_observations"].append({
            "channel": row["source_channel"],
            "label": row["source_label"],
            "keyword": row["source_keyword"],
            "city": row["source_city"],
            "first_seen_at": row["first_seen_at"],
            "last_seen_at": row["last_seen_at"],
            "seen_count": int(row["seen_count"] or 1),
        })
    return summaries


def insert_job_if_new(conn: sqlite3.Connection, job: dict[str, Any]) -> bool:
    """Insert a job atomically and return True only when a row was inserted.

    recruitment_type 一律在入库时按统一分类器重算：平台侧猜测（JS 关键词正则）
    不可靠，数据库为准（实习 = 标题/日薪信号；正式岗 = 月薪/社招/全职信号）。
    """
    from openjob.collection.models import classify_recruitment_type

    title = str(job.get("title") or "")
    values = {
        "id": str(job.get("id") or ""),
        "title": title,
        "company": str(job.get("company") or ""),
        "salary": job.get("salary", ""),
        "city": job.get("city", ""),
        "experience": job.get("experience", ""),
        "education": job.get("education", ""),
        "recruitment_type": classify_recruitment_type(
            title,
            str(job.get("experience") or ""),
            str(job.get("jd") or ""),
            str(job.get("salary") or ""),
        ),
        "jd": job.get("jd", ""),
        "hr_name": job.get("hr_name", ""),
        "hr_title": job.get("hr_title", ""),
        "hr_active": job.get("hr_active", ""),
        "hr_avatar_path": job.get("hr_avatar_path", ""),
        "hr_avatar_url": job.get("hr_avatar_url", ""),
        "company_size": job.get("company_size", ""),
        "company_industry": job.get("company_industry", ""),
        "company_logo_path": job.get("company_logo_path", ""),
        "company_logo_url": job.get("company_logo_url", ""),
        "company_intro": job.get("company_intro", ""),
        "company_intro_url": job.get("company_intro_url", ""),
        "url": job.get("url", ""),
        "source_platform": str(job.get("source_platform") or "boss"),
        "source_job_id": str(job.get("source_job_id") or "") or None,
        "source_keyword": job.get("source_keyword", ""),
        "source_city_code": job.get("source_city_code", ""),
    }
    from openjob.collection.models import COLLECTION_CHANNEL_LABELS

    channel = str(job.get("source_channel") or "").strip()
    if not channel:
        channel = "search"  # 兼容旧调用未传字段
    if channel not in COLLECTION_CHANNEL_LABELS:
        raise ValueError(f"非法来源通道：{channel}")
    if channel == "recommendation" and str(job.get("source_platform") or "boss") != "boss":
        raise ValueError(f"{job.get('source_platform')} 平台不支持推荐页来源")
    values["source_channel"] = channel
    cursor = conn.execute(
        """
        INSERT OR IGNORE INTO jobs (
            id, title, company, salary, city, experience, education, recruitment_type, jd,
            hr_name, hr_title, hr_active, company_size, company_industry, url,
            source_platform, source_job_id, source_keyword, source_city_code, source_channel,
            company_logo_path, company_logo_url, company_intro, company_intro_url,
            hr_avatar_path, hr_avatar_url
        ) VALUES (
            :id, :title, :company, :salary, :city, :experience, :education, :recruitment_type, :jd,
            :hr_name, :hr_title, :hr_active, :company_size, :company_industry, :url,
            :source_platform, :source_job_id, :source_keyword, :source_city_code, :source_channel,
            :company_logo_path, :company_logo_url, :company_intro, :company_intro_url,
            :hr_avatar_path, :hr_avatar_url
        )
        """,
        values,
    )
    inserted = cursor.rowcount == 1
    # 来源观察责任层唯一化（收尾 Batch A）：observation 由 _SharedProcessor 按
    # 采集候选明确记录；本函数不再隐式记录，避免首次新岗位 seen_count 被翻倍。
    conn.commit()
    return inserted


def insert_job(conn: sqlite3.Connection, job: dict[str, Any]) -> bool:
    """Backward-compatible insert entry point; returns whether it was new."""
    return insert_job_if_new(conn, job)


def update_job_hr_snapshot(
    conn: sqlite3.Connection,
    job_id: str,
    *,
    hr_name: str,
    hr_title: str,
    hr_active: str,
    hr_avatar_path: str = "",
    hr_avatar_url: str = "",
) -> bool:
    """把样本详情页顺路提取的 HR 信息写回该岗位行（company-enrich 用）。

    只补空不覆盖：已有 hr_name 的岗位说明近期采集过，不回退。
    """
    cursor = conn.execute(
        """
        UPDATE jobs SET
            hr_name = COALESCE(NULLIF(hr_name, ''), ?),
            hr_title = COALESCE(NULLIF(hr_title, ''), ?),
            hr_active = COALESCE(NULLIF(hr_active, ''), ?),
            hr_avatar_path = COALESCE(NULLIF(hr_avatar_path, ''), ?),
            hr_avatar_url = COALESCE(NULLIF(hr_avatar_url, ''), ?),
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND deleted_at IS NULL
        """,
        (hr_name, hr_title, hr_active, hr_avatar_path, hr_avatar_url, job_id),
    )
    conn.commit()
    return cursor.rowcount == 1


def update_company_profile(
    conn: sqlite3.Connection,
    company: str,
    *,
    intro: str,
    intro_url: str,
    logo_path: str | None = None,
    logo_url: str | None = None,
) -> int:
    """把一家公司的简介/Logo 回填到其名下全部有效岗位（company-enrich 用）。

    简介/主页链接总是覆盖（回填目标就是缺失行）；Logo 用 COALESCE 只补空，
    不覆盖采集时已落盘的结果。返回受影响行数。
    """
    cursor = conn.execute(
        """
        UPDATE jobs SET
            company_intro = ?,
            company_intro_url = ?,
            company_logo_path = COALESCE(NULLIF(company_logo_path, ''), ?),
            company_logo_url = COALESCE(NULLIF(company_logo_url, ''), ?),
            updated_at = CURRENT_TIMESTAMP
        WHERE company = ? AND deleted_at IS NULL
        """,
        (intro, intro_url, logo_path or "", logo_url or "", company),
    )
    conn.commit()
    return cursor.rowcount


def companies_missing_intro(conn: sqlite3.Connection, limit: int | None = None) -> list[dict[str, Any]]:
    """列出缺简介的 BOSS 公司（含岗位数与一条样本详情页 URL，供回填访问）。"""
    sql = """
        SELECT company, COUNT(*) AS job_count,
               MAX(created_at) AS latest_job_at,
               (SELECT url FROM jobs j2
                 WHERE j2.company = j1.company AND j2.deleted_at IS NULL
                   AND j2.source_platform = 'boss'
                   AND j2.url LIKE 'https://www.zhipin.com/job_detail/%'
                 ORDER BY j2.created_at DESC LIMIT 1) AS sample_url
        FROM jobs j1
        WHERE j1.deleted_at IS NULL AND j1.source_platform = 'boss'
          AND (j1.company_intro IS NULL OR j1.company_intro = '')
        GROUP BY j1.company
        ORDER BY job_count DESC, latest_job_at DESC
    """
    if limit is not None:
        sql += " LIMIT ?"
        rows = conn.execute(sql, (limit,)).fetchall()
    else:
        rows = conn.execute(sql).fetchall()
    return [dict(row) for row in rows]


def update_job_score(conn: sqlite3.Connection, job_id: str, score: int, reason: str) -> None:
    """Update job matching score."""
    conn.execute(
        "UPDATE jobs SET score = ?, score_reason = ?, scored_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND deleted_at IS NULL",
        (score, reason, job_id)
    )
    conn.commit()


def update_job_greeting(
    conn: sqlite3.Connection,
    job_id: str,
    greeting: str,
    *,
    fact_status: str = "unverified",
    source_json: str | None = None,
    fact_error: str | None = None,
) -> None:
    """Update greeting plus its authoritative-source verification metadata.

    Manual edits/default platform text are unverified by default and therefore
    cannot be sent until a verified OpenJob draft replaces them.
    """
    status = str(fact_status or "unverified").strip().lower()
    if status not in GREETING_FACT_STATUSES:
        raise ValueError("招呼语事实状态非法")
    conn.execute(
        "UPDATE jobs SET greeting = ?, greeting_fact_status = ?, greeting_source_json = ?, "
        "greeting_fact_error = ?, updated_at = CURRENT_TIMESTAMP "
        "WHERE id = ? AND deleted_at IS NULL",
        (greeting, status, source_json, fact_error, job_id),
    )
    conn.commit()


def update_job_greeting_facts(
    conn: sqlite3.Connection,
    job_id: str,
    *,
    fact_status: str = "unverified",
    source_json: str | None = None,
    fact_error: str | None = None,
) -> None:
    """Update greeting verification metadata without replacing the greeting text.

    Kept separate from :func:`update_job_greeting` so callers that only need to
    persist a generated string remain backward compatible with the historical
    three-argument API.
    """
    status = str(fact_status or "unverified").strip().lower()
    if status not in GREETING_FACT_STATUSES:
        raise ValueError("招呼语事实状态非法")
    conn.execute(
        "UPDATE jobs SET greeting_fact_status = ?, greeting_source_json = ?, "
        "greeting_fact_error = ?, updated_at = CURRENT_TIMESTAMP "
        "WHERE id = ? AND deleted_at IS NULL",
        (status, source_json, fact_error, job_id),
    )
    conn.commit()


def update_job_status(conn: sqlite3.Connection, job_id: str, status: str) -> None:
    """Raw status writer. Business code must use :func:`transition_job_status`."""
    conn.execute(
        "UPDATE jobs SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND deleted_at IS NULL",
        (status, job_id)
    )
    conn.commit()


def transition_job_status(
    conn: sqlite3.Connection,
    job_id: str,
    status: str,
    *,
    via: str = "standard",
    closed_reason: str | None = None,
) -> None:
    """Whitelisted status transition (WP-S0/A2).

    Illegal transitions raise :class:`IllegalJobStatusTransition` and leave the
    original status untouched; same-status rewrites stay idempotent.
    Entering ``interview`` stamps ``interview_at`` (first time only); entering
    ``closed`` stamps ``closed_at``/``closed_reason``.
    """
    row = conn.execute(
        "SELECT status FROM jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)
    ).fetchone()
    if row is not None:
        validate_job_status_transition(str(row["status"] or ""), str(status), via=via)
    with conn:
        if status == "interview":
            conn.execute(
                "UPDATE jobs SET status = ?, interview_at = COALESCE(interview_at, CURRENT_TIMESTAMP), "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND deleted_at IS NULL",
                (status, job_id),
            )
        elif status == "closed":
            conn.execute(
                "UPDATE jobs SET status = ?, closed_at = CURRENT_TIMESTAMP, "
                "closed_reason = COALESCE(NULLIF(?, ''), closed_reason), "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND deleted_at IS NULL",
                (status, str(closed_reason or ""), job_id),
            )
        else:
            conn.execute(
                "UPDATE jobs SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND deleted_at IS NULL",
                (status, job_id),
            )


def record_job_reply(
    conn: sqlite3.Connection,
    job_id: str,
    snippet: str = "",
    *,
    replied_at: str | None = None,
) -> None:
    """A1 投后回流：登记一次 HR 回复事件（首响时间、计数、≤60字摘要）。

    重复扫描由调用方（指纹去重）保证不重复进入本函数。
    """
    snippet = str(snippet or "").strip()[:60]
    if replied_at:
        conn.execute(
            "UPDATE jobs SET reply_count = COALESCE(reply_count, 0) + 1, "
            "last_reply_snippet = ?, replied_at = COALESCE(replied_at, ?), updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND deleted_at IS NULL",
            (snippet, replied_at, job_id),
        )
    else:
        conn.execute(
            "UPDATE jobs SET reply_count = COALESCE(reply_count, 0) + 1, "
            "last_reply_snippet = ?, replied_at = COALESCE(replied_at, CURRENT_TIMESTAMP), "
            "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND deleted_at IS NULL",
            (snippet, job_id),
        )
    conn.commit()


def upsert_conversation(
    conn: sqlite3.Connection,
    *,
    platform: str,
    fingerprint: str,
    hr_name: str = "",
    company: str = "",
    snippet: str = "",
    job_id: str | None,
    match_status: str,
) -> int | None:
    """登记/更新一次监测到的会话（指纹唯一，重复扫描幂等）。

    已处置（resolved/dismissed）的会话不再回退为 pending。
    返回会话行 id；新建且命中 UNIQUE 冲突时仍返回现有 id。
    """
    platform_str = str(platform or "boss")
    fingerprint_str = str(fingerprint)
    hr_name_str = str(hr_name or "")
    company_str = str(company or "")
    match_status_str = str(match_status)
    snippet = str(snippet or "").strip()[:60]
    with conn:
        conn.execute(
            """
            INSERT INTO conversations
                (platform, fingerprint, hr_name, company, last_message_snippet, job_id, match_status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(platform, fingerprint) DO UPDATE SET
                hr_name = excluded.hr_name,
                company = excluded.company,
                last_message_snippet = excluded.last_message_snippet,
                job_id = COALESCE(excluded.job_id, conversations.job_id),
                match_status = excluded.match_status,
                updated_at = CURRENT_TIMESTAMP
            WHERE conversations.handle_status = 'pending'
            """,
            (platform_str, fingerprint_str, hr_name_str, company_str, snippet, job_id, match_status_str),
        )
        row = conn.execute(
            "SELECT id FROM conversations WHERE platform = ? AND fingerprint = ?",
            (platform_str, fingerprint_str),
        ).fetchone()
    return int(row["id"]) if row else None


def set_conversation_handle_status(
    conn: sqlite3.Connection,
    conversation_id: int,
    handle_status: str,
) -> bool:
    """更新会话处置状态（pending → resolved | dismissed）。"""
    if handle_status not in {"pending", "resolved", "dismissed"}:
        raise ValueError("会话处置状态非法")
    cursor = conn.execute(
        "UPDATE conversations SET handle_status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (handle_status, int(conversation_id)),
    )
    conn.commit()
    return cursor.rowcount == 1


def link_conversation(
    conn: sqlite3.Connection,
    conversation_id: int,
    job_id: str,
) -> bool:
    """A3 人工关联：把未匹配/歧义会话绑定到指定岗位（仅 pending 会话可关联）。"""
    cursor = conn.execute(
        """
        UPDATE conversations
        SET job_id = ?, match_status = 'matched', updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND handle_status = 'pending'
        """,
        (str(job_id), int(conversation_id)),
    )
    conn.commit()
    return cursor.rowcount == 1


def list_conversations(
    conn: sqlite3.Connection,
    *,
    handle_status: str | None = "pending",
    limit: int = 100,
) -> list[dict]:
    """列出会话（可按处置状态过滤，联岗位摘要；按更新时间倒序）。"""
    sql = (
        "SELECT c.*, j.company AS job_company, j.title AS job_title, j.status AS job_status "
        "FROM conversations c LEFT JOIN jobs j ON j.id = c.job_id"
    )
    params: list[Any] = []
    if handle_status:
        sql += " WHERE c.handle_status = ?"
        params.append(handle_status)
    sql += " ORDER BY c.updated_at DESC LIMIT ?"
    params.append(int(limit))
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def get_conversation(conn: sqlite3.Connection, conversation_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM conversations WHERE id = ?", (int(conversation_id),)).fetchone()
    return dict(row) if row else None


def add_history(conn: sqlite3.Connection, job_id: str, action: str, detail: str = "") -> None:
    """Add a history record."""
    conn.execute(
        "INSERT INTO history (job_id, action, detail) VALUES (?, ?, ?)",
        (job_id, action, detail)
    )
    conn.commit()


def get_jobs_by_status(conn: sqlite3.Connection, status: str) -> list[dict]:
    """Get all jobs with a given status."""
    rows = conn.execute(
        "SELECT * FROM jobs WHERE status = ? AND deleted_at IS NULL ORDER BY score DESC", (status,)
    ).fetchall()
    return [dict(row) for row in rows]


def get_jobs_pending_confirmation(conn: sqlite3.Connection) -> list[dict]:
    """Get selected jobs whose greeting workflow is not complete."""
    rows = conn.execute("""
        SELECT * FROM jobs
        WHERE status IN ('ready', 'approved')
          AND deleted_at IS NULL
          AND (greeting IS NULL OR TRIM(greeting) = '')
        ORDER BY score DESC
    """).fetchall()
    return [dict(row) for row in rows]


def get_jobs_ready_to_send(conn: sqlite3.Connection, *, boss_default: bool = False) -> list[dict]:
    """Get jobs that have generated greetings and are ready to send.

    boss_default=True：招聘者用 Boss 账号自带默认招呼语直接发送（不经过 OpenJob
    生成链路，无文本可校验）——放宽问候语与事实门，仍限 ready/approved/error
    且未删除；发送纪律（额度/时间窗/间隔）不变。
    """
    if boss_default:
        rows = conn.execute("""
            SELECT * FROM jobs
            WHERE status IN ('ready', 'approved', 'error')
              AND deleted_at IS NULL
            ORDER BY score DESC
        """).fetchall()
        return [dict(row) for row in rows]
    rows = conn.execute("""
        SELECT * FROM jobs
        WHERE status IN ('ready', 'approved')
          AND deleted_at IS NULL
          AND greeting IS NOT NULL
          AND TRIM(greeting) != ''
          AND greeting_fact_status = 'verified'
        ORDER BY score DESC
    """).fetchall()
    return [dict(row) for row in rows]



def get_jobs_with_delivery_backlog(conn: sqlite3.Connection) -> list[dict]:
    """Return previously selected greeting rows that need delivery reconciliation.

    This is intentionally broader than ``get_jobs_ready_to_send``: legacy rows
    created before fact provenance existed are surfaced to the full-workflow
    reconciliation step, where the sender's final safety boundary still blocks
    anything not verified.  They must not be treated as directly sendable by
    API/UI code.
    """
    rows = conn.execute("""
        SELECT * FROM jobs
        WHERE status IN ('ready', 'approved')
          AND deleted_at IS NULL
          AND greeting IS NOT NULL
          AND TRIM(greeting) != ''
        ORDER BY score DESC
    """).fetchall()
    return [dict(row) for row in rows]

def get_jobs_with_send_errors(conn: sqlite3.Connection) -> list[dict]:
    """Get jobs where greeting sending failed and can be retried."""
    rows = conn.execute("""
        SELECT * FROM jobs
        WHERE status = 'error'
          AND deleted_at IS NULL
          AND greeting IS NOT NULL
          AND TRIM(greeting) != ''
        ORDER BY updated_at DESC, score DESC
    """).fetchall()
    return [dict(row) for row in rows]


def get_pending_scored_jobs(conn: sqlite3.Connection, threshold: int = 60) -> list[dict]:
    """Get jobs that passed scoring and are pending confirmation."""
    rows = conn.execute(
        "SELECT * FROM jobs WHERE status = 'scored' AND deleted_at IS NULL AND score >= ? ORDER BY score DESC",
        (threshold,)
    ).fetchall()
    return [dict(row) for row in rows]


def get_stats(conn: sqlite3.Connection) -> dict[str, int]:
    """Get job status statistics."""
    rows = conn.execute(
        "SELECT status, COUNT(*) as cnt FROM jobs WHERE deleted_at IS NULL GROUP BY status"
    ).fetchall()
    return {row["status"]: row["cnt"] for row in rows}


def _migrate_v1_1(conn: sqlite3.Connection) -> None:
    """Add v1.1 columns if they don't exist."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "quick_score" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN quick_score INTEGER DEFAULT 0")
    if "resume_path" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN resume_path TEXT DEFAULT NULL")
    conn.commit()


def _migrate_v1_2(conn: sqlite3.Connection) -> None:
    """Add recycle-bin metadata without rebuilding or rewriting job rows."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "deleted_at" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN deleted_at TIMESTAMP NULL")
    if "deleted_reason" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN deleted_reason TEXT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_deleted_at ON jobs(deleted_at)")
    conn.commit()


def _migrate_v1_3(conn: sqlite3.Connection) -> None:
    """Add source identity columns without rewriting existing BOSS ids."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    additions = {
        "source_platform": "TEXT NOT NULL DEFAULT 'boss'",
        "source_job_id": "TEXT NULL",
        "source_keyword": "TEXT NULL",
        "source_city_code": "TEXT NULL",
    }
    for name, definition in additions.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {name} {definition}")
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_source_identity
        ON jobs(source_platform, source_job_id)
        WHERE source_job_id IS NOT NULL AND TRIM(source_job_id) <> ''
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_source_platform ON jobs(source_platform)")
    conn.commit()


def _migrate_v1_4(conn: sqlite3.Connection) -> None:
    """Add education and recruitment-type fields without aggressive inference."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "education" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN education TEXT")
    if "recruitment_type" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN recruitment_type TEXT DEFAULT 'unknown'")
    searchable = "COALESCE(title, '') || ' ' || COALESCE(jd, '') || ' ' || COALESCE(experience, '')"
    conn.execute(f"""
        UPDATE jobs SET education = CASE
            WHEN {searchable} LIKE '%博士%' THEN '博士'
            WHEN {searchable} LIKE '%硕士%' THEN '硕士'
            WHEN {searchable} LIKE '%本科%' THEN '本科'
            WHEN {searchable} LIKE '%大专%' OR {searchable} LIKE '%专科%' THEN '大专'
            WHEN {searchable} LIKE '%学历不限%' OR {searchable} LIKE '%不限学历%' THEN '不限'
            ELSE education
        END
        WHERE education IS NULL OR TRIM(education) = ''
    """)
    conn.execute(f"""
        UPDATE jobs SET recruitment_type = CASE
            WHEN {searchable} LIKE '%校招%' OR {searchable} LIKE '%校园招聘%'
              OR {searchable} LIKE '%应届%' OR {searchable} LIKE '%毕业生%'
              OR {searchable} LIKE '%管培生%' OR {searchable} LIKE '%实习生%' THEN 'campus'
            WHEN {searchable} LIKE '%社招%' OR {searchable} LIKE '%社会招聘%' THEN 'experienced'
            ELSE 'unknown'
        END
        WHERE recruitment_type IS NULL OR TRIM(recruitment_type) = '' OR recruitment_type = 'unknown'
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_recruitment_type ON jobs(recruitment_type)")
    conn.commit()


def _migrate_v2_2(conn: sqlite3.Connection) -> None:
    """Reclassify recruitment_type with the 实习/正式岗 rules (salary-aware)."""
    from openjob.collection.models import classify_recruitment_type

    rows = conn.execute(
        "SELECT id, title, experience, jd, salary, recruitment_type FROM jobs"
    ).fetchall()
    changed = 0
    for row in rows:
        new_type = classify_recruitment_type(
            row["title"], row["experience"] or "", row["jd"] or "", row["salary"] or ""
        )
        if new_type != row["recruitment_type"]:
            conn.execute(
                "UPDATE jobs SET recruitment_type = ? WHERE id = ?", (new_type, row["id"])
            )
            changed += 1
    if changed:
        conn.commit()


def _migrate_v2_3(conn: sqlite3.Connection) -> None:
    """Add docx_path to resumes (Word 导出 alongside PDF)."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(resumes)").fetchall()}
    if "docx_path" not in cols:
        conn.execute("ALTER TABLE resumes ADD COLUMN docx_path TEXT")
    conn.commit()


def _migrate_v2_4(conn: sqlite3.Connection) -> None:
    """base_resumes.template_path：保存上传的原始 Word 模板（排版复刻用）。"""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(base_resumes)").fetchall()}
    if "template_path" not in cols:
        conn.execute("ALTER TABLE base_resumes ADD COLUMN template_path TEXT")
    conn.commit()


def _migrate_v2_5(conn: sqlite3.Connection) -> None:
    """resumes 素材库审计字段：库哈希、选中素材快照与候选快照。"""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(resumes)").fetchall()}
    for column in ("material_library_sha256", "material_selection_json", "material_candidates_json"):
        if column not in cols:
            conn.execute(f"ALTER TABLE resumes ADD COLUMN {column} TEXT")
    conn.commit()


def _migrate_v2_6(conn: sqlite3.Connection) -> None:
    """Add greeting provenance and fact-verification state.

    Existing greetings are intentionally unverified so historical/generated text
    cannot silently enter a future batch send after the authoritative-source fix.
    """
    cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    for column, definition in (
        ("greeting_fact_status", "TEXT NOT NULL DEFAULT 'unverified'"),
        ("greeting_source_json", "TEXT"),
        ("greeting_fact_error", "TEXT"),
    ):
        if column not in cols:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {column} {definition}")
    conn.execute(
        "UPDATE jobs SET greeting_fact_status = 'unverified' "
        "WHERE greeting IS NOT NULL AND trim(greeting) != '' "
        "AND (greeting_fact_status IS NULL OR trim(greeting_fact_status) = '')"
    )
    conn.commit()


def _migrate_v2_7(conn: sqlite3.Connection) -> None:
    """A1 投后回流：jobs 回复事实字段 + conversations 会话登记表（幂等）。

    聊天正文不留存：conversations 只保存 ≤60 字摘要与结构化字段（隐私存量最小化）。
    """
    cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "replied_at" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN replied_at TIMESTAMP")
    if "reply_count" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN reply_count INTEGER DEFAULT 0")
    if "last_reply_snippet" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN last_reply_snippet TEXT")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            platform TEXT NOT NULL DEFAULT 'boss',
            fingerprint TEXT NOT NULL,
            hr_name TEXT DEFAULT '',
            company TEXT DEFAULT '',
            last_message_snippet TEXT DEFAULT '',
            job_id TEXT,
            match_status TEXT NOT NULL DEFAULT 'unmatched',
            handle_status TEXT NOT NULL DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(platform, fingerprint),
            FOREIGN KEY (job_id) REFERENCES jobs(id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_conversations_handle ON conversations(handle_status, updated_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_conversations_company_hr ON conversations(company, hr_name)"
    )
    conn.commit()


def _migrate_v2_8(conn: sqlite3.Connection) -> None:
    """A2 面试与终态管理：interview_at / closed_at / closed_reason（幂等）。"""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "interview_at" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN interview_at TIMESTAMP")
    if "closed_at" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN closed_at TIMESTAMP")
    if "closed_reason" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN closed_reason TEXT")
    conn.commit()


def _migrate_platform_access_events(conn: sqlite3.Connection) -> None:
    """Scope PR #66 access counters to a platform without losing old BOSS events."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(platform_access_events)").fetchall()}
    if "platform" not in cols:
        conn.execute("ALTER TABLE platform_access_events ADD COLUMN platform TEXT NOT NULL DEFAULT 'boss'")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_platform_access_platform_stage_action "
        "ON platform_access_events(platform, stage, action, created_at)"
    )
    conn.commit()


def _init_scoring_runs(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS scoring_runs (
            id TEXT PRIMARY KEY,
            task_id TEXT,
            status TEXT NOT NULL,
            options_json TEXT NOT NULL,
            remaining_job_ids_json TEXT NOT NULL,
            progress_json TEXT NOT NULL,
            pause_reason TEXT,
            error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            finished_at TIMESTAMP NULL
        );
        CREATE INDEX IF NOT EXISTS idx_scoring_runs_status ON scoring_runs(status);
        """
    )
    conn.commit()


def _init_collection_runs(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS collection_runs (
            id TEXT PRIMARY KEY,
            task_id TEXT,
            status TEXT NOT NULL,
            options_json TEXT NOT NULL,
            platform_states_json TEXT NOT NULL,
            collected_job_ids_json TEXT NOT NULL,
            current_platform TEXT,
            stop_reason TEXT,
            error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            finished_at TIMESTAMP NULL
        );
        CREATE INDEX IF NOT EXISTS idx_collection_runs_status ON collection_runs(status);
        """
    )
    conn.commit()


def _init_scheduled_collection_runs(conn: sqlite3.Connection) -> None:
    """Keep scheduled-workbench executions separate from collection recovery data."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS scheduled_collection_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            schedule_date TEXT NOT NULL,
            schedule_time TEXT NOT NULL,
            status TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            task_id TEXT,
            new_jobs_count INTEGER NOT NULL DEFAULT 0,
            high_score_count INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            finished_at TIMESTAMP NULL,
            UNIQUE(schedule_date, schedule_time)
        );
        CREATE INDEX IF NOT EXISTS idx_scheduled_collection_runs_date
            ON scheduled_collection_runs(schedule_date, schedule_time);
        """
    )
    conn.commit()


def update_job_quick_score(conn: sqlite3.Connection, job_id: str, quick_score: int) -> None:
    """Update job quick (pre-filter) score."""
    conn.execute(
        "UPDATE jobs SET quick_score = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND deleted_at IS NULL",
        (quick_score, job_id)
    )
    conn.commit()


def reset_ai_filtered_jobs(conn: sqlite3.Connection) -> int:
    """Move only AI-scored low-match jobs back to the pending queue."""
    cursor = conn.execute("""
        UPDATE jobs
        SET status = 'pending', score = 0, score_reason = NULL, updated_at = CURRENT_TIMESTAMP
        WHERE status = 'filtered'
          AND deleted_at IS NULL
          AND COALESCE(score_reason, '') != ''
          AND score_reason NOT LIKE '预筛不通过:%'
          AND score_reason NOT LIKE 'AI评分失败:%'
          AND score_reason NOT LIKE 'AI 评分失败:%'
          AND score_reason NOT LIKE '评分失败:%'
    """)
    conn.commit()
    return cursor.rowcount


def add_risk_event(conn: sqlite3.Connection, event_type: str, detail: str = "") -> None:
    """Record a risk/anti-ban event."""
    conn.execute(
        "INSERT INTO risk_events (event_type, detail) VALUES (?, ?)",
        (event_type, detail)
    )
    conn.commit()


def count_platform_access_today(
    conn: sqlite3.Connection,
    *,
    platform: str = "boss",
    stage: str | None = None,
    action: str | None = None,
) -> int:
    """Count recorded platform page opens during the current local day."""
    clauses = [
        "datetime(created_at, 'localtime') >= datetime('now', 'localtime', 'start of day')",
        "platform = ?",
    ]
    params: list[str] = [str(platform or "boss")]
    if stage:
        clauses.append("stage = ?")
        params.append(stage)
    if action:
        clauses.append("action = ?")
        params.append(action)
    row = conn.execute(
        f"SELECT COUNT(*) AS cnt FROM platform_access_events WHERE {' AND '.join(clauses)}",
        params,
    ).fetchone()
    return int(row["cnt"] if row else 0)


def add_platform_access(
    conn: sqlite3.Connection,
    stage: str,
    action: str,
    *,
    platform: str = "boss",
) -> None:
    """Record one platform page-open attempt without URLs or account data."""
    conn.execute(
        "INSERT INTO platform_access_events (platform, stage, action) VALUES (?, ?, ?)",
        (str(platform or "boss"), stage, action),
    )
    conn.commit()


def set_platform_safety_lock(
    conn: sqlite3.Connection,
    reason: str,
    *,
    minutes: int = 10,
) -> None:
    """Persist a temporary account-safety lock across task and process restarts."""
    locked_until = datetime.now(timezone.utc) + timedelta(minutes=max(int(minutes), 1))
    conn.execute(
        """
        INSERT INTO platform_safety_state (id, reason, locked_until, updated_at)
        VALUES (1, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(id) DO UPDATE SET
            reason = excluded.reason,
            locked_until = excluded.locked_until,
            updated_at = CURRENT_TIMESTAMP
        """,
        (reason, locked_until.isoformat()),
    )
    conn.commit()


def get_active_platform_safety_lock(conn: sqlite3.Connection) -> dict[str, str] | None:
    """Return the active safety lock, clearing it after its cooldown expires."""
    row = conn.execute(
        "SELECT reason, locked_until FROM platform_safety_state WHERE id = 1"
    ).fetchone()
    if not row:
        return None
    try:
        locked_until = datetime.fromisoformat(str(row["locked_until"]))
        if locked_until.tzinfo is None:
            locked_until = locked_until.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        locked_until = datetime.now(timezone.utc)
    if locked_until <= datetime.now(timezone.utc):
        conn.execute("DELETE FROM platform_safety_state WHERE id = 1")
        conn.commit()
        return None
    return {"reason": str(row["reason"]), "locked_until": locked_until.isoformat()}


def get_funnel_stats(conn: sqlite3.Connection, *, today: bool = False) -> dict[str, int]:
    """Get cumulative or local-calendar-day funnel counts for dashboard."""
    time_scope = (
        "datetime(created_at, 'localtime') >= datetime('now', 'localtime', 'start of day')"
        if today else "1 = 1"
    )
    scope = f"deleted_at IS NULL AND ({time_scope})"
    total = conn.execute(f"SELECT COUNT(*) as cnt FROM jobs WHERE {scope}").fetchone()["cnt"]
    prefilter_passed = conn.execute(f"""
        SELECT COUNT(*) as cnt FROM jobs
        WHERE {scope}
          AND (status != 'filtered' OR (status = 'filtered' AND score > 0))
    """).fetchone()["cnt"]
    ai_scored = conn.execute(f"""
        SELECT COUNT(*) as cnt FROM jobs
        WHERE {scope}
          AND (
            status IN (
                'scored', 'ready', 'approved', 'rejected', 'sent', 'replied',
                'resume_sent', 'needs_resume', 'follow_up_sent',
                'interview', 'offer', 'hr_rejected', 'closed'
            )
            OR (
                status = 'filtered'
                AND COALESCE(score_reason, '') != ''
                AND score_reason NOT LIKE '预筛不通过:%'
                AND score_reason NOT LIKE 'AI评分失败%'
                AND score_reason NOT LIKE 'AI 评分失败%'
                AND score_reason NOT LIKE '评分失败%'
            )
          )
    """).fetchone()["cnt"]
    approved = conn.execute(
        f"SELECT COUNT(*) as cnt FROM jobs WHERE {scope} AND status IN "
        "('approved', 'sent', 'replied', 'resume_sent', 'needs_resume', 'follow_up_sent', 'interview', 'offer', 'hr_rejected', 'closed')"
    ).fetchone()["cnt"]
    sent = conn.execute(
        f"SELECT COUNT(*) as cnt FROM jobs WHERE {scope} AND status IN "
        "('sent', 'replied', 'resume_sent', 'needs_resume', 'follow_up_sent', 'interview', 'offer', 'hr_rejected', 'closed')"
    ).fetchone()["cnt"]
    replied = conn.execute(
        f"SELECT COUNT(*) as cnt FROM jobs WHERE {scope} AND status IN "
        "('replied', 'resume_sent', 'needs_resume', 'interview', 'offer', 'hr_rejected', 'closed')"
    ).fetchone()["cnt"]
    resume_sent = conn.execute(f"SELECT COUNT(*) as cnt FROM jobs WHERE {scope} AND status = 'resume_sent'").fetchone()["cnt"]
    needs_resume = conn.execute(f"SELECT COUNT(*) as cnt FROM jobs WHERE {scope} AND status = 'needs_resume'").fetchone()["cnt"]
    resume_generated = conn.execute(f"SELECT COUNT(*) as cnt FROM jobs WHERE {scope} AND resume_path IS NOT NULL AND TRIM(resume_path) != ''").fetchone()["cnt"]
    follow_up = conn.execute(f"SELECT COUNT(*) as cnt FROM jobs WHERE {scope} AND status = 'follow_up_sent'").fetchone()["cnt"]
    rejected = conn.execute(f"SELECT COUNT(*) as cnt FROM jobs WHERE {scope} AND status = 'rejected'").fetchone()["cnt"]
    return {"采集总数": total, "初筛通过": prefilter_passed, "AI评分": ai_scored, "人工确认": approved, "发送": sent, "回复": replied, "简历已发": resume_sent, "待手动发简历": needs_resume, "简历生成": resume_generated, "跟进": follow_up, "拒绝": rejected}


def get_daily_activity(conn: sqlite3.Connection, days: int = 7) -> list[dict]:
    """Get daily activity for last N days (local calendar days)."""
    safe_days = max(1, min(int(days), 365))
    rows = conn.execute("""
        SELECT date(h.created_at, 'localtime') as day, h.action, COUNT(*) as cnt
        FROM history h
        JOIN jobs j ON h.job_id = j.id
        WHERE date(h.created_at, 'localtime') >= date('now', 'localtime', ?)
          AND j.deleted_at IS NULL
        GROUP BY date(h.created_at, 'localtime'), h.action
        ORDER BY day DESC
    """, (f"-{safe_days} days",)).fetchall()
    return [dict(row) for row in rows]


def get_weekly_trends(conn: sqlite3.Connection, days: int = 7) -> list[dict]:
    """近 N 日（本地时区日）采集/评分/投递聚合，供首页趋势图。

    采集 = 当日新增岗位数（jobs.created_at）；评分 = 当日被评分岗位数（jobs.scored_at，
    含重评）；投递 = 当日发送类动作数（history: sent/manual_sent/resume_sent）。
    此前趋势图依赖 history 台账，但采集/评分流程从不写 history，两条线恒为零。
    """
    from datetime import datetime, timedelta

    window = f"-{max(int(days), 1) - 1} days"
    counts: dict[str, dict[str, int]] = {}
    today = datetime.now().astimezone().date()
    for offset in range(max(int(days), 1) - 1, -1, -1):
        day = (today - timedelta(days=offset)).isoformat()
        counts[day] = {"scraped": 0, "scored": 0, "sent": 0}

    queries = {
        "scraped": (
            "SELECT date(created_at, 'localtime') AS day, COUNT(*) AS cnt FROM jobs "
            "WHERE deleted_at IS NULL AND created_at IS NOT NULL "
            "AND date(created_at, 'localtime') >= date('now', 'localtime', ?) GROUP BY day"
        ),
        "scored": (
            "SELECT date(scored_at, 'localtime') AS day, COUNT(*) AS cnt FROM jobs "
            "WHERE deleted_at IS NULL AND scored_at IS NOT NULL "
            "AND date(scored_at, 'localtime') >= date('now', 'localtime', ?) GROUP BY day"
        ),
        "sent": (
            "SELECT date(h.created_at, 'localtime') AS day, COUNT(*) AS cnt "
            "FROM history h JOIN jobs j ON h.job_id = j.id "
            "WHERE h.action IN ('sent', 'manual_sent', 'resume_sent') AND j.deleted_at IS NULL "
            "AND date(h.created_at, 'localtime') >= date('now', 'localtime', ?) GROUP BY day"
        ),
    }
    for key, sql in queries.items():
        for row in conn.execute(sql, (window,)):
            bucket = counts.get(str(row["day"]))
            if bucket is not None:
                bucket[key] = int(row["cnt"])
    return [{"day": day, **counts[day]} for day in counts]


def get_top_companies(conn: sqlite3.Connection, limit: int = 5) -> list[dict]:
    """Get top companies by average score."""
    rows = conn.execute("""
        SELECT company, ROUND(AVG(score), 0) as avg_score, COUNT(*) as job_count
        FROM jobs WHERE deleted_at IS NULL AND score > 0
        GROUP BY company
        ORDER BY avg_score DESC
        LIMIT ?
    """, (limit,)).fetchall()
    return [dict(row) for row in rows]


def get_recent_history(conn: sqlite3.Connection, limit: int = 10) -> list[dict]:
    """Get recent history entries with job info."""
    rows = conn.execute("""
        SELECT h.id, h.job_id, h.action, h.detail, h.created_at, j.company, j.title,
               j.resume_path,
               CASE
                 WHEN h.action = 'resume_failed'
                  AND (
                    (j.resume_path IS NOT NULL AND TRIM(j.resume_path) != '')
                    OR EXISTS (
                      SELECT 1
                      FROM history r
                      WHERE r.job_id = h.job_id
                        AND r.action IN ('needs_resume', 'resume_sent')
                        AND r.id > h.id
                    )
                  )
                 THEN 1
                 ELSE 0
               END AS resolved
        FROM history h
        JOIN jobs j ON h.job_id = j.id
        WHERE j.deleted_at IS NULL
        ORDER BY h.created_at DESC, h.id DESC
        LIMIT ?
    """, (limit,)).fetchall()
    return [dict(row) for row in rows]


def get_unresolved_resume_failures(conn: sqlite3.Connection) -> list[dict]:
    """Get the latest resume generation failure for jobs not resolved by a later success."""
    rows = conn.execute("""
        SELECT h.id, h.job_id, h.action, h.detail, h.created_at, j.company, j.title,
               j.resume_path, 0 AS resolved
        FROM history h
        JOIN jobs j ON h.job_id = j.id
        WHERE h.action = 'resume_failed'
          AND j.deleted_at IS NULL
          AND h.id = (
            SELECT MAX(f.id)
            FROM history f
            WHERE f.job_id = h.job_id
              AND f.action = 'resume_failed'
          )
          AND (j.resume_path IS NULL OR TRIM(j.resume_path) = '')
          AND NOT EXISTS (
            SELECT 1
            FROM history r
            WHERE r.job_id = h.job_id
              AND r.action IN ('needs_resume', 'resume_sent')
              AND r.id > h.id
          )
        ORDER BY h.created_at DESC, h.id DESC
    """).fetchall()
    return [dict(row) for row in rows]


def count_unresolved_reply_pending(conn: sqlite3.Connection) -> int:
    """Count latest reply_pending rows that have not been resolved for each job."""
    row = conn.execute("""
        SELECT COUNT(*) AS cnt
        FROM history h
        WHERE h.action = 'reply_pending'
          AND EXISTS (
            SELECT 1 FROM jobs j WHERE j.id = h.job_id AND j.deleted_at IS NULL
          )
          AND h.id = (
            SELECT MAX(p.id)
            FROM history p
            WHERE p.job_id = h.job_id
              AND p.action = 'reply_pending'
          )
          AND NOT EXISTS (
            SELECT 1
            FROM history r
            WHERE r.job_id = h.job_id
              AND r.action IN ('reply_dismissed', 'replied', 'auto_replied')
              AND r.id > h.id
          )
    """).fetchone()
    return int(row["cnt"] or 0)


def count_unresolved_monitor_items(conn: sqlite3.Connection) -> int:
    """Count unresolved reply suggestions and resume generation failures."""
    return count_unresolved_reply_pending(conn) + len(get_unresolved_resume_failures(conn))


def backup_database(keep: int = 7, backup_dir: Path | None = None, source: Path | None = None) -> Path | None:
    """用 SQLite 在线备份 API 落一份快照到 data/backups/，保留最近 keep 份。

    在线备份允许在面板运行中执行；失败返回 None，绝不阻塞采集主流程。
    source 指定要备份的库（默认 DB_PATH）；runtime 路径重定向时调用方必须传。
    """
    import shutil
    from datetime import datetime as _dt

    src = source or DB_PATH
    if not src.exists():
        return None
    target_dir = backup_dir or (src.parent / "backups")
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = _dt.now().strftime("%Y%m%d-%H%M%S")
    import uuid as _uuid

    target = target_dir / f"openjob-{stamp}-{_uuid.uuid4().hex[:6]}.db"
    conn = None
    dest = None
    try:
        conn = sqlite3.connect(str(src), timeout=15.0)
        dest = sqlite3.connect(str(target), timeout=15.0)
        conn.backup(dest)
    except sqlite3.Error:
        if dest is not None:
            dest.close()
            dest = None
        if conn is not None:
            conn.close()
            conn = None
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    finally:
        if dest is not None:
            dest.close()
        if conn is not None:
            conn.close()
    backups = sorted(target_dir.glob("openjob-*.db"))
    for old in backups[:-keep] if len(backups) > keep else []:
        old.unlink(missing_ok=True)
    return target


def integrity_check(db_path: Path | None = None) -> tuple[bool, str]:
    """PRAGMA quick_check：返回 (ok, 描述)。只读连接，不建表不迁移。"""
    path = db_path or DB_PATH
    if not path.exists():
        return False, "数据库文件不存在"
    try:
        conn = sqlite3.connect(_sqlite_readonly_uri(path), uri=True, timeout=15.0)
        try:
            row = conn.execute("PRAGMA quick_check").fetchone()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return False, str(exc)
    result = str(row[0] if row else "")
    return result == "ok", result


def restore_from_backup(backup_path: Path | str, db_path: Path | None = None) -> bool:
    """用备份覆盖当前库：先校验备份完整性，再用 SQLite 在线备份 API 备份现场并恢复。

    兼容 WAL 模式与 Windows 文件锁：恢复失败不破坏现场，校验不通过直接返回 False。
    """
    import os
    import sqlite3 as _sqlite3
    import uuid as _uuid

    backup = Path(backup_path)
    target = db_path or DB_PATH
    if not backup.exists():
        return False
    # 1) 备份文件完整性校验（坏备份绝不覆盖好库）
    try:
        probe = _sqlite3.connect(_sqlite_readonly_uri(backup), uri=True, timeout=15.0)
        try:
            check = probe.execute("PRAGMA quick_check").fetchone()
            tables = {row[0] for row in probe.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            probe.close()
    except _sqlite3.Error:
        return False
    if str(check[0] if check else "") != "ok" or "jobs" not in tables:
        return False
    # 2) 恢复前用 SQLite 在线备份 API 留一份包含 WAL 的完整现场快照
    pre_restore: Path | None = None
    if target.exists():
        pre_restore = target.with_name(
            f"openjob-{_dt_now_stamp()}-pre{os.getpid() & 0xFFFF:04x}-{_uuid.uuid4().hex[:4]}.db"
        )
        src_conn = None
        pre_conn = None
        try:
            src_conn = _sqlite3.connect(str(target), timeout=15.0)
            pre_conn = _sqlite3.connect(str(pre_restore), timeout=15.0)
            src_conn.backup(pre_conn)
        except (_sqlite3.Error, OSError):
            if pre_conn is not None:
                pre_conn.close()
                pre_conn = None
            if src_conn is not None:
                src_conn.close()
                src_conn = None
            try:
                pre_restore.unlink(missing_ok=True)
            except OSError:
                pass
            return False
        finally:
            if pre_conn is not None:
                pre_conn.close()
            if src_conn is not None:
                src_conn.close()
    # 3) 使用 SQLite 在线备份 API 原子写入目标库（WAL 安全且无需 unlink 被占用文件）
    target.parent.mkdir(parents=True, exist_ok=True)
    bak_conn = None
    dst_conn = None
    try:
        bak_conn = _sqlite3.connect(_sqlite_readonly_uri(backup), uri=True, timeout=15.0)
        dst_conn = _sqlite3.connect(str(target), timeout=15.0)
        dst_conn.execute("PRAGMA busy_timeout=15000")
        bak_conn.backup(dst_conn)
        dst_conn.commit()
        return True
    except (_sqlite3.Error, OSError):
        if dst_conn is not None:
            dst_conn.close()
            dst_conn = None
        if bak_conn is not None:
            bak_conn.close()
            bak_conn = None
        if pre_restore and pre_restore.exists():
            rb_src = None
            rb_dst = None
            try:
                rb_src = _sqlite3.connect(_sqlite_readonly_uri(pre_restore), uri=True, timeout=15.0)
                rb_dst = _sqlite3.connect(str(target), timeout=15.0)
                rb_src.backup(rb_dst)
                rb_dst.commit()
            except (_sqlite3.Error, OSError):
                pass
            finally:
                if rb_dst is not None:
                    rb_dst.close()
                if rb_src is not None:
                    rb_src.close()
        return False
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if bak_conn is not None:
            bak_conn.close()


def _dt_now_stamp() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y%m%d-%H%M%S")


RESUME_VERSION_STATUSES = {"parsing", "drafting", "review", "exported", "sent", "failed"}


def _migrate_v2_0(conn: sqlite3.Connection) -> None:
    """Add per-job tailored resume versions (review/diff workflow)."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS resumes (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL REFERENCES jobs(id),
            version INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'parsing',
            jd_analysis_json TEXT,
            match_report_json TEXT,
            diff_json TEXT,
            base_md TEXT,
            content_md TEXT,
            pdf_path TEXT,
            risk_flags_json TEXT,
            error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(job_id, version)
        );
        CREATE INDEX IF NOT EXISTS idx_resumes_job_id ON resumes(job_id);
    """)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "resume_status" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN resume_status TEXT")
    if "resume_id" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN resume_id TEXT")
    conn.commit()


def _migrate_v2_1(conn: sqlite3.Connection) -> None:
    """Add named base resumes (multi-direction resumes) and engine base pointer."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS base_resumes (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            direction TEXT DEFAULT '',
            content_md TEXT NOT NULL,
            is_default INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(resumes)").fetchall()}
    if "base_resume_id" not in cols:
        conn.execute("ALTER TABLE resumes ADD COLUMN base_resume_id TEXT")
    conn.commit()


def base_resume_row(conn: sqlite3.Connection, base_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM base_resumes WHERE id = ?", (base_id,)).fetchone()
    return dict(row) if row else None


def list_base_resumes(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT id, name, direction, is_default, LENGTH(content_md) AS chars, created_at, updated_at "
        "FROM base_resumes ORDER BY is_default DESC, created_at DESC"
    ).fetchall()
    return [dict(row) for row in rows]


def insert_base_resume(
    conn: sqlite3.Connection,
    *,
    base_id: str,
    name: str,
    direction: str,
    content_md: str,
    is_default: bool,
) -> None:
    if is_default:
        conn.execute("UPDATE base_resumes SET is_default = 0 WHERE is_default = 1")
    conn.execute(
        "INSERT INTO base_resumes (id, name, direction, content_md, is_default) VALUES (?, ?, ?, ?, ?)",
        (base_id, name, direction, content_md, 1 if is_default else 0),
    )
    conn.commit()


def delete_base_resume(conn: sqlite3.Connection, base_id: str) -> bool:
    cursor = conn.execute("DELETE FROM base_resumes WHERE id = ?", (base_id,))
    conn.commit()
    return cursor.rowcount > 0


def update_base_resume(
    conn: sqlite3.Connection,
    base_id: str,
    *,
    name: str | None = None,
    direction: str | None = None,
    is_default: bool | None = None,
    content_md: str | None = None,
    template_path: str | None = None,
) -> bool:
    assignments = ["updated_at = CURRENT_TIMESTAMP"]
    params: list[object] = []
    if name is not None:
        assignments.append("name = ?")
        params.append(name)
    if direction is not None:
        assignments.append("direction = ?")
        params.append(direction)
    if content_md is not None:
        assignments.append("content_md = ?")
        params.append(content_md)
    if template_path is not None:
        assignments.append("template_path = ?")
        params.append(template_path)
    if is_default is True:
        exists = conn.execute("SELECT 1 FROM base_resumes WHERE id = ?", (base_id,)).fetchone()
        if exists is None:
            return False
    with conn:
        if is_default is True:
            conn.execute("UPDATE base_resumes SET is_default = 0 WHERE is_default = 1 AND id != ?", (base_id,))
            assignments.append("is_default = 1")
        elif is_default is False:
            assignments.append("is_default = 0")
        params.append(base_id)
        cursor = conn.execute(f"UPDATE base_resumes SET {', '.join(assignments)} WHERE id = ?", params)
    return cursor.rowcount > 0


def resume_version_row(conn: sqlite3.Connection, resume_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM resumes WHERE id = ?", (resume_id,)).fetchone()
    return dict(row) if row else None


def resume_versions_for_job(conn: sqlite3.Connection, job_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM resumes WHERE job_id = ? ORDER BY version DESC", (job_id,)
    ).fetchall()
    return [dict(row) for row in rows]


def latest_resume_version(conn: sqlite3.Connection, job_id: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM resumes WHERE job_id = ? ORDER BY version DESC LIMIT 1", (job_id,)
    ).fetchone()
    return dict(row) if row else None


def next_resume_version(conn: sqlite3.Connection, job_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(version), 0) AS v FROM resumes WHERE job_id = ?", (job_id,)
    ).fetchone()
    return int(row["v"] or 0) + 1


def update_resume_version(
    conn: sqlite3.Connection,
    resume_id: str,
    *,
    status: str | None = None,
    jd_analysis_json: str | None = None,
    match_report_json: str | None = None,
    diff_json: str | None = None,
    base_md: str | None = None,
    base_resume_id: str | None = None,
    content_md: str | None = None,
    pdf_path: str | None = None,
    docx_path: str | None = None,
    risk_flags_json: str | None = None,
    error: str | None = None,
    material_library_sha256: str | None = None,
    material_selection_json: str | None = None,
    material_candidates_json: str | None = None,
) -> None:
    """Update mutable resume fields; None leaves the column untouched."""
    assignments = ["updated_at = CURRENT_TIMESTAMP"]
    params: list[object] = []
    for column, value in (
        ("status", status),
        ("jd_analysis_json", jd_analysis_json),
        ("match_report_json", match_report_json),
        ("diff_json", diff_json),
        ("base_md", base_md),
        ("base_resume_id", base_resume_id),
        ("content_md", content_md),
        ("pdf_path", pdf_path),
        ("docx_path", docx_path),
        ("risk_flags_json", risk_flags_json),
        ("error", error),
        ("material_library_sha256", material_library_sha256),
        ("material_selection_json", material_selection_json),
        ("material_candidates_json", material_candidates_json),
    ):
        if value is not None:
            assignments.append(f"{column} = ?")
            params.append(value)
    params.append(resume_id)
    conn.execute(f"UPDATE resumes SET {', '.join(assignments)} WHERE id = ?", params)
    conn.commit()


def set_job_resume_pointer(
    conn: sqlite3.Connection,
    job_id: str,
    *,
    resume_id: str | None,
    resume_status: str | None,
) -> None:
    conn.execute(
        "UPDATE jobs SET resume_id = ?, resume_status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (resume_id, resume_status, job_id),
    )
    conn.commit()


def get_jobs_needing_resume(conn: sqlite3.Connection) -> list[dict]:
    """Get jobs waiting for manual resume send (tailored PDF generated, not yet sent)."""
    rows = conn.execute(
        "SELECT * FROM jobs WHERE status = 'needs_resume' AND deleted_at IS NULL ORDER BY updated_at DESC"
    ).fetchall()
    return [dict(row) for row in rows]


def _deserialize_interview_prep(row: sqlite3.Row | None) -> dict | None:
    if not row:
        return None
    data = dict(row)
    for src_key, dst_key in (
        ("core_questions_json", "core_questions"),
        ("gap_defenses_json", "gap_defenses"),
        ("reverse_questions_json", "reverse_questions"),
    ):
        try:
            parsed = json.loads(data.get(src_key) or "[]")
            data[dst_key] = parsed if isinstance(parsed, list) else []
        except Exception:
            data[dst_key] = []
    return data


def get_interview_prep(conn: sqlite3.Connection, job_id: str) -> dict | None:
    """Fetch persisted interview prep card for a job."""
    row = conn.execute(
        "SELECT * FROM interview_preps WHERE job_id = ?",
        (str(job_id),),
    ).fetchone()
    return _deserialize_interview_prep(row)


def upsert_interview_prep(
    conn: sqlite3.Connection,
    job_id: str,
    *,
    source: str,
    opening_pitch: str,
    core_questions: list[dict],
    gap_defenses: list[dict],
    reverse_questions: list[str],
    markdown: str,
    notes: str | None = None,
) -> dict:
    """Insert or update an interview prep card while preserving user notes unless overridden."""
    existing = get_interview_prep(conn, job_id)
    final_notes = notes if notes is not None else str((existing or {}).get("notes") or "")
    conn.execute(
        """
        INSERT INTO interview_preps (
            job_id, source, opening_pitch,
            core_questions_json, gap_defenses_json, reverse_questions_json,
            notes, markdown, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON CONFLICT(job_id) DO UPDATE SET
            source = excluded.source,
            opening_pitch = excluded.opening_pitch,
            core_questions_json = excluded.core_questions_json,
            gap_defenses_json = excluded.gap_defenses_json,
            reverse_questions_json = excluded.reverse_questions_json,
            notes = excluded.notes,
            markdown = excluded.markdown,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            str(job_id),
            str(source or "rule"),
            str(opening_pitch or ""),
            json.dumps(core_questions, ensure_ascii=False),
            json.dumps(gap_defenses, ensure_ascii=False),
            json.dumps(reverse_questions, ensure_ascii=False),
            final_notes,
            str(markdown or ""),
        ),
    )
    conn.commit()
    return get_interview_prep(conn, job_id) or {}


def update_interview_prep_notes(
    conn: sqlite3.Connection,
    job_id: str,
    notes: str,
    *,
    markdown: str | None = None,
) -> dict | None:
    """Update user notes (and refreshed markdown) on an existing interview prep card."""
    if markdown is None:
        cursor = conn.execute(
            "UPDATE interview_preps SET notes = ?, updated_at = CURRENT_TIMESTAMP WHERE job_id = ?",
            (str(notes or ""), str(job_id)),
        )
    else:
        cursor = conn.execute(
            "UPDATE interview_preps SET notes = ?, markdown = ?, updated_at = CURRENT_TIMESTAMP WHERE job_id = ?",
            (str(notes or ""), str(markdown or ""), str(job_id)),
        )
    conn.commit()
    if cursor.rowcount <= 0:
        return None
    return get_interview_prep(conn, job_id)
