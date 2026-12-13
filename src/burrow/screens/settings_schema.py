"""Help and controls shared by Settings and Customize setup."""

from dataclasses import dataclass

from burrow.core.config import Profile, Settings
from burrow.ui.theme import THEME_CHOICES

# Use a short action-oriented label and one sentence explaining the effect.
# Keep allowed values separate so the same help works in a narrow terminal.


@dataclass(frozen=True)
class Setting:
    label: str
    description: str
    allowed: str
    control: str = "text"
    options: tuple[tuple[str, str], ...] = ()
    next_launch: bool = False

    def describe(self, default: object) -> str:
        timing = "Takes effect at the next launch." if self.next_launch else "No restart needed."
        return f"{self.description}\n\nAllowed values\n{self.allowed}\n\nDefault {self.display(default)}\n{timing}"

    def display(self, value: object) -> str:
        return next(
            (label for label, option in self.options if option == value), format_value(value)
        )


def format_value(value: object) -> str:
    if isinstance(value, bool):
        return "On" if value else "Off"
    if value == "system":
        return "System (auto)"
    if value == "":
        return "(blank)"
    return str(value)


SETTINGS = {
    "theme": Setting(
        "Theme",
        "Changes Burrow's colors and contrast.",
        "System (auto), or " + ", ".join(THEME_CHOICES[1:]),
        "theme",
    ),
    "reduced_motion": Setting(
        "Reduce motion",
        "Keeps the mascot and live topology map still and disables animated transitions.",
        "On or off. Burrow also respects the terminal's Textual animation override.",
        "switch",
    ),
    "topology_rate_interval": Setting(
        "Map rate interval",
        "Sets how often the live map polls traffic and queue depth.",
        "Whole seconds from 1 to 60.",
        "integer",
    ),
    "topology_structure_interval": Setting(
        "Map structure interval",
        "Sets how often the live map reloads bindings and consumers.",
        "Whole seconds from 2 to 300.",
        "integer",
    ),
    "topology_depth_limit": Setting(
        "Critical ready count",
        "Marks queues critical at this many ready messages.",
        "Whole number from 1 to 1,000,000,000.",
        "integer",
    ),
    "topology_unacked_limit": Setting(
        "Critical unacked count",
        "Marks queues critical at this many unacknowledged messages.",
        "Whole number from 1 to 1,000,000,000.",
        "integer",
    ),
    "database": Setting(
        "Capture database",
        "Saves messages locally for search and replay.",
        "SQLite file path. Leave blank to disable captures.",
        "database",
    ),
    "profile": Setting(
        "Default connection",
        "Chooses the saved direct connection Burrow opens at launch.",
        "A saved profile, or blank to use the launch environment and local defaults.",
        "profile",
        next_launch=True,
    ),
    "output": Setting(
        "Export directory",
        "Chooses where Burrow saves new exports.",
        "Directory path, absolute or relative.",
        "new-folder",
    ),
    "workers": Setting(
        "Export workers",
        "Sets how many targets can export at the same time.",
        "Whole number from 1 to 8.",
        "integer",
    ),
    "compression": Setting(
        "Export format",
        "Chooses how Burrow packages batch exports.",
        "JSON, Gzip, or ZIP.",
        "select",
        (("JSON", "plain"), ("Gzip", "gzip"), ("ZIP", "zip")),
    ),
    "split": Setting(
        "Split by routing key",
        "Writes a separate export for each routing key.",
        "On or off.",
        "switch",
    ),
    "strict_decoding": Setting(
        "Require successful decoding",
        "Stops an export target if Burrow cannot decode a message.",
        "On or off.",
        "switch",
    ),
    "profiles": Setting(
        "Saved profiles",
        "Stores named direct and Kubernetes connection definitions.",
        "A collection of named connection profiles.",
    ),
    "setup_complete": Setting(
        "Setup complete",
        "Controls whether Burrow opens the setup prompt on its own.",
        "True or false.",
        next_launch=True,
    ),
    "check_updates": Setting(
        "Check for updates on launch",
        "Looks for a newer compatible release at startup.",
        "On or off.",
        "switch",
        next_launch=True,
    ),
    "notifications": Setting(
        "Notifications",
        "Controls alert channels, timing, and external privacy.",
        "A notification settings object. Edit it in Preferences → Notifications.",
    ),
    "query_autocomplete": Setting(
        "Automatic SQL completion",
        "Show SQL suggestions as you type in the workbench.",
        "On or off. Ctrl+Space and F4 also open suggestions.",
        "switch",
    ),
    "query_diagnostics": Setting(
        "Automatic SQL checks",
        "Check SQL syntax and names while you type.",
        "On or off. F9 also checks SQL.",
        "switch",
    ),
    "query_diagnostic_delay": Setting(
        "SQL check delay",
        "Wait after editing before checking SQL.",
        "100 to 5,000 milliseconds.",
        "integer",
    ),
    "restore_query_tabs": Setting(
        "Restore SQL tabs",
        "Keep open SQL tabs and their drafts across launches.",
        "On or off.",
        "switch",
    ),
    "query_mask_on_screen": Setting(
        "Mask query results",
        "Apply masking before SQL receives message data.",
        "On or off.",
        "switch",
    ),
    "query_message_masks": Setting(
        "Accept message masks", "Add JSON paths declared by messages.", "On or off.", "switch"
    ),
    "query_mask_rules": Setting(
        "Query mask rules",
        "Redact fields before SQL sees them, including when exporting.",
        'JSON array of rules such as [{"target":"json","path":"/customer/email"}].',
    ),
    "query_csv_safe": Setting(
        "Neutralise CSV formulas",
        "Prefix formula-like CSV cells with an apostrophe.",
        "On or off.",
        "switch",
    ),
    "query_timeout": Setting(
        "Query timeout", "Interrupt slow queries.", "1 to 600 seconds.", "integer"
    ),
    "query_rows": Setting(
        "Query result limit", "Cap rows in the results table.", "1 to 100,000 rows.", "integer"
    ),
    "query_memory": Setting(
        "Query memory", "Set DuckDB's buffer memory budget.", "32 to 4,096 MB.", "integer"
    ),
    "query_stream_rows": Setting(
        "Stream buffer rows", "Drop oldest rows at this limit.", "1 to 100,000 rows.", "integer"
    ),
    "query_stream_mb": Setting(
        "Stream buffer size", "Drop oldest rows at this size.", "1 to 1,024 MB.", "integer"
    ),
    "query_refresh": Setting(
        "Live query refresh",
        "Rerun a live query on a timer.",
        "0 for manual, or 1 to 600 seconds.",
        "integer",
    ),
    "agent_audit": Setting(
        "Log agent actions",
        "Records MCP tool names and outcomes locally.",
        "On or off. The log contains no arguments, credentials or message data.",
        "switch",
    ),
    "agent_export_dir": Setting(
        "Agent export directory",
        "Allows the MCP server to create new masked query exports in one directory.",
        "Use an existing directory. Leave blank to disable agent exports.",
        "folder",
    ),
    "remember_routing_filters": Setting(
        "Remember routing filters",
        "Restores the saved routing-key selection when reopening a Stream source.",
        "On or off. Captures already saved to SQLite are unaffected.",
        "switch",
    ),
    "dead_letter_marks": Setting(
        "Dead-letter queues",
        "Stores manually marked queues per broker virtual host.",
        "Edit in the dead-letter workbench.",
    ),
    "watch_rules": Setting(
        "Watch rules", "Stores conditions configured in Stream.", "Edit with Watch rules in Stream."
    ),
    "watch_cooldown": Setting(
        "Watch notification cooldown",
        "Limits how often message watches can notify the TUI.",
        "1 to 3,600 seconds between watch notifications.",
        "integer",
    ),
}

