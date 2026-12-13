import asyncio
from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from burrow.core.config import Settings
from burrow.notifications import Notification, NotificationEvent, NotificationSettings, Notifier
from burrow.notifications.backends.osc import OSC, escape
from burrow.notifications.backends.sound import Sound, player_args
from burrow.notifications.environment import detect

Event = NotificationEvent


class Recorder:
    def __init__(self, name, calls, *, fail=False):
        self.name = name
        self.calls = calls
        self.fail = fail

    def available(self, env):
        return True

    async def send(self, notification, settings):
        self.calls.append((self.name, notification))
        if self.fail:
            raise OSError("unavailable")
        return True


@pytest.mark.parametrize(
    ("event", "env", "focused", "changes", "expected"),
    [
        (Event.DONE, {}, True, {}, ["toast", "sound"]),
        (Event.DONE, {}, True, {"min_duration_seconds": 15}, ["toast"]),
        (Event.DONE, {}, False, {"min_duration_seconds": 15}, ["toast", "sound"]),
        (Event.FAILED, {}, False, {"desktop": True}, ["toast", "desktop", "sound"]),
        (Event.FAILED, {"SSH_TTY": "/dev/pts/0"}, False, {"desktop": True}, ["toast", "osc"]),
        (Event.FAILED, {"container": "podman"}, False, {"osc": "off"}, ["toast", "bell"]),
        (Event.FAILED, {"CI": "true"}, False, {"desktop": True}, ["toast"]),
        (Event.FAILED, {}, False, {"enabled": False}, ["toast"]),
        (Event.FAILED, {}, True, {"sound": False}, ["toast"]),
        (Event.ATTENTION, {}, True, {}, ["toast"]),
        (Event.ATTENTION, {}, False, {"toast": False, "osc": "off"}, []),
        (Event.INFO, {}, False, {"desktop": True}, ["toast"]),
        (Event.INFO, {}, False, {"info_external": True}, ["toast", "sound"]),
    ],
)
async def test_delivery_matrix(event, env, focused, changes, expected):
    calls = []
    names = ("toast", "sound", "desktop", "bell")
    backends = [Recorder(name, calls) for name in names]
    if env.get("SSH_TTY"):
        backends.append(Recorder("osc", calls))
    notifier = Notifier(
        backends,
        lambda: detect(env, platform="linux", tty=True, focused=focused),
    )
    await notifier.notify(
        Notification(event, "private title", "private payload", 10, prompt_visible=True),
        replace(NotificationSettings(debounce_ms=0), **changes),
    )
    assert [name for name, _ in calls] == expected
    for name, item in calls:
        if name in {"desktop", "osc"}:
            assert (item.title, item.message) == ("Burrow", event.label)


async def test_failing_player_falls_back_without_losing_toast():
    calls = []
    notifier = Notifier(
        [Recorder("toast", calls), Recorder("sound", calls, fail=True), Recorder("bell", calls)],
        lambda: detect({}, platform="linux", tty=True),
    )
    await notifier.notify(
        Notification(Event.FAILED, "", "Failed"), NotificationSettings(debounce_ms=0)
    )
    assert [name for name, _ in calls] == ["toast", "sound", "bell"]


@given(duration=st.integers(0, 1000), threshold=st.integers(1, 1000))
def test_completion_threshold(duration, threshold):
    env = detect({}, platform="linux", tty=True, focused=True)
    item = Notification(Event.DONE, "", "", duration)
    assert Notifier.eligible(item, NotificationSettings(min_duration_seconds=threshold), env) == (
        duration >= threshold
    )


