"""Autonomous SRE Watcher & Real-Time Terminal Log Interceptor for Nemo DevOps."""

from __future__ import annotations

import collections
import logging
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from rich.console import Console
from rich.panel import Panel

logger = logging.getLogger(__name__)
console = Console()


@dataclass
class CaughtErrorEvent:
    timestamp: float
    error_type: str
    message: str
    stack_trace: list[str] = field(default_factory=list)
    detected_file: str | None = None
    detected_line: int | None = None
    suggested_fix: str | None = None
    context_lines: list[str] = field(default_factory=list)


class SreWatcher:
    """Supervises running development processes, intercepts exceptions in real time, and diagnoses root causes."""

    ERROR_PATTERNS = [
        re.compile(r"Traceback \(most recent call last\):", re.IGNORECASE),
        re.compile(r"(?:(?:[A-Z][a-zA-Z0-9]+)?(?:Error|Exception|Fault|Crash)):\s*(.*)", re.IGNORECASE),
        re.compile(r"UnhandledPromiseRejection(?:Warning)?:\s*(.*)", re.IGNORECASE),
        re.compile(r"\b(?:ECONNREFUSED|ETIMEDOUT|ENOTFOUND)\b", re.IGNORECASE),
        re.compile(r"HTTP\/\d(?:\.\d)?\s+50[0-9]\b|status code 50[0-9]|Internal Server Error", re.IGNORECASE),
        re.compile(r"psycopg2\.(?:OperationalError|ProgrammingError):\s*(.*)", re.IGNORECASE),
        re.compile(r"sqlite3\.(?:OperationalError|IntegrityError):\s*(.*)", re.IGNORECASE),
    ]

    def __init__(
        self,
        workspace_dir: Path | str | None = None,
        auto_remediate: bool = False,
        on_error_detected: Callable[[CaughtErrorEvent], None] | None = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir or Path.cwd()).resolve()
        self.auto_remediate = auto_remediate
        self.on_error_detected = on_error_detected
        self.recent_errors: list[CaughtErrorEvent] = []
        self._history_buffer: collections.deque[str] = collections.deque(maxlen=40)
        self._stop_event = threading.Event()

    def parse_line_for_error(self, line: str) -> bool:
        """Check if incoming terminal line indicates an active error or trace start."""
        return any(pat.search(line) for pat in self.ERROR_PATTERNS)

    def extract_file_and_line(self, lines: list[str]) -> tuple[str | None, int | None]:
        """Parse stack trace lines to find the relevant project source file and line number."""
        # Python: File "path/to/file.py", line 42, in ...
        py_match = re.findall(r'File\s+["\']([^"\']+)["\'],\s+line\s+(\d+)', "\n".join(lines))
        if py_match:
            # Pick the deepest file that resides inside the workspace
            for fpath, lnum in reversed(py_match):
                p = Path(fpath)
                if not p.is_absolute():
                    p = self.workspace_dir / p
                if self.workspace_dir in p.parents or p == self.workspace_dir:
                    return str(p), int(lnum)
            # Fallback to the last match
            return py_match[-1][0], int(py_match[-1][1])

        # JS/Node: at Object.<anonymous> (/path/to/file.js:42:15) or at file.ts:12:34
        js_match = re.findall(r'(?:at\s+.*?\s+\(?|\s+)([A-Za-z0-9_\-\.\/\\:]+):(\d+):\d+\)?', "\n".join(lines))
        if js_match:
            for fpath, lnum in reversed(js_match):
                p = Path(fpath)
                if not p.is_absolute():
                    p = self.workspace_dir / p
                if self.workspace_dir in p.parents:
                    return str(p), int(lnum)
            return js_match[-1][0], int(js_match[-1][1])

        return None, None

    def diagnose_error(self, message: str, context: list[str], file_path: str | None, line_num: int | None) -> str:
        """Perform automated root-cause diagnosis for intercepted error."""
        full_ctx = "\n".join(context)

        # Missing Environment Variable
        env_match = re.search(r"KeyError:\s*['\"]([A-Z0-9_]+)['\"]", full_ctx)
        if env_match:
            var_name = env_match.group(1)
            return f"Missing environment variable: '{var_name}'. Add it to your .env file or run 'nemo cloud env sync'."

        # Database Connection Refused
        if "ECONNREFUSED" in full_ctx or "ConnectionRefusedError" in full_ctx or "could not connect to server" in full_ctx:
            return "Database connection refused. Verify that your cloud DB (AWS RDS / Supabase) or local Postgres is running and network access / security groups are open."

        # Missing Module / Package
        mod_match = re.search(r"ModuleNotFoundError:\s*No module named\s*['\"]([^'\"]+)['\"]", full_ctx)
        if mod_match:
            pkg = mod_match.group(1)
            return f"Missing dependency '{pkg}'. Run 'uv add {pkg}' or 'pip install {pkg}' to resolve."

        # Missing Table / Column
        db_miss = re.search(r'(?:relation|table|column)\s+["\']?([a-zA-Z0-9_]+)["\']?\s+does not exist', full_ctx, re.IGNORECASE)
        if db_miss:
            item = db_miss.group(1)
            return f"Schema mismatch: database entity '{item}' does not exist. A pending migration needs to be executed via 'nemo db drift'."

        if file_path and line_num:
            return f"Exception occurred in {Path(file_path).name} at line {line_num}. Inspect code guardrails."

        return f"Unhandled exception: {message[:120]}"

    def handle_intercepted_error(self, trigger_line: str, stack_lines: list[str]) -> CaughtErrorEvent:
        """Assemble diagnosed error event and output diagnostic card to developer."""
        combined = list(self._history_buffer)[-15:] + stack_lines
        detected_file, detected_line = self.extract_file_and_line(combined)
        fix = self.diagnose_error(trigger_line, combined, detected_file, detected_line)

        err_type = "Runtime Error"
        type_match = re.search(r"([A-Za-z0-9_]+(?:Error|Exception))", trigger_line)
        if type_match:
            err_type = type_match.group(1)

        event = CaughtErrorEvent(
            timestamp=time.time(),
            error_type=err_type,
            message=trigger_line.strip(),
            stack_trace=stack_lines,
            detected_file=detected_file,
            detected_line=detected_line,
            suggested_fix=fix,
            context_lines=combined,
        )
        self.recent_errors.append(event)

        loc_str = f"{Path(detected_file).name}:{detected_line}" if (detected_file and detected_line) else "Unknown"

        console.print(Panel(
            f"[bold red]⚡ Nemo SRE Intercepted Error:[/bold red] [bold yellow]{err_type}[/bold yellow]\n\n"
            f"• [bold]Message:[/bold] {event.message[:140]}\n"
            f"• [bold]Location:[/bold] {loc_str}\n"
            f"• [bold cyan]Autonomous Diagnosis:[/bold cyan] {fix}",
            title="[bold red]SRE Incident Auto-Captured[/bold red]",
            border_style="red",
        ))

        if self.on_error_detected:
            self.on_error_detected(event)

        return event

    def run_process_and_watch(self, command: str | list[str]) -> int:
        """Launch development process, mirror its output, and continuously catch runtime errors."""
        cmd_str = command if isinstance(command, str) else " ".join(command)
        console.print(f"[bold cyan]🔍 Nemo SRE Watcher Active:[/bold cyan] Supervising [bold green]{cmd_str}[/bold green]\n")

        # Use shell=True on Windows for command strings (like 'npm run dev' or 'uvicorn ...')
        proc = subprocess.Popen(
            command,
            shell=isinstance(command, str),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            cwd=str(self.workspace_dir),
        )

        in_traceback = False
        traceback_acc: list[str] = []

        try:
            assert proc.stdout is not None
            for line in iter(proc.stdout.readline, ""):
                sys.stdout.write(line)
                sys.stdout.flush()
                clean = line.rstrip()
                self._history_buffer.append(clean)

                if "Traceback (most recent call last):" in clean:
                    in_traceback = True
                    traceback_acc = [clean]
                    continue

                if in_traceback:
                    traceback_acc.append(clean)
                    # Traceback concludes on error name line (e.g. ValueError: ...)
                    if re.match(r"^[A-Za-z0-9_.]+(?:Error|Exception):", clean):
                        in_traceback = False
                        self.handle_intercepted_error(clean, traceback_acc)
                        traceback_acc = []
                elif self.parse_line_for_error(clean):
                    self.handle_intercepted_error(clean, [clean])

            proc.wait()
            return proc.returncode
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
            console.print("\n[dim]Nemo SRE Watcher stopped by user.[/dim]")
            return 0
