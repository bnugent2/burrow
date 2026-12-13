"""Bake the supplied burrow-*.gif files into terminal frames (requires Pillow)."""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path
from string import ascii_letters, digits

from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageSequence

# The source clips have different framing. Line up the burrow floor and scale.
CLIPS = {
    "idle": (93, 30, 567, 295),
    "annoyed": (63, 3, 597, 310),
    "coffee": (52, -12, 614, 311),
    "happy": (64, 3, 579, 317),
    "sleep": (99, 19, 573, 296),
}
SIZES = {"full": (35, 28), "compact": (31, 22)}
KEYS = ascii_letters + digits


def encode(frame: Image.Image, indexed: Image.Image) -> list[str]:
    # Remove the background around the burrow and keep the dark interior intact.
    colors = tuple(frame.get_flattened_data())
    mask = Image.new("L", frame.size)
    mask.putdata([255 if max(color) >= 34 else 0 for color in colors])
    padded = ImageOps.expand(mask, border=2)
    closed = padded.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
    ImageDraw.floodfill(closed, (0, 0), 128)
    interior = closed.crop((2, 2, frame.width + 2, frame.height + 2)).get_flattened_data()
    indices = frame.quantize(palette=indexed, dither=Image.Dither.NONE).get_flattened_data()
    pixels = "".join(
        KEYS[index] if max(color) >= 34 else "." if area == 128 else "@"
        for color, index, area in zip(colors, indices, interior, strict=True)
    )
    return [pixels[y * frame.width : (y + 1) * frame.width] for y in range(frame.height)]


def build(source: Path) -> dict:
    frames = {size: {} for size in SIZES}
    for clip, crop in CLIPS.items():
        with Image.open(source / f"burrow-{clip}.gif") as gif:
            for size, dimensions in SIZES.items():
                frames[size][clip] = [
                    (
                        frame.info["duration"],
                        frame.convert("RGB").crop(crop).resize(dimensions, Image.Resampling.BOX),
                    )
                    for frame in ImageSequence.Iterator(gif)
                ]

    # Use one palette for both sizes and all clips so colors stay stable between frames.
    colors = [
        color
        for clips in frames.values()
        for sequence in clips.values()
        for _, frame in sequence
        for color in frame.get_flattened_data()
        if max(color) >= 34
    ]
    samples = Image.new("RGB", (len(colors), 1))
    samples.putdata(colors)
    indexed = samples.quantize(len(KEYS))
    rgb = indexed.getpalette()
    assert rgb is not None
    palette = {".": None, "@": "#151421"}
    palette.update(
        {
            key: "#{:02X}{:02X}{:02X}".format(*rgb[index : index + 3])
            for index, key in zip(range(0, len(KEYS) * 3, 3), KEYS, strict=True)
        }
    )
    result = {"palette": palette}
    for size, clips in frames.items():
        result[size] = encoded = {}
        for clip, sequence in clips.items():
            encoded[clip] = [(duration, encode(frame, indexed)) for duration, frame in sequence]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="directory with the five original GIFs")
    args = parser.parse_args()
    destination = Path(__file__).resolve().parents[1] / "src/burrow/assets/mascot.json.gz"
    destination.write_bytes(gzip.compress(json.dumps(build(args.source)).encode(), mtime=0))
