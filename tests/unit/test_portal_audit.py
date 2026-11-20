"""Coverage-audit exit-code behaviour."""

from __future__ import annotations

from scripts.audit_portals import exit_code


def test_exit_code_reports_errors_and_optional_zero_results() -> None:
    ok = [{"status": "ok", "enabled": True}]
    zero = [{"status": "zero_results", "enabled": True}]
    disabled_zero = [{"status": "zero_results", "enabled": False}]
    error = [{"status": "error", "enabled": True}]

    assert exit_code(ok) == 0
    assert exit_code(zero) == 0
    assert exit_code(zero, fail_on_zero=True) == 1
    assert exit_code(disabled_zero, fail_on_zero=True) == 0
    assert exit_code(error) == 1
