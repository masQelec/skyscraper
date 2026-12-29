#!/usr/bin/env python3
"""Convert Skyscraper cache to offline C13 editorial input."""

import argparse
import hashlib
import json
import re
import tempfile
from datetime import date
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 25_000_000

ARCADE = {
    "arcade", "mame", "fba", "neogeo",
    "atomiswave", "naomi", "naomi2",
}

TEXT = {
    "title": ("title", 256),
    "description": ("description", 4096),
    "developer": ("developer", 256),
    "publisher": ("publisher", 256),
    "tags": ("genre", 256),
}

LIMITS = {
    "cover": (600, 600),
    "screenshot": (640, 480),
    "logo": (600, 240),
}

MIME = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
}


def metadata(resources):
    result = {}

    for source, (target, maximum) in TEXT.items():
        value = resources.get(source, "").strip()

        value = value.replace("\r\n", "\n").replace("\r", "\n")

        if (
            value and len(value) <= maximum
            and all(
                c in "\n\t" or 32 <= ord(c) != 127
                for c in value
            )
        ):
            result[target] = value

    value = resources.get("releasedate", "").strip()

    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            date.fromisoformat(value)
            result["release_date"] = value
        except ValueError:
            pass

    value = resources.get("players", "").strip()

    if re.fullmatch(r"[1-9]\d{0,8}", value):
        result["players"] = int(value)
    else:
        match = re.fullmatch(
            r"([1-9]\d{0,2})[-–]([1-9]\d{0,2})",
            value
        )

        if match and int(match[1]) <= int(match[2]):
            result["players"] = f"{match[1]}-{match[2]}"

    try:
        rating = float(resources.get("rating", ""))

        if 0 <= rating <= 1:
            result["rating"] = rating
    except ValueError:
        pass

    return result


def optimize(path, role):
    if path.stat().st_size > 32 * 1024**2:
        raise ValueError("Oversized source image")

    raw = path.read_bytes()

    with Image.open(BytesIO(raw)) as opened:
        if getattr(opened, "n_frames", 1) != 1:
            raise ValueError("Animated image not allowed")

        original_format = opened.format
        orientation = opened.getexif().get(274, 1)
        original = ImageOps.exif_transpose(opened)
        original.load()

        alpha = (
            "A" in original.getbands()
            or "transparency" in original.info
        )

        image = original.convert(
            "RGBA" if alpha else "RGB"
        )

        original_size = image.size

        image.thumbnail(
            LIMITS[role],
            Image.Resampling.LANCZOS
        )

        buffer = BytesIO()

        image.save(
            buffer,
            format="WEBP",
            lossless=role != "cover",
            quality=85,
            method=6,
        )

        data = buffer.getvalue()
        mime = "image/webp"

        if (
            image.size == original_size
            and orientation == 1
            and original_format in MIME
            and len(raw) <= len(data)
        ):
            data = raw
            mime = MIME[original_format]

        with Image.open(BytesIO(data)) as check:
            check.load()

            if check.size != image.size:
                raise ValueError("Image dimensions changed")

            if alpha:
                if (
                    check.convert("RGBA")
                    .getchannel("A").tobytes()
                    != image.getchannel("A").tobytes()
                ):
                    raise ValueError("Transparency changed")

        if not 0 < len(data) <= 8 * 1024**2:
            raise ValueError("Invalid output image size")

        return data, mime


def read_xml(path, expected):
    raw = path.read_bytes()

    if len(raw) > 128 * 1024**2:
        raise ValueError("Oversized XML")

    if b"<!DOCTYPE" in raw.upper():
        raise ValueError("DTD not allowed")

    root = ET.fromstring(raw)

    if root.tag != expected:
        raise ValueError("Unexpected XML root")

    return root