PROFILE = {
    "environment": Setting(
        "Broker environment",
        "Controls production confirmations. Detected production always takes precedence.",
        "Auto uses the cluster name. An unknown environment requires production confirmation.",
        "select",
        (("Auto", "auto"), ("Production", "production"), ("Non-production", "non-production")),
    ),
    "prometheus_url": Setting(
        "Prometheus URL",
        "Loads historical broker metrics for this connection.",
        "An HTTP or HTTPS base URL. Leave blank to use live Management metrics only.",
    ),
    "prometheus_job": Setting(
        "Prometheus job",
        "Limits historical metrics to this RabbitMQ deployment.",
        "The exact scrape job label for this deployment.",
    ),
    "read_only": Setting(
        "Read-only broker",
        "Blocks writes, temporary queue creation, and queue reads that change deliveries.",
        "On or off. Reconnect to apply.",
        "switch",
    ),
    "agent_snapshots": Setting(
        "Allow agent queue snapshots",
        "Allows MCP to sample and requeue messages on this non-production profile.",
        "Requires a writable, non-production profile and confirmation on each call.",
        "switch",
    ),
    "agent_publish": Setting(
        "Allow agent test publishing",
        "Allows MCP to publish test messages on this profile.",
        "Requires an explicitly non-production, writable profile. Off by default.",
        "switch",
    ),
    "agent_taps": Setting(
        "Allow agent assertion taps",
        "Allows MCP assertions to create temporary exchange bindings on this profile.",
        "Requires a writable, non-production profile and confirmation for each tap.",
        "switch",
    ),
    "docker_container": Setting(
        "Managed Docker container",
        "Identifies the Burrow-managed local RabbitMQ container for this profile.",
        "Assigned by the local Docker setup.",
    ),
    "proto_config": Setting(
        "Protobuf decoder config",
        "Maps routing keys to message names in a local descriptor set.",
        "Path to a decoder JSON file, or blank to disable.",
        "file",
    ),
    "name": Setting(
        "Profile name", "Identifies this connection in the profile picker.", "Non-blank text."
    ),
    "management": Setting(
        "Management URL",
        "Connects the topology and monitoring views to RabbitMQ.",
        "HTTP or HTTPS URL without credentials.",
    ),
    "amqp": Setting(
        "AMQP URL",
        "Connects message capture and export to RabbitMQ.",
        "AMQP or AMQPS URL without credentials.",
    ),
    "user": Setting(
        "Username",
        "Sets the RabbitMQ login name for this profile.",
        "Text, or blank to use RABBITMQ_USER.",
    ),
    "password_env": Setting(
        "Password environment variable",
        "Reads the login password from the named environment variable.",
        "An environment variable name.",
    ),
    "password": Setting(
        "Saved password",
        "Uses this password before looking at the environment. Burrow saves it in the private config file.",
        "Text, or blank to use the environment.",
        "password",
    ),
    "context": Setting(
        "Kubernetes context",
        "Chooses which cluster Burrow connects to.",
        "A kubeconfig context name.",
    ),
    "cluster_name": Setting(
        "Cluster name",
        "Tells Plato or tmx-cluster which cluster to select.",
        "A cluster name. Leave blank when selecting an existing kubeconfig context.",
    ),
    "kubeconfig": Setting(
        "Kubeconfig file",
        "Chooses where Burrow reads Kubernetes contexts and credentials.",
        "File path, or blank to use the current Kubernetes configuration.",
        "file",
    ),
    "namespace": Setting(
        "Namespace",
        "Scopes service discovery and RabbitMQ port forwards.",
        "A Kubernetes namespace. Blank searches all namespaces during discovery.",
    ),
    "amqp_resource": Setting(
        "AMQP resource",
        "Port-forwards the resource that serves RabbitMQ messages.",
        "Resource such as svc/rabbitmq.",
    ),
    "management_resource": Setting(
        "Management resource",
        "Port-forwards the resource that serves the Management API.",
        "Resource such as svc/rabbitmq, or blank to use the AMQP resource.",
    ),
    "amqp_port": Setting(
        "AMQP remote port",
        "Chooses the AMQP port on the Kubernetes resource.",
        "Port number from 1 to 65535.",
    ),
    "management_port": Setting(
        "Management remote port",
        "Chooses the Management API port on the Kubernetes resource.",
        "Port number from 1 to 65535.",
    ),
    "secret": Setting(
        "Credentials Secret",
        "Reads the RabbitMQ login from a Kubernetes Secret.",
        "Secret name, or blank to use the profile credentials.",
    ),
    "username_key": Setting(
        "Secret username key",
        "Chooses which Secret entry contains the username.",
        "A key in the selected Secret.",
    ),
    "password_key": Setting(
        "Secret password key",
        "Chooses which Secret entry contains the password.",
        "A key in the selected Secret.",
    ),
    "ecosystem": Setting(
        "Plato ecosystem",
        "Scopes the cluster selector to a Plato ecosystem.",
        "Default, lz1, or lz2.",
        "select",
        (("Default", ""), ("lz1", "lz1"), ("lz2", "lz2")),
    ),
    "delivery_stream": Setting(
        "Delivery Stream mode",
        "Groups Delivery Stream datasets and protects named ingestion queues.",
        "On or off. Reconnect to apply a change.",
        "switch",
    ),
}

DEFAULT_SETTINGS = Settings()
DEFAULT_PROFILE = Profile("")
PREFERENCE_GROUPS = (
    ("Appearance", ("theme", "reduced_motion")),
    (
        "Captures and exports",
        ("database", "output", "workers", "compression", "split", "strict_decoding"),
    ),
    ("Updates", ("check_updates",)),
)

AGENT_PREFERENCES = ("agent_audit", "agent_export_dir")

TOPOLOGY_PREFERENCES = (
    "topology_rate_interval",
    "topology_structure_interval",
    "topology_depth_limit",
    "topology_unacked_limit",
)
QUERY_PREFERENCES = (
    "query_autocomplete",
    "query_diagnostics",
    "query_diagnostic_delay",
    "restore_query_tabs",
    "query_mask_on_screen",
    "query_message_masks",
    "query_mask_rules",
    "query_csv_safe",
    "query_timeout",
    "query_rows",
    "query_memory",
    "query_stream_rows",
    "query_stream_mb",
    "query_refresh",
)
