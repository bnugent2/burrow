import io
import sys
from pathlib import Path

import pytest
from textual.widgets import ContentSwitcher

from burrow.app import BurrowApp
from burrow.broker import Broker
from burrow.cli import main
from burrow.config import Profile, Settings
from burrow.home import BRAND_LOCKUP, TUNNEL_ICON, WORDMARK, brand_art
from burrow.setup import SetupWizard
from burrow.theme import EMBER
from burrow.updates import installed_version


@pytest.mark.parametrize("command", ["--help", "--version"])
@pytest.mark.parametrize(
    ("interactive", "width"), [(False, 80), (True, 32), (True, 50), (True, 80)]
)
def test_cli_branding_fits_terminal_and_keeps_redirection_plain(
    monkeypatch, command, interactive, width
):
    output = io.StringIO()
    monkeypatch.setattr(output, "isatty", lambda: interactive)
    monkeypatch.setattr(sys, "stdout", output)
    monkeypatch.setattr(sys, "argv", ["burrow", command])
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", str(width))
    monkeypatch.setenv("NO_COLOR", "1")
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 0
    text = output.getvalue()
    if command == "--help":
        assert "configure" in text
    if interactive:
        stencil = {32: TUNNEL_ICON, 50: WORDMARK, 80: BRAND_LOCKUP}[width]
        art_lines = brand_art(stencil, EMBER, monochrome=True).plain.splitlines()
        lines = text.splitlines()
        assert [line.rstrip() for line in lines[:4]] == [line.rstrip() for line in art_lines]
        assert lines[4] == (f"v{installed_version()}" if command == "--version" else "")
    else:
        assert "\x1b" not in text
        assert "█" not in text
        if command == "--version":
            assert text == f"Burrow {installed_version()}\n"


def test_configuring_updates_preserves_existing_settings(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    original = Settings(
        database="capture.sqlite3",
        profile="work",
        profiles={"work": Profile("work")},
        setup_complete=True,
        check_updates=False,
    )
    original.save(path)
    index = "https://packages.example.test/api/pypi/dev/simple"
    monkeypatch.setattr(sys, "argv", ["burrow", "--config", str(path), "--set-update-index", index])
    main()
    original.update_index = index
    assert Settings.load(path) == original


def test_printing_icon_path_does_not_load_settings(monkeypatch, tmp_path, capsys):
    path = tmp_path / "settings.json"
    path.write_text("invalid legacy settings")
    monkeypatch.setattr(sys, "argv", ["burrow", "--config", str(path), "--icon-path"])
    main()
    icon = Path(capsys.readouterr().out.strip())
    assert icon.is_file()
    assert icon.suffix == (".ico" if sys.platform == "win32" else ".png")


def test_configure_opens_wizard_for_existing_profile(monkeypatch, tmp_path):
    path = tmp_path / "settings.json"
    settings = Settings(
        profile="work",
        profiles={"work": Profile("work")},
        setup_complete=True,
        check_updates=False,
    )
    settings.save(path)

    async def topology(self):
        return []

    async def run_with_pilot(self):
        assert self.settings_path == path
        assert self.settings.profile == "work"
        async with self.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            assert isinstance(self.screen, SetupWizard)
            await pilot.press("escape")
            assert not isinstance(self.screen, SetupWizard)
            assert self.query_one("#views", ContentSwitcher).current == "home"

    monkeypatch.setattr(Broker, "topology", topology)
    monkeypatch.setattr(BurrowApp, "run_async", run_with_pilot)
    monkeypatch.setattr(sys, "argv", ["burrow", "configure", "--config", str(path)])
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 0
    assert Settings.load(path) == settings


def test_tui_crash_returns_nonzero_and_omits_exception_values(monkeypatch, tmp_path, capsys):
    original = BurrowApp.run_async

    async def run_headless(self):
        return await original(self, headless=True)

    def unexpected_failure(self):
        raise RuntimeError("password=private-value")

    monkeypatch.setattr(BurrowApp, "run_async", run_headless)
    monkeypatch.setattr(BurrowApp, "on_mount", unexpected_failure)
    monkeypatch.setattr(
        sys, "argv", ["burrow", "--demo", "--config", str(tmp_path / "config.json")]
    )
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 1
    error_output = capsys.readouterr().err
    assert "Burrow closed unexpectedly" in error_output
    assert "RuntimeError" in error_output
    assert "private-value" not in error_output
