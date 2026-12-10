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


PDF_SINIRI = 15 * 1024 * 1024  # bundan büyük PDF'ler Gemini'ye gönderilmez (yalnızca başlıkla çalışılır)


def pdf_bytes(url: str) -> bytes | None:
    """Haber linki bir PDF ise dosyayı indirmeyi bir kez dener.
    MEB dosya indirmelerinde bot koruması (JavaScript doğrulama sayfası) kullanabiliyor; bu korumayı aşmaya
    çalışmayız. PDF gelmezse None döner ve haber 'içerik okunamadı' uyarısıyla yazılı iletilir."""
    if not re.search(r"\.pdf($|\?)", url, re.I):
        return None
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; egitim-haber-izleyici/1.0)",
                                               "Accept": "application/pdf"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            data = r.read(PDF_SINIRI + 1)
    except Exception as e:
        print(f"  PDF indirilemedi ({e})")
        return None
    if data.startswith(b"%PDF") and len(data) <= PDF_SINIRI:
        print(f"  PDF indirildi ({len(data) // 1024} KB), Gemini'ye eklenecek")
        return data
    neden = "site doğrulama sayfası döndürdü (bot koruması)" if b"<script" in data[:400] else f"{len(data)} bayt, PDF değil"
    print(f"  PDF alınamadı: {neden}")
    return None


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
# İki aşama:
#   prepare(): araç gerektirmez (Gemini puanı, senaryo, kontrol, yazılı özet). Video gerekiyorsa iş paketi döner.
#   render_send(): ffmpeg / edge-tts / Node gerektirir; videoyu üretip Telegram'a yollar.
# Böylece araçlar yalnızca video gereken bir haber çıktığında kurulur.

def prepare(item: dict, force_video: bool = False) -> dict:
    """item: {"kaynak","title","url","score","hits"}.
    Döner: {"durum": "atlandı"|"özet"|"video", "puan": int, "is": video iş paketi (yalnızca video ise)}"""
    kaynak, title, url = item["kaynak"], item["title"], item["url"]
    pdf = pdf_bytes(url)
    metin = "" if pdf else article_text(url)
    # İçerik okunamadıysa (PDF indirilemedi, sayfa boş vb.) yine video üretilir; ama Gemini yalnızca başlığı
    # kullanır ve hiçbir ayrıntı uydurmaz (başlık modu). Mesajda bu durum açıkça belirtilir.
    baslik_modu = not pdf and len(metin) < 80
    if baslik_modu:
        print(f"  İçerik okunamadı, yalnızca başlıkla devam (başlık modu): {title[:90]}")
        metin = f"(Duyurunun içeriği okunamadı. Bilinen tek bilgi başlıktır: {title})"
    a = gemini.analyze(kaynak, title, url, metin, pdf, baslik_modu=baslik_modu)
    puan = int(a.get("puan", 0))
    print(f"  Gemini [{puan}/10] {title[:90]} — {a.get('neden', '')[:120]}")

    if puan < BILDIRIM_PUAN and not force_video:
        return {"durum": "atlandı", "puan": puan}

    head = (f"📢 <b>{esc(kaynak)}</b> · önem {puan}/10\n<b>{esc(title)}</b>\n\n"
            f"📝 {esc(a.get('ozet', ''))}\n\n🔗 {esc(url)}")
    if baslik_modu:
        head += ("\n\n⚠️ <b>İçerik okunamadı:</b> <i>duyurunun metni/PDF'i otomatik açılamadı; video yalnızca "
                 "başlığa dayanıyor ve tarih/ayrıntı içermez. Paylaşmadan önce linkten kontrol et.</i>")

    if puan < VIDEO_PUAN and not force_video:
        tg_send(head + "\n\n<i>(Video üretilmedi: önem puanı düşük.)</i>")
        return {"durum": "özet", "puan": puan}

    k = gemini.verify(metin, a, pdf)
    uyari = ""
    if not k.get("dogru", True):
        uyari = "\n\n⚠️ <b>Kontrol uyarısı</b> (yayınlamadan önce bak):\n" + "\n".join(
            f"• {esc(s)}" for s in k.get("sorunlar", [])[:4])
    tarih = dt.datetime.now(TZ_TR).strftime("%d.%m.%Y")
    return {"durum": "video", "puan": puan,
            "is": {"haber": item, "analiz": a, "kontrol": k, "head": head, "uyari": uyari, "tarih": tarih,
                   "deneme": 0}}


