from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from math import isfinite


@dataclass(frozen=True)
class NotificationSettings:
    enabled: bool = True
    toast: bool = True
    bell: bool = False
    sound: bool = True
    sound_volume: float = 0.6
    sound_dir: str = ""
    desktop: bool = False
    osc: str = "auto"
    min_duration_seconds: float = 10
    only_when_unfocused: bool = True
    show_details: bool = False
    debounce_ms: int = 750
    info_external: bool = False

    def validate(self) -> None:
        switches = (
            self.enabled,
            self.toast,
            self.bell,
            self.sound,
            self.desktop,
            self.only_when_unfocused,
            self.show_details,
            self.info_external,
        )
        if any(type(switch) is not bool for switch in switches):
            raise ValueError("Notification switches must be true or false.")
        if self.osc not in ("auto", "off", "9", "777", "99") or not isinstance(self.sound_dir, str):
            raise ValueError("Choose a supported terminal protocol and sound directory.")
        if type(self.sound_volume) not in (int, float) or not 0 <= self.sound_volume <= 1:
            raise ValueError("Notification volume must be between 0 and 1.")
        duration = self.min_duration_seconds
        if type(duration) not in (int, float) or not duration >= 0 or not isfinite(duration):
            raise ValueError("Notification duration must be a finite nonnegative number.")
        if type(self.debounce_ms) is not int or self.debounce_ms < 0:
            raise ValueError("Notification debounce must be a nonnegative integer.")

    def effective(
        self,
        environ: Mapping[str, str],
        *,
        quiet: bool = False,
        no_sound: bool = False,
        no_desktop: bool = False,
    ) -> NotificationSettings:
        if quiet or environ.get("BURROW_NOTIFY") == "0":
            return replace(self, enabled=False)
        return replace(
            self,
            sound=self.sound and not no_sound and environ.get("BURROW_NO_SOUND") != "1",
            desktop=self.desktop and not no_desktop,
        )
