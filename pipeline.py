"""Faz 2: aday haber -> Gemini değerlendirme + senaryo + kontrol -> seslendirme -> video -> Telegram."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import traceback
import urllib.request
import uuid
from pathlib import Path

import gemini
from watcher import TZ_TR, clean, esc, fetch, tg_send

ROOT = Path(__file__).resolve().parent
VIDEO_PUAN = 7   # Gemini puanı bu ve üstü -> video
BILDIRIM_PUAN = 5  # bu ve üstü (videodan düşük) -> sadece yazılı özet


# ---------------------------------------------------------------- haber metni
def article_text(url: str) -> str:
    if re.search(r"\.(pdf|docx?|xlsx?|zip)$", url, re.I):
        return ""
    page = fetch(url)
    page = re.sub(r"(?is)<(script|style|noscript|nav|header|footer|form|select)\b.*?</\1>", " ", page)
    paras = [clean(p) for p in re.findall(r"(?is)<(?:p|li|h[1-4]|td)\b[^>]*>(.*?)</(?:p|li|h[1-4]|td)>", page)]
    paras = [p for p in paras if len(p) > 40]
    text = "\n".join(dict.fromkeys(paras))  # tekrarları at, sırayı koru
    if len(text) < 300:  # paragraf yapısı yoksa tüm sayfa metni
        text = clean(page)
    return text[:15000]


# ---------------------------------------------------------------- telegram video
def tg_send_video(path: Path, caption: str) -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print(f"[telegram kapalı] video: {path}\n{caption}")
        return False
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in {"chat_id": chat, "caption": caption[:1024], "parse_mode": "HTML",
                 "supports_streaming": "true"}.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="video"; filename="video.mp4"\r\n'
                 f'Content-Type: video/mp4\r\n\r\n'.encode() + path.read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendVideo", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        urllib.request.urlopen(req, timeout=180).read()
        return True
    except Exception as e:
        print(f"Telegram video hatası: {e}")
        return False


# ---------------------------------------------------------------- ana işlem
def handle(item: dict, force_video: bool = False) -> str:
    """item: {"kaynak","title","url","score","hits"}. Ne yapıldığını döndürür."""
    kaynak, title, url = item["kaynak"], item["title"], item["url"]
    metin = article_text(url)
    if len(metin) < 80:
        metin = title  # PDF vb. ise en azından başlıkla çalış
    a = gemini.analyze(kaynak, title, url, metin)
    puan = int(a.get("puan", 0))
    print(f"  Gemini [{puan}/10] {title[:90]} — {a.get('neden', '')[:120]}")

    if puan < BILDIRIM_PUAN and not force_video:
        return f"atlandı ({puan}/10)"

    head = (f"📢 <b>{esc(kaynak)}</b> · önem {puan}/10\n<b>{esc(title)}</b>\n\n"
            f"📝 {esc(a.get('ozet', ''))}\n\n🔗 {esc(url)}")

    if puan < VIDEO_PUAN and not force_video:
        tg_send(head + "\n\n<i>(Video üretilmedi: önem puanı düşük.)</i>")
        return f"özet gönderildi ({puan}/10)"

    k = gemini.verify(metin, a)
    uyari = ""
    if not k.get("dogru", True):
        uyari = "\n\n⚠️ <b>Kontrol uyarısı</b> (yayınlamadan önce bak):\n" + "\n".join(
            f"• {esc(s)}" for s in k.get("sorunlar", [])[:4])

    import video  # edge-tts / hyperframes yalnızca video gerektiğinde yüklensin
    tarih = dt.datetime.now(TZ_TR).strftime("%d.%m.%Y")
    workdir = ROOT / "out" / re.sub(r"\W+", "-", title.lower())[:50]
    mp4 = video.make_video(a, kaynak, url, tarih, workdir)
    (workdir / "senaryo.json").write_text(json.dumps({"haber": item, "analiz": a, "kontrol": k},
                                                     ensure_ascii=False, indent=1), encoding="utf-8")
    senaryo_txt = "\n".join([a["kanca"], *[m["metin"] for m in a["maddeler"]], a["kapanis"],
                             f"Ayrıntılara {video.site_of(url, kaynak)} adresinden ulaşabilirsiniz."])
    caption = head + uyari + f"\n\n🎙️ <i>{esc(senaryo_txt)}</i>"
    if len(caption) > 1024:  # Telegram açıklama sınırı: senaryoyu ayrı mesajla gönder
        caption = head + uyari
        tg_send_video(mp4, caption[:1024])
        tg_send(f"🎙️ <b>Senaryo</b>\n{esc(senaryo_txt)}")
    else:
        tg_send_video(mp4, caption)
    return f"video gönderildi ({puan}/10)"


def safe_handle(item: dict, force_video: bool = False) -> str:
    try:
        return handle(item, force_video)
    except Exception as e:
        traceback.print_exc()
        tg_send(f"⚠️ Video hattı hata verdi, haber yazılı olarak iletiliyor.\n"
                f"📢 <b>{esc(item['kaynak'])}</b>\n<b>{esc(item['title'])}</b>\n🔗 {esc(item['url'])}\n"
                f"<code>{esc(str(e))[:300]}</code>")
        return f"hata: {e}"
