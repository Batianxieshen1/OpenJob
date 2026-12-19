"""OpenJob CLI - 主入口"""

import os
from pathlib import Path

import click
from rich.console import Console

from openjob import __version__
from openjob.config import load_config

console = Console()


def _hint_web():
    """Print a one-line hint about the web dashboard."""
    console.print("[dim]💡 运行 openjob web 可打开可视化看板[/dim]")


def _project_root() -> Path:
    """Return the installed project root used for config.yaml and runtime data."""
    return Path(__file__).resolve().parents[2]


def _runtime_base_dir(config_path: Path | None = None) -> Path:
    """Resolve where config.yaml and data/ should be read from."""
    if config_path is not None:
        return config_path.resolve().parent
    root = _project_root()
    if (root / "config.yaml").exists():
        return root
    if Path("config.yaml").exists():
        return Path.cwd()
    return Path.cwd()



def _is_first_run(config_path: Path | None = None) -> bool:
    """Check if this is the first run (no config.yaml exists)."""
    path = config_path or _runtime_base_dir() / "config.yaml"
    return not path.exists()


def _prompt_setup(port: int = 8686) -> None:
    """Show first-run setup prompt pointing to Web Dashboard."""
    console.print()
    console.print("[bold cyan]═══ 欢迎使用 OpenJob ═══[/bold cyan]")
    console.print()
    console.print("[yellow]检测到尚未配置，建议先进入 Web 端完成初始设置：[/yellow]")
    console.print()
    console.print(f"  [bold]openjob web[/bold]  →  打开配置面板 (http://127.0.0.1:{port})")
    console.print()
    console.print("[dim]在面板中可以设置：[/dim]")
    console.print("[dim]  • 简历路径、期望薪资、一票否决词[/dim]")
    console.print("[dim]  • 搜索关键词、目标城市[/dim]")
    console.print("[dim]  • AI 评分阈值、发送频率限制[/dim]")
    console.print("[dim]  • 发送时间窗口、每日上限[/dim]")
    console.print()
    console.print("[dim]如需跳过，可手动创建 config.yaml（参考 config.example.yaml）[/dim]")
    console.print()


@click.group(name="openjob", invoke_without_command=True)
@click.version_option(version=__version__, prog_name="openjob")
@click.option("--config", "config_path", default=None, type=click.Path(exists=False), help="配置文件路径（默认 config.yaml）")
@click.pass_context
def cli(ctx: click.Context, config_path: str | None) -> None:
    """OpenJob - 某直聘智能求职Agent"""
    ctx.ensure_object(dict)
    path = Path(config_path) if config_path else None
    base_dir = _runtime_base_dir(path)
    if path is None and (base_dir / "config.yaml").exists():
        path = base_dir / "config.yaml"
    ctx.obj["base_dir"] = base_dir
    os.chdir(base_dir)
    ctx.obj["config"] = load_config(path)
    from openjob.browser import configure
    configure(ctx.obj["config"])

    # First run: no subcommand and no config → prompt setup
    if ctx.invoked_subcommand is None:
        if _is_first_run(path):
            _prompt_setup()
        else:
            console.print("[bold cyan]OpenJob[/bold cyan] 已就绪")
            console.print("[dim]运行 openjob --help 查看可用命令[/dim]")
            _hint_web()


@cli.command()
@click.pass_context
def connect(ctx: click.Context) -> None:
    """检测 OpenJob Browser Runtime 与浏览器（Chrome / Edge）连接"""
    from openjob.browser import configure
    from openjob.browser.diagnostics import print_browser_diagnostics

    config = ctx.obj["config"]
    configure(config)
    ok = print_browser_diagnostics(config, console)
    if not ok:
        raise SystemExit(1)

    console.print("\n[bold green]连接检测完成[/bold green]")


@cli.command(name="ai-status")
@click.pass_context
def ai_status(ctx: click.Context) -> None:
    """安全检测 AI 服务配置与连接状态（不显示 API Key）"""
    from openjob.web.preflight import check_ai_connection

    checks = check_ai_connection(ctx.obj["config"], required=True)
    has_error = False
    for check in checks:
        status = check.get("status")
        if status == "pass":
            marker = "[green]✓[/green]"
        elif status == "warning":
            marker = "[yellow]![/yellow]"
        else:
            marker = "[red]✗[/red]"
            has_error = True
        console.print(f"{marker} {check.get('message', 'AI 检测结果')}")
        console.print(f"  [dim]{check.get('detail', '')}[/dim]")
    if has_error:
        raise SystemExit(1)


