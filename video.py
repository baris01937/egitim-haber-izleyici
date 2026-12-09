"""Senaryodan 9:16 HyperFrames videosu üretir.

Tasarım matematiklebaris.net ile aynı dili kullanır: kareli kâğıt zemin, siyah kenarlıklı
beyaz kartlar, sert gölgeler, nane / sarı vurgular, Baloo 2 + Nunito yazı tipleri.

make_video(senaryo, kaynak, url, tarih, workdir) -> mp4 yolu
senaryo: {"baslik", "kanca", "maddeler": [{"ekran","metin"}], "kapanis"}
"""
from __future__ import annotations

import html
import json
import shutil
import subprocess
import urllib.parse
from pathlib import Path

import tts

ROOT = Path(__file__).resolve().parent
HF = "hyperframes@0.10.21"
W, H = 1080, 1920
TAIL = 1.2  # seslendirme bittikten sonra son karenin bekleme süresi

ETIKET = {
    "MEB": "MEB", "MEB Duyuru": "MEB DUYURU", "ÖDSGM": "MEB · ÖDSGM", "ÖSYM": "ÖSYM", "YÖK": "YÖK", "Resmî Gazete": "RESMÎ GAZETE",
}
VARSAYILAN_SITE = {
    "MEB": "meb.gov.tr", "MEB Duyuru": "meb.gov.tr", "ÖDSGM": "odsgm.meb.gov.tr", "ÖSYM": "osym.gov.tr",
    "YÖK": "yok.gov.tr", "Resmî Gazete": "resmigazete.gov.tr",
}
# Seslendirmede alan adlarının doğal okunuşu
OKUNUS = {
    "meb": "meb", "odsgm": "ödsgm", "osym": "ösym", "yok": "yök", "gov": "gov", "tr": "tr",
    "resmigazete": "resmi gazete", "www": "",
}


def e(s: str) -> str:
    return html.escape(s, quote=True)


