#!/usr/bin/env python3
"""生成同时间轴双视频对照页，离线打开并保留文件相对位置。"""
import argparse
import math
import os
from fractions import Fraction
from html import escape
from pathlib import Path
from string import Template
from urllib.parse import quote


def rate(value):
    try:
        fps = float(Fraction(value))
        if 0 < fps < math.inf:
            return fps
    except (ValueError, OverflowError, ZeroDivisionError):
        pass
    raise argparse.ArgumentTypeError("帧率应为正数或分数，例如 30 或 30000/1001")


def cue(value):
    seconds, _, label = value.partition("|")
    try:
        t = float(seconds)
        if 0 <= t < math.inf and label.strip():
            return t, label.strip()
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("请使用「非负秒数|说明」格式")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base", type=Path, metavar="BASE", help="参考或已验收视频")
    p.add_argument("candidate", type=Path, metavar="CANDIDATE", help="候选视频")
    p.add_argument("out", type=Path, metavar="OUT.html", help="保存对照页")
    p.add_argument("--fps", type=rate, default=30, help="逐帧步长依据，默认 30")
    p.add_argument("--cue", type=cue, action="append", default=[], help="秒数|说明，可重复")
    p.add_argument("--force", action="store_true", help="覆盖已有对照页")
    a = p.parse_args()
    if a.out.suffix.lower() not in {".html", ".htm"}:
        p.error("输出应为 .html 或 .htm 文件")
    try:
        urls = []
        for src in (a.base, a.candidate):
            if not src.is_file():
                p.error(f"找不到视频文件 {src}")
            if a.out.exists() and a.out.samefile(src):
                p.error("不可覆盖输入视频")
            relative = Path(os.path.relpath(src, a.out.parent)).as_posix()
            urls.append(quote(relative, safe="/"))
        marks = "".join(
            f'<button data-time="{t}"><b>{t:g}s</b> {escape(label)}</button>'
            for t, label in sorted(a.cue, key=lambda item: item[0])
        )
        page = PAGE.substitute(base=urls[0], candidate=urls[1], fps=a.fps, cues=marks)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        with a.out.open("w" if a.force else "x", encoding="utf-8") as stream:
            stream.write(page)
    except FileExistsError:
        p.error("输出已存在。确认覆盖时加 --force")
    except ValueError:
        p.error("无法建立相对路径，请将视频与页面放在同一卷上")
    except OSError as exc:
        p.error(str(exc))


