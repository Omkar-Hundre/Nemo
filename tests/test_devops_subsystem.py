"""Comprehensive Verification Suite for Nemo DevOps, SRE, and Autonomous Testing Subsystems."""

import asyncio
from pathlib import Path

import pytest
from nemo.devops.cloud import AwsCloudManager, CloudIdentity, SupabaseCloudManager, sync_cloud_env
from nemo.devops.database import UniversalDatabaseManager
from nemo.devops.testing import AutonomousTestEngineer, StressMetrics, ThresholdResult
from nemo.devops.watcher import CaughtErrorEvent, SreWatcher


def test_cloud_managers_initialization():
    """Verify AWS and Supabase cloud managers initialize with safe fallbacks."""
    aws = AwsCloudManager(profile="test-profile", region="us-west-2")
    assert aws.profile == "test-profile"
    assert aws.region == "us-west-2"

    ident = aws.get_identity()
    assert isinstance(ident, CloudIdentity)
    assert ident.provider == "aws"

    supa = SupabaseCloudManager(project_url="https://abcdefghijklmnop.supabase.co", api_key="dummy-key")
    assert supa.project_url == "https://abcdefghijklmnop.supabase.co"
    pg_uri = supa.generate_postgres_uri(password="secret123", mode="direct")
    assert "postgresql://postgres:secret123@db.abcdefghijklmnop.supabase.co:5432/postgres" == pg_uri


def test_sync_cloud_env(tmp_path: Path):
    """Verify zero-copy .env synchronization and masking."""
    env_file = tmp_path / ".env"
    env_file.write_text("EXISTING_KEY=old_value\n# Comment\n", encoding="utf-8")

    res = sync_cloud_env(
        target_dir=tmp_path,
        env_vars={"DATABASE_URL": "postgresql://usr:pass@host:5432/db", "NEW_SECRET": "secret999"},
        overwrite_existing=False,
    )

    assert "DATABASE_URL" in res["added"]
    assert "NEW_SECRET" in res["added"]

    content = env_file.read_text(encoding="utf-8")
    assert "EXISTING_KEY=old_value" in content
    assert "DATABASE_URL=postgresql://usr:pass@host:5432/db" in content
    assert "NEW_SECRET=secret999" in content


def test_universal_database_manager(tmp_path: Path):
    """Test multi-cloud database manager with SQLite test schema."""
    db_file = tmp_path / "test_nemo.db"
    db_uri = f"sqlite:///{db_file}"

    mgr = UniversalDatabaseManager(db_uri)

    # 1. Test ping
    ok, msg = mgr.test_connection()
    assert ok is True
    assert "sqlite" in msg.lower()

    # 2. Create tables
    mgr.execute_query("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE);", allow_mutations=True)
    mgr.execute_query("CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL, FOREIGN KEY(user_id) REFERENCES users(id));", allow_mutations=True)

    # 3. Insert data
    mgr.execute_query("INSERT INTO users (name, email) VALUES ('Alice', 'alice@example.com')", allow_mutations=True)
    mgr.execute_query("INSERT INTO users (name, email) VALUES ('Bob', 'bob@example.com')", allow_mutations=True)

    # 4. Inspect tables
    tables = mgr.inspect_tables()
    assert "users" in tables
    assert "orders" in tables

    # 5. Inspect schema
    schemas = mgr.inspect_schema("users")
    assert len(schemas) == 1
    u_schema = schemas[0]
    col_names = [c.name for c in u_schema.columns]
    assert "id" in col_names
    assert "name" in col_names
    assert "email" in col_names
    assert "id" in u_schema.primary_keys
    assert u_schema.row_count_estimate == 2

    # 6. Run safe query
    q_res = mgr.execute_query("SELECT id, name, email FROM users ORDER BY id ASC")
    assert q_res["success"] is True
    assert len(q_res["rows"]) == 2
    assert q_res["rows"][0][1] == "Alice"

    # 7. Safety guard: block destructive mutations unless explicitly enabled
    block_res = mgr.execute_query("DROP TABLE users", allow_mutations=False)
    assert block_res["success"] is False
    assert "blocked by Nemo safety guard" in block_res["error"]


def test_sre_watcher_diagnostics(tmp_path: Path):
    """Test SRE watcher exception interception, file/line mapping, and root cause diagnosis."""
    watcher = SreWatcher(workspace_dir=tmp_path)

    # Test error line detection
    assert watcher.parse_line_for_error("Traceback (most recent call last):") is True
    assert watcher.parse_line_for_error("KeyError: 'AWS_ACCESS_KEY_ID'") is True
    assert watcher.parse_line_for_error("HTTP/1.1 500 Internal Server Error") is True
    assert watcher.parse_line_for_error("200 OK - Normal log line") is False

    # Test diagnosis for missing env var
    diag = watcher.diagnose_error(
        message="KeyError: 'STRIPE_SECRET_KEY'",
        context=["KeyError: 'STRIPE_SECRET_KEY'"],
        file_path=str(tmp_path / "server.py"),
        line_num=42,
    )
    assert "Missing environment variable: 'STRIPE_SECRET_KEY'" in diag

    # Test diagnosis for connection refused
    diag2 = watcher.diagnose_error(
        message="ConnectionRefusedError: [Errno 111] Connection refused",
        context=["ConnectionRefusedError: [Errno 111] Connection refused"],
        file_path=None,
        line_num=None,
    )
    assert "Database connection refused" in diag2


def test_autonomous_test_engineer_test_generation(tmp_path: Path):
    """Test autonomous test synthesis from a Python source file."""
    src_file = tmp_path / "sample_service.py"
    src_file.write_text(
        "def calculate_tax(amount: float, rate: float = 0.1) -> float:\n"
        "    if amount < 0:\n"
        "        raise ValueError('Negative amount')\n"
        "    return amount * rate\n\n"
        "class OrderProcessor:\n"
        "    def process(self, order_id: str):\n"
        "        return True\n",
        encoding="utf-8",
    )

    engineer = AutonomousTestEngineer(workspace_dir=tmp_path)
    out_test_file = engineer.generate_tests_for_file(src_file)

    assert Path(out_test_file).exists()
    content = Path(out_test_file).read_text(encoding="utf-8")

    assert "def test_calculate_tax_target_case():" in content
    assert "def test_calculate_tax_edge_case_null_empty():" in content
    assert "def test_calculate_tax_edge_case_extreme_boundary():" in content
    assert "def test_orderprocessor_instantiation():" in content


@pytest.mark.asyncio
async def test_load_balancing_verification():
    """Test replica distribution computation with mock statistics."""
    engineer = AutonomousTestEngineer()
    res = await engineer.verify_load_balancing(["http://127.0.0.1:8001", "http://127.0.0.1:8002"], total_requests=10)
    assert "hits_per_target" in res
    assert "uniformity_score_pct" in res
    assert "is_balanced" in res