@given(delay=st.integers(0, 1500))
def test_external_debounce(delay):
    async def verify():
        now = 0.0
        calls = []

        async def no_wait(seconds):
            pass

        notifier = Notifier(
            [Recorder("sound", calls), Recorder("toast", calls)],
            lambda: detect({}, platform="linux", tty=True),
            clock=lambda: now,
            sleep=no_wait,
        )
        item = Notification(Event.FAILED, "", "")
        await notifier.notify(item, NotificationSettings())
        now += delay / 1000
        await notifier.notify(item, NotificationSettings())
        assert sum(name == "sound" for name, _ in calls) == 1 + (delay >= 750)

    asyncio.run(verify())


async def test_notifications_in_one_burst_are_coalesced():
    unblock = asyncio.Event()
    entered = asyncio.Event()

    async def wait(seconds):
        entered.set()
        await unblock.wait()

    calls = []
    notifier = Notifier(
        [Recorder("toast", calls)],
        lambda: detect({}, platform="linux", tty=False),
        sleep=wait,
    )
    settings = NotificationSettings()
    task = asyncio.create_task(notifier.notify(Notification(Event.INFO, "Job", "First"), settings))
    await entered.wait()
    await notifier.notify(Notification(Event.INFO, "Job", "Second"), settings)
    unblock.set()
    await task
    assert [item.message for _, item in calls] == ["Second (2 notifications)"]


@pytest.mark.parametrize(
    ("env", "flag"),
    [
        ({"SSH_CONNECTION": "connected"}, "ssh"),
        ({"SSH_TTY": "/dev/pts/1"}, "ssh"),
        ({"TMUX": "/tmp/socket"}, "tmux"),
        ({"GITLAB_CI": "true"}, "ci"),
        ({"WSL_DISTRO_NAME": "Ubuntu"}, "wsl"),
        ({"container": "docker"}, "container"),
    ],
)
def test_environment_detection(env, flag):
    assert getattr(detect(env, platform="linux", tty=True), flag)


@pytest.mark.parametrize(
    ("env", "protocol"),
    [
        ({"KITTY_WINDOW_ID": "1"}, "99"),
        ({"WEZTERM_EXECUTABLE": "wezterm"}, "777"),
        ({"TERM_PROGRAM": "ghostty"}, "777"),
        ({"TERM_PROGRAM": "iTerm.app"}, "9"),
        ({"TERM_PROGRAM": "unknown"}, None),
    ],
)
def test_detected_protocol(env, protocol):
    assert detect(env, platform="linux", tty=True).protocol == protocol


def test_osc_drops_control_sequences_and_wraps_tmux():
    value = escape("777", "title;bad", "body\x1b\a\x9d\n", tmux=True)
    assert value == "\x1bPtmux;\x1b\x1b]777;notify;titlebad;body\x1b\x1b\\\x1b\\"


async def test_unknown_osc_requires_an_explicit_protocol():
    writes = []
    osc = OSC(writes.append, lambda: detect({}, platform="linux", tty=True))
    item = Notification(Event.INFO, "Burrow", "Test")
    assert not await osc.send(item, NotificationSettings())
    assert await osc.send(item, NotificationSettings(osc="9"))
    assert writes == ["\x1b]9;Burrow · Test\x1b\\"]


@pytest.mark.parametrize(
    ("program", "expected"),
    [
        ("afplay", ("-v", "0.6")),
        ("pw-play", ("--volume", "0.6")),
        ("paplay", ("--volume", "39322")),
        ("aplay", ("-q",)),
    ],
)
def test_audio_player_flags(program, expected, tmp_path):
    path = tmp_path / "sound.wav"
    assert player_args(program, path, 0.6) == (*expected, str(path))


async def test_audio_timeout_terminates_and_reaps_process(monkeypatch):
    class Process:
        returncode = None
        waits = 0

        async def wait(self):
            self.waits += 1
            if self.returncode is None:
                raise TimeoutError
            return self.returncode

        def kill(self):
            self.returncode = -9

    process = Process()

    async def subprocess(*args, **kwargs):
        assert args == ("/usr/bin/pw-play", "test.wav")
        assert kwargs == dict(stdin=-3, stdout=-3, stderr=-3)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", subprocess)
    with pytest.raises(TimeoutError):
        await Sound.play("/usr/bin/pw-play", "test.wav")
    assert process.returncode == -9 and process.waits == 2


