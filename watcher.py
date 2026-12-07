"""MEB / ÖDSGM / ÖSYM / YÖK / Resmî Gazete haber izleyici (Faz 1).

Kullanım:
  python watcher.py            # normal çalışma: yeni haberleri bul, önemlileri Telegram'a gönder
  python watcher.py --test     # erişim testi: her kaynaktan kaç haber okunabildiğini yaz, durum dosyasına dokunma
  python watcher.py --chat-id  # Telegram botuna yazdıktan sonra chat id'ni bulmak için

Ortam değişkenleri (GitHub Secrets):
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID  -> yoksa bildirimler sadece ekrana yazılır.

Sadece Python standart kütüphanesi kullanır; ek kurulum gerekmez.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "state" / "seen.json"
KEYWORDS_FILE = ROOT / "keywords.json"
MAX_SEEN = 5000
FAIL_ALERT_AFTER = 6    # bir kaynak art arda bu kadar kez hata verirse Telegram'a uyarı
MAX_PER_RUN = 3         # bir çalışmada en fazla kaç haber için video/özet hazırlanır
SURE_BUTCESI = 18 * 60  # sn; bu süre dolunca kuyrukta kalan haberler sonraki çalışmaya kalır
ON_ELEME_PUAN = 5       # Gemini'nin başlığa verdiği ön puan bu ve üstüyse haber tam incelenir
RAPOR_SAATI = 20        # her gün bu saatten (TR) sonraki ilk çalışmada günlük rapor gönderilir
UA = "Mozilla/5.0 (compatible; egitim-haber-izleyici/1.0)"
TZ_TR = dt.timezone(dt.timedelta(hours=3))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


# ---------------------------------------------------------------- yardımcılar
def fetch(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "tr-TR,tr;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        charset = r.headers.get_content_charset()
    for enc in [charset, "utf-8", "cp1254"]:
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            pass
    return raw.decode("utf-8", errors="replace")


def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(html.unescape(text).split())


def anchors(page: str):
    """Sayfadaki (href, metin) çiftleri."""
    for m in re.finditer(r"<a\b[^>]*?href\s*=\s*[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", page, re.S | re.I):
        yield m.group(1).strip().replace("\\", "/"), clean(m.group(2))


def collect(base: str, pages: list[str], href_re: str, min_len: int = 15) -> list[dict]:
    """Verilen sayfalardan href_re'ye uyan linkleri topla; aynı link için en uzun metni başlık say."""
    best: dict[str, str] = {}
    for p in pages:
        for href, text in anchors(fetch(p)):
            if not re.search(href_re, href):
                continue
            url = urllib.parse.urljoin(base, href)
            if len(text) > len(best.get(url, "")):
                best[url] = text
    return [{"url": u, "title": t} for u, t in best.items() if len(t) >= min_len]


# ---------------------------------------------------------------- kaynaklar
def src_meb():
    return collect(
        "https://www.meb.gov.tr/",
        ["https://www.meb.gov.tr/", "https://www.meb.gov.tr/meb_duyuruindex.php",
         "https://www.meb.gov.tr/meb_haberindex.php"],
        r"/(haber|duyuru)/\d+(/tr)?$",
    )


def src_odsgm():
    xml = fetch("https://odsgm.meb.gov.tr/meb_iys_dosyalar/xml/rss_duyurular.xml")
    items = []
    for it in re.findall(r"<item>(.*?)</item>", xml, re.S):
        t = re.search(r"<title>(.*?)</title>", it, re.S)
        l = re.search(r"<link>(.*?)</link>", it, re.S)
        if t and l:
            items.append({"url": clean(l.group(1)), "title": clean(t.group(1))})
    # RSS'te olmayan duyurular için ana sayfa da taransın
    items += collect("https://odsgm.meb.gov.tr/", ["https://odsgm.meb.gov.tr/"], r"/www/.+/icerik/\d+")
    return items


OSYM_DATE = re.compile(r"^\d{1,2} (Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık) \d{4}\s*")


def src_osym():
    best: dict[str, str] = {}
    for href, text in anchors(fetch("https://www.osym.gov.tr/Duyurular/Index")):
        if href.startswith("/") and OSYM_DATE.match(text):
            url = urllib.parse.urljoin("https://www.osym.gov.tr/", href)
            best[url] = OSYM_DATE.sub("", text)
    return [{"url": u, "title": t} for u, t in best.items()]


