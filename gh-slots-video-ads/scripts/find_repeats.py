#!/usr/bin/env python3
"""Find plausible repeats of a known sound in the same or a second local short clip. Read-only."""
import argparse
import json
import math
import subprocess
from pathlib import Path

import numpy as np

RATE = 12000
MAX_SECONDS = 180


def decode(path, exe):
    # Keep channel differences. The scan works on decoded time, starting at sample 0.
    proc = subprocess.run([exe, "-nostdin", "-v", "error", "-xerror", "-i", str(path),
                           "-map", "0:a:0", "-t", str(MAX_SECONDS + 1), "-ar", str(RATE),
                           "-ac", "2", "-f", "f32le", "-"], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    if proc.returncode:
        raise ValueError(proc.stderr.decode("utf-8", "replace").strip())
    x = np.frombuffer(proc.stdout, dtype="<f4").reshape(-1, 2)
    if not len(x) or not np.isfinite(x).all():
        raise ValueError("没有有效的音频采样")
    if len(x) > MAX_SECONDS * RATE:
        raise ValueError(f"适用于不超过 {MAX_SECONDS} 秒的短片，请对已有分段分别检查")
    return x


def filtered(x, low, high):
    """Taper the spectral window. Preserve timing on the decoded sample grid."""
    n = len(x)
    size = 1 << (n + RATE // 4 - 1).bit_length()
    f = np.fft.rfftfreq(size, 1 / RATE)
    slope = max(10, min(100, (high - low) / 4))
    w = np.minimum(np.clip((f - low) / slope + 1, 0, 1),
                   np.clip((high - f) / slope + 1, 0, 1))
    y = np.fft.irfft(np.fft.rfft(x, size) * w, size)[:n]
    return y - y.mean()


def score(x, a, b, low, high, target=None):
    """Energy-normalized correlation at every valid start in the search track."""
    length = b - a
    source = filtered(x, low, high)
    ref = source[a:b] - source[a:b].mean()
    y = source if target is None else filtered(target, low, high)
    n = len(y)
    size = 1 << (n - 1).bit_length()
    norm = np.linalg.norm(ref)
    if norm < 1e-6 * math.sqrt(length):
        return None
    corr = np.fft.irfft(np.fft.rfft(y, size) * np.fft.rfft(ref, size).conj(), size)
    acc = np.r_[0., np.cumsum(y * y)]
    sums = np.r_[0., np.cumsum(y)]
    energy = acc[length:] - acc[:-length] - (sums[length:] - sums[:-length]) ** 2 / length
    denom = norm * np.sqrt(np.maximum(energy, length * 1e-12))
    return np.clip(corr[:n - length + 1] / denom, -1., 1.)


def scan(x, a, b, band, gap, minimum, limit, target=None):
    if target is not None and len(target) < b - a:
        raise ValueError("待查音轨短于所选参考片段")
    mid = (x[:, 0] + x[:, 1]) * .5
    side = (x[:, 0] - x[:, 1]) * .5
    tracks = {}
    for key, channel in (("mid", mid), ("side", side)):
        other = None
        if target is not None:
            sign = 1 if key == "mid" else -1
            other = (target[:, 0] + sign * target[:, 1]) * .5
        r = score(channel, a, b, *band, target=other)
        if r is not None:
            tracks[key] = r
    if not tracks:
        raise ValueError("选段在目标频带中近乎静音，请重选可听片段")
    best = np.maximum.reduce([np.abs(q) for q in tracks.values()])
    if target is None:
        best[max(0, a - gap):a + gap + 1] = 0
    hits = []
    for _ in range(limit):
        i = int(best.argmax())
        if best[i] < minimum:
            break
        hits.append({"start": round(i / RATE, 5), "end": round((i + b - a) / RATE, 5),
                     "offset": round((i - a) / RATE, 5),
                     "correlation": {k: round(float(v[i]), 4) for k, v in tracks.items()}})
        best[max(0, i - gap):i + gap + 1] = 0
    return hits


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument("--search-in", type=Path, help="在另一条成片里搜索，也检查相同时间位置")
    p.add_argument("--start", type=float, required=True, help="目标声音起点，秒")
    p.add_argument("--end", type=float, required=True, help="目标声音终点，秒")
    p.add_argument("--band", type=float, nargs=2, default=(60., 5500.), metavar=("LOW", "HIGH"))
    p.add_argument("--min-score", type=float, default=.30)
    p.add_argument("--gap", type=float, help="相邻候选最小间隔，秒，默认选段的一半")
    p.add_argument("--limit", type=int, default=8)
    p.add_argument("--ffmpeg", default="ffmpeg")
    opts = p.parse_args()
    if not 0 <= opts.start < opts.end <= MAX_SECONDS or opts.end - opts.start < .04:
        p.error("请输入有效秒数，选段至少 40 毫秒")
    if not 0 <= opts.band[0] < opts.band[1] <= RATE / 2:
        p.error("分析频带应在 0 到 6000 Hz 之间且下界小于上界")
    if not 0 < opts.min_score <= 1 or not 1 <= opts.limit <= 100:
        p.error("相似度须大于 0 且不超过 1，候选数量为 1 到 100")
    if opts.gap is not None and not 0 < opts.gap <= MAX_SECONDS:
        p.error("请输入有效的正间隔")
    try:
        src = opts.file.resolve(strict=True)
        if not src.is_file():
            raise ValueError("请指定本地文件")
        dest = opts.search_in.resolve(strict=True) if opts.search_in else src
        if not dest.is_file():
            raise ValueError("请指定本地搜索对象")
        x = decode(src, opts.ffmpeg)
        a, b = (round(v * RATE) for v in (opts.start, opts.end))
        if b > len(x):
            raise ValueError("目标片段超出音轨")
        gap = max(1, round(opts.gap * RATE) if opts.gap else (b - a) // 2)
        other = None if dest.samefile(src) else decode(dest, opts.ffmpeg)
        hits = scan(x, a, b, opts.band, gap, opts.min_score, opts.limit, other)
        print(json.dumps({"source": src.name, "search_in": dest.name, "origin": "first decoded audio sample",
                          "reference_seconds": [a / RATE, b / RATE], "band_hz": opts.band,
                          "candidates": hits, "review_by_ear": True}, indent=2, ensure_ascii=False))
    except (OSError, ValueError) as e:
        p.error(str(e))


if __name__ == "__main__":
    main()
