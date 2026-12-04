"""Windows quiet-process launch helpers."""

from __future__ import annotations

import subprocess

import pytest

from src.services import subprocess_utils


def test_no_window_kwargs_are_empty_outside_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess_utils.os, "name", "posix")

    assert subprocess_utils.windows_no_window_kwargs() == {}
    assert subprocess_utils.windows_no_window_kwargs(new_process_group=True) == {}


def test_no_window_kwargs_include_create_no_window_and_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(subprocess_utils.os, "name", "nt")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200, raising=False)

    assert subprocess_utils.windows_no_window_kwargs() == {
        "creationflags": 0x08000000,
    }
    assert subprocess_utils.windows_no_window_kwargs(new_process_group=True) == {
        "creationflags": 0x08000200,
    }