def site_of(url: str, kaynak: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower().removeprefix("www.")
    return host or VARSAYILAN_SITE.get(kaynak, "meb.gov.tr")


def spoken_site(site: str) -> str:
    parts = [OKUNUS.get(p, p) for p in site.split(".")]
    return " nokta ".join(p for p in parts if p)


def caption_groups(segments: list[dict], max_words: int = 4, max_chars: int = 20) -> list[dict]:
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


def title_size(t: str, max_w: int = 750, max_h: int = 212, lo: int = 54, hi: int = 112) -> int:
    """Başlığın kutuya (max_w x max_h) sığacağı en büyük yazı boyutu.
    Satırlar tarayıcı gibi kelime kelime kırılır; Baloo 2 ExtraBold'da harf ~0.47em, boşluk ~0.25em,
    güvenlik için genişliğin %92'si kullanılır."""
    words = t.split()
    for f in range(hi, lo - 1, -2):
        limit = max_w * 0.92
        satir, cur = 1, 0.0
        for w in words:
            ww = len(w) * 0.47 * f
            if ww > limit:  # tek kelime bile sığmıyor
                satir = 99
                break
            add = ww if cur == 0 else cur + 0.25 * f + ww
            if add > limit:
                satir += 1
                cur = ww
            else:
                cur = add
        if satir * f * 1.02 <= max_h:
            return f
    return lo


def build_html(s: dict, kaynak: str, site: str, tarih: str, narr: dict) -> str:
    total = round(narr["duration"] + TAIL, 2)
    segs = narr["segments"]          # [kanca, madde1..n, kapanis, site cümlesi]
    maddeler = s["maddeler"][:4]
    n = len(maddeler)
    card_h, gap = (128, 16) if n >= 4 else (160, 30)
    top0 = 700
    bullet_font = 48 if n >= 4 else 58
    intro_end = round(max(1.5, segs[1]["start"] - 0.1), 3)  # giriş kartı ilk maddeye kadar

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
    for i, c in enumerate(caption_groups(segs[:-1])):  # son cümle (site adresi) CTA kartında yazıyor
        caps.append(f'''
        <div id="c{i}" class="clip cap" data-start="{c["start"]}" data-duration="{round(c["end"] - c["start"], 3)}" data-track-index="4"><span id="c{i}-t">{e(c["text"])}</span></div>''')

    cta_start = round(segs[-1]["start"], 3)
    cap_ids = json.dumps([f"c{i}" for i in range(len(caps))])
    bullet_ids = json.dumps([f"b{i}" for i in range(n)])

    return f'''<!doctype html>
<html lang="tr" data-resolution="portrait">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width={W}, height={H}" />
    <script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>
    <style>
      @font-face {{ font-family:"Baloo 2"; font-weight:400 800; src:url("assets/fonts/baloo2-latinext.woff2") format("woff2");
                    unicode-range:U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF; }}
      @font-face {{ font-family:"Baloo 2"; font-weight:400 800; src:url("assets/fonts/baloo2-latin.woff2") format("woff2");
                    unicode-range:U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD; }}
      @font-face {{ font-family:"Nunito"; font-weight:200 1000; src:url("assets/fonts/nunito-latinext.woff2") format("woff2");
                    unicode-range:U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF; }}
      @font-face {{ font-family:"Nunito"; font-weight:200 1000; src:url("assets/fonts/nunito-latin.woff2") format("woff2");
                    unicode-range:U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD; }}
      :root {{ --paper:#f7fdfa; --grid:#cfeee2; --ink:#0f1a16; --ink-soft:#24322d; --mint:#00e0a1; --mint-deep:#00a877;
               --mint-soft:#d9fbef; --yellow:#ffe500; --yellow-soft:#fff6a8; --red:#e5484d; --white:#ffffff;
               --display:"Baloo 2", sans-serif; --body:"Nunito", sans-serif; }}
      * {{ margin:0; padding:0; box-sizing:border-box; }}
      html, body {{ width:{W}px; height:{H}px; overflow:hidden; background:var(--paper); }}
      #root {{ position:relative; width:100%; height:100%; font-family:var(--body); color:var(--ink); }}
      #bg {{ position:absolute; inset:-84px; background-color:var(--paper);
             background-image: linear-gradient(var(--grid) 2px, transparent 2px), linear-gradient(90deg, var(--grid) 2px, transparent 2px);
             background-size:42px 42px; }}
      #progress-wrap {{ position:absolute; left:0; top:0; width:{W}px; height:16px; background:var(--white); border-bottom:3px solid var(--ink); }}
      #progress {{ position:absolute; left:0; top:0; height:13px; width:{W}px; background:var(--mint); transform-origin:0 50%; }}
      #top {{ position:absolute; left:60px; right:60px; top:190px; height:80px; display:flex; align-items:center; justify-content:center; gap:16px; }}
      .pill {{ font-family:var(--display); font-weight:800; font-size:44px; line-height:1; padding:18px 34px 12px;
               border:3px solid var(--ink); border-radius:999px; box-shadow:4px 4px 0 var(--ink); white-space:nowrap; }}
      #pill-veli {{ background:var(--mint); }}
      #pill-kaynak {{ background:var(--yellow); }}
      #title {{ position:absolute; left:60px; right:60px; top:290px; height:390px; display:flex; flex-direction:column; justify-content:center; align-items:center; text-align:center; }}
      #title-text {{ font-family:var(--display); font-weight:800; line-height:1.0; color:var(--ink); }}
      #title-bar {{ margin-top:16px; width:340px; height:20px; background:var(--yellow); border:3px solid var(--ink); border-radius:999px; transform-origin:50% 50%; }}
      #source {{ margin-top:16px; font-size:40px; font-weight:800; color:var(--ink-soft); }}
      .layer {{ position:absolute; inset:0; }}
      #intro {{ position:absolute; left:60px; right:60px; top:200px; height:1080px; display:flex; flex-direction:column;
                align-items:center; justify-content:center; gap:56px; }}
      #intro-card {{ width:100%; background:var(--red); color:var(--white); border:5px solid var(--ink); border-radius:28px;
                     box-shadow:12px 12px 0 var(--ink); padding:44px 20px 22px; text-align:center; }}
      #intro-l1 {{ font-family:var(--display); font-weight:800; font-size:150px; line-height:0.95; }}
      #intro-l2 {{ font-family:var(--display); font-weight:800; font-size:215px; line-height:0.95; color:var(--yellow);
                   text-shadow:6px 6px 0 var(--ink); }}
      #intro-title {{ font-family:var(--display); font-weight:800; line-height:1.02; text-align:center; color:var(--ink); }}
      .bullet {{ position:absolute; left:60px; right:60px; }}  /* TikTok: alt yarıda sağdan geniş pay */
      .card {{ height:100%; display:flex; align-items:center; gap:26px; background:var(--white); color:var(--ink);
               border:4px solid var(--ink); border-radius:24px; padding:0 30px; box-shadow:8px 8px 0 var(--ink); }}
      .num {{ flex:none; width:92px; height:92px; border-radius:50%; background:var(--mint); border:3px solid var(--ink); color:var(--ink);
              font-family:var(--display); font-weight:800; font-size:54px; display:flex; align-items:center; justify-content:center; padding-top:6px; }}
      .btxt {{ font-weight:800; line-height:1.08; }}
      .cap {{ position:absolute; left:60px; right:60px; top:1300px; height:150px; display:flex; align-items:center; justify-content:center; text-align:center; }}
      .cap span {{ display:inline-block; font-family:var(--display); font-weight:800; font-size:80px; line-height:1.05; color:var(--ink);
                   background:var(--yellow); border:4px solid var(--ink); border-radius:20px; padding:16px 30px 8px; box-shadow:7px 7px 0 var(--ink); }}
      #cta {{ position:absolute; left:60px; right:60px; top:720px; height:540px; }}
      #cta-card {{ height:100%; background:var(--mint); border:4px solid var(--ink); border-radius:24px; box-shadow:8px 8px 0 var(--ink);
                   display:flex; flex-direction:column; align-items:center; justify-content:center; gap:26px; text-align:center; padding:0 30px; }}
      #cta-label {{ font-family:var(--display); font-weight:800; font-size:78px; line-height:1; }}
      #cta-site {{ font-family:var(--display); font-weight:800; font-size:{96 if len(site) <= 16 else 80}px; line-height:1; background:var(--white);
                   border:4px solid var(--ink); border-radius:999px; padding:22px 40px 10px; }}
      #cta-note {{ font-weight:800; font-size:52px; color:var(--ink-soft); }}
      #logo-card {{ position:absolute; left:250px; top:1500px; width:580px; height:250px; background:var(--white); border:3px solid var(--ink);
                    border-radius:22px; display:flex; align-items:center; justify-content:center; box-shadow:6px 6px 0 var(--ink); }}
      #logo-card img {{ width:510px; height:auto; }}
      #handle {{ position:absolute; left:60px; right:60px; top:1780px; text-align:center; color:var(--ink); font-family:var(--display); font-weight:800; font-size:42px; }}
      #site {{ position:absolute; left:60px; right:60px; top:1840px; text-align:center; color:var(--mint-deep); font-weight:800; font-size:36px; }}
    </style>
  </head>
  <body>
    <div id="root" data-composition-id="main" data-start="0" data-duration="{total}" data-width="{W}" data-height="{H}">
      <div id="bg" data-layout-ignore></div>
      <div id="progress-wrap" data-layout-ignore><div id="progress"></div></div>
      <div id="intro-layer" class="layer">
        <div id="intro" class="clip" data-start="0" data-duration="{intro_end}" data-track-index="1">
          <div id="intro-card"><div id="intro-l1">SON DAKİKA</div><div id="intro-l2">DUYURU!</div></div>
          <div id="intro-title" style="font-size:{title_size(s["baslik"], max_w=960, max_h=400, hi=140)}px">{e(s["baslik"])}</div>
        </div>
      </div>
      <div id="top"><span id="pill-veli" class="pill">VELİLERE DUYURU</span><span id="pill-kaynak" class="pill">{e(ETIKET.get(kaynak, kaynak))}</span></div>
      <div id="title">
        <div id="title-text" style="font-size:{title_size(s["baslik"], max_w=960, max_h=280, hi=150)}px">{e(s["baslik"])}</div>
        <div id="title-bar"></div>
        <div id="source">Kaynak: {e(site)} · {e(tarih)}</div>
      </div>
      <div id="bullets" class="layer">{"".join(bullets)}
      </div>
      <div id="cta-layer" class="layer">
        <div id="cta" class="clip" data-start="{cta_start}" data-duration="{round(total - cta_start, 3)}" data-track-index="3">
          <div id="cta-card">
            <div id="cta-label">Ayrıntılar için</div>
            <div id="cta-site">{e(site)}</div>
            <div id="cta-note">adresini ziyaret edin</div>
          </div>
        </div>
      </div>
      <div id="captions" class="layer">{"".join(caps)}
      </div>
      <div id="logo-card" data-layout-ignore><img src="assets/logo.png" alt="Matematikle Barış" /></div>
      <div id="handle" data-layout-ignore>@_matematiklebaris_</div>
      <div id="site" data-layout-ignore>matematiklebaris.net</div>
      <audio id="voice" class="clip" src="assets/voice.mp3" data-start="0" data-duration="{round(narr["duration"], 3)}" data-track-index="5" data-volume="1"></audio>
    </div>
    <script>
      const tl = gsap.timeline({{ paused: true }});
      const T = {total};
      tl.fromTo("#bg", {{ x: 0, y: 0 }}, {{ x: -42, y: -42, duration: T, ease: "none" }}, 0);
      tl.fromTo("#progress", {{ scaleX: 0 }}, {{ scaleX: 1, duration: T, ease: "none" }}, 0);
      const IE = {intro_end};
      // giriş: SON DAKİKA kartı (kare 0'da görünür, nabız gibi atar), sonra normal düzene geçiş
      tl.fromTo("#intro-card", {{ scale: 0.94, rotation: -3 }}, {{ scale: 1, rotation: -2, duration: 0.35, ease: "back.out(2)" }}, 0);
      tl.to("#intro-card", {{ scale: 1.05, duration: 0.28, yoyo: true, repeat: 3, ease: "sine.inOut" }}, 0.45);
      tl.fromTo("#intro-title", {{ opacity: 0, y: 30 }}, {{ opacity: 1, y: 0, duration: 0.4, ease: "power3.out" }}, 0.25);
      tl.to(["#intro-card", "#intro-title"], {{ opacity: 0, scale: 0.9, duration: 0.25, ease: "power2.in" }}, IE - 0.25);
      tl.set(["#top", "#title"], {{ opacity: 0 }}, 0);
      tl.to(["#top", "#title"], {{ opacity: 1, duration: 0.35, ease: "power2.out" }}, IE);
      tl.fromTo("#title-text", {{ scale: 0.97 }}, {{ scale: 1, duration: 0.6, ease: "power3.out" }}, IE);
      tl.fromTo("#title-bar", {{ scaleX: 0.15 }}, {{ scaleX: 1, duration: 0.7, ease: "power3.out" }}, IE + 0.15);
      {bullet_ids}.forEach((id) => {{
        const st = parseFloat(document.getElementById(id).dataset.start);
        tl.fromTo("#" + id + "-card", {{ opacity: 0, y: 40, scale: 0.96 }}, {{ opacity: 1, y: 0, scale: 1, duration: 0.45, ease: "back.out(1.6)" }}, st);
        tl.to("#" + id + "-card", {{ opacity: 0, duration: 0.3, ease: "power2.in" }}, {cta_start} - 0.1);
      }});
      tl.fromTo("#cta-card", {{ opacity: 0, scale: 0.85, rotation: -2 }}, {{ opacity: 1, scale: 1, rotation: 0, duration: 0.5, ease: "back.out(1.8)" }}, {cta_start});
      tl.to("#cta-site", {{ scale: 1.06, duration: 0.35, yoyo: true, repeat: 5, ease: "sine.inOut" }}, {cta_start} + 0.7);
      {cap_ids}.forEach((id) => {{
        const host = document.getElementById(id);
        const st = parseFloat(host.dataset.start), en = st + parseFloat(host.dataset.duration);
        tl.fromTo("#" + id + "-t", {{ opacity: 0, y: 14, scale: 0.94 }}, {{ opacity: 1, y: 0, scale: 1, duration: 0.14, ease: "power2.out" }}, st);
        tl.to("#" + id + "-t", {{ opacity: 0, duration: 0.08, ease: "power2.in" }}, Math.max(st + 0.15, en - 0.08));
      }});
      window.__timelines["main"] = tl;
      tl.seek(0);
    </script>
  </body>
</html>
'''


def make_video(senaryo: dict, kaynak: str, url: str, tarih: str, workdir: Path, quality: str = "standard") -> Path:
    if workdir.exists():
        shutil.rmtree(workdir)
    (workdir / "assets" / "fonts").mkdir(parents=True)
    site = site_of(url, kaynak)
    texts = ([senaryo["kanca"]] + [m["metin"] for m in senaryo["maddeler"][:4]] + [senaryo["kapanis"]]
             + [f"Ayrıntılara {spoken_site(site)} adresinden ulaşabilirsiniz."])
    narr = tts.narrate(texts, workdir / "_tts")
    shutil.copy(narr["audio"], workdir / "assets" / "voice.mp3")
    shutil.copy(ROOT / "video_assets" / "logo.png", workdir / "assets" / "logo.png")
    for f in (ROOT / "video_assets" / "fonts").glob("*.woff2"):
        shutil.copy(f, workdir / "assets" / "fonts" / f.name)
    (workdir / "index.html").write_text(build_html(senaryo, kaynak, site, tarih, narr), encoding="utf-8")
    (workdir / "hyperframes.json").write_text(json.dumps({"paths": {"assets": "assets"}}), encoding="utf-8")
    out = workdir / "video.mp4"
    npx = shutil.which("npx") or "npx"
    subprocess.run([npx, "--yes", HF, "render", str(workdir), "-o", str(out), "-q", quality, "--quiet"],
                   check=True)
    return out
