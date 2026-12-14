from __future__ import annotations

import asyncio
import os
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from textual import events, on, work
from textual.app import ComposeResult, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Input, Label, Select, Switch, TabbedContent, TabPane

from burrow.broker.client import BrokerError
from burrow.broker.kube import (
    PLATO_NAMESPACE,
    Tunnel,
    default_user_secret,
    kubectl,
    plato_command,
    services,
    tmx_cluster_command,
)
from burrow.core.config import Profile
from burrow.core.models import terminal_text
from burrow.screens.access_view import TunnelScreen
from burrow.screens.local_view import LocalBrokerScreen
from burrow.screens.notification_view import NotificationPreferences
from burrow.screens.settings_controls import SettingHelp, SettingRow
from burrow.screens.settings_schema import (
    AGENT_PREFERENCES,
    DEFAULT_PROFILE,
    DEFAULT_SETTINGS,
    PREFERENCE_GROUPS,
    PROFILE,
    QUERY_PREFERENCES,
    SETTINGS,
    TOPOLOGY_PREFERENCES,
)
from burrow.ui.lazy import LazyView, after_build
from burrow.ui.widgets import ActivityLabel

if TYPE_CHECKING:
    from burrow.app import BurrowApp
    from burrow.broker.kube import Service
    from burrow.screens.setup import SetupChoice

CONNECTION_FIELDS = (
    "name",
    "management",
    "amqp",
    "user",
    "password_env",
    "password",
    "proto_config",
    "prometheus_url",
    "prometheus_job",
)
KUBE_FIELDS = (
    "kubeconfig",
    "context",
    "namespace",
    "amqp_resource",
    "amqp_port",
    "management_resource",
    "management_port",
    "secret",
    "username_key",
    "password_key",
)
PROFILE_INPUTS = (*CONNECTION_FIELDS, "cluster_name", *KUBE_FIELDS)
PREFERENCE_IDS = {
    "strict_decoding": "cfg-strict",
    "check_updates": "cfg-check-updates",
}