async def test_missing_audio_player(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert not await Sound("linux").send(Notification(Event.DONE, "", ""), NotificationSettings())


@pytest.mark.parametrize("pipewire_result", [False, TimeoutError()])
async def test_linux_falls_back_to_pulse_when_pipewire_is_unusable(monkeypatch, pipewire_result):
    calls = []

    async def play(binary, *args):
        calls.append(binary)
        if binary.endswith("pw-play"):
            if isinstance(pipewire_result, TimeoutError):
                raise pipewire_result
            return pipewire_result
        return True

    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(Sound, "play", staticmethod(play))
    assert await Sound("linux").send(Notification(Event.FAILED, "", ""), NotificationSettings())
    assert calls == ["/usr/bin/pw-play", "/usr/bin/paplay"]


def test_settings_load_defaults_and_round_trip(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"theme":"ember"}', encoding="utf-8")
    current = Settings.load(path)
    assert current.notifications == NotificationSettings()
    current.notifications = NotificationSettings(desktop=True, osc="off", sound_volume=0.2)
    current.save(path)
    assert Settings.load(path).notifications == current.notifications
    assert not current.notifications.effective({"BURROW_NOTIFY": "0"}).enabled
    assert not current.notifications.effective({"BURROW_NO_SOUND": "1"}).sound
    assert not current.notifications.effective({}, no_desktop=True).desktop


async def test_desktop_api_uses_the_prepared_payload(monkeypatch):
    from types import SimpleNamespace

    from burrow.notifications.backends.desktop import Desktop

    calls = []

    class DesktopNotifier:
        def __init__(self, *, app_name):
            calls.append(app_name)

        async def get_capabilities(self):
            return frozenset({"body"})

        async def request_authorisation(self):
            return True

        async def send(self, *, title, message):
            calls.append((title, message))

    monkeypatch.setattr(
        "burrow.notifications.backends.desktop.import_module",
        lambda name: SimpleNamespace(DesktopNotifier=DesktopNotifier),
    )
    item = Notification(Event.FAILED, "Broker name", "Broker payload").external(False)
    assert await Desktop().send(item, NotificationSettings())
    assert calls == ["Burrow", ("Burrow", "Task failed")]


async def test_windows_plays_a_file_asynchronously(monkeypatch):
    from types import SimpleNamespace

    calls = []
    mock = SimpleNamespace(
        PlaySound=lambda path, flags: calls.append((path, flags)),
        SND_FILENAME=1,
        SND_ASYNC=2,
        SND_NODEFAULT=4,
    )
    monkeypatch.setattr("burrow.notifications.backends.sound.import_module", lambda name: mock)
    assert await Sound("win32").send(Notification(Event.DONE, "", ""), NotificationSettings())
    assert calls[0][0].endswith("done.wav") and calls[0][1] == 7


def test_cli_notify_test_without_a_broker(tmp_path, monkeypatch, capsys):
    import sys

    from burrow.cli import main

    path = tmp_path / "settings.json"
    path.write_text('{"notifications":{"debounce_ms":0}}', encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["burrow", "notify-test", "--event", "error", "--quiet", "--config", str(path)],
    )
    main()
    output = capsys.readouterr().out
    assert "Task failed" in output
    assert "Sound: skipped (external notifications are disabled)." in output


@pytest.mark.parametrize(
    "options",
    [
        {"sound": "on"},
        {"osc": "unsupported"},
        {"sound_volume": 1.1},
        {"min_duration_seconds": -1},
        {"debounce_ms": -1},
    ],
)
def test_invalid_notification_settings_are_rejected(options):
    with pytest.raises(ValueError):
        NotificationSettings(**options).validate()
