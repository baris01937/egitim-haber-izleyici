"""Senaryodan 9:16 HyperFrames videosu üretir (Matematikle Barış tasarımı).

make_video(senaryo, kaynak, tarih, workdir) -> mp4 yolu
senaryo: {"baslik", "kanca", "maddeler": [{"ekran","metin"}], "kapanis"}
"""
from __future__ import annotations

import html
import json
import shutil
import subprocess
from pathlib import Path

import tts

ROOT = Path(__file__).resolve().parent
HF = "hyperframes@0.10.21"
W, H = 1080, 1920
TAIL = 0.8  # seslendirme bittikten sonra son karenin bekleme süresi

KAYNAK_SITE = {
    "MEB": "meb.gov.tr", "ÖDSGM": "odsgm.meb.gov.tr", "ÖSYM": "osym.gov.tr",
    "YÖK": "yok.gov.tr", "Resmî Gazete": "resmigazete.gov.tr",
}


ETIKET = {
    "MEB": "MEB DUYURUSU", "ÖDSGM": "MEB · ÖDSGM", "ÖSYM": "ÖSYM DUYURUSU",
    "YÖK": "YÖK DUYURUSU", "Resmî Gazete": "RESMÎ GAZETE",
}


def e(s: str) -> str:
    return html.escape(s, quote=True)


def caption_groups(segments: list[dict], max_words: int = 4, max_chars: int = 21) -> list[dict]:
    groups = []
    for seg in segments:
        cur: list[dict] = []
        for w in seg["words"]:
            text = " ".join(x["text"] for x in cur + [w])
            if cur and (len(cur) >= max_words or len(text) > max_chars):
                groups.append(cur)
                cur = []
            cur.append(w)
        if cur:
            groups.append(cur)
    out = []
    for i, g in enumerate(groups):
        start = max(0.1, g[0]["start"] - 0.05)
        end = g[-1]["end"] + 0.1
        if i + 1 < len(groups):  # bir sonraki grup başlamadan kapansın
            end = min(end, max(start + 0.2, groups[i + 1][0]["start"] - 0.05))
        out.append({"text": " ".join(w["text"] for w in g), "start": round(start, 3), "end": round(end, 3)})
    return out


def title_size(t: str) -> int:
    n = len(t)
    return 88 if n <= 18 else 76 if n <= 30 else 66 if n <= 42 else 58