class SettingsView(LazyView):
    BINDINGS = [
        Binding("question_mark", "setting_help", "Setting help", show=False),
        Binding("f1", "setting_help", "Setting help"),
        Binding("ctrl+r", "reset_setting", "Reset field", show=False),
        Binding("ctrl+f", "find_setting", "Find setting", show=False),
    ]

    def __init__(self) -> None:
        super().__init__(id="settings")
        self.service_choices = []
        self.busy = False
        self.writing = False
        self.setup_method: SetupChoice | None = None
        self.focused_setting: SettingRow | None = None

    @property
    def burrow(self) -> BurrowApp:
        return cast("BurrowApp", self.app)

    @on(Button.Pressed, "#cfg-notifications")
    def open_notifications(self) -> None:
        self.app.push_screen(NotificationPreferences(self.burrow.settings.notifications))

    def fields(self, fields: tuple[str, ...], profile: Profile) -> ComposeResult:
        for attr in fields:
            yield SettingRow(
                attr, PROFILE[attr], getattr(profile, attr), getattr(DEFAULT_PROFILE, attr)
            )

    def compose_body(self) -> ComposeResult:
        config = self.burrow.settings
        profile = config.profiles.get(config.profile, Profile(""))
        with Horizontal(id="settings-heading", classes="view-heading"):
            yield Label("Settings", classes="view-title")
            yield Input(placeholder="Find settings", id="cfg-search")
            yield Button("Setup wizard", id="cfg-run-setup")
        with Horizontal(id="cfg-setup-guide"):
            yield Label("", id="cfg-setup-hint", markup=False)
            yield Button("Setup choices", id="cfg-setup-back")
        with Horizontal(classes="toolbar"):
            yield Select(
                [(name, name) for name in sorted(config.profiles)],
                id="cfg-profile",
                prompt="Saved connection profiles",
            )
            yield Button("New", id="cfg-new")
            yield Button("Save profile", id="cfg-save-profile")
        with TabbedContent(id="settings-tabs"):
            with TabPane("Connection", id="cfg-connection"):
                with VerticalScroll(classes="form-scroll"):
                    yield from self.fields(CONNECTION_FIELDS, profile)
                    yield from self.fields(("environment",), profile)
                    yield SettingRow(
                        "read_only",
                        PROFILE["read_only"],
                        profile.read_only,
                        DEFAULT_PROFILE.read_only,
                    )
                    for key in ("agent_snapshots", "agent_publish", "agent_taps"):
                        yield SettingRow(key, PROFILE[key], getattr(profile, key), False)
                    yield SettingRow(
                        "delivery_stream",
                        PROFILE["delivery_stream"],
                        profile.delivery_stream,
                        DEFAULT_PROFILE.delivery_stream,
                        control_id="cfg-delivery-stream",
                    )
                    yield SettingRow(
                        "profile",
                        replace(
                            SETTINGS["profile"],
                            label="Use this profile on launch",
                            allowed="On or off. Save this profile to change the launch default.",
                            control="switch",
                        ),
                        bool(config.profile),
                        False,
                        control_id="cfg-default-profile",
                    )
                with Horizontal(classes="settings-actions"):
                    yield Button("Connect directly", id="cfg-connect-direct", variant="primary")
                    yield Button("Local Docker broker", id="cfg-local-docker")
            with TabPane("Kubernetes", id="cfg-kube"):
                with VerticalScroll(classes="form-scroll"):
                    yield Label(
                        "Select a cluster or use an existing kubeconfig context.", markup=False
                    )
                    yield from self.fields(("cluster_name",), profile)
                    yield SettingRow(
                        "ecosystem",
                        PROFILE["ecosystem"],
                        profile.ecosystem,
                        DEFAULT_PROFILE.ecosystem,
                    )
                    with Horizontal(classes="toolbar"):
                        yield Button("Run Plato", id="cfg-plato")
                        yield Button("Run tmx-cluster", id="cfg-tmx-cluster")
                    with Horizontal(classes="toolbar"):
                        yield Select([], prompt="Kubeconfig contexts", id="cfg-contexts")
                        yield Button("List contexts", id="cfg-load-contexts")
                    with Horizontal(classes="toolbar"):
                        yield Select([], prompt="RabbitMQ services", id="cfg-services")
                        yield Button("Discover", id="cfg-discover")
                    yield from self.fields(KUBE_FIELDS, profile)
                with Horizontal(classes="settings-actions"):
                    yield Button("Connect via Kubernetes", id="cfg-connect-kube", variant="primary")
                    yield Button("Tunnel only", id="cfg-tunnel")
            with TabPane("Preferences", id="cfg-preferences"):
                with VerticalScroll(classes="form-scroll"):
                    for _, fields in (
                        *PREFERENCE_GROUPS,
                        ("Topology", TOPOLOGY_PREFERENCES),
                        ("Query", QUERY_PREFERENCES),
                        ("Agents", AGENT_PREFERENCES),
                        ("Stream", ("remember_routing_filters", "watch_cooldown")),
                    ):
                        for key in fields:
                            yield SettingRow(
                                key,
                                SETTINGS[key],
                                getattr(config, key),
                                getattr(DEFAULT_SETTINGS, key),
                                control_id=PREFERENCE_IDS.get(key),
                            )
                with Horizontal(classes="settings-actions"):
                    yield Button("Save preferences", id="cfg-save-preferences", variant="primary")
                    yield Button("Check for updates", id="cfg-check-now")
                    yield Button("Notifications", id="cfg-notifications")
        with Horizontal(id="cfg-help-bar"):
            yield Label(
                "Focus a setting for help. Press ? or F1 for details.",
                id="cfg-field-help",
                markup=False,
            )
            yield Button("Reset field", id="cfg-reset-field")
        yield ActivityLabel("", id="settings-feedback", classes="summary", markup=False)

    @on(events.DescendantFocus)
    def show_focused_setting(self, event: events.DescendantFocus) -> None:
        for parent in event.widget.ancestors:
            if isinstance(parent, SettingRow):
                self.focused_setting = parent
                help_text = self.query_one("#cfg-field-help", Label)
                help_text.update(
                    f"{parent.spec.description}  ·  Default {parent.spec.display(parent.default)}"
                )
                break

    def action_setting_help(self) -> None:
        if self.focused_setting is not None:
            self.app.push_screen(SettingHelp(self.focused_setting))

    @on(Button.Pressed, "#cfg-reset-field")
    def action_reset_setting(self) -> None:
        if self.focused_setting is not None and self.focused_setting.display:
            self.focused_setting.reset()

    def action_find_setting(self) -> None:
        self.query_one("#cfg-search", Input).focus()

    @on(Input.Changed, "#cfg-search")
    def filter_settings(self, event: Input.Changed) -> None:
        query = event.value.casefold().strip()
        matches = 0
        for row in self.query(SettingRow):
            row.display = query in f"{row.spec.label} {row.spec.description}".casefold()
            matches += row.display
        if query:
            tabs = self.query_one("#settings-tabs", TabbedContent)
            matching_tabs = [
                tab.id
                for tab in tabs.query(TabPane)
                if any(row.display for row in tab.query(SettingRow))
            ]
            if matching_tabs and tabs.active not in matching_tabs:
                tabs.active = matching_tabs[0] or tabs.active
            self.query_one("#cfg-field-help", Label).update(
                f"{matches} matching settings across Connection, Kubernetes and Preferences."
                if matches
                else "No settings match. Clear the search to see every setting."
            )

    @after_build
    def setup_hint(self, message: str) -> None:
        self.query_one("#cfg-setup-guide").display = bool(message)
        self.query_one("#cfg-setup-hint", Label).update(message)

    @after_build
    def guide_setup(self, choice: SetupChoice) -> None:
        self.setup_method = choice
        self.query_one("#cfg-search", Input).value = ""
        tabs = self.query_one(TabbedContent)
        if choice == "local":
            name = "Local RabbitMQ"
            saved = self.burrow.settings.profiles.get(name)
            if saved is None:
                self.new_profile()
                self.populate(Profile(name))
            else:
                self.query_one("#cfg-profile", Select).value = name
                self.populate(saved)
                tabs.active = "cfg-connection"
            self.setup_hint("Check the URLs and credentials, then connect directly.")
            focus = "#cfg-connect-direct"
        elif choice == "kubeconfig":
            tabs.active = "cfg-kube"
            self.setup_hint("Pick a context, then discover RabbitMQ in its namespace.")
            self.load_contexts()
            focus = "#cfg-contexts"
        else:
            tabs.active = "cfg-kube"
            selector = "tmx-cluster" if choice == "tmx-cluster" else "Plato"
            self.setup_hint(f"Enter a cluster name, then choose Run {selector}.")
            focus = "#cfg-cluster_name"
        self.call_after_refresh(self.query_one(focus).focus)

    @after_build
    def focus_profile(self) -> None:
        if self.display:
            self.query_one("#cfg-profile").focus(scroll_visible=False)

    def display_status(self, message: str, *, error: bool = False, working: bool = False) -> None:
        label = self.query_one("#settings-feedback", ActivityLabel)
        if working:
            label.show_activity(message)
        else:
            label.update(message)
        label.set_class(error, "form-error")

    @after_build
    def sync_preferences(self) -> None:
        config = self.burrow.settings
        for row in self.query_one("#cfg-preferences").query(SettingRow):
            row.set_value(getattr(config, row.key))
        profile_name = self.query_one("#cfg-name", Input).value
        self.query_one("#cfg-default-profile", Switch).value = bool(
            profile_name and profile_name == config.profile
        )

    def profile(self) -> Profile:
        fields = {
            attr: self.query_one(f"#cfg-{attr}", Input).value.strip() for attr in PROFILE_INPUTS
        }
        fields["password"] = self.query_one("#cfg-password", Input).value
        fields["ecosystem"] = str(self.query_one("#cfg-ecosystem", Select).value)
        fields["environment"] = str(self.query_one("#cfg-environment", Select).value)
        saved = self.burrow.settings.profiles.get(fields["name"])
        container = (
            saved.docker_container
            if saved and (saved.management, saved.amqp) == (fields["management"], fields["amqp"])
            else ""
        )
        profile = Profile(
            **fields,
            docker_container=container,
            delivery_stream=self.query_one("#cfg-delivery-stream", Switch).value,
            read_only=self.query_one("#cfg-read_only", Switch).value,
            agent_snapshots=self.query_one("#cfg-agent_snapshots", Switch).value,
            agent_publish=self.query_one("#cfg-agent_publish", Switch).value,
            agent_taps=self.query_one("#cfg-agent_taps", Switch).value,
        )
        profile.validate()
        return profile

    def connection_profile(self) -> Profile:
        field = self.query_one("#cfg-name", Input)
        if not field.value.strip():
            field.value = "Default"
        return self.profile()

    def populate(self, profile: Profile) -> None:
        for attr in PROFILE_INPUTS:
            self.query_one(f"#cfg-{attr}", Input).value = getattr(profile, attr)
        self.query_one("#cfg-ecosystem", Select).value = profile.ecosystem
        self.query_one("#cfg-environment", Select).value = profile.environment
        self.query_one("#cfg-delivery-stream", Switch).value = profile.delivery_stream
        self.query_one("#cfg-read_only", Switch).value = profile.read_only
        self.query_one("#cfg-agent_snapshots", Switch).value = profile.agent_snapshots
        self.query_one("#cfg-agent_publish", Switch).value = profile.agent_publish
        self.query_one("#cfg-agent_taps", Switch).value = profile.agent_taps
        self.query_one("#cfg-default-profile", Switch).value = bool(
            profile.name and profile.name == self.burrow.settings.profile
        )
        self.query_one("#cfg-contexts", Select).value = Select.NULL
        self.query_one("#cfg-services", Select).set_options([])
        self.service_choices = []

    @after_build
    def select_saved_profile(self, profile: Profile) -> None:
        picker = self.query_one("#cfg-profile", Select)
        picker.set_options([(name, name) for name in sorted(self.burrow.settings.profiles)])
        picker.value = profile.name
        self.populate(profile)

    @on(Button.Pressed, "#cfg-local-docker")
    @after_build
    def open_local_broker(self) -> None:
        if self.busy or self.writing:
            self.display_status(
                "Finish the current connection or settings change first.", error=True
            )
            return
        selected = self.query_one("#cfg-profile", Select).value
        profile = self.burrow.settings.profiles.get(str(selected))
        self.app.push_screen(LocalBrokerScreen(profile.docker_container if profile else ""))

    @on(Select.Changed, "#cfg-profile")
    def select_profile(self, event: Select.Changed) -> None:
        name = event.value
        if isinstance(name, str) and name in self.burrow.settings.profiles:
            self.populate(self.burrow.settings.profiles[name])

    @on(Button.Pressed, "#cfg-new")
    def new_profile(self) -> None:
        self.query_one("#cfg-profile", Select).value = Select.NULL
        self.populate(Profile(""))
        self.query_one(TabbedContent).active = "cfg-connection"
        self.query_one("#cfg-name").focus()

    @on(Button.Pressed, "#cfg-save-profile")
    @work
    async def save_profile(self) -> None:
        if self.writing:
            self.display_status("Wait for the current settings change to finish.")
            return
        self.writing = True
        try:
            profile = self.profile()
            config = self.burrow.settings
            picker = self.query_one("#cfg-profile", Select)
            if profile.name in config.profiles and picker.value != profile.name:
                raise ValueError(
                    "Select the saved profile to review its values before replacing it."
                )
            default = (
                profile.name
                if self.query_one("#cfg-default-profile", Switch).value
                else ("" if config.profile == profile.name else config.profile)
            )
            updated = replace(
                config, profile=default, profiles={**config.profiles, profile.name: profile}
            )
            await self.burrow.save_settings(updated)
            picker.set_options([(name, name) for name in sorted(updated.profiles)])
            picker.value = profile.name
            self.display_status(f"Saved profile · {terminal_text(profile.name)}")
        except (ValueError, OSError) as exc:
            self.display_status(
                str(exc) if isinstance(exc, ValueError) else "Could not write settings.", error=True
            )
        finally:
            self.writing = False

    @on(Button.Pressed, "#cfg-save-preferences")
    @work
    async def preferences(self) -> None:
        if self.writing:
            self.display_status("Wait for the current settings change to finish.")
            return
        self.writing = True
        try:
            rows = self.query_one("#cfg-preferences").query(SettingRow)
            values = {row.key: row.value() for row in rows}
            config = replace(self.burrow.settings, **values)
            await self.burrow.apply_preferences(config)
            self.display_status("Preferences saved.")
        except Exception as exc:
            self.display_status(
                str(exc)
                if isinstance(exc, (ValueError, BrokerError))
                else self.burrow.error_text(exc),
                error=True,
            )
        finally:
            self.writing = False

    @on(Button.Pressed, "#cfg-check-now")
    def check_updates(self) -> None:
        self.burrow.check_updates()

    @on(Button.Pressed, "#cfg-load-contexts")
    @work(exclusive=True, group="contexts")
    async def load_contexts(self) -> None:
        try:
            kubeconfig = self.query_one("#cfg-kubeconfig", Input).value.strip()
            items = (
                await kubectl("config", "get-contexts", "-o", "name", kubeconfig=kubeconfig)
            ).splitlines()
            self.query_one("#cfg-contexts", Select).set_options(
                [(item, item) for item in items if item]
            )
            self.display_status(
                f"{len(items)} kubeconfig contexts."
                if items
                else "No contexts found. Try a cluster selector or a local broker."
            )
        except BrokerError as exc:
            self.display_status(str(exc), error=True)

    @on(Select.Changed, "#cfg-contexts")
    def select_context(self, event: Select.Changed) -> None:
        if event.value is not Select.NULL:
            self.query_one("#cfg-context", Input).value = str(event.value)
            self.query_one("#cfg-services", Select).set_options([])
            self.service_choices = []
            if self.setup_method == "kubeconfig":
                self.setup_hint("Check the namespace, then discover or enter the RabbitMQ service.")
                self.call_after_refresh(self.query_one("#cfg-discover").focus)

    @on(Button.Pressed, "#cfg-plato, #cfg-tmx-cluster")
    @work(group="cluster-selector")
    async def select_cluster(self, event: Button.Pressed) -> None:
        if self.busy or self.burrow.work_in_progress():
            self.display_status(
                "Finish the current connection, capture or export first.", error=True
            )
            return
        self.busy = True
        legacy = event.button.id == "cfg-tmx-cluster"
        selector = "tmx-cluster" if legacy else "Plato"
        buttons = self.query("#cfg-plato, #cfg-tmx-cluster")
        for button in buttons:
            button.disabled = True
        try:
            name = self.query_one("#cfg-cluster_name", Input).value
            args = (
                tmx_cluster_command(name)
                if legacy
                else plato_command(name, str(self.query_one("#cfg-ecosystem", Select).value))
            )
            kubeconfig = self.query_one("#cfg-kubeconfig", Input).value.strip()
            env = (
                {**os.environ, "KUBECONFIG": str(Path(kubeconfig).expanduser())}
                if kubeconfig
                else None
            )
            status = 0
            failure = None
            with self.app.suspend():
                try:
                    status = await asyncio.to_thread(subprocess.call, args, env=env)
                except (OSError, asyncio.CancelledError, KeyboardInterrupt) as exc:
                    # Exit Textual's suspension normally before surfacing failures.
                    failure = exc
            if failure is not None:
                raise failure
            if status:
                raise BrokerError(
                    f"{selector} exited with status {status}. Check the cluster name and your login."
                )
            current = (await kubectl("config", "current-context", kubeconfig=kubeconfig)).strip()
            if not current:
                raise BrokerError(f"{selector} did not select a kubeconfig context.")
            self.query_one("#cfg-context", Input).value = current
            namespace = self.query_one("#cfg-namespace", Input)
            if not legacy and namespace.value.strip() == DEFAULT_PROFILE.namespace:
                namespace.value = PLATO_NAMESPACE
            self.query_one("#cfg-services", Select).set_options([])
            self.service_choices = []
            self.display_status(f"{selector} selected · {terminal_text(current)}")
            if not legacy:
                self.discover()
            if self.setup_method in {"plato", "tmx-cluster"}:
                if legacy:
                    self.setup_hint(
                        "Check the namespace, then discover or enter the RabbitMQ service."
                    )
                    self.query_one("#cfg-discover").focus()
                else:
                    self.setup_hint("Check the discovered service, then connect via Kubernetes.")
                    self.query_one("#cfg-connect-kube").focus()
        except FileNotFoundError:
            self.display_status(
                f"{selector} is unavailable. Install it or use kubeconfig contexts.", error=True
            )
        except SuspendNotSupported:
            self.display_status(
                f"{selector} requires a terminal that supports interactive suspension.", error=True
            )
        except (BrokerError, OSError, ValueError) as exc:
            self.display_status(
                str(exc)
                if isinstance(exc, (BrokerError, ValueError))
                else f"Could not start {selector}.",
                error=True,
            )
        finally:
            self.busy = False
            for button in buttons:
                button.disabled = False

    @on(Button.Pressed, "#cfg-discover")
    @work(exclusive=True, group="discovery")
    async def discover(self) -> None:
        try:
            context = self.query_one("#cfg-context", Input).value.strip()
            namespace = self.query_one("#cfg-namespace", Input).value.strip()
            if not context:
                raise BrokerError("Choose a context first.")
            kubeconfig = self.query_one("#cfg-kubeconfig", Input).value.strip()
            found = await services(context, namespace, kubeconfig)
            if context != self.query_one("#cfg-context", Input).value.strip():
                return
            self.service_choices = found
            self.query_one("#cfg-services", Select).set_options(
                [(f"{item.namespace} / {item.resource}", index) for index, item in enumerate(found)]
            )
            if len(found) == 1:
                picker = self.query_one("#cfg-services", Select)
                with picker.prevent(Select.Changed):
                    picker.value = 0
                hint = self.apply_service(found[0])
                self.display_status(
                    f"Found {terminal_text(found[0].namespace)} / "
                    f"{terminal_text(found[0].resource)} and filled in the connection. {hint}".strip()
                )
            elif found:
                self.display_status(
                    f"{len(found)} matching services. Enter a resource manually if needed."
                )
            else:
                where = f"namespace {terminal_text(namespace)}" if namespace else "any namespace"
                self.display_status(
                    f"No RabbitMQ service found in {where}. "
                    + (
                        "Clear the namespace to search all of them, or enter"
                        if namespace
                        else "Enter"
                    )
                    + " the resource and ports manually.",
                    error=True,
                )
        except (BrokerError, ValueError, KeyError, TypeError) as exc:
            self.display_status(
                str(exc) if isinstance(exc, BrokerError) else "Could not read services.", error=True
            )

    @on(Select.Changed, "#cfg-services")
    def select_service(self, event: Select.Changed) -> None:
        index = event.value
        if not isinstance(index, int) or not 0 <= index < len(self.service_choices):
            return
        if hint := self.apply_service(self.service_choices[index]):
            self.display_status(hint)

    def apply_service(self, item: Service) -> str:
        """Fill the profile from a discovered Service. TLS is used only when the URL asks for it."""
        self.query_one("#cfg-namespace", Input).value = item.namespace
        amqp_url = self.query_one("#cfg-amqp", Input)
        management_url = self.query_one("#cfg-management", Input)
        amqp_secure = bool(item.amqps and amqp_url.value.startswith("amqps://"))
        mgmt_secure = bool(item.https and management_url.value.startswith("https://"))
        amqp = item.amqps if amqp_secure else item.amqp
        management = item.https if mgmt_secure else item.management
        # Only update the listeners this Service exposes so split-service profiles still work.
        if amqp and amqp_url.value.startswith(("amqp://", "amqps://")):
            amqp_url.value = (
                ("amqps" if amqp_secure else "amqp") + "://" + amqp_url.value.split("://", 1)[1]
            )
        if management and management_url.value.startswith(("http://", "https://")):
            management_url.value = (
                ("https" if mgmt_secure else "http")
                + "://"
                + management_url.value.split("://", 1)[1]
            )
        if amqp:
            self.query_one("#cfg-amqp_resource", Input).value = item.resource
            self.query_one("#cfg-amqp_port", Input).value = amqp
        if management:
            self.query_one("#cfg-management_resource", Input).value = item.resource
            self.query_one("#cfg-management_port", Input).value = management
        if not self.query_one("#cfg-secret", Input).value.strip():
            self.fill_default_secret(item)
        tls_only = [
            name
            for name, plain, secure in (
                ("AMQP", item.amqp, item.amqps),
                ("Management", item.management, item.https),
            )
            if secure and not plain
        ]
        return (
            f"This service only exposes TLS for {' and '.join(tls_only)}. "
            "Set the URL to amqps:// or https:// to use it."
            if tls_only
            else ""
        )

    @work(exclusive=True, group="default-secret")
    async def fill_default_secret(self, item: Service) -> None:
        context = self.query_one("#cfg-context", Input).value.strip()
        kubeconfig = self.query_one("#cfg-kubeconfig", Input).value.strip()
        try:
            secret = await default_user_secret(context, item.namespace, item.resource, kubeconfig)
        except BrokerError:
            return
        field = self.query_one("#cfg-secret", Input)
        if (
            secret
            and not field.value.strip()
            and context == self.query_one("#cfg-context", Input).value.strip()
            and item.namespace == self.query_one("#cfg-namespace", Input).value.strip()
        ):
            field.value = secret

    @on(Button.Pressed, "#cfg-tunnel")
    def open_tunnel(self) -> None:
        try:
            profile = self.connection_profile()
            if not profile.context or not profile.namespace:
                raise ValueError("Choose a context and namespace first.")
        except ValueError as exc:
            self.display_status(str(exc), error=True)
            return
        self.app.push_screen(TunnelScreen(profile))

    @on(Button.Pressed, "#cfg-connect-direct, #cfg-connect-kube")
    def start_connect(self, event: Button.Pressed) -> None:
        if not self.busy and not self.burrow.work_in_progress():
            self.busy = True
            self.connect(event.button.id == "cfg-connect-kube")
        else:
            self.display_status(
                "Finish the current connection, capture or export first.", error=True
            )

    @work
    async def connect(self, kubernetes: bool) -> None:
        tunnel = Tunnel() if kubernetes else None
        try:
            profile = self.connection_profile()
            if tunnel is not None:
                self.display_status("Starting Kubernetes port forwards…", working=True)
                broker = await tunnel.connect(profile)
            else:
                self.display_status("Checking management connection…", working=True)
                broker = profile.broker()
                await broker.request("GET", "overview")
            await self.burrow.use_connection(broker, tunnel)
            tunnel = None
            self.display_status(f"Connected · {terminal_text(broker.label)}")
            if self.setup_method is not None or self.burrow.first_run:
                self.setup_method = None
                self.burrow.first_run = False
                self.setup_hint("Connected. Save the profile to reuse these connection settings.")
                self.burrow.finish_setup()
        except (BrokerError, OSError, ValueError) as exc:
            self.display_status(
                str(exc) if not isinstance(exc, OSError) else "Could not start the connection.",
                error=True,
            )
        finally:
            if tunnel is not None:
                await tunnel.close()
            self.busy = False