def prepare(cache, rom_root, platform, output,
            gameplay_verified=False):

    cache = cache.resolve(strict=True)
    rom_root = rom_root.resolve(strict=True)

    if output.exists() or output.is_symlink():
        raise ValueError("Output must be new")

    resources = {}

    for row in read_xml(
        cache / "db.xml", "resources"
    ).iter("resource"):

        if row.get("source") != "screenscraper":
            continue

        identity = row.get("id", "")
        kind = row.get("type", "")

        if not re.fullmatch(r"[a-f0-9]{40}", identity):
            raise ValueError("Invalid cache identity")

        if kind not in (
            set(TEXT) | {
                "releasedate", "players", "rating",
                "cover", "screenshot", "wheel", "marquee"
            }
        ):
            continue

        record = resources.setdefault(identity, {})

        if kind in record:
            raise ValueError("Duplicate cache resource")

        record[kind] = row.text or ""

    games = {}
    skipped = []
    missing_dates = 0

    with tempfile.TemporaryDirectory(
        prefix=".skyscraper-editorial-",
        dir=output.parent
    ) as temporary:

        stage = Path(temporary) / "editorial"
        stage.mkdir(mode=0o700)

        media = stage / "media"
        media.mkdir(mode=0o700)

        for row in read_xml(
            cache / "quickid.xml", "quickids"
        ).iter("quickid"):

            path = Path(row.get("filepath", ""))
            identity = row.get("id", "")

            if not path.is_absolute():
                raise ValueError("Invalid ROM path")

            resolved = path.resolve(strict=True)
            relative = resolved.relative_to(rom_root)

            if not relative.parts or relative.parts[0] != platform:
                raise ValueError("Platform mismatch")

            key = "roms/" + relative.as_posix()

            if key in games:
                raise ValueError("Duplicate ROM path")

            info = resolved.stat()

            if not resolved.is_file():
                raise ValueError("Invalid ROM file")

            timestamp = int(row.get("timestamp", "-1"))

            if info.st_mtime_ns // 1_000_000 != timestamp:
                skipped.append({
                    "path": key,
                    "reason": "STALE_QUICKID"
                })
                continue

            record = resources.get(identity)

            if not record:
                skipped.append({
                    "path": key,
                    "reason": "NO_RESOURCES"
                })
                continue

            fields = metadata(record)

            if (
                record.get("releasedate")
                and "release_date" not in fields
            ):
                missing_dates += 1

            images = {}

            selections = {
                "cover": ["cover"],
                "logo": (
                    ["wheel", "marquee"]
                    if platform in ARCADE
                    else ["wheel"]
                ),
            }

            if gameplay_verified:
                selections["screenshot"] = ["screenshot"]

            for role, candidates in selections.items():
                for kind in candidates:
                    value = record.get(kind, "").strip()

                    if not value:
                        continue

                    source = (cache / value).resolve()

                    if not source.is_relative_to(cache):
                        raise ValueError("Unsafe image path")

                    if not source.is_file():
                        continue

                    data, mime = optimize(source, role)
                    sha = hashlib.sha256(data).hexdigest()

                    target = media / sha

                    if target.exists():
                        if target.read_bytes() != data:
                            raise ValueError("Digest collision")
                    else:
                        target.write_bytes(data)

                    images[role] = {
                        "bytes": len(data),
                        "sha256": sha,
                        "type": mime,
                    }

                    break

            if fields or images:
                games[key] = {
                    "metadata": fields,
                    "images": images,
                }

        if not games:
            raise ValueError("No valid editorial records")

        index = {
            "schema": "retrobat-editorial/1",
            "games": games,
        }

        report = {
            "games": len(games),
            "objects": len(list(media.iterdir())),
            "media_bytes": sum(
                p.stat().st_size for p in media.iterdir()
            ),
            "incomplete_dates": missing_dates,
            "gameplay_verified": gameplay_verified,
            "skipped": skipped,
            "published": False,
        }

        for name, value in (
            ("index.json", index),
            ("report.json", report)
        ):
            (stage / name).write_text(
                json.dumps(
                    value, ensure_ascii=False,
                    sort_keys=True, indent=2
                ) + "\n",
                encoding="utf-8"
            )

        if output.exists():
            raise ValueError("Output appeared")

        stage.rename(output)

    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--rom-root", type=Path, required=True)
    parser.add_argument("--platform", required=True)
    parser.add_argument("--output", type=Path, required=True)

    parser.add_argument(
        "--gameplay-verified",
        action="store_true",
        help="Include only previously verified gameplay captures"
    )

    args = parser.parse_args()

    print(json.dumps(
        prepare(
            args.cache, args.rom_root,
            args.platform, args.output,
            args.gameplay_verified
        ),
        ensure_ascii=False, indent=2
    ))
