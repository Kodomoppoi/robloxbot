"""Testes da interface visual executável (smoke test headless)."""

from __future__ import annotations

from robloxbot.ui.app import main


def test_gui_smoke_test_builds_tabs_cleanly(capsys) -> None:
    code = main(["--smoke-test"])
    assert code == 0
    out = capsys.readouterr().out
    assert "GUI_SMOKE_OK" in out