def build_html(s: dict, kaynak: str, tarih: str, narr: dict) -> str:
    total = round(narr["duration"] + TAIL, 2)
    segs = narr["segments"]
    maddeler = s["maddeler"][:4]
    n = len(maddeler)
    card_h, gap = (92, 14) if n >= 4 else (112, 20)
    top0 = 690
    bullet_font = 32 if n >= 4 else 36

    bullets = []
    for i, m in enumerate(maddeler):
        st = round(segs[i + 1]["start"], 3)
        top = top0 + i * (card_h + gap)
        bullets.append(f'''
      <div id="b{i}" class="clip bullet" data-start="{st}" data-duration="{round(total - st, 3)}" data-track-index="2"
           style="top:{top}px;height:{card_h}px">
        <div class="card" id="b{i}-card"><span class="num">{i + 1}</span><span class="btxt" style="font-size:{bullet_font}px">{e(m["ekran"])}</span></div>
      </div>''')

    caps = []
    for i, c in enumerate(caption_groups(segs)):
        caps.append(f'''
      <div id="c{i}" class="clip cap" data-start="{c["start"]}" data-duration="{round(c["end"] - c["start"], 3)}" data-track-index="4"><span id="c{i}-t">{e(c["text"])}</span></div>''')

    end_start = round(segs[-1]["start"], 3)
    site = KAYNAK_SITE.get(kaynak, "")
    cap_ids = json.dumps([f"c{i}" for i in range(len(caps))])
    bullet_ids = json.dumps([f"b{i}" for i in range(n)])

    return f'''<!doctype html>
<html lang="tr" data-resolution="portrait">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width={W}, height={H}" />
    <script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>
    <style>
      :root {{ --nane:#00FFBA; --koyu:#004734; --acik:#C8FFF0; --kirmizi:#FF2D2D; }}
      * {{ margin:0; padding:0; box-sizing:border-box; }}
      html, body {{ width:{W}px; height:{H}px; overflow:hidden; background:var(--koyu); }}
      #root {{ position:relative; width:100%; height:100%; font-family:Montserrat, sans-serif; color:#fff; }}
      #bg {{ position:absolute; inset:-120px; background-color:var(--koyu);
             background-image: linear-gradient(rgba(0,255,186,.07) 2px, transparent 2px),
                               linear-gradient(90deg, rgba(0,255,186,.07) 2px, transparent 2px);
             background-size: 60px 60px; }}
      #glow {{ position:absolute; left:-200px; top:-300px; width:1400px; height:1100px;
               background: radial-gradient(closest-side, rgba(0,255,186,.18), transparent); }}
      #progress {{ position:absolute; left:0; top:0; height:12px; width:{W}px; background:var(--nane); transform-origin:0 50%; }}
      #top {{ position:absolute; left:120px; right:210px; top:300px; height:64px; display:flex; align-items:center; justify-content:space-between; }}
      #pill {{ background:var(--kirmizi); color:#fff; font-weight:900; font-size:28px; letter-spacing:.04em; padding:12px 26px; border-radius:40px; }}
      #handle {{ position:absolute; left:120px; right:210px; top:1600px; text-align:center; color:var(--nane); font-weight:700; font-size:30px; }}
      #title {{ position:absolute; left:120px; right:210px; top:385px; height:285px; display:flex; flex-direction:column; justify-content:center; }}
      #title-text {{ font-weight:900; line-height:1.05; letter-spacing:-.01em; color:#fff; }}
      #title-bar {{ margin-top:22px; width:220px; height:12px; background:var(--nane); border-radius:6px; transform-origin:0 50%; }}
      #source {{ margin-top:16px; font-size:28px; font-weight:600; color:var(--acik); opacity:.85; }}
      .layer {{ position:absolute; inset:0; }}
      .bullet {{ position:absolute; left:120px; right:210px; }}
      .card {{ height:100%; display:flex; align-items:center; gap:24px; background:var(--acik); color:var(--koyu);
               border-radius:22px; padding:0 22px; box-shadow:0 10px 0 rgba(0,0,0,.25); }}
      .num {{ flex:none; width:56px; height:56px; border-radius:50%; background:var(--koyu); color:var(--nane);
              font-weight:900; font-size:32px; display:flex; align-items:center; justify-content:center; }}
      .btxt {{ font-weight:800; line-height:1.15; }}
      .cap {{ position:absolute; left:120px; right:210px; top:1110px; height:130px; display:flex; align-items:center; justify-content:center; text-align:center; }}
      .cap span {{ display:inline-block; font-weight:900; font-size:54px; line-height:1.1; color:#fff;
                   text-shadow: 0 4px 0 #002a1f, 0 0 18px rgba(0,0,0,.6); }}
      #logo-card {{ position:absolute; left:245px; top:1340px; width:500px; height:225px; background:#fff; border-radius:28px;
                    display:flex; align-items:center; justify-content:center; box-shadow:0 12px 0 rgba(0,0,0,.25); }}
      #logo-card img {{ width:440px; height:auto; }}
      #site {{ position:absolute; left:120px; right:210px; top:1650px; text-align:center; color:var(--nane); font-weight:700; font-size:30px; }}
    </style>
  </head>
  <body>
    <div id="root" data-composition-id="main" data-start="0" data-duration="{total}" data-width="{W}" data-height="{H}">
      <div id="bg" data-layout-ignore></div>
      <div id="glow" data-layout-ignore></div>
      <div id="progress" data-layout-ignore></div>
      <div id="top"><span id="pill">{e(ETIKET.get(kaynak, kaynak))}</span></div>
      <div id="handle" data-layout-ignore>@_matematiklebaris_</div>
      <div id="title">
        <div id="title-text" style="font-size:{title_size(s["baslik"])}px">{e(s["baslik"])}</div>
        <div id="title-bar"></div>
        <div id="source">Kaynak: {e(site)} · {e(tarih)}</div>
      </div>
      <div id="bullets" class="layer">{"".join(bullets)}
      </div>
      <div id="captions" class="layer">{"".join(caps)}
      </div>
      <div id="logo-card" data-layout-ignore><img src="assets/logo.png" alt="Matematikle Barış" /></div>
      <div id="site" data-layout-ignore>matematiklebaris.net</div>
      <audio id="voice" class="clip" src="assets/voice.mp3" data-start="0" data-duration="{round(narr["duration"], 3)}" data-track-index="5" data-volume="1"></audio>
    </div>
    <script>
      const tl = gsap.timeline({{ paused: true }});
      const T = {total};
      tl.fromTo("#bg", {{ x: 0, y: 0 }}, {{ x: -60, y: -60, duration: T, ease: "none" }}, 0);
      tl.fromTo("#progress", {{ scaleX: 0 }}, {{ scaleX: 1, duration: T, ease: "none" }}, 0);
      tl.fromTo("#title-text", {{ scale: 0.97 }}, {{ scale: 1, duration: 0.6, ease: "power3.out" }}, 0);
      tl.fromTo("#title-bar", {{ scaleX: 0.15 }}, {{ scaleX: 1, duration: 0.7, ease: "power3.out" }}, 0.15);
      // maddeler sırayla gelir
      {bullet_ids}.forEach((id) => {{
        const host = document.getElementById(id);
        const st = parseFloat(host.dataset.start);
        tl.fromTo("#" + id + "-card", {{ opacity: 0, y: 40, scale: 0.96 }}, {{ opacity: 1, y: 0, scale: 1, duration: 0.45, ease: "back.out(1.6)" }}, st);
      }});
      // altyazılar
      {cap_ids}.forEach((id) => {{
        const host = document.getElementById(id);
        const st = parseFloat(host.dataset.start), en = st + parseFloat(host.dataset.duration);
        tl.fromTo("#" + id + "-t", {{ opacity: 0, y: 14, scale: 0.94 }}, {{ opacity: 1, y: 0, scale: 1, duration: 0.14, ease: "power2.out" }}, st);
        tl.to("#" + id + "-t", {{ opacity: 0, duration: 0.08, ease: "power2.in" }}, Math.max(st + 0.15, en - 0.08));
      }});
      // kapanış: logo kartı öne çıkar
      tl.fromTo("#logo-card", {{ scale: 1 }}, {{ scale: 1.08, duration: 0.5, ease: "back.out(2)" }}, {end_start});
      window.__timelines["main"] = tl;
      tl.seek(0);
    </script>
  </body>
</html>
'''


def make_video(senaryo: dict, kaynak: str, tarih: str, workdir: Path, quality: str = "standard") -> Path:
    if workdir.exists():
        shutil.rmtree(workdir)
    (workdir / "assets").mkdir(parents=True)
    texts = [senaryo["kanca"]] + [m["metin"] for m in senaryo["maddeler"][:4]] + [senaryo["kapanis"]]
    narr = tts.narrate(texts, workdir / "_tts")
    shutil.copy(narr["audio"], workdir / "assets" / "voice.mp3")
    shutil.copy(ROOT / "video_assets" / "logo.png", workdir / "assets" / "logo.png")
    (workdir / "index.html").write_text(build_html(senaryo, kaynak, tarih, narr), encoding="utf-8")
    (workdir / "hyperframes.json").write_text(json.dumps({"paths": {"assets": "assets"}}), encoding="utf-8")
    out = workdir / "video.mp4"
    npx = shutil.which("npx") or "npx"
    subprocess.run([npx, "--yes", HF, "render", str(workdir), "-o", str(out), "-q", quality, "--quiet"],
                   check=True)
    return out
