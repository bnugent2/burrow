from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from platformdirs import user_config_path

from .broker import Broker
from .notifications.settings import NotificationSettings
from .prometheus import validate_prometheus
from .theme import SYSTEM_THEME, THEME_CHOICES
from .updates import validate_index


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

    def validate(self) -> None:
        if (
            any(
                not isinstance(value, str)
                for key, value in asdict(self).items()
                if key not in {"delivery_stream", "read_only"}
            )
            or type(self.delivery_stream) is not bool
            or type(self.read_only) is not bool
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
    update_index: str = ""
    check_updates: bool = True
    notifications: NotificationSettings = field(default_factory=NotificationSettings)

    @classmethod
    def load(cls, path: Path) -> Settings:
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            profiles = data.pop("profiles", {})
            notifications = NotificationSettings(**data.pop("notifications", {}))
            cfg = cls(
                **data,
                profiles={name: Profile(**fields) for name, fields in profiles.items()},
                notifications=notifications,
            )
            cfg.validate()
            for profile in cfg.profiles.values():
                profile.validate()
            return cfg
        except (TypeError, ValueError, AttributeError):
            raise ValueError("Burrow settings are invalid.") from None

    def validate(self) -> None:
        self.notifications.validate()
        for value, minimum, maximum, label in (
            (self.topology_rate_interval, 1, 60, "Topology rate interval"),
            (self.topology_structure_interval, 2, 300, "Topology structure interval"),
            (self.topology_depth_limit, 1, 1_000_000_000, "Topology ready threshold"),
            (self.topology_unacked_limit, 1, 1_000_000_000, "Topology unacked threshold"),
        ):
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{label} must be between {minimum:,} and {maximum:,}.")
        if self.theme not in THEME_CHOICES or self.compression not in (
            "plain",
            "gzip",
            "zip",
        ):
            raise ValueError("Choose a supported theme and export format.")
        if any(not isinstance(value, str) for value in (self.database, self.profile, self.output)):
            raise ValueError("Settings paths and profile names must be text.")
        if (
            type(self.split) is not bool
            or type(self.strict_decoding) is not bool
            or type(self.setup_complete) is not bool
            or type(self.reduced_motion) is not bool
        ):
            raise ValueError("Settings switches must be true or false.")
        if type(self.check_updates) is not bool or not isinstance(self.update_index, str):
            raise ValueError("The update index and update switch are invalid.")
        validate_index(self.update_index)
        if type(self.workers) is not int or not 1 <= self.workers <= 8:
            raise ValueError("Export workers must be between 1 and 8.")

    def save(self, path: Path) -> None:
        self.validate()
        write_private(path, asdict(self))
