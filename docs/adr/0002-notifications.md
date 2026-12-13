# ADR 0002 · Notification delivery

## Context

Exports and other background tasks can finish while the user has switched to another window. Burrow needs to report completion, failure, and prompts in local terminals, over SSH, and on hosts without audio or a graphical desktop.

## Decision

Use one injectable dispatcher with the Textual app as its toast surface. Generate the four original PCM sounds with the Python standard library and ship them with the package. Use installed OS players asynchronously, with a timeout and process cleanup. Keep `desktop-notifier` optional. Use terminal OSC notifications and a bell fallback where audio would play on the wrong host. Keep popups generic by default and limit alert frequency.

## Consequences

Playback depends on the OS player and the terminal. Windows and `aplay` use file or system volume. Terminal identification and focus reporting vary over SSH and multiplexers. The test suite injects a fake environment or backend and verifies the generated samples without playing audio. See [Notifications](../notifications.md) for the platform matrix and audition steps.
