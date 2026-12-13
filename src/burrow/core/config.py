from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from platformdirs import user_config_path

from burrow.broker.client import Broker
from burrow.broker.prometheus import validate_prometheus
from burrow.core.masking import MaskRule
from burrow.notifications.settings import NotificationSettings
from burrow.ui.theme import SYSTEM_THEME, THEME_CHOICES
from burrow.watches.core import MAX_RULES, MAX_SCOPES, WatchRule


def config_path() -> Path:
    if os.name != "nt":
        legacy = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        existing = legacy / "burrow" / "settings.json"
        if os.environ.get("XDG_CONFIG_HOME") or existing.exists():
            return existing
    return user_config_path("burrow", appauthor=False, roaming=True) / "settings.json"


def write_private(path: Path, data: dict, *, exclusive: bool = False) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if exclusive:
            os.link(name, path)
        else:
            os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


@dataclass(frozen=True)
class Profile:
    name: str
    management: str = "http://localhost:15672"
    amqp: str = "amqp://localhost/"
    user: str = ""
    password_env: str = "RABBITMQ_PASSWORD"  # noqa: S105 - environment variable name
    password: str = field(default="", repr=False)
    context: str = ""
    cluster_name: str = ""
    kubeconfig: str = ""
    namespace: str = "default"
    amqp_resource: str = ""
    management_resource: str = ""
    amqp_port: str = "5672"
    management_port: str = "15672"
    secret: str = ""
    username_key: str = "username"
    password_key: str = "password"  # noqa: S105 - Kubernetes Secret field name
    ecosystem: str = ""
    delivery_stream: bool = False
    read_only: bool = False
    proto_config: str = ""
    docker_container: str = ""
    prometheus_url: str = ""
    prometheus_job: str = ""
    environment: str = "auto"
    agent_snapshots: bool = False
    agent_publish: bool = False
    agent_taps: bool = False

    def validate(self) -> None:
        if (
            any(
                not isinstance(value, str)
                for key, value in asdict(self).items()
                if key
                not in {
                    "delivery_stream",
                    "read_only",
                    "agent_snapshots",
                    "agent_publish",
                    "agent_taps",
                }
            )
            or type(self.delivery_stream) is not bool
            or type(self.read_only) is not bool
            or type(self.agent_snapshots) is not bool
            or type(self.agent_publish) is not bool
            or type(self.agent_taps) is not bool
        ):
            raise ValueError("Profile fields must be text except for the profile switches.")
        for url, schemes in ((self.amqp, ("amqp", "amqps")), (self.management, ("http", "https"))):
            parts = urlsplit(url)
            if parts.scheme not in schemes or not parts.hostname or parts.username is not None:
                raise ValueError(
                    "Enter broker URLs with the matching scheme and no embedded credentials."
                )
            _ = parts.port
        if not self.name.strip() or self.ecosystem not in ("", "lz1", "lz2"):
            raise ValueError("Enter a profile name and a supported Plato ecosystem.")
        if self.environment not in ("auto", "production", "non-production"):
            raise ValueError("Choose a supported broker environment.")
        validate_prometheus(self.prometheus_url, self.prometheus_job)

    def broker(
        self,
        *,
        amqp_port: int | None = None,
        management_port: int | None = None,
        credentials: tuple[str, str] | None = None,
    ) -> Broker:
        self.validate()
        user = self.user or os.getenv("RABBITMQ_USER", "guest")
        password = self.password or os.getenv(self.password_env, "guest")
        if credentials is not None:
            user, password = credentials
        amqp = urlsplit(self.amqp)
        management = urlsplit(self.management)
        authority = f"127.0.0.1:{amqp_port}" if amqp_port else amqp.netloc
        auth = f"{quote(user, safe='')}:{quote(password, safe='')}"
        endpoint = urlunsplit(amqp._replace(netloc=f"{auth}@{authority}"))
        management_endpoint = urlunsplit(
            management._replace(netloc=f"127.0.0.1:{management_port}")
            if management_port
            else management
        )
        broker = Broker(management_endpoint, endpoint, user, password)
        broker.delivery_stream = self.delivery_stream
        broker.read_only = self.read_only
        broker.proto_config = self.proto_config
        broker.docker_container = self.docker_container
        broker.prometheus_url = self.prometheus_url
        broker.prometheus_job = self.prometheus_job
        broker.environment = self.environment
        broker.cluster_name = self.cluster_name
        if amqp_port:
            broker.cluster_hint = self.context
            broker.identity = json.dumps(
                [
                    "kubernetes",
                    self.kubeconfig,
                    self.context,
                    self.namespace,
                    self.amqp_resource,
                    self.amqp_port,
                    broker.vhost,
                ],
                ensure_ascii=False,
            )
            broker.label = f"{self.context} / {self.namespace} / {broker.vhost}"
        return broker


