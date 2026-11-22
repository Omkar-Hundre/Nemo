"""DevOps, Cloud, Database, SRE Watcher, and Autonomous Testing CLI commands for Nemo."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from nemo.devops.cloud import AwsCloudManager, SupabaseCloudManager, sync_cloud_env
from nemo.devops.database import UniversalDatabaseManager
from nemo.devops.testing import AutonomousTestEngineer
from nemo.devops.watcher import SreWatcher

console = Console()

cloud_app = typer.Typer(
    name="cloud",
    help="Automate cloud infrastructure (AWS, Supabase, Docker, zero-copy .env wiring).",
)
db_app = typer.Typer(
    name="db",
    help="Universal multi-cloud database terminal queries, schema inspection, and drift check.",
)
test_app = typer.Typer(
    name="test",
    help="Autonomous testing, threshold benchmarking, stress testing, and load balancing.",
)


# =========================================================
# CLOUD COMMANDS
# =========================================================

@cloud_app.command("status")
def cloud_status_cmd(
    profile: Optional[str] = typer.Option(None, "--profile", "-p", help="AWS CLI profile name."),
) -> None:
    """Inspect active cloud infrastructure and credentials (AWS & Supabase)."""
    aws_mgr = AwsCloudManager(profile=profile)
    aws_ident = aws_mgr.get_identity()

    supa_mgr = SupabaseCloudManager()
    supa_ident = supa_mgr.get_identity()

    table = Table(title="Nemo Cloud Provider Status", border_style="cyan")
    table.add_column("Provider", style="bold cyan")
    table.add_column("Status", style="bold")
    table.add_column("Account / Identifier", style="white")
    table.add_column("Details", style="dim")

    # AWS Row
    if aws_ident.is_authenticated:
        table.add_row(
            "AWS",
            "[green]Connected[/green]",
            f"Account: {aws_ident.account_id}",
            f"ARN: {aws_ident.arn_or_ref} (Region: {aws_ident.region})",
        )
    else:
        err = aws_ident.details.get("error", "Not configured")
        table.add_row("AWS", "[yellow]Unauthenticated[/yellow]", "None", f"CLI: {err[:60]}")

    # Supabase Row
    if supa_ident.is_authenticated:
        table.add_row(
            "Supabase",
            "[green]Connected[/green]",
            f"Project: {supa_ident.arn_or_ref}",
            f"URL: {supa_mgr.project_url}",
        )
    else:
        err = supa_ident.details.get("error", "No URL/key found")
        table.add_row("Supabase", "[yellow]Unconfigured[/yellow]", "None", f"{err[:60]}")

    console.print(table)


@cloud_app.command("setup")
def cloud_setup_cmd(
    provider: str = typer.Argument(..., help="Cloud provider to set up: 'aws' or 'supabase'."),
    project_dir: Path = typer.Option(Path.cwd(), "--project", "-d", help="Target project root."),
) -> None:
    """Automate cloud credentials retrieval and wiring into target project."""
    provider_clean = provider.lower().strip()

    if provider_clean == "aws":
        aws_mgr = AwsCloudManager()
        if not aws_mgr.is_cli_available():
            console.print("[bold red]AWS CLI is not installed on PATH.[/bold red]")
            console.print("Please install AWS CLI: https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html")
            return

        ident = aws_mgr.get_identity()
        if not ident.is_authenticated:
            console.print(f"[bold yellow]AWS is not logged in.[/bold yellow] Run [bold cyan]'aws configure'[/bold cyan] to authenticate.")
            return

        console.print(f"[bold green]✓ AWS Authenticated:[/bold green] Account {ident.account_id} (Region: {ident.region})")

        # Discover RDS instances
        instances = aws_mgr.list_rds_instances()
        env_vars = {
            "AWS_DEFAULT_REGION": ident.region,
            "AWS_ACCOUNT_ID": ident.account_id or "",
        }
        if instances:
            primary = instances[0]
            if primary.get("host"):
                env_vars["DATABASE_HOST"] = str(primary["host"])
                env_vars["DATABASE_PORT"] = str(primary.get("port", 5432))
                console.print(f"[cyan]• Found RDS database instance:[/cyan] {primary['id']} ({primary.get('engine')})")

        res = sync_cloud_env(project_dir, env_vars)
        console.print(f"[bold green]✓ Wired AWS configuration into {res['env_file']}[/bold green]")

    elif provider_clean in ("supabase", "superbase"):
        supa_mgr = SupabaseCloudManager()
        ident = supa_mgr.get_identity()
        if not ident.is_authenticated:
            console.print("[yellow]Supabase environment variables (SUPABASE_URL and SUPABASE_KEY) are not set.[/yellow]")
            url = typer.prompt("Enter Supabase Project URL (https://<id>.supabase.co)")
            key = typer.prompt("Enter Supabase Anon or Service Key", hide_input=True)
            supa_mgr = SupabaseCloudManager(project_url=url, api_key=key)

        db_uri = supa_mgr.generate_postgres_uri(mode="direct")
        env_vars = {
            "SUPABASE_URL": supa_mgr.project_url,
            "SUPABASE_KEY": supa_mgr.api_key,
        }
        if db_uri:
            env_vars["DATABASE_URL"] = db_uri

        res = sync_cloud_env(project_dir, env_vars)
        console.print(f"[bold green]✓ Wired Supabase credentials into {res['env_file']}[/bold green]")
    else:
        console.print(f"[bold red]Unknown provider '{provider}'. Supported providers: 'aws', 'supabase'.[/bold red]")


# =========================================================
# DATABASE COMMANDS
# =========================================================

@db_app.command("inspect")
def db_inspect_cmd(
    table: Optional[str] = typer.Option(None, "--table", "-t", help="Specific table name to inspect in detail."),
    uri: Optional[str] = typer.Option(None, "--uri", "-u", help="Database connection URI (default: from .env)."),
) -> None:
    """Inspect tables and schemas across AWS RDS, Supabase, Postgres, or SQLite."""
    target_uri = uri or os.environ.get("DATABASE_URL")
    if not target_uri:
        # Fallback to local sqlite if present
        for f in ("nemo.db", "app.db", "data.db", "dev.db"):
            if Path(f).exists():
                target_uri = f
                break

    if not target_uri:
        console.print("[bold red]No database URI provided.[/bold red] Set DATABASE_URL in .env or pass --uri.")
        return

    mgr = UniversalDatabaseManager(target_uri)
    ok, ping_msg = mgr.test_connection()
    if not ok:
        console.print(f"[bold red]✗ Database Connection Failed:[/bold red] {ping_msg}")
        return

    schemas = mgr.inspect_schema(table_name=table)
    if not schemas:
        console.print("[yellow]No tables found in database.[/yellow]")
        return

    if table:
        ts = schemas[0]
        t_view = Table(title=f"Table Schema: [bold cyan]{ts.name}[/bold cyan]", border_style="cyan")
        t_view.add_column("Column", style="bold")
        t_view.add_column("Type", style="green")
        t_view.add_column("Nullable", style="yellow")
        t_view.add_column("Default", style="dim")
        t_view.add_column("Key", style="bold magenta")

        for c in ts.columns:
            key_tag = "PK" if c.primary_key else ""
            t_view.add_row(c.name, c.type, str(c.nullable), c.default or "-", key_tag)

        console.print(t_view)
        if ts.indexes:
            idx_names = ", ".join(idx.get("name") or "unnamed" for idx in ts.indexes)
            console.print(f"[dim]Indexes: {idx_names}[/dim]")
    else:
        t_list = Table(title="Database Tables Overview", border_style="cyan")
        t_list.add_column("Table Name", style="bold cyan")
        t_list.add_column("Columns", style="white")
        t_list.add_column("Primary Keys", style="magenta")
        t_list.add_column("Estimated Rows", style="green")

        for ts in schemas:
            pk_str = ", ".join(ts.primary_keys) or "None"
            t_list.add_row(ts.name, str(len(ts.columns)), pk_str, str(ts.row_count_estimate or "-"))

        console.print(t_list)


@db_app.command("query")
def db_query_cmd(
    query: str = typer.Argument(..., help="SQL query to execute."),
    uri: Optional[str] = typer.Option(None, "--uri", "-u", help="Database connection URI."),
    limit: int = typer.Option(50, "--limit", "-l", help="Maximum row limit."),
    allow_mutations: bool = typer.Option(False, "--write", help="Allow INSERT/UPDATE/DELETE/ALTER queries."),
) -> None:
    """Execute SQL query safely and display results in terminal table."""
    target_uri = uri or os.environ.get("DATABASE_URL")
    if not target_uri:
        for f in ("nemo.db", "app.db", "data.db", "dev.db"):
            if Path(f).exists():
                target_uri = f
                break

    if not target_uri:
        console.print("[bold red]No database URI provided.[/bold red] Set DATABASE_URL or pass --uri.")
        return

    mgr = UniversalDatabaseManager(target_uri)
    res = mgr.execute_query(query=query, limit=limit, allow_mutations=allow_mutations)

    if not res.get("success"):
        console.print(f"[bold red]Query Error:[/bold red] {res.get('error')}")
        return

    columns = res.get("columns", [])
    rows = res.get("rows", [])

    tbl = Table(title=f"Query Result ({len(rows)} rows)", border_style="cyan")
    for col in columns:
        tbl.add_column(str(col), style="cyan")

    for r in rows:
        tbl.add_row(*[str(cell) for cell in r])

    console.print(tbl)


@db_app.command("drift")
def db_drift_cmd(
    project_dir: Path = typer.Option(Path.cwd(), "--project", "-d", help="Project root to inspect models."),
    uri: Optional[str] = typer.Option(None, "--uri", "-u", help="Database connection URI."),
) -> None:
    """Detect schema drift between project code models and live cloud/local database."""
    target_uri = uri or os.environ.get("DATABASE_URL")
    if not target_uri:
        for f in ("nemo.db", "app.db", "data.db"):
            if Path(f).exists():
                target_uri = f
                break

    if not target_uri:
        console.print("[bold red]No database URI provided.[/bold red] Set DATABASE_URL or pass --uri.")
        return

    mgr = UniversalDatabaseManager(target_uri)
    res = mgr.check_schema_drift(project_dir=project_dir)

    console.print(Panel(
        f"• [bold]Model Files Scanned:[/bold] {', '.join(res['model_files_scanned']) or 'None found'}\n"
        f"• [bold]Declared Model Tables:[/bold] {len(res['declared_model_tables'])}\n"
        f"• [bold]Live Database Tables:[/bold] {len(res['live_database_tables'])}\n"
        f"• [bold]Missing in Live Database:[/bold] {'[bold red]' + ', '.join(res['missing_in_database']) + '[/bold red]' if res['missing_in_database'] else '[green]None ✓[/green]'}\n"
        f"• [bold]Extra in Live Database:[/bold] {', '.join(res['extra_in_database']) or 'None'}",
        title="[bold cyan]Database Schema Drift Audit[/bold cyan]",
        border_style="yellow" if res["has_drift"] else "green",
    ))


# =========================================================
# SRE WATCHER COMMAND
# =========================================================

def watch_cmd_handler(command: str) -> None:
    """Supervise a server command continuously, catching exceptions and diagnosing root cause in real time."""
    watcher = SreWatcher()
    watcher.run_process_and_watch(command)


# =========================================================
# AUTONOMOUS TESTING & STRESS COMMANDS
# =========================================================

@test_app.command("generate")
def test_generate_cmd(
    file_path: Path = typer.Argument(..., help="Path to Python source file to generate tests for."),
) -> None:
    """Autonomously generate comprehensive pytest suite covering target cases + hard edge cases."""
    engineer = AutonomousTestEngineer()
    try:
        out_path = engineer.generate_tests_for_file(file_path)
        console.print(Panel(
            f"Autonomous test suite generated successfully!\n\n"
            f"• [bold]Source File:[/bold] [cyan]{file_path}[/cyan]\n"
            f"• [bold]Test File:[/bold] [bold green]{out_path}[/bold green]\n"
            f"• [bold]Coverage:[/bold] Happy path targets, null/empty edge cases, boundary numbers, extreme types.\n\n"
            f"Run tests with: [bold yellow]uv run pytest {out_path}[/bold yellow]",
            title="[bold green]Nemo Autonomous Test Generation[/bold green]",
            border_style="green",
        ))
    except Exception as exc:
        console.print(f"[bold red]Failed to generate tests:[/bold red] {exc}")


@test_app.command("stress")
def test_stress_cmd(
    url: str = typer.Option(..., "--url", "-u", help="Target URL endpoint to load test."),
    rps: int = typer.Option(50, "--rps", "-r", help="Target requests per second."),
    duration: float = typer.Option(5.0, "--duration", "-d", help="Test duration in seconds."),
    method: str = typer.Option("GET", "--method", "-m", help="HTTP method (GET, POST)."),
) -> None:
    """Run sustained asynchronous load test against endpoint and display latency distribution."""
    console.print(f"[bold cyan]Running stress test:[/bold cyan] {method} {url} @ {rps} RPS for {duration}s...")
    engineer = AutonomousTestEngineer()
    metrics = asyncio.run(engineer.run_stress_test(url=url, target_rps=rps, duration_seconds=duration, method=method))

    tbl = Table(title=f"Stress Test Metrics: {url}", border_style="cyan")
    tbl.add_column("Metric", style="bold")
    tbl.add_column("Value", style="green")

    tbl.add_row("Total Requests", str(metrics.total_requests))
    tbl.add_row("Successful (2xx/3xx)", str(metrics.successful_requests))
    tbl.add_row("Failed (4xx/5xx)", f"[red]{metrics.failed_requests}[/red]" if metrics.failed_requests else "0")
    tbl.add_row("Actual Throughput", f"{metrics.actual_rps} RPS")
    tbl.add_row("p50 (Median) Latency", f"{metrics.p50_ms} ms")
    tbl.add_row("p90 Latency", f"{metrics.p90_ms} ms")
    tbl.add_row("p95 Latency", f"{metrics.p95_ms} ms")
    tbl.add_row("p99 Latency", f"{metrics.p99_ms} ms")
    tbl.add_row("Min / Max Latency", f"{metrics.min_ms} ms / {metrics.max_ms} ms")

    console.print(tbl)


@test_app.command("threshold")
def test_threshold_cmd(
    url: str = typer.Option(..., "--url", "-u", help="Target URL endpoint to benchmark."),
    start_rps: int = typer.Option(10, "--start-rps", help="Initial throughput load."),
    step_rps: int = typer.Option(25, "--step-rps", help="Step increase per test iteration."),
    max_rps: int = typer.Option(200, "--max-rps", help="Maximum testing ceiling."),
) -> None:
    """Discover breaking point RPS and saturation limits for endpoint."""
    console.print(f"[bold cyan]Initiating threshold detection for:[/bold cyan] {url} (Ramping {start_rps} -> {max_rps} RPS)...")
    engineer = AutonomousTestEngineer()
    res = asyncio.run(engineer.run_threshold_test(url=url, start_rps=start_rps, step_rps=step_rps, max_rps=max_rps))

    breaking_str = f"[bold red]{res.breaking_point_rps} RPS[/bold red]" if res.breaking_point_rps else "[green]None reached within test ceiling[/green]"

    console.print(Panel(
        f"• [bold]Target URL:[/bold] {res.target_url}\n"
        f"• [bold]Baseline Latency (p50):[/bold] {res.baseline_p50_ms} ms\n"
        f"• [bold]Breaking Point Threshold:[/bold] {breaking_str}\n"
        f"• [bold]Max Sustainable Throughput:[/bold] [bold green]{res.max_sustainable_rps} RPS[/bold green]\n"
        f"• [bold]Saturation Analysis:[/bold] {res.saturation_reason}",
        title="[bold yellow]Nemo Threshold & Saturation Benchmark[/bold yellow]",
        border_style="yellow" if res.breaking_point_rps else "green",
    ))


@test_app.command("load-balance")
def test_load_balance_cmd(
    ports: Optional[str] = typer.Option(None, "--ports", "-p", help="Comma-separated ports on localhost, e.g. '8001,8002'."),
    urls: Optional[str] = typer.Option(None, "--urls", "-u", help="Comma-separated replica URLs."),
    requests: int = typer.Option(60, "--requests", "-n", help="Total test requests to dispatch."),
) -> None:
    """Verify traffic distribution uniformity and failover readiness across server replicas."""
    targets: list[str] = []
    if urls:
        targets = [u.strip() for u in urls.split(",") if u.strip()]
    elif ports:
        targets = [f"http://127.0.0.1:{p.strip()}" for p in ports.split(",") if p.strip()]

    if len(targets) < 2:
        console.print("[bold red]Please provide at least 2 replica endpoints to test load balancing.[/bold red]")
        return

    engineer = AutonomousTestEngineer()
    res = asyncio.run(engineer.verify_load_balancing(target_urls=targets, total_requests=requests))

    tbl = Table(title="Load Balancing Distribution Check", border_style="cyan")
    tbl.add_column("Replica Target", style="cyan")
    tbl.add_column("Received Hits", style="green")

    for t, cnt in res["hits_per_target"].items():
        tbl.add_row(t, str(cnt))

    console.print(tbl)
    console.print(Panel(
        f"• [bold]Uniformity Score:[/bold] {res['uniformity_score_pct']}%\n"
        f"• [bold]Status:[/bold] {'[bold green]Uniformly Balanced ✓[/bold green]' if res['is_balanced'] else '[bold yellow]Uneven Traffic Distribution ⚠️[/bold yellow]'}\n"
        f"• [bold]Standard Deviation:[/bold] {res['stdev_hits']} hits across {len(targets)} replicas",
        title="[bold cyan]Replica Balance Verification[/bold cyan]",
        border_style="green" if res["is_balanced"] else "yellow",
    ))
