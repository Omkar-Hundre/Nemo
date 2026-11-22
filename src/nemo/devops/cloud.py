"""Cloud Infrastructure & Zero-Copy Credential Provisioning for Nemo DevOps."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)


@dataclass
class CloudIdentity:
    """Identity and account details retrieved from a cloud provider."""

    provider: str
    account_id: str | None = None
    arn_or_ref: str | None = None
    user_or_email: str | None = None
    region: str = "us-east-1"
    is_authenticated: bool = False
    details: dict[str, Any] = field(default_factory=dict)


class AwsCloudManager:
    """Manages AWS infrastructure, identity verification, RDS, S3, and environment wiring."""

    def __init__(self, profile: str | None = None, region: str | None = None) -> None:
        self.profile = profile or os.environ.get("AWS_PROFILE", "default")
        self.region = region or os.environ.get("AWS_REGION", os.environ.get("AWS_DEFAULT_REGION", "us-east-1"))
        self._aws_bin = shutil.which("aws") or shutil.which("aws.exe")

    def is_cli_available(self) -> bool:
        """Check if aws CLI executable is installed on host system."""
        return self._aws_bin is not None

    def _run_cmd(self, args: list[str]) -> tuple[bool, str]:
        """Execute aws cli command safely."""
        if not self._aws_bin:
            return False, "AWS CLI not found on PATH. Please install AWS CLI (or set credentials in env)."
        cmd = [self._aws_bin] + args
        if self.profile and "--profile" not in args:
            cmd.extend(["--profile", self.profile])
        if self.region and "--region" not in args:
            cmd.extend(["--region", self.region])

        try:
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if res.returncode == 0:
                return True, res.stdout.strip()
            return False, res.stderr.strip() or res.stdout.strip()
        except Exception as exc:
            return False, str(exc)

    def get_identity(self) -> CloudIdentity:
        """Inspect active AWS caller identity via STS."""
        ok, out = self._run_cmd(["sts", "get-caller-identity", "--output", "json"])
        if not ok:
            return CloudIdentity(
                provider="aws",
                is_authenticated=False,
                details={"error": out},
                region=self.region,
            )

        try:
            data = json.loads(out)
            return CloudIdentity(
                provider="aws",
                account_id=data.get("Account"),
                arn_or_ref=data.get("Arn"),
                user_or_email=data.get("UserId"),
                region=self.region,
                is_authenticated=True,
                details=data,
            )
        except json.JSONDecodeError:
            return CloudIdentity(provider="aws", is_authenticated=False, details={"error": out})

    def list_rds_instances(self) -> list[dict[str, Any]]:
        """List active RDS database instances and connection endpoints."""
        ok, out = self._run_cmd(["rds", "describe-db-instances", "--output", "json"])
        if not ok:
            logger.debug("AWS RDS describe failed: %s", out)
            return []
        try:
            data = json.loads(out)
            instances = []
            for item in data.get("DBInstances", []):
                endpoint = item.get("Endpoint", {})
                instances.append({
                    "id": item.get("DBInstanceIdentifier"),
                    "engine": item.get("Engine"),
                    "status": item.get("DBInstanceStatus"),
                    "host": endpoint.get("Address"),
                    "port": endpoint.get("Port"),
                    "db_name": item.get("DBName"),
                    "master_username": item.get("MasterUsername"),
                    "allocated_storage_gb": item.get("AllocatedStorage"),
                })
            return instances
        except Exception as exc:
            logger.debug("Failed parsing RDS instances: %s", exc)
            return []

    def list_s3_buckets(self) -> list[str]:
        """List S3 storage bucket names."""
        ok, out = self._run_cmd(["s3api", "list-buckets", "--query", "Buckets[].Name", "--output", "json"])
        if not ok:
            return []
        try:
            return json.loads(out)
        except Exception:
            return []

    def construct_rds_connection_string(
        self,
        instance_id: str,
        password: str = "YOUR_PASSWORD",
        database_name: str | None = None,
    ) -> str | None:
        """Build database URI for a given RDS instance."""
        instances = self.list_rds_instances()
        target = next((inst for inst in instances if inst["id"] == instance_id), None)
        if not target or not target.get("host"):
            return None

        engine = target.get("engine", "postgres")
        protocol = "postgresql" if "postgres" in engine else ("mysql" if "mysql" in engine else "db")
        user = target.get("master_username") or "postgres"
        db = database_name or target.get("db_name") or "postgres"
        host = target["host"]
        port = target.get("port", 5432)

        return f"{protocol}://{user}:{password}@{host}:{port}/{db}"


class SupabaseCloudManager:
    """Manages Supabase project connection, configuration extraction, and environment wiring."""

    def __init__(self, project_url: str | None = None, api_key: str | None = None) -> None:
        self.project_url = (project_url or os.environ.get("SUPABASE_URL", "")).rstrip("/")
        self.api_key = api_key or os.environ.get("SUPABASE_KEY", os.environ.get("SUPABASE_ANON_KEY", ""))

    def get_identity(self) -> CloudIdentity:
        """Verify connectivity to Supabase project REST endpoint."""
        if not self.project_url or not self.api_key:
            return CloudIdentity(
                provider="supabase",
                is_authenticated=False,
                details={"error": "SUPABASE_URL and SUPABASE_KEY/SUPABASE_ANON_KEY are not set."},
            )

        headers = {
            "apikey": self.api_key,
            "Authorization": f"Bearer {self.api_key}",
        }
        try:
            with httpx.Client(timeout=6.0) as client:
                res = client.get(f"{self.project_url}/rest/v1/", headers=headers)
                ref_match = re.search(r"https?://([a-zA-Z0-9_-]+)\.supabase\.", self.project_url)
                project_ref = ref_match.group(1) if ref_match else "unknown"

                if res.status_code in (200, 404):
                    # 200 or 404 on base rest endpoint means host resolved and is a valid Supabase project
                    return CloudIdentity(
                        provider="supabase",
                        arn_or_ref=project_ref,
                        is_authenticated=True,
                        details={"project_url": self.project_url, "status_code": res.status_code},
                    )
                return CloudIdentity(
                    provider="supabase",
                    arn_or_ref=project_ref,
                    is_authenticated=False,
                    details={"error": f"HTTP {res.status_code}: {res.text[:200]}"},
                )
        except Exception as exc:
            return CloudIdentity(
                provider="supabase",
                is_authenticated=False,
                details={"error": str(exc)},
            )

    def generate_postgres_uri(
        self,
        password: str = "YOUR_DB_PASSWORD",
        user: str = "postgres",
        port: int = 5432,
        mode: str = "direct",
    ) -> str | None:
        """Generate direct or pooled PostgreSQL URI for project."""
        ref_match = re.search(r"https?://([a-zA-Z0-9_-]+)\.supabase\.", self.project_url)
        if not ref_match:
            return None
        project_ref = ref_match.group(1)

        if mode == "pooler":
            # Supabase Session/Transaction pooler (port 6543 or 5432)
            return f"postgresql://{user}.{project_ref}:{password}@aws-0-us-east-1.pooler.supabase.com:6543/postgres"
        # Direct connection
        return f"postgresql://{user}:{password}@db.{project_ref}.supabase.co:{port}/postgres"


def sync_cloud_env(
    target_dir: Path | str,
    env_vars: dict[str, str],
    env_file_name: str = ".env",
    overwrite_existing: bool = False,
) -> dict[str, Any]:
    """Securely write or merge cloud credentials into project .env without destroying existing variables."""
    target_path = Path(target_dir).resolve() / env_file_name
    existing_vars: dict[str, str] = {}
    lines: list[str] = []

    if target_path.exists():
        content = target_path.read_text(encoding="utf-8")
        lines = content.splitlines()
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k, v = stripped.split("=", 1)
                existing_vars[k.strip()] = v.strip().strip("'\"")

    added_keys: list[str] = []
    updated_keys: list[str] = []
    skipped_keys: list[str] = []

    for k, v in env_vars.items():
        if k in existing_vars:
            if overwrite_existing:
                existing_vars[k] = v
                updated_keys.append(k)
            else:
                skipped_keys.append(k)
        else:
            existing_vars[k] = v
            added_keys.append(k)

    # Reconstruct clean .env file
    new_content_lines = []
    written_keys = set()

    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k in existing_vars and k not in written_keys:
                new_content_lines.append(f"{k}={existing_vars[k]}")
                written_keys.add(k)
            else:
                new_content_lines.append(line)
        else:
            new_content_lines.append(line)

    # Append any remaining newly added keys
    if added_keys:
        if new_content_lines and new_content_lines[-1].strip() != "":
            new_content_lines.append("")
        new_content_lines.append(f"# Added automatically by Nemo DevOps ({len(added_keys)} variables)")
        for k in added_keys:
            if k not in written_keys:
                new_content_lines.append(f"{k}={existing_vars[k]}")
                written_keys.add(k)

    target_path.write_text("\n".join(new_content_lines) + "\n", encoding="utf-8")

    def _mask(val: str) -> str:
        if len(val) <= 6:
            return "***"
        return val[:3] + "..." + val[-3:]

    masked_summary = {k: _mask(v) for k, v in env_vars.items()}

    return {
        "env_file": str(target_path),
        "added": added_keys,
        "updated": updated_keys,
        "skipped": skipped_keys,
        "configured_variables": masked_summary,
    }