def src_yok():
    return collect(
        "https://www.yok.gov.tr/",
        ["https://www.yok.gov.tr/tr/announcements", "https://www.yok.gov.tr/tr/news"],
        r"/(announcements|news)/[\w\-%]+$",
    )


def src_resmigazete():
    return collect(
        "https://www.resmigazete.gov.tr/",
        ["https://www.resmigazete.gov.tr/"],
        r"/eskiler/\d{4}/\d{2}/\d{8}-\d+\.htm$",
        min_len=10,
    )


SOURCES = {
    "MEB": src_meb,
    "ÖDSGM": src_odsgm,
    "ÖSYM": src_osym,
    "YÖK": src_yok,
    "Resmî Gazete": src_resmigazete,
}


# ---------------------------------------------------------------- puanlama
FOLD = str.maketrans("çğıöşüâîû", "cgiosuaiu")


def fold(s: str) -> str:
    s = s.replace("I", "ı").replace("İ", "i").lower()
    return s.translate(FOLD)


def load_keywords():
    kw = json.loads(KEYWORDS_FILE.read_text(encoding="utf-8"))

    def compile_(words):
        unique = {fold(w): w for w in reversed(words)}  # "merkezi"/"merkezî" gibi tekrarlar bir kez sayılsın
        return [(w, re.compile(r"(?<!\w)" + re.escape(f))) for f, w in unique.items()]

    return kw["esik"], compile_(kw["yuksek"]), compile_(kw["orta"]), compile_(kw["dislama"])


def score(title: str, kw) -> tuple[int, list[str]]:
    _, high, mid, excl = kw
    t = fold(title)
    s, hits = 0, []
    for group, pts in ((high, 3), (mid, 1), (excl, -5)):
        for word, rx in group:
            if rx.search(t):
                s += pts
                hits.append(("-" if pts < 0 else "") + word)
    return s, hits


# ---------------------------------------------------------------- telegram
def tg_send(text: str) -> None:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("[telegram kapalı] " + text.replace("\n", " | "))
        return
    data = urllib.parse.urlencode({
        "chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "false",
    }).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except Exception as e:  # bildirim hatası izleyiciyi durdurmasın
        print(f"Telegram hatası: {e}")
    time.sleep(1)  # Telegram hız limitine takılmamak için


def tg_chat_id() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        sys.exit("Önce TELEGRAM_BOT_TOKEN ortam değişkenini ayarla.")
    data = json.loads(urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20).read())
    chats = {(u.get("message") or {}).get("chat", {}).get("id") for u in data.get("result", [])} - {None}
    print("Bulunan chat id'ler:", chats or "yok - önce bota Telegram'dan bir mesaj yaz")


def esc(s: str) -> str:
    return html.escape(s, quote=False)


# ---------------------------------------------------------------- ana akış
def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"seen": [], "fails": {}, "seeded": []}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    state["seen"] = state["seen"][-MAX_SEEN:]
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def run_test() -> int:
    kw = load_keywords()
    bad = 0
    for name, fn in SOURCES.items():
        try:
            items = fn()
            print(f"✅ {name}: {len(items)} haber okundu")
            for it in items[:3]:
                s, _ = score(it["title"], kw)
                print(f"     [{s:+d}] {it['title'][:100]}")
            if not items:
                bad += 1
        except Exception as e:
            bad += 1
            print(f"❌ {name}: {type(e).__name__}: {e}")
    return 1 if bad else 0


def news_key(url: str) -> str:
    """Aynı haberin farklı linklerini tek anahtara indir.
    Ör. ÖDSGM aynı haberi hem .../icerik/1794 hem .../icerik/1794/tr (farklı slug) ile yayınlıyor."""
    m = re.match(r"https?://(?:www\.)?([^/]+)/.*?/(haber|duyuru|icerik)/(\d+)", url)
    if m:
        return f"{m.group(1)}/{m.group(2)}/{m.group(3)}"
    return re.sub(r"(/tr)?/?$", "", url.split("#")[0])


