"""The results story as one web page that plays itself.

`build` turns `raptor.api.insight.playback` scenes into a single HTML file
with nothing to download: it opens from an e-mail or a shared folder, on a
machine without RAPTOR Studio. The charts are the ones every other export
draws (`charts_svg.render`), grouped so the page's script can uncover them.

The page is finished before the script runs. Without scripts, on paper, or
when the reader's system asks for reduced motion, every scene is simply its
chart and its words.
"""
from __future__ import annotations

import html
from collections.abc import Sequence
from typing import Any

from raptor.api.insight.playback import Scene, motion
from raptor.core.atomic_io import atomic_write_text
from raptor.render.charts_svg import render

_CSS = """
:root{--ink:#132238;--muted:#5d7080;--line:#d7e0e8;--accent:#1371bb;--paper:#f4f7fa}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);
 font:16px/1.5 system-ui,"Segoe UI","Noto Sans",sans-serif}
main{max-width:1040px;margin:0 auto;padding:24px 20px 40px}
header h1{font-size:20px;line-height:1.3;margin:0}
header p{margin:2px 0 16px;color:var(--muted);font-size:14px}
.scene{background:#fff;border:1px solid var(--line);border-radius:10px;
 padding:20px 24px;margin:0 0 20px;break-inside:avoid}
.scene h2{font-size:24px;line-height:1.25;margin:0 0 6px;text-wrap:balance}
.scene .say{margin:0 0 12px;max-width:68ch;font-size:17px}
.scene svg{display:block;width:100%;height:auto}
nav{display:none}
.js .scene{display:none;min-height:0;margin:0}
.js .scene.on{display:block}
.js nav{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:14px 0 0}
nav button{font:inherit;font-size:15px;min-height:40px;padding:6px 16px;
 border:1px solid var(--line);border-radius:8px;background:#fff;color:var(--ink);
 cursor:pointer}
nav button.main{background:var(--accent);border-color:var(--accent);color:#fff;
 min-width:88px}
nav button:disabled{opacity:.45;cursor:default}
nav button:focus-visible{outline:3px solid #8fc1ea;outline-offset:2px}
#where{color:var(--muted);font-size:14px;font-variant-numeric:tabular-nums}
#bar{flex:1 1 120px;height:4px;background:var(--line);border-radius:2px;overflow:hidden}
#bar i{display:block;height:100%;width:0;background:var(--accent)}
footer{color:var(--muted);font-size:13px;margin-top:18px}
@media print{nav{display:none!important}.js .scene{display:block!important;margin:0 0 16px}
 body{background:#fff}}
"""

_JS = """
(function(){
'use strict';
var root=document.documentElement,scenes=[].slice.call(document.querySelectorAll('.scene'));
if(!scenes.length)return;
root.classList.add('js');
var still=window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches;
var at=0,t=0,last=0,playing=false,
 play=document.getElementById('play'),back=document.getElementById('back'),
 next=document.getElementById('next'),where=document.getElementById('where'),
 bar=document.querySelector('#bar i');
function ease(v){return 1-Math.pow(1-v,3)}
function draw(scene,f){
 var steps=scene.querySelectorAll('.step'),n=steps.length,i,g,e;
 for(i=0;i<n;i++){
  g=Math.max(0,Math.min(1,f*n-i));e=ease(g);
  steps[i].style.opacity=g>0?Math.min(1,.25+e):0;
  steps[i].style.transform=g>=1?'':steps[i].classList.contains('grow')?
   'translateX('+(-24*(1-e))+'px)':'translateY('+(-60*(1-e))+'px)';
 }
 var clip=scene.querySelector('.sweep');
 if(clip)clip.setAttribute('width',+clip.dataset.left+f*clip.dataset.width);
}
function lengths(){var s=scenes[at];return[+s.dataset.draw,+s.dataset.hold]}
function paint(){
 var l=lengths();draw(scenes[at],l[0]>0&&!still?Math.min(1,t/l[0]):1);
 bar.style.width=(100*Math.min(1,t/(l[0]+l[1])))+'%';
}
function label(){
 play.textContent=playing?'Pause':(at===scenes.length-1&&t>=sum()?'Replay':'Play');
 back.disabled=at===0;next.disabled=at===scenes.length-1;
 where.textContent=(at+1)+' of '+scenes.length;
}
function sum(){var l=lengths();return l[0]+l[1]}
function show(i,start){
 draw(scenes[at],1);scenes[at].classList.remove('on');at=i;t=start;
 scenes[at].classList.add('on');paint();label();
}
function tick(now){
 if(!playing)return;
 t+=Math.min(.1,(now-last)/1000);last=now;
 if(t>=sum()){
  if(at<scenes.length-1)show(at+1,0);
  else{playing=false;t=sum();label()}
 }
 paint();if(playing)requestAnimationFrame(tick);
}
function setPlaying(on){
 if(on&&at===scenes.length-1&&t>=sum())show(0,0);
 playing=on;label();
 if(on){last=performance.now();requestAnimationFrame(tick)}
}
function go(d){
 var to=at+d;if(to<0||to>=scenes.length)return;
 show(to,playing?0:1e9);
}
play.onclick=function(){setPlaying(!playing)};
back.onclick=function(){go(-1)};next.onclick=function(){go(1)};
document.addEventListener('keydown',function(e){
 if(e.key==='ArrowRight')go(1);else if(e.key==='ArrowLeft')go(-1);
 else if(e.key===' '&&e.target.tagName!=='BUTTON'){e.preventDefault();setPlaying(!playing)}
});
window.addEventListener('beforeprint',function(){scenes.forEach(function(s){draw(s,1)})});
scenes[0].classList.add('on');
if(still){t=1e9;paint();label()}else{paint();setPlaying(true)}
})();
"""


