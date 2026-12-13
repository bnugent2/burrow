from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Environment:
    platform: str
    tty: bool
    headless: bool
    ssh: bool
    container: bool
    ci: bool
    wsl: bool
    tmux: bool
    protocol: str | None
    graphical: bool
    dumb: bool
    focused: bool | None

    @property
    def terminal(self) -> bool:
        return self.tty and not (self.headless or self.ci or self.dumb)

    @property
    def local(self) -> bool:
        return self.terminal and not (self.ssh or self.container or self.wsl)


def detect(
    env: Mapping[str, str],
    *,
    platform: str,
    tty: bool,
    headless: bool = False,
    container: bool = False,
    focused: bool | None = None,
) -> Environment:
    program = env.get("TERM_PROGRAM", "").casefold()
    protocol = None
    if env.get("KITTY_WINDOW_ID") or program == "kitty":
        protocol = "99"
    elif env.get("WEZTERM_EXECUTABLE") or program in {"wezterm", "ghostty"}:
        protocol = "777"
    elif program == "iterm.app" or env.get("LC_TERMINAL") == "iTerm2":
        protocol = "9"
    return Environment(
        platform,
        tty,
        headless,
        bool(env.get("SSH_CONNECTION") or env.get("SSH_TTY")),
        container
        or bool(
            env.get("container")
            or env.get("KUBERNETES_SERVICE_HOST")
            or env.get("REMOTE_CONTAINERS")
            or env.get("DEVCONTAINER")
        ),
        any(
            env.get(key, "").casefold() not in {"", "0", "false", "no"}
            for key in ("CI", "GITLAB_CI", "GITHUB_ACTIONS")
        ),
        bool(env.get("WSL_DISTRO_NAME") or env.get("WSL_INTEROP")),
        bool(env.get("TMUX")),
        protocol,
        platform in {"darwin", "win32"}
        or bool(
            env.get("DBUS_SESSION_BUS_ADDRESS") or env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")
        ),
        env.get("TERM") == "dumb",
        focused,
    )
