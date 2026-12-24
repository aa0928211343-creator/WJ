#!/usr/bin/env python3
"""Read-only checks for local video ad deliverables. Requires ffmpeg and ffprobe."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess


def run(command):
    result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode or result.stderr.strip():
        raise ValueError(result.stderr.strip()[-1200:] or f"{command[0]} exited {result.returncode}")
    return result.stdout


def check(path, args):
    errors = []
    report = {"file": str(path), "limit_exclusive": args.limit_bytes, "decode_ok": False,
              "errors": errors}
    try:
        if not path.is_file():
            raise ValueError("Local file missing")
        path = path.resolve(strict=True)
        size = path.stat().st_size
        report["bytes"] = size
        if size >= args.limit_bytes:
            errors.append("File must be strictly below the byte limit")
        data = json.loads(run([args.ffprobe, "-v", "error", "-show_streams",
                               "-show_format", "-of", "json", path]))
        report["duration_s"] = data.get("format", {}).get("duration")
        streams = [s for s in data.get("streams", []) if s["codec_type"] in ("video", "audio")
                   and not s.get("disposition", {}).get("attached_pic")]
        fields = ("index", "codec_type", "codec_name", "width", "height", "avg_frame_rate",
                  "start_time", "duration", "nb_frames", "channels", "sample_rate", "bit_rate")
        report["streams"] = [{key: s[key] for key in fields if key in s} for s in streams]
        if not any(s["codec_type"] == "video" for s in streams):
            raise ValueError("No video stream")
        if not args.allow_silent and not any(s["codec_type"] == "audio" for s in streams):
            errors.append("No audio stream")
        mapping = [v for s in streams for v in ("-map", "0:" + str(s["index"]))]
        run([args.ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", path, *mapping,
             "-abort_on", "empty_output_stream", "-f", "null", "-"])
        report["decode_ok"] = True
    except (OSError, KeyError, ValueError) as exc:
        errors.append(str(exc))
    report["ok"] = not errors
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--limit-bytes", type=int, default=45_000_000)
    parser.add_argument("--allow-silent", action="store_true", help="Audio stream optional")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe")
    args = parser.parse_args()
    if args.limit_bytes <= 0:
        parser.error("limit must be positive")
    if not args.ffprobe:
        ff = Path(shutil.which(args.ffmpeg) or args.ffmpeg)
        near = ff.with_name("ffprobe" + ff.suffix)
        args.ffprobe = str(near.resolve()) if near.is_file() else "ffprobe"
    reports = [check(path, args) for path in args.files]
    print(json.dumps(reports, indent=2))
    return 0 if all(r["ok"] for r in reports) else 1


if __name__ == "__main__":
    raise SystemExit(main())