PAGE = Template("""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>视频对照验收</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#10141b;color:#edf2fb;font:15px/1.55 system-ui,sans-serif}
main{max-width:1460px;margin:auto;padding:14px 3vw}.pair{display:grid;grid-template-columns:1fr 1fr;gap:12px}
h2{margin:0 0 7px;font-size:16px;font-weight:600}section{min-width:0}small,p{font-size:13px;color:#aebbd1}
video{display:block;width:100%;height:clamp(170px,calc(100vh - 250px),76vh);background:#090b10;object-fit:contain;border-radius:8px}
fieldset{margin:12px 0 0;border:0;padding:0;min-width:0}.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
input,button,select{font:inherit;accent-color:#7ddacf}button,select,#sec{background:#222d40;color:inherit;border:1px solid #37455b;border-radius:7px;padding:6px 10px}
button,select,input[type=range]{cursor:pointer}button:hover:enabled{border-color:#7ddacf}button:disabled{opacity:.55;cursor:default}
#toggle{background:#7ddacf;color:#0b2e32;min-width:76px;font-weight:bold}#bar{margin:0;flex:1;min-width:100px}
#sec{width:92px}output{font-variant-numeric:tabular-nums;font-size:14px;white-space:nowrap}.row+.row{margin-top:10px}
b{color:#7ddacf;font-weight:600}#marks button{overflow-wrap:anywhere;max-width:100%;text-align:left}p{margin:10px 0 0}
</style>
<main>
<div class="pair">
<section><h2>参考 / 已验收版 <small>静音</small></h2><video muted playsinline preload="auto" src="$base"></video></section>
<section><h2>候选版 <small>有声</small></h2><video playsinline preload="auto" src="$candidate"></video></section>
</div>
<fieldset id="controls" disabled>
<div class="row"><input aria-label="进度" id="bar" type="range" min="0" value="0" step="any"><output id="clock"></output></div>
<div class="row">
<button id="toggle">播放</button><button id="prev">← 前一帧</button><button id="next">后一帧 →</button>
<select id="speed" aria-label="播放速度"><option value=".25">0.25×</option><option value=".5">0.5×</option><option value="1" selected>1×</option><option value="1.5">1.5×</option><option value="2">2×</option></select>
<label><input id="sec" type="number" min="0" step="any" placeholder="时间" aria-label="跳转秒数"> 秒</label><button id="go">跳转</button>
</div><div class="row" id="marks">$cues</div>
</fieldset>
<p role="status" id="notice">正在读取视频…</p>
<p>空格播放或暂停，← / → 逐帧，Home 回到开头。逐帧仅适用于同帧率的恒定帧率视频，帧号从 0 起。浏览器仅能近似定位。</p>
</main>
<script>
'use strict';
const [a,b]=document.querySelectorAll('video'), el=id=>document.getElementById(id);
const fps=$fps, bar=el('bar'), controls=el('controls'), note=el('notice'), toggle=el('toggle');
let end=0, run=false, job=0, token=0, info='';
a.muted=true;
function show(){
  const t=Math.min(b.currentTime,end);
  bar.value=t;
  el('clock').textContent=t.toFixed(3)+' / '+end.toFixed(3)+' 秒  ·  帧 '+Math.floor(t*fps+1e-6);
}
function stop(t=b.currentTime){
  run=false; token++; cancelAnimationFrame(job); a.pause(); b.pause(); toggle.textContent='播放';
  // Avoid showing the next frame of the longer clip at the common endpoint.
  t=Math.max(0,Math.min(t,end-.0001));
  if(b.currentTime!==t)b.currentTime=t;
  if(a.currentTime!==t)a.currentTime=t;
  show();
}
function tick(){
  if(!run)return;
  if(a.ended||b.ended||b.currentTime>=end)return stop(end);
  const drift=a.currentTime-b.currentTime;
  if(!a.seeking && Math.abs(drift)>Math.max(.04,1/fps))a.currentTime=b.currentTime;
  show(); job=requestAnimationFrame(tick);
}
function play(){
  if(run)return stop();
  stop(b.currentTime>=end-.001?0:b.currentTime);
  const id=token;
  run=true; toggle.textContent='暂停'; note.textContent=info;
  Promise.all([a.play(),b.play()]).catch(()=>{
    if(token===id){stop();note.textContent='播放失败，请检查视频路径及浏览器的解码支持。'}
  });
  tick();
}
function step(delta){
  const i=Math.floor(b.currentTime*fps+1e-6)+delta;
  stop(i<=0?0:(i+.01)/fps);
}
function ready(){
  if(a.error||b.error){token++;a.pause();b.pause();run=false;controls.disabled=true;note.textContent='视频加载失败，请检查相对路径及编码格式。';return;}
  if(![a,b].every(v=>Number.isFinite(v.duration)&&v.duration>0))return;
  end=Math.min(a.duration,b.duration);bar.max=end;el('sec').max=end;controls.disabled=false;
  for(const btn of document.querySelectorAll('[data-time]')){
    btn.disabled=+btn.dataset.time>end;btn.onclick=()=>stop(+btn.dataset.time);
  }
  info='逐帧步长按 '+Number(fps.toFixed(3))+' fps 计算。';
  if(Math.abs(a.duration-b.duration)>.001)info+=' 视频时长不同，仅对照共同区间。';
  note.textContent=info;show();
}
for(const v of [a,b]){v.onloadedmetadata=ready;v.onerror=ready;v.onended=()=>{if(run)stop(end)}}
toggle.onclick=play; el('prev').onclick=()=>step(-1); el('next').onclick=()=>step(1);
bar.oninput=()=>stop(+bar.value);
el('speed').onchange=e=>{a.playbackRate=b.playbackRate=+e.target.value};
el('go').onclick=()=>{const t=el('sec').valueAsNumber;if(Number.isFinite(t))stop(t)};
document.onkeydown=e=>{
  if(controls.disabled||e.ctrlKey||e.metaKey||e.altKey)return;
  if(e.target===el('sec')){if(e.key==='Enter')el('go').click();return}
  if(e.target.tagName==='SELECT')return;
  if(e.key===' '){e.preventDefault();if(!e.repeat)play()}
  else if(e.key==='ArrowLeft'||e.key==='ArrowRight')step(e.key==='ArrowRight'?1:-1);
  else if(e.key==='Home')stop(0);else return;
  e.preventDefault();
};
ready();
</script></html>
""")


if __name__ == "__main__":
    main()
