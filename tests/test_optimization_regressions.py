"""针对本次深度优化所修复的核心缺陷的回归测试。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from openjob.ai import fact_policy, prefilter
from openjob.ai.resume_engine.engine import export_resume_pdf
from openjob.contracts import validate_job_status_transition
from openjob.data_export import _ALLOWED_DATA_ENTRIES
from openjob.db import (
    DELETION_PROTECTED_STATUSES,
    backup_database,
    get_db,
    insert_job,
    permanent_delete_jobs,
    record_job_reply,
    restore_from_backup,
)
from openjob.job_filters import parse_monthly_salary_k
from openjob.scoring_selection import _is_retryable_failure
from openjob.web.market_stats import _experience_group, compute_market_stats
from openjob.web.resume_upload import safe_resume_filename


def test_error_status_can_retry_reject_stale_or_close():
    for target in ("approved", "rejected", "stale", "closed"):
        err = validate_job_status_transition("error", target)
        assert err is None, f"error -> {target} 应被允许，实际错误: {err}"


def test_deletion_protected_statuses_include_a2_states():
    for status in ("interview", "offer", "hr_rejected", "closed"):
        assert status in DELETION_PROTECTED_STATUSES


def test_record_job_reply_preserves_first_replied_at(tmp_path: Path):
    db_path = tmp_path / "openjob.db"
    conn = get_db(db_path)
    try:
        insert_job(conn, {"id": "job-1", "title": "工程师", "company": "测试公司", "status": "sent"})
        record_job_reply(conn, "job-1", "第一次回复", replied_at="2026-01-01 10:00:00")
        record_job_reply(conn, "job-1", "第二次回复", replied_at="2026-01-02 12:00:00")
        row = conn.execute(
            "SELECT replied_at, reply_count, last_reply_snippet FROM jobs WHERE id = 'job-1'"
        ).fetchone()
        assert row["replied_at"] == "2026-01-01 10:00:00"
        assert row["reply_count"] == 2
        assert "第二次回复" in row["last_reply_snippet"]
    finally:
        conn.close()


def test_permanent_delete_cleans_resumes_and_unlinks_conversations(tmp_path: Path):
    db_path = tmp_path / "openjob.db"
    conn = get_db(db_path)
    try:
        insert_job(conn, {"id": "job-del", "title": "分析", "company": "甲公司", "status": "filtered"})
        conn.execute("UPDATE jobs SET deleted_at = CURRENT_TIMESTAMP WHERE id = 'job-del'")
        conn.execute(
            "INSERT INTO resumes (id, job_id, version, status, content_md) VALUES ('r1', 'job-del', 1, 'review', '# hi')"
        )
        conn.execute(
            "INSERT INTO conversations (fingerprint, platform, hr_name, company, job_id, match_status) VALUES ('fp-1', 'boss', '李HR', '甲公司', 'job-del', 'matched')"
        )
        conn.commit()
        res = permanent_delete_jobs(conn, ["job-del"], confirmed=True, confirmation="PERMANENT_DELETE")
        assert res["affected_count"] == 1
        assert conn.execute("SELECT COUNT(*) FROM resumes WHERE job_id = 'job-del'").fetchone()[0] == 0
        conv = conn.execute("SELECT job_id, match_status FROM conversations WHERE hr_name = '李HR'").fetchone()
        assert conv["job_id"] is None
        assert conv["match_status"] == "unmatched"
    finally:
        conn.close()


def test_backup_and_restore_wal_safe(tmp_path: Path):
    db_path = tmp_path / "openjob.db"
    backup_dir = tmp_path / "backups"
    conn = get_db(db_path)
    try:
        insert_job(conn, {"id": "before-1", "title": "旧岗位", "company": "旧公司"})
    finally:
        conn.close()

    backup_file = backup_database(source=db_path, backup_dir=backup_dir)
    assert backup_file is not None and backup_file.exists()

    conn = get_db(db_path)
    try:
        insert_job(conn, {"id": "after-2", "title": "新岗位", "company": "新公司"})
    finally:
        conn.close()

    assert restore_from_backup(backup_file, db_path=db_path) is True
    conn = get_db(db_path)
    try:
        ids = {row["id"] for row in conn.execute("SELECT id FROM jobs").fetchall()}
        assert ids == {"before-1"}
    finally:
        conn.close()


def test_safe_resume_filename_windows_and_cjk():
    assert safe_resume_filename("个人简历.docx") == "个人简历.docx"
    sanitized = safe_resume_filename('简历<2026>:v1?.pdf')
    for ch in '<>:"|?*':
        assert ch not in sanitized
    reserved = safe_resume_filename("CON.pdf")
    assert not reserved.upper().startswith("CON.")


def test_market_stats_experience_groups_and_simplified_welfare():
    assert _experience_group("5-10年") == "5年以上"
    assert _experience_group("10年以上") == "5年以上"
    assert _experience_group("3-5年") == "3-5年"
    assert _experience_group("３-５年") == "3-5年"
    stats = compute_market_stats([
        {"company": "", "city": "北京", "salary": "15-20K", "jd": "免费班车 五险一金", "source_platform": "boss"},
        {"company": "好公司", "city": "北京", "salary": "15-20K", "jd": "免费班车", "source_platform": "boss"},
    ])
    welfare_names = {item["name"] for item in stats["welfare_freq"]}
    assert "免费班车" in welfare_names
    assert all(item["name"] for item in stats["top_companies"])


def test_parse_monthly_salary_k_units():
    assert parse_monthly_salary_k("15-25K") == (15.0, 25.0)
    assert parse_monthly_salary_k("8-12千") == (8.0, 12.0)
    assert parse_monthly_salary_k("1.5-2.5万") == (15.0, 25.0)
    assert parse_monthly_salary_k("10000-15000元/月") == (10.0, 15.0)


def test_prefilter_non_str_deal_breaker_and_intern_boundary():
    cfg = {"profile": {"deal_breakers": [996], "allow_internship": False}}
    score, reason = prefilter.quick_score({"title": "后端开发", "company": "甲", "jd": "弹性工作"}, cfg)
    assert score > 0 and "通过" in reason
    score2, reason2 = prefilter.quick_score({"title": "Internal Tools Engineer", "company": "乙", "jd": "internal"}, cfg)
    assert score2 > 0 and "实习" not in reason2
    score3, reason3 = prefilter.quick_score({"title": "Software Intern", "company": "丙", "jd": ""}, cfg)
    assert score3 == 0 and "实习" in reason3


def test_data_export_excludes_hr_avatars():
    assert "assets/logos" in _ALLOWED_DATA_ENTRIES
    assert "assets" not in _ALLOWED_DATA_ENTRIES


def test_scoring_selection_recognizes_numbered_failure_reason():
    assert _is_retryable_failure({"status": "pending", "score_reason": "AI评分失败(第2次): ReadTimeout"})
    assert _is_retryable_failure({"status": "pending", "score_reason": "AI评分失败: 429"})


def test_fact_policy_redacts_contact_adjacent_to_cjk():
    redacted = fact_policy.redact_sensitive("请致电13812345678或发邮件至alice@example.com谢谢")
    assert "13812345678" not in redacted
    assert "alice@example.com" not in redacted


def test_export_resume_pdf_only_does_not_raise(tmp_path: Path):
    db_path = tmp_path / "openjob.db"
    conn = get_db(db_path)
    try:
        insert_job(conn, {"id": "job-pdf", "title": "产品经理", "company": "样例科技"})
        conn.execute(
            "INSERT INTO resumes (id, job_id, version, status, content_md, base_md) VALUES ('r-pdf', 'job-pdf', 1, 'review', '# 简历\n- 经验', '# 简历')"
        )
        conn.commit()
    finally:
        conn.close()

    def _fake_pdf(md_text: str, out_path: Path):
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"%PDF-1.4\n%test\n")
        return True

    with patch("openjob.ai.resume_engine.engine._db", side_effect=lambda: get_db(db_path)), \
         patch("openjob.ai.resume_engine.engine._render_pdf", side_effect=_fake_pdf):
        out = export_resume_pdf("r-pdf", config={"profile": {"resume_output_dir": str(tmp_path / "out")}}, fmt="pdf")
        assert out is not None
        assert out.suffix == ".pdf"
        assert out.exists()