def run() -> None:
    t0 = time.monotonic()
    kw = load_keywords()
    threshold = kw[0]
    aday_esik = json.loads(KEYWORDS_FILE.read_text(encoding="utf-8")).get("aday_esik", 1)
    import gemini
    ai = gemini.enabled()
    state = load_state()
    state.setdefault("seeded", [])
    state.setdefault("kuyruk", [])

    # Test: verilen haber linkini hiç görülmemiş say -> bu çalışmada gerçek akıştan geçer
    test_url = os.environ.get("TEST_URL", "").strip()
    if test_url:
        tk = news_key(test_url)
        once = len(state["seen"])
        state["seen"] = [u for u in state["seen"] if news_key(u) != tk]
        print(f"TEST: {tk} görülmemiş sayıldı ({once - len(state['seen'])} kayıt silindi).")

    # Günlük istatistik (gün değişince sıfırlanır)
    bugun = dt.datetime.now(TZ_TR).strftime("%Y-%m-%d")
    ist = state.setdefault("istatistik", {})
    if ist.get("tarih") != bugun:
        ist.clear()
        ist.update({"tarih": bugun, "kontrol": 0, "yeni": 0, "video": 0, "ozet": 0, "hata": 0, "kaynak_hata": 0})
    ist["kontrol"] += 1

    first_run = not state["seen"]
    seen = {news_key(u) for u in state["seen"]}
    now = dt.datetime.now(TZ_TR).strftime("%d.%m.%Y %H:%M")
    notified = new_total = 0
    yeni: list[dict] = []

    for name, fn in SOURCES.items():
        try:
            items = fn()
            if not items:
                raise RuntimeError("hiç haber bulunamadı (sayfa yapısı değişmiş olabilir)")
            state["fails"][name] = 0
            seeding = name not in state["seeded"]  # bu kaynak ilk kez okunuyorsa eski haberleri bildirme
        except Exception as e:
            n = state["fails"].get(name, 0) + 1
            state["fails"][name] = n
            ist["kaynak_hata"] += 1
            print(f"❌ {name}: {e} (art arda {n}. hata)")
            if n == FAIL_ALERT_AFTER:
                tg_send(f"⚠️ <b>{esc(name)}</b> kaynağı art arda {n} kez okunamadı.\n<code>{esc(str(e))[:300]}</code>")
            continue

        for it in items:
            k = news_key(it["url"])
            if k in seen:
                continue
            seen.add(k)
            state["seen"].append(k)
            new_total += 1
            s, hits = score(it["title"], kw)
            print(f"  yeni [{s:+d}] {name}: {it['title'][:110]}")
            if not seeding:
                yeni.append({"kaynak": name, "title": it["title"], "url": it["url"], "score": s, "hits": hits})
        if seeding:
            state["seeded"].append(name)
            print(f"  {name}: ilk okuma, mevcut haberler bildirimsiz kaydedildi.")

    if first_run:
        print(f"İlk çalışma: {new_total} mevcut haber 'görüldü' olarak kaydedildi, bildirim gönderilmedi.")
        tg_send(f"✅ Eğitim haber izleyicisi kuruldu ({now}). {new_total} mevcut haber kaydedildi; "
                f"bundan sonra çıkan önemli haberler buraya gelecek.")

    if not ai:  # Gemini anahtarı yoksa: Faz 1 usulü anahtar kelime bildirimi
        for it in yeni:
            if it["score"] >= threshold:
                notified += 1
                tg_send(f"📢 <b>{esc(it['kaynak'])}</b> · puan {it['score']}\n\n<b>{esc(it['title'])}</b>\n\n"
                        f"🔑 {esc(', '.join(h for h in it['hits'] if not h.startswith('-')))}\n🔗 {esc(it['url'])}")
    elif yeni:
        # Açıkça alakasız olanlar (yalnızca dışlama kelimesi taşıyanlar) hariç TÜM yeni başlıklar Gemini'ye sorulur.
        adaylar = [it for it in yeni if it["score"] > -5]
        atlanan = len(yeni) - len(adaylar)
        if atlanan:
            print(f"  {atlanan} haber dışlama kelimesi nedeniyle Gemini'ye sorulmadı.")
        try:
            puanlar = gemini.triage(adaylar) if adaylar else {}
            for i, it in enumerate(adaylar):
                p = puanlar.get(i, 0)
                print(f"  ön eleme [{p}/10] {it['kaynak']}: {it['title'][:100]}")
                if p >= ON_ELEME_PUAN:
                    state["kuyruk"].append({**it, "on_puan": p})
        except Exception as e:  # Gemini hiç yanıt vermezse anahtar kelimeye geri dön: haber kaybolmasın
            print(f"  Ön eleme yapılamadı ({e}); anahtar kelime puanına göre devam ediliyor.")
            state["kuyruk"].extend(it for it in adaylar if it["score"] >= aday_esik)

    if ai and state["kuyruk"]:
        import pipeline
        save_state(state)
        islenen = 0
        while state["kuyruk"] and islenen < MAX_PER_RUN and time.monotonic() - t0 < SURE_BUTCESI:
            item = state["kuyruk"].pop(0)
            sonuc = pipeline.safe_handle(item)
            islenen += 1
            print(f"  -> {sonuc}")
            if sonuc.startswith(("video", "özet")):
                notified += 1
            if sonuc.startswith("video"):
                ist["video"] += 1
            elif sonuc.startswith("özet"):
                ist["ozet"] += 1
            elif sonuc.startswith("hata"):
                ist["hata"] += 1
            save_state(state)
        if state["kuyruk"]:
            print(f"  Kuyrukta {len(state['kuyruk'])} haber kaldı; sonraki çalışmada işlenecek.")

    if not first_run:
        ist["yeni"] += new_total
    gunluk_rapor(state)
    print(f"{now} - yeni: {new_total}, bildirilen: {notified}, süre: {int(time.monotonic() - t0)} sn")
    save_state(state)