@dataclass
class Settings:
    theme: str = SYSTEM_THEME
    reduced_motion: bool = False
    topology_rate_interval: int = 2
    topology_structure_interval: int = 10
    topology_depth_limit: int = 1000
    topology_unacked_limit: int = 500
    database: str = ""
    profile: str = ""
    output: str = "./dump"
    workers: int = 3
    compression: str = "plain"
    split: bool = False
    strict_decoding: bool = False
    profiles: dict[str, Profile] = field(default_factory=dict)
    setup_complete: bool = False
    check_updates: bool = True
    notifications: NotificationSettings = field(default_factory=NotificationSettings)
    query_mask_on_screen: bool = True
    query_message_masks: bool = True
    query_mask_rules: str = "[]"
    query_csv_safe: bool = True
    query_timeout: int = 30
    query_rows: int = 10_000
    query_memory: int = 512
    query_stream_rows: int = 10_000
    query_stream_mb: int = 100
    query_refresh: int = 0
    query_autocomplete: bool = True
    query_diagnostics: bool = True
    query_diagnostic_delay: int = 500
    restore_query_tabs: bool = True
    agent_audit: bool = True
    agent_export_dir: str = ""
    remember_routing_filters: bool = True
    watch_rules: dict[str, tuple[WatchRule, ...]] = field(default_factory=dict)
    watch_cooldown: int = 30
    dead_letter_marks: dict[str, list[str]] = field(default_factory=dict)

    def mask_rules(self) -> tuple[MaskRule, ...]:
        try:
            values = json.loads(self.query_mask_rules)
            if not isinstance(values, list) or len(values) > 128:
                raise ValueError
            rules = tuple(MaskRule(**value) for value in values)
            for rule in rules:
                rule.validate()
            return rules
        except TypeError, ValueError, RecursionError:
            raise ValueError(
                "Enter up to 128 query masks as a JSON array of rule objects."
            ) from None

    @classmethod
    def load(cls, path: Path) -> Settings:
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            data.pop("update_index", None)
            profiles = data.pop("profiles", {})
            notifications = NotificationSettings(**data.pop("notifications", {}))
            watches = data.pop("watch_rules", {})
            cfg = cls(
                **data,
                profiles={name: Profile(**fields) for name, fields in profiles.items()},
                notifications=notifications,
                watch_rules={
                    scope: tuple(WatchRule(**rule) for rule in rules)
                    for scope, rules in watches.items()
                },
            )
            cfg.validate()
            for profile in cfg.profiles.values():
                profile.validate()
            return cfg
        except TypeError, ValueError, AttributeError:
            raise ValueError("Burrow settings are invalid.") from None

    def validate(self) -> None:
        self.notifications.validate()
        self.mask_rules()
        if (
            not isinstance(self.dead_letter_marks, dict)
            or len(self.dead_letter_marks) > 128
            or any(
                not isinstance(scope, str)
                or len(scope) != 64
                or not isinstance(queues, list)
                or len(queues) > 100
                or any(
                    not isinstance(queue, str) or not 1 <= len(queue.encode()) <= 255
                    for queue in queues
                )
                for scope, queues in self.dead_letter_marks.items()
            )
        ):
            raise ValueError("Save up to 100 marked dead-letter queues per virtual host.")
        if len(self.watch_rules) > MAX_SCOPES:
            raise ValueError("The watch source limit was reached.")
        for scope, rules in self.watch_rules.items():
            if not isinstance(scope, str) or len(scope) != 64 or len(rules) > MAX_RULES:
                raise ValueError("The saved watch rules are invalid.")
            for rule in rules:
                rule.validate()
            if len({rule.name.casefold() for rule in rules}) != len(rules):
                raise ValueError("Use a unique name for each watch rule on a source.")
        for value, minimum, maximum, label in (
            (self.topology_rate_interval, 1, 60, "Topology rate interval"),
            (self.topology_structure_interval, 2, 300, "Topology structure interval"),
            (self.topology_depth_limit, 1, 1_000_000_000, "Topology ready threshold"),
            (self.topology_unacked_limit, 1, 1_000_000_000, "Topology unacked threshold"),
            (self.query_timeout, 1, 600, "Query timeout"),
            (self.query_rows, 1, 100_000, "Query result rows"),
            (self.query_memory, 32, 4096, "Query memory"),
            (self.query_stream_rows, 1, 100_000, "Query stream buffer rows"),
            (self.query_stream_mb, 1, 1024, "Query stream buffer MB"),
            (self.query_refresh, 0, 600, "Query refresh interval"),
            (self.query_diagnostic_delay, 100, 5000, "SQL check delay"),
            (self.watch_cooldown, 1, 3600, "Watch notification cooldown"),
        ):
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{label} must be between {minimum:,} and {maximum:,}.")
        if self.theme not in THEME_CHOICES or self.compression not in (
            "plain",
            "gzip",
            "zip",
        ):
            raise ValueError("Choose a supported theme and export format.")
        if any(
            not isinstance(value, str)
            for value in (self.database, self.profile, self.output, self.agent_export_dir)
        ):
            raise ValueError("Settings paths and profile names must be text.")
        if (
            type(self.split) is not bool
            or type(self.strict_decoding) is not bool
            or type(self.setup_complete) is not bool
            or type(self.reduced_motion) is not bool
            or type(self.query_mask_on_screen) is not bool
            or type(self.query_message_masks) is not bool
            or type(self.query_csv_safe) is not bool
            or type(self.query_autocomplete) is not bool
            or type(self.query_diagnostics) is not bool
            or type(self.restore_query_tabs) is not bool
            or type(self.agent_audit) is not bool
            or type(self.remember_routing_filters) is not bool
        ):
            raise ValueError("Settings switches must be true or false.")
        if type(self.check_updates) is not bool:
            raise ValueError("The update switch is invalid.")
        if type(self.workers) is not int or not 1 <= self.workers <= 8:
            raise ValueError("Export workers must be between 1 and 8.")

    def save(self, path: Path) -> None:
        self.validate()
        write_private(path, asdict(self))
