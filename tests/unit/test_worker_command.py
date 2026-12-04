"""Unit tests for admin-triggered worker process launches."""

from __future__ import annotations

from typing import Any

import pytest

from src.admin import _parser
from src.config import Settings
from src.services.worker_command import WorkerCommandError, WorkerCommandLauncher


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        app_env="test",
        jwt_secret_key="worker-command-secret-with-32-bytes",
    )


class FakeProcess:
    pid = 4321

    def __init__(self, command: list[str], **kwargs: Any) -> None:
        self.command = command
        self.kwargs = kwargs


def test_scrape_and_ingestion_commands_are_structured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[FakeProcess] = []

    def fake_popen(command: list[str], **kwargs: Any) -> FakeProcess:
        process = FakeProcess(command, **kwargs)
        seen.append(process)
        return process

    monkeypatch.setattr("src.services.worker_command.subprocess.Popen", fake_popen)
    launcher = WorkerCommandLauncher(make_settings())

    scrape = launcher.launch_scrape(portal="bayern", max_pages=2)
    ingestion = launcher.launch_ingestion(limit=5)

    assert scrape.pid == 4321
    assert scrape.command[-4:] == ("--portal", "bayern", "--max-pages", "2")
    assert ingestion.command[-4:] == ("src.worker", "process", "--limit", "5")
    assert all(process.kwargs["stdout"] is not None for process in seen)


def test_windows_worker_process_is_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[FakeProcess] = []

    def fake_popen(command: list[str], **kwargs: Any) -> FakeProcess:
        process = FakeProcess(command, **kwargs)
        seen.append(process)
        return process

    monkeypatch.setattr("src.services.worker_command.subprocess.Popen", fake_popen)
    monkeypatch.setattr("src.services.worker_command.os.name", "nt")
    monkeypatch.setattr(
        "src.services.worker_command.windows_no_window_kwargs",
        lambda *, new_process_group=False: {
            "creationflags": 0x08000000 | (0x00000200 if new_process_group else 0)
        },
    )

    WorkerCommandLauncher(make_settings()).launch_ingestion(limit=1)

    assert seen[0].kwargs["creationflags"] == 0x08000200


def test_unknown_portal_is_rejected() -> None:
    launcher = WorkerCommandLauncher(make_settings())

    with pytest.raises(WorkerCommandError, match="unknown portal"):
        launcher.launch_scrape(portal="does-not-exist")


def test_disabled_portal_is_rejected() -> None:
    launcher = WorkerCommandLauncher(make_settings())

    with pytest.raises(WorkerCommandError, match="disabled"):
        launcher.launch_scrape(portal="hessen")


def test_source_filters_and_cpv_flags_are_forwarded(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[FakeProcess] = []

    def fake_popen(command: list[str], **kwargs: Any) -> FakeProcess:
        process = FakeProcess(command, **kwargs)
        seen.append(process)
        return process

    monkeypatch.setattr("src.services.worker_command.subprocess.Popen", fake_popen)

    result = WorkerCommandLauncher(make_settings()).launch_scrape(
        portal="all",
        source_ids=["33"],
        source_domains=["evergabe.nrw.de"],
        source_groups=["state"],
        include_unverified=True,
        cpv_categories=["waste_bags"],
        cpv_codes=["39830000"],
        cpv_select_all=False,
    )

    command = result.command
    assert command[command.index("--source") + 1] == "33"
    assert command[command.index("--source-domain") + 1] == "evergabe.nrw.de"
    assert command[command.index("--source-group") + 1] == "state"
    assert "--include-unverified" in command
    assert command[command.index("--cpv-category") + 1] == "waste_bags"
    assert command[command.index("--cpv-code") + 1] == "39830000"
    assert "--no-select-all" in command
    assert seen[0].command == list(command)


def test_unknown_source_filter_is_rejected() -> None:
    launcher = WorkerCommandLauncher(make_settings())

    with pytest.raises(WorkerCommandError, match="no runnable registered source matches"):
        launcher.launch_scrape(portal="all", source_ids=["does-not-exist"])


def test_family_compatible_source_can_be_triggered_explicitly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.services.worker_command.subprocess.Popen",
        lambda command, **kwargs: FakeProcess(command, **kwargs),
    )
    launcher = WorkerCommandLauncher(make_settings())

    # Index 1 is a registered, non-enabled source with a detected adapter.
    result = launcher.launch_scrape(portal="all", source_ids=["1"], include_unverified=True)

    assert "--source" in result.command
    assert "--include-unverified" in result.command
    assert "1" in result.command


def test_family_compatible_source_needs_include_unverified() -> None:
    launcher = WorkerCommandLauncher(make_settings())

    with pytest.raises(WorkerCommandError, match="include_unverified"):
        launcher.launch_scrape(portal="all", source_ids=["1"])


def test_include_unverified_allows_a_disabled_catalogue_portal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "src.services.worker_command.subprocess.Popen",
        lambda command, **kwargs: FakeProcess(command, **kwargs),
    )
    launcher = WorkerCommandLauncher(make_settings())

    result = launcher.launch_scrape(portal="hessen", include_unverified=True)

    assert "--include-unverified" in result.command
    assert result.command[result.command.index("--portal") + 1] == "hessen"


def test_worker_run_retention_cli_arguments_parse() -> None:
    args = _parser().parse_args(["purge-worker-runs", "--retention-days", "30", "--dry-run", "--json"])

    assert args.command == "purge-worker-runs"
    assert args.retention_days == 30
    assert args.dry_run is True
    assert args.as_json is True
