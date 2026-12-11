from __future__ import annotations

import asyncio
import os
import sqlite3
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from textual import events, on, work
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.containers import Horizontal
from textual.message import Message
from textual.screen import Screen
from textual.widgets import Button, ContentSwitcher, Footer, Input, Label

from .appearance import detect_theme, interactive_terminal
from .broker import Broker, BrokerError, DemoBroker
from .catalog import Catalog
from .config import Settings, config_path
from .connection_view import QuickConnection
from .diagnostics import crash_notice
from .export_view import ExportView
from .history import History
from .home import HomeView, Mascot
from .kube import Tunnel
from .models import terminal_text
from .monitoring import MonitoringView
from .notifications import Notification, NotificationEvent, Notifier
from .notifications.events import Severity
from .notifications.runtime import app_notifier
from .publish_workspace import PublishWorkspace
from .sessions import SessionsView
from .settings_controls import SettingRow
from .settings_view import SettingsView
from .setup import CustomizeSetup, SetupChoice, SetupWizard
from .stream import StreamView
from .theme import ALL_THEMES, DEFAULT_DARK_THEME, DEFAULT_LIGHT_THEME, SYSTEM_THEME
from .theme_picker import ThemePicker
from .topology import TopologyView
from .updates import UpdateError, check_for_update, configured_index, installed_version
from .widgets import Question


class NotificationRequested(Message):
    def __init__(self, notification: Notification) -> None:
        super().__init__()
        self.notification = notification