def gunluk_rapor(state: dict) -> None:
    """Her gün RAPOR_SAATI'nden sonraki ilk çalışmada Telegram'a kısa bir durum raporu gönderir."""
    simdi = dt.datetime.now(TZ_TR)
    ist = state["istatistik"]
    if simdi.hour < RAPOR_SAATI or state.get("son_rapor") == ist["tarih"]:
        return
    state["son_rapor"] = ist["tarih"]
    sorunlu = [k for k, v in state.get("fails", {}).items() if v]
    durum = "✅ Sistem çalışıyor" if not sorunlu and not ist["hata"] else "⚠️ Dikkat: bazı hatalar var"
    satirlar = [
        f"📊 <b>Günlük rapor</b> · {simdi.strftime('%d.%m.%Y %H:%M')}",
        durum,
        "",
        f"🔄 Kontrol sayısı: {ist['kontrol']}",
        f"📰 Yeni haber: {ist['yeni']}",
        f"🎬 Video: {ist['video']} · 📝 Özet: {ist['ozet']}",
        f"⚠️ Video hattı hatası: {ist['hata']} · Site okuma hatası: {ist['kaynak_hata']}",
    ]
    if sorunlu:
        satirlar.append(f"🔴 Şu an okunamayan: {', '.join(sorunlu)}")
    if state.get("kuyruk"):
        satirlar.append(f"⏳ Sırada bekleyen haber: {len(state['kuyruk'])}")
    tg_send("\n".join(satirlar))


def run_demo(url: str, kaynak: str) -> None:
    """Belirli bir haber linki için uçtan uca video üret ve Telegram'a gönder (puandan bağımsız)."""
    import pipeline
    page = fetch(url)
    m = re.search(r"(?is)<title>(.*?)</title>", page)  # sitelerde <h1> genelde kurum adı; <title> haber başlığı
    title = clean(m.group(1)).split(" | ")[0].strip() if m else url
    print(pipeline.handle({"kaynak": kaynak, "title": title, "url": url, "score": 0, "hits": []},
                          force_video=True))


if __name__ == "__main__":
    if "--test" in sys.argv:
        sys.exit(run_test())
    if "--chat-id" in sys.argv:
        tg_chat_id()
    elif "--demo" in sys.argv:
        i = sys.argv.index("--demo")
        run_demo(sys.argv[i + 1], sys.argv[i + 2] if len(sys.argv) > i + 2 else "MEB")
    else:
        run()
