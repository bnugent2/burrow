"""Record the isolated offline topology demo in asciicast v2 format (Unix PTY)."""

import asyncio
import codecs
import errno
import json
import os
import select
import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings


def record(target: Path) -> None:
    if os.name == "nt":
        raise SystemExit("Record the demo from WSL or a Unix terminal with PTY support.")
    import fcntl
    import pty
    import termios

    width, height = 120, 40
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", height, width, 0, 0))
    environment = os.environ.copy()
    for name in ("NO_COLOR", "SSH_CONNECTION", "SSH_TTY", "TEXTUAL", "BURROW_REDUCE_MOTION"):
        environment.pop(name, None)
    environment.update(TERM="xterm-256color", COLORTERM="truecolor")
    header = {
        "version": 2,
        "width": width,
        "height": height,
        "title": "Burrow · simulated topology",
    }
    timeline = iter(((3.0, b"\r"), (4.5, b"\x1b[C"), (6.2, b"t"), (7.7, b"\x1b"), (9, b"q")))
    next_key = next(timeline, None)
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    events = []
    try:
        with TemporaryDirectory(prefix="burrow-topology-") as directory:
            config = Path(directory) / "settings.json"
            config.write_text('{"theme":"ember","check_updates":false}', encoding="utf-8")
            command = [
                sys.executable,
                "-m",
                "burrow",
                "topology",
                "--demo",
                "--scenario",
                "cycle",
                "--config",
                str(config),
                "--quiet",
            ]
            with subprocess.Popen(  # noqa: S603
                command,
                env=environment,
                stdin=slave,
                stdout=slave,
                stderr=slave,
            ) as process:
                os.close(slave)
                slave = -1
                started = monotonic()
                while monotonic() - started < 14:
                    elapsed = monotonic() - started
                    if next_key and elapsed >= next_key[0] and process.poll() is None:
                        os.write(master, next_key[1])
                        next_key = next(timeline, None)
                    readable, _, _ = select.select([master], [], [], 0.05)
                    if readable:
                        try:
                            chunk = os.read(master, 65536)
                        except OSError as error:
                            if error.errno != errno.EIO:
                                raise
                            break
                        if not chunk:
                            break
                        events.append([round(elapsed, 4), "o", decoder.decode(chunk)])
                    elif process.poll() is not None:
                        break
                if process.poll() is None:
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                if process.returncode:
                    raise SystemExit("The offline topology demo did not exit cleanly.")
    finally:
        os.close(master)
        if slave >= 0:
            os.close(slave)
    recorded = "".join(event[2] for event in events)
    if "SIMULATED" not in recorded or "READ ONLY" in recorded or "closed unexpectedly" in recorded:
        raise SystemExit("The capture did not show the expected simulator screen.")
    target.write_text(
        "\n".join(json.dumps(event, ensure_ascii=False) for event in [header, *events]) + "\n",
        encoding="utf-8",
    )
    print(target)


async def poster(target: Path) -> None:
    os.environ.pop("NO_COLOR", None)
    app = BurrowApp(
        DemoBroker(),
        None,
        theme="ember",
        settings=Settings(theme="ember", reduced_motion=True, check_updates=False),
        topology_on_launch=True,
        topology_scenario="cycle",
    )
    app.topology.map.clock = lambda: 10.0
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        target.write_text(
            app.export_screenshot(title="Burrow · Simulated topology"), encoding="utf-8"
        )
    print(target)


if __name__ == "__main__":
    destination = Path("docs/assets/walkthroughs/live-topology")
    asyncio.run(poster(destination.with_suffix(".svg")))
    record(destination.with_suffix(".cast"))
