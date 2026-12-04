"""Launch bounded worker commands from the admin operations console."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from src.config import Settings
from src.scrapers.portal_config import PortalConfigError, load_portal_targets
from src.scrapers.source_registry import (
    SourceRegistryError,
    load_source_registry,
    merge_source_targets,
)
from src.services.subprocess_utils import windows_no_window_kwargs

__all__ = [
    "WorkerCommandError",
    "WorkerCommandLauncher",
    "WorkerCommandResult",
]


class WorkerCommandError(ValueError):
    """Raised when a manual worker command cannot be started."""


@dataclass(frozen=True, slots=True)
class WorkerCommandResult:
    action: str
    command: tuple[str, ...]
    pid: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "accepted": True,
            "action": self.action,
            "command": list(self.command),
            "pid": self.pid,
        }


class WorkerCommandLauncher:
    """Spawn a detached one-shot worker for an admin-triggered run.

    Portal/domain advisory locks still protect against duplicate workers. The
    API only starts a process and returns immediately; progress is visible in
    ``worker_runs`` and the ingestion queue.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def launch_scrape(
        self,
        *,
        portal: str = "all",
        max_pages: int | None = 1,
        command_id: str | None = None,
        source_ids: Sequence[str] = (),
        source_domains: Sequence[str] = (),
        source_groups: Sequence[str] = (),
        include_unverified: bool = False,
        cpv_categories: Sequence[str] = (),
        cpv_codes: Sequence[str] = (),
        cpv_select_all: bool | None = None,
    ) -> WorkerCommandResult:
        self._validate_portal(
            portal,
            source_ids=source_ids,
            source_domains=source_domains,
            source_groups=source_groups,
            include_unverified=include_unverified,
        )
        command = [sys.executable, "-m", "src.worker", "scrape", "--portal", portal]
        if max_pages is not None:
            command.extend(["--max-pages", str(max_pages)])
        for value in source_ids:
            command.extend(["--source", value])
        for value in source_domains:
            command.extend(["--source-domain", value])
        for value in source_groups:
            command.extend(["--source-group", value])
        if include_unverified:
            command.append("--include-unverified")
        for category in cpv_categories:
            command.extend(["--cpv-category", category])
        for code in cpv_codes:
            command.extend(["--cpv-code", code])
        if cpv_select_all is not None:
            command.append("--select-all" if cpv_select_all else "--no-select-all")
        if command_id is not None:
            command.extend(["--command-id", command_id])
        return self._spawn("scrape", command)

    def launch_ingestion(
        self,
        *,
        limit: int = 10,
        command_id: str | None = None,
    ) -> WorkerCommandResult:
        if not 1 <= limit <= 50:
            raise WorkerCommandError("limit must be between 1 and 50")
        command = [
            sys.executable,
            "-m",
            "src.worker",
            "process",
            "--limit",
            str(limit),
        ]
        if command_id is not None:
            command.extend(["--command-id", command_id])
        return self._spawn("ingestion", command)

    def terminate(self, pid: int) -> bool:
        """Send a graceful termination request to a running command process."""

        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return False
        except OSError as exc:  # pragma: no cover - platform-specific permission errors
            raise WorkerCommandError(f"could not terminate worker process {pid}: {exc}") from exc
        return True

    def _validate_portal(
        self,
        portal: str,
        *,
        source_ids: Sequence[str] = (),
        source_domains: Sequence[str] = (),
        source_groups: Sequence[str] = (),
        include_unverified: bool = False,
    ) -> None:
        explicit_sources = bool(source_ids or source_domains or source_groups)
        try:
            targets = load_portal_targets(self.settings.portal_config_file, enabled_only=False)
            sources = load_source_registry(self.settings.source_registry_file)
            plan = merge_source_targets(
                targets,
                sources,
                source_ids=source_ids,
                source_domains=source_domains,
                source_groups=source_groups,
                include_unverified=include_unverified,
            )
        except (PortalConfigError, SourceRegistryError) as exc:
            raise WorkerCommandError(f"source catalogue unavailable: {exc}") from exc
        if explicit_sources and not plan.selected_sources:
            raise WorkerCommandError(
                "no runnable registered source matches the request; "
                "pass include_unverified to pilot family-compatible sources"
            )
        if explicit_sources and not plan.targets:
            raise WorkerCommandError("the matched sources have no executable scraper adapter")
        if portal == "all":
            return
        target = next((item for item in plan.targets if item.id == portal), None)
        if target is None:
            catalogue_target = next((item for item in targets if item.id == portal), None)
            if catalogue_target is not None and not explicit_sources and not include_unverified:
                raise WorkerCommandError(
                    f"portal {portal!r} is disabled; enable it in portals.yaml or pass include_unverified"
                )
            raise WorkerCommandError(f"unknown portal {portal!r}")
        if not explicit_sources and not include_unverified and not target.enabled:
            raise WorkerCommandError(
                f"portal {portal!r} is disabled; enable it in portals.yaml or pass include_unverified"
            )

    def _spawn(self, action: str, command: list[str]) -> WorkerCommandResult:
        kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "posix":
            kwargs["start_new_session"] = True
        else:
            # Detached worker without a visible console window on Windows.
            kwargs.update(windows_no_window_kwargs(new_process_group=True))
        try:
            process = subprocess.Popen(command, **kwargs)
        except OSError as exc:
            raise WorkerCommandError(f"could not start {action} worker: {exc}") from exc
        return WorkerCommandResult(action=action, command=tuple(command), pid=process.pid)
