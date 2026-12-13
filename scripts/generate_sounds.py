"""Render the original Burrow sounds as deterministic mono PCM WAV assets."""

import argparse
import math
import struct
import tempfile
import tomllib
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOUNDS = ROOT / "src/burrow/assets/sounds"
NAMES = ("done", "error", "attention", "info")


def amplitude(db: float) -> float:
    return 10 ** (db / 20)


def render(rate: int, target_db: float, config: dict) -> list[int]:
    size = round(rate * config["note_ms"] / 1000)
    delay = round(rate * config["echo_ms"] / 1000) if config.get("echo", True) else 0
    offsets = [round(rate * offset / 1000) for offset in config["offsets_ms"]]
    mix = [0.0] * (max(offsets) + size + delay)
    attack = config["attack_ms"] / 1000
    decay = config["decay_ms"] / 1000
    fade = round(rate * config["fade_ms"] / 1000)
    partial_decay = config["partial_decay_ms"] / 1000
    for frequency, offset, db in zip(
        config["frequencies"], offsets, config["levels_db"], strict=True
    ):
        level = amplitude(db)
        for index in range(size):
            t = index / rate
            phase = math.tau * frequency * t
            envelope = (1 - math.cos(math.pi * min(1, t / attack))) / 2 * math.exp(-t / decay)
            envelope *= min(1, (size - 1 - index) / fade)
            tone = (
                config["fundamental"] * math.sin(phase)
                + config["harmonic"] * math.sin(2 * phase)
                + config["partial"]
                * math.exp(-t / partial_decay)
                * math.sin(config["partial_ratio"] * phase)
            )
            value = tone * envelope * level
            mix[offset + index] += value
            if delay:
                mix[offset + index + delay] += value * amplitude(config["echo_db"])
    scale = 32767 * amplitude(target_db + config.get("gain_db", 0)) / max(map(abs, mix))
    return [round(sample * scale) for sample in mix]


def generate(destination: Path) -> None:
    config = tomllib.loads((ROOT / "scripts/sounds.toml").read_text(encoding="utf-8"))
    destination.mkdir(parents=True, exist_ok=True)
    for name in NAMES:
        rate = config["audio"]["rate"]
        samples = render(rate, config["audio"]["target_db"], config["timbre"] | config[name])
        with wave.open(str(destination / f"{name}.wav"), "wb") as output:
            output.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            output.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def check() -> None:
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory)
        generate(target)
        for name in NAMES:
            with (
                wave.open(str(target / f"{name}.wav"), "rb") as fresh,
                wave.open(str(SOUNDS / f"{name}.wav"), "rb") as bundled,
            ):
                if fresh.getparams() != bundled.getparams():
                    raise SystemExit(f"{name}.wav format or size differs. Run just sounds.")
                pattern = f"<{fresh.getnframes()}h"
                actual = struct.unpack(pattern, fresh.readframes(fresh.getnframes()))
                expected = struct.unpack(pattern, bundled.readframes(bundled.getnframes()))
                if any(abs(a - b) > 1 for a, b in zip(actual, expected, strict=True)):
                    raise SystemExit(f"{name}.wav samples differ. Run just sounds.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    if parser.parse_args().check:
        check()
    else:
        generate(SOUNDS)
