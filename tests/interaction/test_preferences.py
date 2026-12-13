import asyncio
import sys
from dataclasses import fields
from types import SimpleNamespace

import pytest
from textual.widgets import Button, Input, Label, OptionList, Switch, TabbedContent

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.appearance import desktop_appearance, detect_theme, terminal_appearance
from burrow.core.config import Profile, Settings
from burrow.screens.settings_controls import SettingHelp
from burrow.screens.settings_schema import PROFILE, SETTINGS
from burrow.screens.setup import CustomizeSetup
from burrow.ui.theme import THEME_NAMES, THEME_VARIANTS
from burrow.ui.theme_picker import ThemePicker


def test_schema_documents_all_config_fields(tmp_path):
    assert set(THEME_VARIANTS) == set(THEME_NAMES)
    for model, specs, defaults in (
        (Settings, SETTINGS, Settings()),
        (Profile, PROFILE, Profile("")),
    ):
        assert set(specs) == {item.name for item in fields(model)}
        for key, spec in specs.items():
            assert spec.label and spec.description and spec.allowed
            help_text = spec.describe(getattr(defaults, key))
            assert "Default" in help_text
            assert "restart" in help_text or "next launch" in help_text
    path = tmp_path / "settings.json"
    path.write_text("{}")
    assert Settings.load(path).theme == "system"
    path.write_text('{"theme":"ember"}')
    assert Settings.load(path).theme == "ember"


@pytest.mark.parametrize(
    ("value", "result"),
    [("15;0", False), ("0;default;15", True), ("0;255", True), ("0;232", False), ("bad", None)],
)
def test_terminal_palette_background(value, result):
    assert terminal_appearance(value) is result


@pytest.mark.parametrize(
    ("platform", "responses", "expected"),
    [
        ("win32", {"reg.exe": "    AppsUseLightTheme    REG_DWORD    0x1"}, True),
        ("darwin", {"AppleInterfaceStyle": "Dark"}, False),
        ("darwin", {"AppleLanguages": "(en)"}, True),
        ("linux", {"gdbus": "(<uint32 1>,)"}, False),
        ("linux", {"gdbus": "(<uint32 0>,)", "gsettings": "'prefer-light'"}, True),
    ],
)
async def test_desktop_appearance_probes(monkeypatch, platform, responses, expected):
    monkeypatch.setattr("burrow.core.appearance.sys", SimpleNamespace(platform=platform))
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/unused")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")

    async def probe(*args):
        return responses.get(args[-1], responses.get(args[0], ""))

    monkeypatch.setattr("burrow.core.appearance.probe", probe)
    assert await desktop_appearance() is expected


async def test_system_appearance_precedence_and_bound(monkeypatch):
    tty = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(sys, "stdin", tty)
    monkeypatch.setattr(sys, "stdout", tty)
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    monkeypatch.delenv("SSH_TTY", raising=False)
    calls = []

    async def desktop():
        calls.append(True)
        return True

    monkeypatch.setattr("burrow.core.appearance.desktop_appearance", desktop)
    monkeypatch.setenv("COLORFGBG", "15;0")
    assert await detect_theme() == "ember"
    assert not calls
    monkeypatch.delenv("COLORFGBG")
    assert await detect_theme() == "porcelain"
    assert len(calls) == 1
    monkeypatch.setenv("SSH_TTY", "/dev/pts/0")
    assert await detect_theme() == "ember"
    monkeypatch.delenv("SSH_TTY")
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
    assert await detect_theme() == "ember"
    assert len(calls) == 1

    async def slow():
        await asyncio.sleep(10)

    monkeypatch.setattr(sys, "stdin", tty)
    monkeypatch.setattr("burrow.core.appearance.desktop_appearance", slow)
    assert await asyncio.wait_for(detect_theme(), 0.9) == "ember"


async def press_button(pilot, selector):
    widget = pilot.app.screen.query_one(selector, Button)
    widget.focus()
    await pilot.press("enter")
    await pilot.pause()


