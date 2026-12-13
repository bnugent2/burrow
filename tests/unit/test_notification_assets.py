import math
import struct
import subprocess
import sys
import wave
from pathlib import Path

from burrow.notifications.assets import sound_path
from burrow.notifications.events import NotificationEvent


def test_bundled_sounds_have_the_expected_pcm_and_levels():
    limits = {"done": 420, "error": 450, "attention": 400, "info": 160}
    peaks = {}
    rms_levels = {}
    for event in NotificationEvent:
        with sound_path(event) as path, wave.open(str(path), "rb") as wav:
            assert path.stat().st_size < 40_000
            assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 44_100)
            assert wav.getcomptype() == "NONE"
            count = wav.getnframes()
            assert count / 44.1 <= limits[event.value]
            samples = struct.unpack(f"<{count}h", wav.readframes(count))
            assert samples[0] == samples[-1] == 0
            assert abs(sum(samples) / count / 32767) < 0.001
            peaks[event] = 20 * math.log10(max(map(abs, samples)) / 32767)
            ceiling = -6 if event is NotificationEvent.FAILED else -8.99
            assert -12.01 <= peaks[event] <= ceiling
            assert max(map(abs, samples)) < 32767
            rms_levels[event] = 20 * math.log10(
                math.sqrt(sum(sample * sample for sample in samples) / count) / 32767
            )
    assert peaks[NotificationEvent.FAILED] >= peaks[NotificationEvent.DONE] + 2
    assert peaks[NotificationEvent.FAILED] >= peaks[NotificationEvent.ATTENTION] + 2
    loudest_other = max(
        level for event, level in rms_levels.items() if event is not NotificationEvent.FAILED
    )
    assert rms_levels[NotificationEvent.FAILED] >= loudest_other + 4


def test_regeneration_matches_bundled_sounds():
    script = Path(__file__).resolve().parents[2] / "scripts/generate_sounds.py"
    subprocess.run([sys.executable, str(script), "--check"], check=True)  # noqa: S603 - fixed test script


def test_sound_directory_overrides_individual_files(tmp_path):
    chosen = tmp_path / "done.wav"
    chosen.touch()
    with sound_path(NotificationEvent.DONE, str(tmp_path)) as path:
        assert path == chosen
    with sound_path(NotificationEvent.FAILED, str(tmp_path)) as path:
        assert path.name == "error.wav"
        assert path != tmp_path / path.name