@cli.command()
@click.option("--keyword", "-k", default=None, help="搜索关键词（覆盖配置文件）")
@click.option("--limit", "-l", default=None, type=int, help="最多抓取岗位数（默认不限制）")
@click.pass_context
def scrape(ctx: click.Context, keyword: str | None, limit: int | None) -> None:
    """采集岗位信息"""
    from openjob.scraper.jobs import scrape_jobs

    config = ctx.obj["config"]
    keywords = [keyword] if keyword else config["search"]["keywords"]

    console.print(f"[bold]开始采集岗位...[/bold] 关键词: {keywords}")
    count = scrape_jobs(config, keywords, limit)
    console.print(f"[green]✓[/green] 采集完成，共获取 {count} 个新岗位")
    _hint_web()


@cli.command()
@click.option("--rescore-filtered", is_flag=True, help="同时重新评分之前被 AI 判为低分的岗位")
@click.pass_context
def score(ctx: click.Context, rescore_filtered: bool) -> None:
    """对采集的岗位进行AI评分"""
    from openjob.ai.scorer import score_jobs

    config = ctx.obj["config"]
    console.print("[bold]开始AI评分...[/bold]")
    scored, filtered = score_jobs(config, rescore_filtered=rescore_filtered)
    console.print(f"[green]✓[/green] 评分完成: {scored} 个通过, {filtered} 个过滤")


@cli.command()
@click.pass_context
def greet(ctx: click.Context) -> None:
    """为已确认的岗位生成招呼语"""
    from openjob.ai.greeter import generate_greetings

    config = ctx.obj["config"]
    console.print("[bold]生成招呼语...[/bold]")
    count = generate_greetings(config)
    console.print(f"[green]✓[/green] 已生成 {count} 条招呼语")


@cli.command()
@click.pass_context
def confirm(ctx: click.Context) -> None:
    """展示投递清单并确认"""
    from openjob.ui.confirm import show_confirmation

    config = ctx.obj["config"]
    show_confirmation(config)


@cli.command()
@click.option("--force", is_flag=True, help="跳过发送时间窗（不跳过休息日与每日额度）")
@click.option("--skip-day-off", is_flag=True, help="显式跳过防检测随机休息日（破坏防检测节奏，慎用）")
@click.pass_context
def send(ctx: click.Context, force: bool, skip_day_off: bool) -> None:
    """自动发送已生成的招呼语"""
    from openjob.executor.sender import send_greetings

    config = ctx.obj["config"]
    console.print("[bold]开始发送招呼语...[/bold]")
    sent = send_greetings(config, force=force, skip_day_off=skip_day_off)
    console.print(f"[green]✓[/green] 发送完成: {sent} 条")
    _hint_web()


@cli.command()
@click.option("--full", is_flag=True, help="完整仪表盘视图")
@click.pass_context
def status(ctx: click.Context, full: bool) -> None:
    """查看投递状态统计"""
    if full:
        from openjob.tracker.status import show_dashboard
        show_dashboard()
    else:
        from openjob.tracker.status import show_status
        show_status()