@pytest.mark.e2e
async def test_theme_picker_preview_revert_help_search_and_reset(tmp_path):
    app = BurrowApp(
        DemoBroker(), None, settings=Settings(theme="ember"), settings_path=tmp_path / "prefs.json"
    )
    async with app.run_test(size=(80, 24)) as pilot:
        app.switch_view("settings")
        await pilot.pause()
        app.settings_view.query_one(TabbedContent).active = "cfg-preferences"
        await pilot.pause()
        await press_button(pilot, "#cfg-theme")
        assert isinstance(app.screen, ThemePicker)
        picker = app.screen
        options = picker.query_one(OptionList)
        assert options.get_option_at_index(0).id == "system"
        ids = [options.get_option_at_index(index).id for index in range(options.option_count)]
        assert ids.index("porcelain") == ids.index("ember") + 1
        picker.query_one(Input).value = "porcelain"
        await pilot.pause()
        assert app.theme == "porcelain"
        await pilot.press("escape")
        await pilot.pause()
        assert app.theme == "ember"

        await press_button(pilot, "#cfg-theme")
        await press_button(pilot, "#theme-variant")
        picker = app.screen
        options = picker.query_one(OptionList)
        assert all(
            THEME_VARIANTS[options.get_option_at_index(i).id] == "Light"
            for i in range(1, options.option_count)
        )
        picker.query_one(Input).value = "porcelain"
        await pilot.pause()
        options.focus()
        await pilot.press("enter")
        await pilot.pause()
        assert app.theme == "porcelain"
        assert app.settings.theme == "ember"
        await pilot.press("f1")
        await pilot.pause()
        assert isinstance(app.screen, SettingHelp)
        await pilot.press("escape")
        app.settings_view.query_one("#cfg-theme", Button).focus()
        await pilot.pause()
        await pilot.press("ctrl+r")
        await pilot.pause()
        assert app.theme_choice == "system"
        app.settings_view.query_one("#cfg-search", Input).value = "export workers"
        await pilot.pause()
        assert "1 matching" in str(app.settings_view.query_one("#cfg-field-help", Label).render())
        assert not (tmp_path / "prefs.json").exists()


@pytest.mark.e2e
async def test_customize_reviews_and_saves_only_after_confirmation(tmp_path):
    path = tmp_path / "settings.json"
    original = Settings(theme="porcelain", workers=4)
    original.save(path)
    app = BurrowApp(DemoBroker(), None, settings=original, settings_path=path, setup_on_launch=True)
    async with app.run_test(size=(76, 24)) as pilot:
        await pilot.pause()
        await press_button(pilot, "#customize")
        assert isinstance(app.screen, CustomizeSetup)
        await press_button(pilot, "#customize-next")
        app.screen.query_one("#cfg-reduced_motion", Switch).value = True
        await pilot.press("escape")
        await pilot.pause()
        assert Settings.load(path) == original
        assert app.theme == "porcelain"

        app.open_setup()
        await pilot.pause()
        await press_button(pilot, "#customize")
        await press_button(pilot, "#customize-skip")
        app.screen.query_one("#cfg-reduced_motion", Switch).value = True
        await press_button(pilot, "#customize-next")
        app.screen.query_one("#cfg-workers", Input).value = "6"
        await press_button(pilot, "#customize-next")
        await press_button(pilot, "#customize-skip")
        assert Settings.load(path) == original
        summary = str(app.screen.query_one("#customize-summary", Label).render())
        assert "Export workers  4 → 6" in summary
        assert "Reduce motion  Off → On" in summary
        await press_button(pilot, "#customize-next")
        for _ in range(100):
            if app.settings.setup_complete:
                break
            await asyncio.sleep(0.03)
        saved = Settings.load(path)
        assert saved.setup_complete and saved.workers == 6 and saved.reduced_motion
        assert saved.theme == "porcelain"
        assert app.animation_level == "none"