class BurrowApp(App[None]):
    TITLE = "Burrow"
    CSS_PATH = "app.tcss"
    HORIZONTAL_BREAKPOINTS = [(0, "compact"), (100, "wide")]
    VERTICAL_BREAKPOINTS = [(0, "short"), (30, "tall")]
    BINDINGS = [
        Binding("0", "view('home')", "Home", show=False),
        Binding("1", "view('topology')", "Topology", show=False),
        Binding("2", "view('stream')", "Stream", show=False),
        Binding("3", "view('sessions')", "Sessions", show=False),
        Binding("4", "view('exports')", "Exports", show=False),
        Binding("5", "view('monitor')", "Monitoring", show=False),
        Binding("6", "view('publish')", "Publish", show=False),
        Binding("7", "view('settings')", "Settings", show=False),
        Binding(
            "ctrl+p", "command_palette", "Commands", priority=True, show=False, key_display="Ctrl+P"
        ),
        Binding("slash", "search", "Search", key_display="/"),
        Binding("ctrl+g", "quick_connection", "Switch broker", show=False),
        Binding("ctrl+t", "theme_toggle", "Toggle theme", show=False),
        Binding("p", "pause", "Pause / resume"),
        Binding("f", "follow", "Follow latest"),
        Binding("q", "quit", "Quit", show=False),
    ]

    def _handle_exception(self, error: Exception) -> None:
        # Textual's default fatal report renders local variables. Keep its
        # test-runner error signal while sending a credential-free exit panel.
        if self._exception is None:
            self._exception = error
            self._exception_event.set()
            self.exit(return_code=1, message=crash_notice(error))

    def __init__(
        self,
        broker: Broker | DemoBroker,
        history: History | None,
        *,
        theme: str | None = None,
        settings: Settings | None = None,
        settings_path: Path | None = None,
        first_run: bool = False,
        setup_on_launch: bool = False,
        notifier: Notifier | None = None,
        quiet: bool = False,
        no_sound: bool = False,
        no_desktop: bool = False,
        topology_on_launch: bool = False,
        topology_scenario: str = "fanout",
        topology_ascii: bool = False,
        topology_no_motion: bool = False,
        topology_hud: bool = False,
    ) -> None:
        super().__init__()
        self.interactive_tty = interactive_terminal()
        self.default_animation_level = self.animation_level
        self.broker = broker
        self.settings = settings or Settings(
            theme=theme or SYSTEM_THEME, database=str(history.path) if history else ""
        )
        self.settings_path = settings_path or config_path()
        self.publish_workspace = PublishWorkspace(
            Catalog(self.settings_path.with_suffix(".messages.sqlite3"))
        )
        self.notifier = notifier or app_notifier(self)
        self.quiet = quiet
        self.no_sound = no_sound
        self.no_desktop = no_desktop
        self.first_run = first_run
        self.setup_on_launch = setup_on_launch
        self.tunnel: Tunnel | None = None
        self.settings_lock = asyncio.Lock()
        self.store = history
        self.initialize_history: asyncio.Task[None] | None = None
        for available_theme in ALL_THEMES:
            self.register_theme(available_theme)
        self.theme_choice = theme or self.settings.theme
        self.system_theme = DEFAULT_DARK_THEME
        self.last_theme_probe = float("-inf")
        self.theme = self.effective_theme(self.theme_choice)
        if self.settings.reduced_motion:
            self.animation_level = "none"
        self.home = HomeView()
        self.stream = StreamView()
        self.topology_on_launch = topology_on_launch
        self.topology = TopologyView(
            scenario=topology_scenario,
            ascii_only=topology_ascii,
            no_motion=topology_no_motion,
            hud=topology_hud,
        )
        self.sessions = SessionsView()
        self.exports = ExportView()
        self.settings_view = SettingsView()
        self.monitor = MonitoringView()

    def notify(
        self,
        message: str,
        *,
        title: str = "",
        severity: Severity = "information",
        timeout: float | None = None,
        markup: bool = True,
        event: NotificationEvent | None = None,
        duration: float | None = None,
        prompt_visible: bool = False,
    ) -> None:
        inferred = NotificationEvent.FAILED if severity == "error" else NotificationEvent.INFO
        self.post_message(
            NotificationRequested(
                Notification(
                    event or inferred,
                    title,
                    message,
                    duration=duration,
                    prompt_visible=prompt_visible,
                    severity=severity if event is None else None,
                    timeout=timeout,
                    markup=markup,
                )
            )
        )

    @on(NotificationRequested)
    def dispatch_notification(self, message: NotificationRequested) -> None:
        settings = self.settings.notifications.effective(
            os.environ,
            quiet=self.quiet,
            no_sound=self.no_sound,
            no_desktop=self.no_desktop,
        )

        async def notify() -> None:
            await self.notifier.notify(message.notification, settings)

        self.run_worker(notify, group="notifications")

    @work(group="notification-settings")
    async def toggle_notification_setting(self, key: str) -> None:
        async with self.settings_lock:
            preferences = self.settings.notifications
            enabled = not getattr(preferences, key)
            config = replace(self.settings, notifications=replace(preferences, **{key: enabled}))
            try:
                await asyncio.to_thread(config.save, self.settings_path)
            except OSError:
                self.notify("Could not save notification settings.", severity="error")
                return
            self.settings = config
        label = "Sounds" if key == "sound" else "Desktop notifications"
        self.notify(f"{label} {'enabled' if enabled else 'disabled'}.")

    def send_test_notification(self) -> None:
        self.notify(
            "Sample notification from Burrow.",
            title="Notification test",
            event=NotificationEvent.DONE,
            duration=self.settings.notifications.min_duration_seconds,
        )

    def compose(self) -> ComposeResult:
        with Horizontal(id="masthead"):
            yield Label("◆  Burrow", id="wordmark")
            yield Label(terminal_text(self.broker.label), id="broker-label", markup=False)
            yield Label("PRODUCTION", classes="badge warning", id="production-warning")
            yield Label(
                "CAPTURE OFF" if self.store is None else "SQLITE",
                classes="badge",
                id="capture-mode",
            )
        with Horizontal(id="navigation"):
            yield Button("0 Home", id="nav-home", classes="active")
            yield Button("1 Topology", id="nav-topology")
            yield Button("2 Stream", id="nav-stream")
            yield Button("3 Sessions", id="nav-sessions")
            yield Button("4 Exports", id="nav-exports")
            yield Button("5 Monitor", id="nav-monitor")
            yield Button("6 Publish", id="nav-publish")
            yield Button("7 Settings", id="nav-settings")
        with ContentSwitcher(initial="home", id="views"):
            yield self.home
            yield self.topology
            yield self.stream
            yield self.sessions
            yield self.exports
            yield self.monitor
            yield self.publish_workspace
            yield self.settings_view
        yield Footer()

    def on_mount(self) -> None:
        self.refresh_system_theme()
        self.update_production_warning()
        if not self.first_run:
            self.detect_cluster()
        self.query_one("#home-setup").focus()
        if self.topology_on_launch:
            self.call_after_refresh(self.open_topology_map)
        if (self.first_run and not self.topology_on_launch) or self.setup_on_launch:
            self.call_after_refresh(self.open_setup, startup=True)
        if self.settings.check_updates and not isinstance(self.broker, DemoBroker):
            self.check_updates(manual=False)
        if self.store is not None:
            self.initialize_history = asyncio.create_task(asyncio.to_thread(self.store.initialize))
            self.restore_history()

    def effective_theme(self, choice: str) -> str:
        return self.system_theme if choice == SYSTEM_THEME else choice

    def set_theme_choice(self, choice: str) -> None:
        self.theme_choice = choice
        self.theme = self.effective_theme(choice)
        if choice == SYSTEM_THEME:
            self.refresh_system_theme()

    @on(events.AppFocus)
    def app_focused(self) -> None:
        self.refresh_system_theme()

    def refresh_system_theme(self) -> None:
        if self.is_headless or not self.interactive_tty:
            return
        now = asyncio.get_running_loop().time()
        if now - self.last_theme_probe < 2:
            return
        self.last_theme_probe = now
        self.probe_appearance()

    @work(exclusive=True, group="system-appearance")
    async def probe_appearance(self) -> None:
        resolved = await detect_theme(tty=self.interactive_tty)
        if resolved == self.system_theme:
            return
        self.system_theme = resolved
        if self.theme_choice == SYSTEM_THEME:
            self.theme = self.system_theme
        for screen in self.screen_stack:
            if isinstance(screen, ThemePicker):
                screen.refresh_system_label()
            for row in screen.query(SettingRow):
                if row.spec.control == "theme":
                    row.refresh_field()

    def update_production_warning(self) -> None:
        broker = self.broker
        warning = self.query_one("#production-warning", Label)
        warning.display = isinstance(broker, Broker) and any(
            "prod" in name.casefold() for name in (broker.cluster_name, broker.cluster_hint)
        )
        if warning.display and isinstance(broker, Broker):
            warning.tooltip = terminal_text(broker.cluster_name or broker.cluster_hint)

    @work(exclusive=True, group="cluster-name")
    async def detect_cluster(self) -> None:
        broker = self.broker
        if not isinstance(broker, Broker):
            return
        try:
            overview = await broker.request("GET", "overview")
        except BrokerError:
            return
        if self.broker is broker and isinstance(overview, dict):
            name = overview.get("cluster_name")
            if isinstance(name, str):
                broker.cluster_name = name
                self.update_production_warning()

    @work(exclusive=True, group="updates")
    async def check_updates(
        self, *, manual: bool = True, index_override: str | None = None
    ) -> None:
        try:
            index = configured_index(
                self.settings.update_index if index_override is None else index_override
            )
            if not index:
                if manual:
                    self.notify(
                        "Set the package index in Settings → Preferences to check for updates."
                    )
                return
            latest = await check_for_update(index)
        except (ValueError, UpdateError) as exc:
            if manual:
                self.notify(str(exc), title="Update check", severity="warning")
            return
        if latest is not None:
            self.notify(
                f"Burrow {latest} is available. For a uv tool install, run uv tool upgrade burrow.",
                title=f"Installed version {installed_version()}",
                timeout=12,
            )
        elif manual:
            self.notify("You’re on the latest compatible release.", title="Update check")

    def open_setup(self, *, startup: bool = False) -> None:
        if not startup and (
            self.settings_view.busy or (not self.first_run and self.work_in_progress())
        ):
            self.notify(
                "Finish the active connection, capture, or export before opening setup.",
                severity="warning",
            )
            return
        self.push_screen(SetupWizard(self.settings), self.setup_choice)

    def setup_choice(self, choice: SetupChoice | None) -> None:
        if choice == "customize":
            self.push_screen(CustomizeSetup(self.settings), self.customized_setup)
        elif choice == "docker":
            self.switch_view("settings")
            self.settings_view.open_local_broker()
        elif choice in ("kubeconfig", "plato", "tmx-cluster", "local"):
            self.switch_view("settings")
            self.settings_view.guide_setup(choice)
        else:
            if self.settings_view.setup_method is not None:
                self.settings_view.setup_method = None
                self.settings_view.setup_hint("")
                self.switch_view("home")
            if self.first_run:
                self.first_run = False
                if choice == "skip":
                    self.finish_setup()
                self.topology.refresh_topology()
                self.detect_cluster()

    def customized_setup(self, choice: str | None) -> None:
        if choice == "back":
            self.open_setup(startup=True)
        elif choice in ("kubeconfig", "plato", "tmx-cluster", "local", "docker", "skip"):
            self.setup_choice(choice)
        elif choice is None:
            self.setup_choice(None)

    @work
    async def finish_setup(self) -> None:
        try:
            async with self.settings_lock:
                if not self.settings.setup_complete:
                    config = replace(self.settings, setup_complete=True)
                    await asyncio.to_thread(config.save, self.settings_path)
                    self.settings = config
        except OSError:
            self.notify("Could not save setup status.", severity="warning")

    async def history(self) -> History | None:
        if self.initialize_history is not None:
            await asyncio.shield(self.initialize_history)
        return self.store

    @work(exclusive=True, group="restore-history")
    async def restore_history(self, *, refresh: bool = False) -> None:
        try:
            history = await self.history()
            if history is not None:
                broker = self.broker
                source = await asyncio.to_thread(history.latest_source, broker.identity)
                if history is not self.store or broker is not self.broker:
                    return
                if (source is not None and not self.stream.initialized) or (
                    refresh and self.stream.state == "History"
                ):
                    self.stream.open_source(source, preview=True)
        except (OSError, sqlite3.Error) as exc:
            label = self.query_one("#capture-mode", Label)
            label.update("SQLITE ERROR")
            label.add_class("error")
            self.notify(self.error_text(exc), severity="error", title="Local history")

    def work_in_progress(self) -> bool:
        worker = self.stream.capture_worker
        return bool(
            (worker is not None and not worker.is_finished)
            or self.exports.control is not None
            or self.sessions.deleting_all
        )

    async def save_settings(self, config: Settings) -> None:
        async with self.settings_lock:
            config = replace(
                config, setup_complete=config.setup_complete or self.settings.setup_complete
            )
            await asyncio.to_thread(config.save, self.settings_path)
            self.settings = config

    async def apply_preferences(self, config: Settings) -> None:
        config.validate()
        if self.work_in_progress() or self.settings_view.busy:
            raise BrokerError(
                "Finish the current connection, capture or export before applying preferences."
            )
        path = Path(config.database).expanduser() if config.database else None
        current = self.store.path if self.store else None
        changed = path != current
        new_store = History(path) if changed and path else None
        if new_store is not None:
            await asyncio.to_thread(new_store.initialize)
        await self.save_settings(config)
        self.set_theme_choice(config.theme)
        level = "none" if config.reduced_motion else self.default_animation_level
        if self.animation_level != level:
            self.animation_level = level
            self.home.query_one(Mascot).sync_motion()
        self.exports.apply_defaults()
        if changed:
            self.store = new_store
            self.initialize_history = None
            badge = self.query_one("#capture-mode", Label)
            badge.update("SQLITE" if new_store else "CAPTURE OFF")
            badge.remove_class("error")
            self.sessions.back()
            self.stream.reset()
            self.restore_history()

    async def use_connection(self, broker: Broker, tunnel: Tunnel | None) -> None:
        if self.monitor.purging:
            raise BrokerError("Wait for the queue purge to finish before changing brokers.")
        if self.work_in_progress():
            raise BrokerError("Finish the current capture or export before changing brokers.")
        old_tunnel = self.tunnel
        self.broker, self.tunnel = broker, tunnel
        self.update_production_warning()
        self.detect_cluster()
        self.monitor.reset_connection()
        self.query_one("#broker-label", Label).update(terminal_text(broker.label))
        self.topology.selected = None
        self.topology.sources.clear()
        self.topology.apply_profile()
        self.topology.render_sources()
        self.topology.refresh_topology()
        if self.topology.map.opened:
            self.topology.focus_current()
        self.stream.reset()
        self.restore_history()
        if self.query_one("#views", ContentSwitcher).current == "exports":
            self.exports.refresh_targets()
        if old_tunnel is not None:
            await old_tunnel.close()

    async def on_unmount(self) -> None:
        if self.tunnel is not None:
            await self.tunnel.close()

    @staticmethod
    def error_text(exc: Exception) -> str:
        if isinstance(exc, BrokerError):
            return str(exc)
        if isinstance(exc, (OSError, sqlite3.Error)):
            return "Cannot access SQLite history. Check the database path, permissions and FTS5 support."
        return f"Operation failed ({type(exc).__name__})."

    @on(Button.Pressed, "#home-setup, #cfg-setup-back, #cfg-run-setup")
    def setup_pressed(self) -> None:
        self.open_setup()

    @on(Button.Pressed, "#navigation Button, #home-actions Button")
    def navigate(self, event: Button.Pressed) -> None:
        if event.button.id is not None:
            self.switch_view(event.button.id.split("-", 1)[1])

    def open_topology_map(self) -> None:
        self.topology.map_mode = True
        self.switch_view("topology")
        self.topology.set_map(True)

    @on(events.Resize)
    def resize_topology(self) -> None:
        if self.topology.map.opened:
            self.topology.map.resized()

    def switch_view(self, view: str) -> None:
        self.query_one("#views", ContentSwitcher).current = view
        if view != "topology":
            self.topology.map.close()
        if view != "monitor":
            self.monitor.cancel_refresh()
            self.monitor.logs.stop()
            self.monitor.history.workers.cancel_group(self.monitor.history, "prometheus")
        for button in self.query("#navigation Button"):
            button.set_class(button.id == f"nav-{view}", "active")
        self.refresh_bindings()
        if view == "sessions":
            if self.sessions.opened is None:
                self.sessions.reload_sessions()
                self.sessions.query_one("#refresh-sessions").focus()
            else:
                self.sessions.query_one(Input).focus(scroll_visible=False)
        elif view == "stream":
            inspector = self.stream.query_one(".message-table")
            (inspector if inspector.display else self.stream.query_one(Input)).focus()
        elif view == "home":
            self.home.query_one("#home-topology").focus(scroll_visible=False)
        elif view == "exports":
            if self.exports.broker_loaded is not self.broker:
                self.exports.refresh_targets()
            self.exports.table.focus(scroll_visible=False)
        elif view == "settings":
            self.settings_view.query_one("#cfg-profile").focus(scroll_visible=False)
        elif view == "monitor":
            self.monitor.open()
        elif view == "publish":
            self.publish_workspace.open()
        else:
            self.topology.focus_current()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "search":
            view = self.query_one("#views", ContentSwitcher).current
            if view == "monitor":
                return self.monitor.pane == "queues"
            return view not in {"home", "settings"}
        if action in {"pause", "follow"}:
            return self.query_one("#views", ContentSwitcher).current == "stream"
        return super().check_action(action, parameters)

    def action_view(self, view: str) -> None:
        self.switch_view(view)

    def action_search(self) -> None:
        current = self.query_one("#views", ContentSwitcher).current
        if current == "topology":
            if self.topology.map_mode:
                self.topology.map.action_search()
            else:
                self.topology.query_one("#topology-search").focus()
        elif current == "stream":
            self.stream.query_one(Input).focus()
        elif current == "exports":
            self.exports.query_one("#export-filter").focus()
        elif current == "monitor":
            self.monitor.query_one("#monitor-filter").focus()
        elif self.sessions.opened is not None:
            self.sessions.query_one(Input).focus(scroll_visible=False)
        else:
            self.notify("Open a saved session to search its payloads.")

    def action_pause(self) -> None:
        if self.query_one("#views", ContentSwitcher).current == "stream":
            self.stream.toggle_pause()

    def action_follow(self) -> None:
        if self.query_one("#views", ContentSwitcher).current == "stream":
            self.stream.toggle_follow()

    def action_theme_toggle(self) -> None:
        self.set_theme_choice(
            DEFAULT_LIGHT_THEME if self.current_theme.dark else DEFAULT_DARK_THEME
        )

    async def action_quit(self) -> None:
        if self.sessions.deleting_all:
            self.notify("Wait for session deletion to finish before quitting.", severity="warning")
            return
        if self.monitor.purging:
            self.notify("Wait for the queue purge to finish before quitting.", severity="warning")
            return
        if self.exports.control is not None or self.settings_view.busy:
            self.notify(
                "Finish the connection or cancel the export before quitting.", severity="warning"
            )
            return
        if self.stream.state in {"Live", "Connecting"}:
            self.push_screen(
                Question("Quit and stop capture?", "The active stream will close.", "Quit"),
                lambda confirmed: self.exit() if confirmed else None,
            )
        else:
            self.exit()

    def action_quick_connection(self) -> None:
        if self.settings_view.busy or self.work_in_progress() or self.monitor.purging:
            self.notify("Finish the active work before switching brokers.", severity="warning")
        elif not self.settings.profiles:
            self.notify("Save a connection profile in Settings first.")
        else:
            self.push_screen(
                QuickConnection(self.settings.profiles, self.settings.profile),
                lambda result: self.connect_quickly(*result) if result else None,
            )

    @work
    async def connect_quickly(self, name: str, vhost: str, kubernetes: bool) -> None:
        if self.settings_view.busy or self.work_in_progress() or self.monitor.purging:
            return
        self.settings_view.busy = True
        tunnel = Tunnel() if kubernetes else None
        try:
            profile = self.settings.profiles[name]
            if vhost:
                amqp = urlsplit(profile.amqp)
                profile = replace(
                    profile, amqp=urlunsplit(amqp._replace(path="/" + quote(vhost, safe="")))
                )
            if tunnel is None:
                broker = profile.broker()
                await broker.request("GET", "overview")
            else:
                broker = await tunnel.connect(profile)
            await self.use_connection(broker, tunnel)
            tunnel = None
            self.notify(f"Connected to {terminal_text(broker.label)}")
        except (BrokerError, ValueError, OSError, KeyError) as exc:
            self.notify(terminal_text(str(exc)), title="Switch broker", severity="error")
        finally:
            if tunnel is not None:
                await tunnel.close()
            self.settings_view.busy = False

    def get_system_commands(self, screen: Screen):
        yield from super().get_system_commands(screen)
        if screen.is_modal:
            return
        yield SystemCommand(
            "Toggle notification sounds",
            "Turn local sounds on or off",
            lambda: self.toggle_notification_setting("sound"),
        )
        yield SystemCommand(
            "Toggle desktop notifications",
            "Turn desktop notifications on or off",
            lambda: self.toggle_notification_setting("desktop"),
        )
        yield SystemCommand(
            "Send a test notification",
            "Try the enabled notification channels",
            self.send_test_notification,
        )
        yield SystemCommand(
            "Open home", "Return to the Burrow home screen", lambda: self.switch_view("home")
        )
        yield SystemCommand(
            "Check for updates",
            "Look for a new Burrow release on your package index",
            self.check_updates,
        )
        yield SystemCommand(
            "Connection setup",
            "Choose a Kubernetes context, cluster selector, or local broker",
            self.open_setup,
        )
        yield SystemCommand(
            "Switch broker or virtual host",
            "Connect through a saved profile",
            self.action_quick_connection,
        )
        yield SystemCommand(
            "Open topology",
            "Browse exchanges, queues and bindings",
            lambda: self.switch_view("topology"),
        )
        yield SystemCommand(
            "Open live topology map",
            "Trace exchanges, queues, streams and consumers",
            self.open_topology_map,
        )
        if self.topology.map.opened:
            live = self.topology.map
            yield SystemCommand("Fit topology map", "Frame the current topology", live.fit)
            yield SystemCommand("Find topology node", "Search by name", live.action_search)
            yield SystemCommand("Refresh topology map", "Sample the broker now", live.action_reload)
            yield SystemCommand(
                "Toggle topology list", "Switch between map and tree", live.action_list_view
            )
        yield SystemCommand(
            "Open live stream", "Inspect live messages", lambda: self.switch_view("stream")
        )
        yield SystemCommand(
            "Open capture sessions",
            "Review and replay local history",
            lambda: self.switch_view("sessions"),
        )
        yield SystemCommand(
            "Open batch exports",
            "Export selected queues and streams",
            lambda: self.switch_view("exports"),
        )
        yield SystemCommand(
            "Open monitoring",
            "Inspect broker health, queue depth and active consumers",
            lambda: self.switch_view("monitor"),
        )
        yield SystemCommand(
            "Open publish",
            "Compose a message or open a saved draft",
            lambda: self.switch_view("publish"),
        )
        yield SystemCommand(
            "Open settings",
            "Manage broker profiles, Kubernetes and preferences",
            lambda: self.switch_view("settings"),
        )
        yield SystemCommand(
            "Declare a queue",
            "Create a named queue in the current virtual host",
            self.topology.new_queue,
        )
        yield SystemCommand(
            "Toggle light/dark theme",
            "Switch between the default dark and light themes",
            self.action_theme_toggle,
        )