def render_send(job: dict) -> None:
    """Video iş paketini render edip Telegram'a gönderir (araçlar kurulu olmalı)."""
    import video
    item, a = job["haber"], job["analiz"]
    kaynak, title, url = item["kaynak"], item["title"], item["url"]
    workdir = ROOT / "out" / re.sub(r"\W+", "-", title.lower())[:50]
    mp4 = video.make_video(a, kaynak, url, job["tarih"], workdir)
    (workdir / "senaryo.json").write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
    senaryo_txt = "\n".join([a["kanca"], *[m["metin"] for m in a["maddeler"]], a["kapanis"],
                             f"Ayrıntılara {video.site_of(url, kaynak)} adresinden ulaşabilirsiniz."])
    caption = job["head"] + job["uyari"] + f"\n\n🎙️ <i>{esc(senaryo_txt)}</i>"
    if len(caption) > 1024:  # Telegram açıklama sınırı: senaryoyu ayrı mesajla gönder
        if not tg_send_video(mp4, (job["head"] + job["uyari"])[:1024]):
            raise RuntimeError("Telegram videoyu kabul etmedi")
        tg_send(f"🎙️ <b>Senaryo</b>\n{esc(senaryo_txt)}")
    elif not tg_send_video(mp4, caption):
        raise RuntimeError("Telegram videoyu kabul etmedi")
    # Instagram'a elle yükleme için: dokununca kopyalanan hazır açıklama
    tg_send("📋 <b>Instagram açıklaması</b> (dokun, kopyalanır)\n\n"
            f"<pre>{esc(instagram_caption(a, video.site_of(url, kaynak)))}</pre>")


SABIT_ETIKETLER = ["matematiklebaris", "veli", "eğitim", "MEB"]


def instagram_caption(a: dict, site: str) -> str:
    """Gemini'nin yazdığı açıklama + kaynak site + hesap + hashtag'ler (tekrarsız)."""
    aciklama = (a.get("ig_aciklama") or a.get("ozet") or a.get("baslik", "")).strip()
    etiketler, gorulen = [], set()
    for t in list(a.get("hashtagler") or []) + SABIT_ETIKETLER:
        t = re.sub(r"[^\w]+", "", str(t))  # Instagram etiketinde yalnızca harf/rakam/alt çizgi geçerli
        if t and t.lower() not in gorulen:
            gorulen.add(t.lower())
            etiketler.append("#" + t)
    return (f"{aciklama}\n\n"
            f"📌 Ayrıntılar: {site}\n"
            f"👉 Güncel eğitim duyuruları için takipte kalın: @_matematiklebaris_\n\n"
            + " ".join(etiketler[:12]))


def handle(item: dict, force_video: bool = False) -> str:
    """Tek seferde hazırlık + video (Video deneme iş akışı bunu kullanır)."""
    r = prepare(item, force_video)
    if r["durum"] == "video":
        render_send(r["is"])
        return f"video gönderildi ({r['puan']}/10)"
    return f"{r['durum']} ({r['puan']}/10)"


def safe_prepare(item: dict) -> dict:
    try:
        return prepare(item)
    except Exception as e:
        traceback.print_exc()
        tg_send(f"⚠️ Haber değerlendirilemedi, yazılı olarak iletiliyor.\n"
                f"📢 <b>{esc(item['kaynak'])}</b>\n<b>{esc(item['title'])}</b>\n🔗 {esc(item['url'])}\n"
                f"<code>{esc(str(e))[:300]}</code>")
        return {"durum": "hata", "puan": 0}


def video_fallback(job: dict, hata: str) -> None:
    """Video birkaç denemede üretilemezse haberi yazılı olarak ilet."""
    tg_send(job["head"] + job["uyari"]
            + "\n\n⚠️ <i>Video üretilemedi; haber yazılı iletildi.</i>\n"
            + f"<code>{esc(hata)[:300]}</code>")