def _words(text: str) -> str:
    """Escaped, with each figure kept on one line with its % sign."""
    return html.escape(text).replace(" %", "\u00a0%")


def _provenance(story: Any) -> str:
    prov = story.provenance or {}
    parts = [f"{int(prov.get('runs') or 0):,} runs"]
    if prov.get("requested_runs"):
        parts[0] += f" of {int(prov['requested_runs']):,} asked for"
    if prov.get("each_design"):
        parts[0] += " of each design"
    if prov.get("run_length"):
        parts.append(f"{float(prov['run_length']):,.4g} {prov.get('units') or ''}".strip()
                     + " each" if float(prov["run_length"]) < 1000 else
                     f"{float(prov['run_length']):,.0f} {prov.get('units') or ''}".strip()
                     + " each")
    if prov.get("model_hash"):
        parts.append(f"model {str(prov['model_hash'])[:8]}")
    return " · ".join(parts)


def build(story: Any, scenes: Sequence[Scene], *, title: str = "") -> str:
    """One self-contained HTML page playing `scenes`; `title` names the model."""
    if not scenes:
        raise ValueError("there is no result to play: run the model first")
    name = title or str((story.provenance or {}).get("model_name") or "") or "Results"
    body = []
    for i, scene in enumerate(scenes):
        svg = render(scene.chart, width=960, height=440, id_prefix=f"s{i}-",
                     animated=bool(motion(scene.chart)))
        body.append(
            f"<section class='scene' data-draw='{scene.draw_seconds:g}' "
            f"data-hold='{scene.hold_seconds:.1f}'>"
            f"<h2>{html.escape(scene.title)}</h2>"
            f"<p class='say'>{_words(scene.say)}</p>{svg}</section>")
    return (
        "<!DOCTYPE html>\n<html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(name)}: results story</title><style>{_CSS}</style>"
        f"</head><body><main><header><h1>{html.escape(name)}</h1>"
        f"<p>{html.escape(_provenance(story))}</p></header>"
        + "".join(body) +
        "<nav aria-label='Story controls'>"
        "<button id='back' type='button'>Back</button>"
        "<button id='play' type='button' class='main'>Play</button>"
        "<button id='next' type='button'>Next</button>"
        "<span id='where' aria-live='polite'></span><span id='bar'><i></i></span></nav>"
        "<footer>Made with RAPTOR Studio. These are simulated results: they are as "
        "good as the model behind them.</footer>"
        f"</main><script>{_JS}</script></body></html>\n")


def write(story: Any, scenes: Sequence[Scene], path: str | Any, *,
          title: str = "") -> str:
    """Write the page and return its path as text."""
    text = build(story, scenes, title=title)
    atomic_write_text(path, text)
    return str(path)