@cli.command()
@click.option("--package", "package_path", default=None, type=click.Path(), help="导出脱敏诊断包 zip 到该路径")
@click.option("--include-logs", is_flag=True, help="诊断包包含脱敏后的运行日志尾部（默认不含）")
@click.pass_context
def doctor(ctx: click.Context, package_path: str | None, include_logs: bool) -> None:
    """运行环境自诊断：浏览器/AI/配置/数据库/磁盘/备份/风控/定时任务"""
    from openjob.diagnostics import build_diagnostic_package, render_doctor, run_doctor

    base_dir = ctx.obj["base_dir"]
    config = ctx.obj["config"]
    results = run_doctor(base_dir, config)
    failures = render_doctor(results, lambda line: console.print(line))
    if package_path:
        payload = build_diagnostic_package(base_dir, config, include_logs=include_logs)
        target = Path(package_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        note = "（含脱敏日志尾部）" if include_logs else "（不含日志，可用 --include-logs 附加脱敏日志）"
        console.print(f"\n[green]✓[/green] 脱敏诊断包已导出：{target} {note}")
    if failures:
        raise SystemExit(1)


@cli.command()
@click.argument("backup", type=click.Path(exists=True, dir_okay=False))
@click.option("--yes", is_flag=True, help="跳过二次确认")
@click.pass_context
def restore(ctx: click.Context, backup: str, yes: bool) -> None:
    """从 data/backups/ 的备份恢复数据库（恢复前自动备份当前库）"""
    from openjob.db import restore_from_backup

    if not yes:
        console.print(f"[yellow]将用备份覆盖当前数据库：{backup}[/yellow]")
        console.print("[dim]当前数据会先自动备份一份再被替换。加 --yes 跳过确认。[/dim]")
        raise SystemExit(1)
    restored = restore_from_backup(backup)
    if restored:
        console.print(f"[green]✓[/green] 已恢复：{Path(backup).name} → openjob.db（原库已另存备份）")
    else:
        console.print("[red]✗[/red] 恢复失败：备份文件无效或被其他进程占用，请确认工作台已停止")
        raise SystemExit(1)


@cli.command(name="export-data")
@click.option("--out", "-o", default=None, type=click.Path(), help="导出 zip 路径（默认 data/exports/openjob-export-<日期>.zip）")
@click.option("--no-resumes", is_flag=True, help="不打包简历产物目录")
@click.pass_context
def export_data(ctx: click.Context, out: str | None, no_resumes: bool) -> None:
    """全量数据导出：库快照+简历产物+素材库+用量（不含 config.yaml/API Key）"""
    from datetime import datetime as _dt

    from openjob.data_export import build_export_archive

    base_dir = ctx.obj["base_dir"]
    target = Path(out) if out else base_dir / "data" / "exports" / f"openjob-export-{_dt.now():%Y%m%d}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = build_export_archive(base_dir, include_resumes=not no_resumes)
    target.write_bytes(payload)
    console.print(f"[green]✓[/green] 已导出：{target}（{len(payload) / 1024:.0f} KB，不含 config.yaml 与 API Key）")


@cli.command(name="company-enrich")
@click.option("--apply", is_flag=True, help="正式回填（默认 dry-run：只预览清单与预计访问量，不访问页面不写库）")
@click.option("--limit", "-l", default=None, type=int, help="本次最多回填的公司数（默认不限制，受日额度约束）")
@click.option("--daily-limit", default=None, type=int, help="覆盖公司主页日访问额度（默认读 collection.company_daily_page_limit）")
@click.pass_context
def company_enrich(ctx: click.Context, apply: bool, limit: int | None, daily_limit: int | None) -> None:
    """回填存量岗位的公司 Logo 与简介（默认 dry-run 预览）"""
    from openjob.company_enrich import run_company_enrich

    config = ctx.obj["config"]
    base_dir = ctx.obj["base_dir"]
    if not apply:
        summary = run_company_enrich(
            config, base_dir / "data" / "openjob.db",
            apply=False, limit=limit, log=lambda line: console.print(line),
        )
        console.print(
            f"[bold]待回填：{summary['companies']} 家公司（覆盖 {summary['jobs_covered']} 条岗位）[/bold]，"
            f"其中 {summary['skipped_no_sample_url']} 家缺样本详情页链接"
        )
        console.print(f"[dim]预计页面访问 ≈ {summary['estimated_pages']} 次（每公司 1 详情 + 1 主页），受日额度与节流约束[/dim]")
        console.print("[yellow]以上为 dry-run 预览（未访问页面、未写库）。确认后加 --apply 正式回填。[/yellow]")
        return
    console.print("[bold]开始公司画像回填（Ctrl+C 可中断，下次续跑）...[/bold]")
    summary = run_company_enrich(
        config, base_dir / "data" / "openjob.db",
        apply=True, limit=limit, daily_limit_override=daily_limit,
        log=lambda line: console.print(line),
    )
    if summary["status"] == "blocked":
        console.print(f"[red]{summary.get('message', '检测到平台风险，本轮已停止')}[/red]")
        raise SystemExit(1)
    if summary["status"] == "completed":
        console.print(f"[green]✓[/green] {summary.get('message', '')}")
    else:
        console.print(f"[yellow]○ {summary.get('message', '回填未全部完成')}[/yellow]")


@cli.command()
@click.option("--write", "do_write", is_flag=True, help="确认后写入归档目录（默认仅预览，不写任何文件）")
@click.option("--yes", is_flag=True, help="跳过写入前的交互确认")
@click.pass_context
def weekly(ctx: click.Context, do_write: bool, yes: bool) -> None:
    """求职周报：上周数字+环比+待办（dry-run 预览，确认后才写盘）"""
    from openjob.weekly_report import collect_weekly_stats, render_weekly_markdown, write_weekly_report

    base_dir = ctx.obj["base_dir"]
    config = ctx.obj["config"]
    report = collect_weekly_stats(base_dir / "data" / "openjob.db")
    markdown = render_weekly_markdown(report, config)
    console.print(markdown)
    if not do_write:
        console.print("\n[dim]以上为预览（未写入任何文件）。加 --write 归档到周报目录。[/dim]")
        return
    if not yes:
        console.print("[yellow]写入需显式确认：加 --yes 跳过交互。[/yellow]")
        raise SystemExit(1)
    path = write_weekly_report(markdown, config, base_dir)
    console.print(f"[green]✓[/green] 周报已归档：{path}")


@cli.command()
@click.pass_context
def run(ctx: click.Context) -> None:
    """一键运行完整流程: 采集→评分→确认→招呼语→发送"""
    from openjob.pipeline import run_pipeline

    config = ctx.obj["config"]
    console.print("[bold cyan]═══ OpenJob 启动 ═══[/bold cyan]\n")
    run_pipeline(config)
    _hint_web()


@cli.command()
@click.option("--job-id", default=None, help="指定岗位ID生成简历")
@click.pass_context
def resume(ctx: click.Context, job_id: str | None) -> None:
    """为指定岗位生成定制简历PDF"""
    from openjob.ai.resume import generate_tailored_resume

    config = ctx.obj["config"]
    if job_id:
        generate_tailored_resume(job_id, config)
    else:
        console.print("[yellow]请指定 --job-id[/yellow]")


@cli.command()
@click.option("--once", is_flag=True, help="只检查一次（不循环）")
@click.option("--interval", default=None, type=int, help="循环检查间隔(分钟)，默认读取配置文件")
@click.pass_context
def monitor(ctx: click.Context, once: bool, interval: int | None) -> None:
    """监控HR回复，自动回复或发送简历"""
    from openjob.executor.monitor import (
        get_effective_monitor_interval_minutes,
        monitor_and_send_resumes,
    )

    config = ctx.obj["config"]
    interval_min = get_effective_monitor_interval_minutes(config, interval)
    interval_sec = interval_min * 60

    if once:
        console.print("[bold cyan]═══ 单次监听模式 ═══[/bold cyan]\n")
        summary = monitor_and_send_resumes(config)
        parts = [
            f"自动回复{summary.get('replied', 0)}条",
            f"跳过{summary.get('skipped', 0)}条",
        ]
        if summary.get("needs_resume"):
            parts.append(f"[bold yellow]待手动发简历{summary['needs_resume']}份[/bold yellow]")
        if summary.get("follow_up"):
            parts.append(f"跟进{summary['follow_up']}条")
        if summary.get("rejected"):
            parts.append(f"拒绝{summary['rejected']}条")
        console.print(f"\n[bold]本次: {', '.join(parts)}[/bold]")
        if summary.get("stop_reason"):
            console.print("[red]检测到平台风险信号，本次监测已安全停止[/red]")
    else:
        console.print(f"[bold cyan]═══ 持续监听模式 (间隔 {interval_min:g} 分钟) ═══[/bold cyan]\n")
        console.print("[dim]按 Ctrl+C 停止[/dim]\n")
        try:
            while True:
                try:
                    summary = monitor_and_send_resumes(config)
                    if summary.get("stop_reason"):
                        console.print("[red]检测到平台风险信号，持续监测已安全停止[/red]")
                        break
                except Exception as e:
                    console.print(f"[red]本轮监听出错: {e}[/red]")
                    console.print("[dim]将在下一轮重试...[/dim]")
                console.print(f"\n[dim]等待 {interval_min:g} 分钟后再次检查...[/dim]\n")
                import time
                time.sleep(interval_sec)
        except KeyboardInterrupt:
            console.print("\n[yellow]已停止监听[/yellow]")


@cli.command()
@click.option("--port", "-p", default=8686, help="服务端口（默认 8686）")
@click.option("--no-open", is_flag=True, help="不自动打开浏览器")
@click.option("--demo", is_flag=True, help="启动离线演示模式（使用内置脱敏数据，无需配置 API Key 或浏览器）")
@click.pass_context
def web(ctx: click.Context, port: int, no_open: bool, demo: bool) -> None:
    """启动 Web Dashboard（本地看板 + 配置管理）"""
    from openjob.web.server import run_server, set_base_dir, set_demo_mode

    if demo:
        from openjob.web.demo_seed import prepare_demo_workspace

        demo_dir = prepare_demo_workspace()
        set_base_dir(demo_dir)
        set_demo_mode(True)
        console.print("[bold cyan]═══ OpenJob Web Dashboard（离线演示模式）═══[/bold cyan]")
        console.print(f"[dim]http://127.0.0.1:{port} · 已载入内置脱敏演示数据，不触碰真实配置与数据库[/dim]")
        console.print()
    else:
        set_demo_mode(False)
        set_base_dir(ctx.obj["base_dir"])
        console.print("[bold cyan]═══ OpenJob Web Dashboard ═══[/bold cyan]")
        console.print(f"[dim]http://127.0.0.1:{port}[/dim]")
        console.print()
    run_server(host="127.0.0.1", port=port, open_browser=not no_open)


if __name__ == "__main__":
    cli()
