import io
import json
import re
import sys
from pathlib import Path

import pytest
from textual.widgets import ContentSwitcher

from burrow.app import BurrowApp
from burrow.broker.client import Broker
from burrow.cli import main
from burrow.core.config import Profile, Settings
from burrow.core.updates import installed_version
from burrow.screens.home import BRAND_LOCKUP, TUNNEL_ICON, WORDMARK, brand_art
from burrow.screens.setup import SetupWizard
from burrow.ui.theme import EMBER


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


@pytest.mark.parametrize("width", [32, 80])
@pytest.mark.parametrize(
    ("command", "detail"),
    [
        ("configure", "--database"),
        ("topology", "--scenario"),
        ("--profile dev topology", "--scenario"),
        ("notify-test", "--event"),
        ("tunnel", "--exec"),
        ("credentials", "--show"),
        ("expect", "--confirm-tap"),
        ("mcp", "--demo"),
        ("agents", "--print-only"),
        ("agents setup", "--client"),
        ("local", "--config"),
        ("local create", "--stream-port"),
        ("local status", "--name"),
        ("local start", "--name"),
        ("local stop", "--name"),
        ("local restart", "--name"),
        ("local credentials", "--show"),
        ("catalog", "--config"),
        ("catalog list", "configured sources"),
        ("catalog add", "--allow-direct"),
        ("catalog remove", "local cache"),
        ("catalog startup", "{on,off}"),
        ("catalog check", "available update"),
        ("catalog sync", "--dry-run"),
        ("catalog rollback", "--version"),
        ("catalog versions", "available offline"),
        ("catalog entries", "--source"),
        ("catalog copy", "entry ID"),
        ("catalog init", "--id"),
        ("catalog validate", "--previous-index"),
        ("catalog publish", "--acknowledge-warnings"),
        ("catalog tag", "--confirm"),
    ],
)
def test_cli_command_help_describes_each_command(monkeypatch, capsys, command, detail, width):
    monkeypatch.setenv("COLUMNS", str(width))
    monkeypatch.setattr(sys, "argv", ["burrow", *command.split(), "--help"])
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 0
    captured = capsys.readouterr()
    usage_command = command.removeprefix("--profile dev ")
    normalized = " ".join(captured.out.split())
    assert normalized.startswith(f"usage: burrow {usage_command}")
    assert "Examples\n" in captured.out
    assert detail in normalized
    assert max(map(len, captured.out.splitlines())) <= width
    assert "\x1b" not in captured.out
    assert not captured.err
    if usage_command == "notify-test":
        assert "--config" in captured.out
        assert "--scenario" not in captured.out
    if usage_command == "configure":
        assert "--kubernetes" not in captured.out


def test_root_help_groups_all_flags_and_styles_only_interactive_output(monkeypatch):
    output = io.StringIO()
    monkeypatch.setattr(output, "isatty", lambda: True)
    monkeypatch.setattr(sys, "stdout", output)
    monkeypatch.setattr(sys, "argv", ["burrow", "--help"])
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", "48")
    monkeypatch.delenv("NO_COLOR", raising=False)
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 0
    styled = output.getvalue()
    assert "\x1b[" in styled
    plain = re.sub(r"\x1b\[[0-9;]+m", "", styled)
    usage = plain.split("usage:", 1)[1]
    assert usage.startswith(" burrow [OPTIONS]\n")
    assert usage.index("Examples") < usage.index("Connection and capture:")
    assert "agents setup" in usage and "mcp" in usage
    assert max(map(len, plain.splitlines())) <= 48
    assert set(re.findall(r"^  (?:-h, )?(--[a-z-]+)", usage, re.MULTILINE)) == {
        "--help",
        "--version",
        "--check-updates",
        "--icon-path",
        "--scenario",
        "--no-animation",
        "--ascii",
        "--debug-hud",
        "--demo",
        "--quiet",
        "--no-sound",
        "--no-desktop-notify",
        "--event",
        "--database",
        "--theme",
        "--config",
        "--profile",
        "--kubernetes",
        "--plan",
        "--inspect",
        "--yes",
    }


def test_loading_legacy_settings_ignores_update_index(tmp_path):
    path = tmp_path / "settings.json"
    original = Settings(
        database="capture.sqlite3",
        profile="work",
        profiles={"work": Profile("work")},
        setup_complete=True,
        check_updates=False,
    )
    original.save(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["update_index"] = "https://packages.example.test/api/pypi/dev/simple"
    path.write_text(json.dumps(data), encoding="utf-8")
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
