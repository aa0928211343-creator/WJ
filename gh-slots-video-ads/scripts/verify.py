#!/usr/bin/env python3
"""Read-only comparison of video specs, timestamped RGB regions and first audio payload."""
import argparse
import json
import shutil
import subprocess
from pathlib import Path


def run(exe, *args):
    proc = subprocess.run([str(exe), "-v", "error", *map(str, args)],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode:
        raise ValueError(proc.stderr.decode("utf-8", errors="replace").strip() or
                         f"{exe} returned {proc.returncode}")
    return proc.stdout.decode("utf-8", errors="replace").strip()


def numbers(value):
    try:
        values = tuple(int(t) for t in value.split(","))
        if min(values) >= 0:
            return values
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("请输入逗号分隔的非负整数")


def probe(tool, video):
    obj = json.loads(run(tool, "-show_streams", "-show_format", "-of", "json", video))
    streams = obj.get("streams", [])
    pictures = [s for s in streams if s.get("codec_type") == "video"
                and not s.get("disposition", {}).get("attached_pic")]
    if not pictures:
        raise ValueError(f"找不到视频轨 {video}")
    s = pictures[0]
    info = {k: s[k] for k in (
        "index", "codec_name", "width", "height", "pix_fmt", "sample_aspect_ratio",
        "r_frame_rate", "avg_frame_rate", "time_base", "start_time", "duration",
        "nb_frames", "color_range", "color_space", "color_transfer", "color_primaries"
    ) if k in s}
    info["rotation"] = next((d["rotation"] for d in s.get("side_data_list", [])
                             if "rotation" in d), s.get("tags", {}).get("rotate", 0))
    info["container_duration"] = obj.get("format", {}).get("duration")
    info["audio"] = [{k: a.get(k) for k in ("index", "codec_name", "sample_rate",
                       "channels", "start_time", "duration")}
                     for a in streams if a.get("codec_type") == "audio"]
    return info


def hashes(ff, video, index, rect):
    x, y, w, h = rect
    # Converting before cropping avoids silently shifting odd chroma coordinates.
    raw = run(ff, "-nostdin", "-xerror", "-noautorotate", "-i", video, "-map",
              f"0:{index}", "-vf", f"format=rgb24,crop={w}:{h}:{x}:{y}",
              "-fps_mode", "passthrough", "-enc_time_base", "1:1000000",
              "-c:v", "rawvideo", "-f", "framehash", "-hash", "sha256", "-")
    result = []
    for line in raw.splitlines():
        if not line or line.startswith("#"):
            continue
        fields = [f.strip() for f in line.split(",")]
        if len(fields) < 6 or int(fields[4]) != w*h*3:
            raise ValueError("解码结果尺寸或格式异常")
        result.append((int(fields[2]), fields[5]))
    if not result:
        raise ValueError(f"没有可核对的视频帧 {video}")
    return result


def compare(args, paths, specs, rect):
    if len(rect) != 4 or min(rect[2:]) < 1:
        raise ValueError("矩形应为 x,y,w,h，宽高必须为正")
    x, y, w, h = rect
    if len({(s["width"], s["height"]) for s in specs}) > 1:
        raise ValueError("先对齐两个视频的尺寸或仅查看元数据")
    if x+w > specs[0]["width"] or y+h > specs[0]["height"]:
        raise ValueError("核验区域超出画面")
    a, b = [hashes(args.ffmpeg, p, s["index"], rect) for p, s in zip(paths, specs)]
    n = min(len(a), len(b))
    chosen = sorted(set(args.frames)) if args.frames else range(n)
    if chosen[-1] >= n:
        raise ValueError(f"帧号超出共同区间 0–{n-1}")
    changed = [i for i in chosen if a[i][1] != b[i][1]]
    shifted = [i for i in chosen if a[i][0] != b[i][0]]
    return dict(roi=rect, decoded_frames=[len(a), len(b)], unmatched_count=abs(len(a)-len(b)),
                checked=len(chosen), selection=list(chosen) if args.frames else "common_indices",
                pts_differences=len(shifted), first_pts_differences=shifted[:20],
                rgb_differences=len(changed), first_rgb_differences=changed[:20])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base", type=Path)
    p.add_argument("candidate", type=Path)
    p.add_argument("--roi", type=numbers, metavar="X,Y,W,H", action="append", default=[])
    p.add_argument("--frames", type=numbers, metavar="N,N,...", help="0 起算的抽查帧号，配合 --roi")
    p.add_argument("--audio", action="store_true", help="对比第一条音轨压缩载荷")
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--ffprobe")
    args = p.parse_args()
    if args.frames and not args.roi:
        p.error("--frames 需要 --roi")
    try:
        paths = [t.resolve(strict=True) for t in (args.base, args.candidate)]
        if not all(t.is_file() for t in paths):
            raise ValueError("请提供两个本地文件")
        if not args.ffprobe:
            ff = Path(shutil.which(args.ffmpeg) or args.ffmpeg)
            near = ff.with_name("ffprobe" + ff.suffix)
            args.ffprobe = str(near.resolve()) if near.is_file() else "ffprobe"
        specs = [probe(args.ffprobe, v) for v in paths]
        out = dict(base=specs[0], candidate=specs[1])
        if args.audio:
            audio = [run(args.ffmpeg, "-nostdin", "-xerror", "-i", v, "-map", "0:a:0",
                         "-c:a", "copy", "-f", "hash", "-hash", "sha256", "-")
                     if s["audio"] else None for v, s in zip(paths, specs)]
            out["audio_payload"] = dict(sha256=audio, equal=None if not all(audio)
                                        else audio[0] == audio[1])
        if args.roi:
            out["regions"] = [compare(args, paths, specs, r) for r in args.roi]
        print(json.dumps(out, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, IndexError) as e:
        p.error(str(e))


if __name__ == "__main__":
    main()

