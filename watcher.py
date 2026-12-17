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
import urllib.error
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
VIDEO_DENEME_SINIRI = 3   # render bu kadar kez başarısız olursa haber yazılı iletilir
VIDEO_BEKLEME_SINIRI = 6  # araçlar bu kadar çalışma (≈1 saat) kurulamazsa haber yazılı iletilir
RAPOR_SAATI = 20        # her gün bu saatten (TR) sonraki ilk çalışmada günlük rapor gönderilir
UA = "Mozilla/5.0 (compatible; egitim-haber-izleyici/1.0)"
TZ_TR = dt.timezone(dt.timedelta(hours=3))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


# ---------------------------------------------------------------- yardımcılar
def fetch(url: str, timeout: int = 25, tries: int = 3, data: bytes | None = None, headers: dict | None = None) -> str:
    """Sayfayı indirir. Devlet sitelerinde ara sıra görülen geçici hatalar (SSL el sıkışması zaman aşımı,
    bağlantı kopması, 5xx) için birkaç saniye bekleyip yeniden dener; 404 gibi kalıcı hatalarda denemez."""
    req = urllib.request.Request(url, data=data,
                                 headers={"User-Agent": UA, "Accept-Language": "tr-TR,tr;q=0.9", **(headers or {})})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                charset = r.headers.get_content_charset()
            break
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
            if attempt == tries - 1:
                raise
        time.sleep(4 * (attempt + 1))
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
    # Ana sayfadaki haberler (il/ilçe haberleri dahil)
    return collect("https://www.meb.gov.tr/", ["https://www.meb.gov.tr/"], r"/(haber|duyuru)/\d+(/tr)?$")


def _meb_liste(sayfa: str, ajax: str, ekstra: dict, adet: int = 25) -> list[dict]:
    """MEB liste sayfaları içeriği JavaScript ile ...index_ajax.php adresinden çekiyor (DataTables).
    Aynı isteği doğrudan atıp en yeni kayıtları alırız."""
    form = {"draw": "1", "start": "0", "length": str(adet), "order[0][column]": "0", "order[0][dir]": "desc",
            "columns[0][data]": "ISLEMSAAT", "columns[1][data]": "BASLIK", "search[value]": "", **ekstra}
    raw = fetch(ajax, data=urllib.parse.urlencode(form).encode(),
                headers={"X-Requested-With": "XMLHttpRequest", "Referer": sayfa})
    items = []
    for r in json.loads(raw.lstrip("﻿")).get("data", []):
        link = (r.get("LINK") or "").strip()
        title = clean(r.get("BASLIK") or "")
        if link and title:
            items.append({"url": urllib.parse.urljoin("https://www.meb.gov.tr/", link), "title": title})
    return items


def src_meb_duyuru():
    # Bakanlığın resmi Duyurular listesi (sınav takvimleri, kılavuzlar, burslar; çoğu ana sayfada görünmez)
    # ve Basın Açıklamaları (ör. okul tatili kararları).
    return (_meb_liste("https://www.meb.gov.tr/meb_duyuruindex.php",
                       "https://www.meb.gov.tr/meb_duyuruindex_ajax.php", {"kategori": "4"})
            + _meb_liste("https://www.meb.gov.tr/meb_haberindex.php?KATEGORI=286",
                         "https://www.meb.gov.tr/meb_haberindex_ajax.php", {"kategori": "286", "dil": "tr"}, adet=10))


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
    # Maddeler .htm ya da doğrudan .pdf olabilir (bazı günler tamamı PDF). "-N" eki olmayan
    # 20261212.pdf gazetenin bütünüdür, alınmaz.
    items = collect(
        "https://www.resmigazete.gov.tr/",
        ["https://www.resmigazete.gov.tr/"],
        r"/eskiler/\d{4}/\d{2}/\d{8}-\d+\.(?:htm|pdf)$",
        min_len=10,
    )
    for it in items:
        it["title"] = it["title"].lstrip("–—- ")
    return items


SOURCES = {
    "MEB": src_meb,
    "MEB Duyuru": src_meb_duyuru,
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
    state.setdefault("video_kuyruk", [])

    # Test: verilen haber linkini hiç görülmemiş say -> bu çalışmada gerçek akıştan geçer
    # (test haberi günlük rapordaki sayılara katılmaz)
    test_url = os.environ.get("TEST_URL", "").strip()
    tk = news_key(test_url) if test_url else None
    if test_url:
        once = len(state["seen"])
        state["seen"] = [u for u in state["seen"] if news_key(u) != tk]
        print(f"TEST: {tk} görülmemiş sayıldı ({once - len(state['seen'])} kayıt silindi).")

    # Günlük istatistik (gün değişince sıfırlanır)
    bugun = dt.datetime.now(TZ_TR).strftime("%Y-%m-%d")
    ist = state.setdefault("istatistik", {})
    if ist.get("tarih") != bugun:
        ist.clear()
        ist.update({"tarih": bugun, "yeni": 0, "video": 0, "ozet": 0, "hata": 0, "kaynak_hata": 0})
    ist.pop("kontrol", None)  # eski sürümden kalan sayaç

    first_run = not state["seen"]
    seen = {news_key(u) for u in state["seen"]}
    now = dt.datetime.now(TZ_TR).strftime("%d.%m.%Y %H:%M")
    notified = new_total = gercek_yeni = 0
    yeni: list[dict] = []

    for name, fn in SOURCES.items():
        try:
            items = fn()
            if not items:
                raise RuntimeError("hiç haber bulunamadı (sayfa yapısı değişmiş olabilir)")
            onceki = state["fails"].get(name, 0)
            if onceki >= FAIL_ALERT_AFTER:  # uyarı gönderilmişti: düzeldiğini de haber ver
                sure = onceki * 10
                sure_txt = (f"{sure // 60} saat" + (f" {sure % 60} dk" if sure % 60 else "")) if sure >= 60 else f"{sure} dk"
                tg_send(f"✅ <b>{esc(name)}</b> kaynağı yeniden okunuyor "
                        f"(yaklaşık {sure_txt} süren kesinti sona erdi).")
            state["fails"][name] = 0
            seeding = name not in state["seeded"]  # bu kaynak ilk kez okunuyorsa eski haberleri bildirme
        except Exception as e:
            n = state["fails"].get(name, 0) + 1
            state["fails"][name] = n
            if n == 2:  # yalnızca 10 dakikadan uzun süren kesintiler sayılır (tek seferlik aksaklık değil)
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
            test = k == tk
            if not test:
                new_total += 1
                if not seeding:  # ilk okumada sessizce kaydedilen eski haberler rapora sayılmaz
                    gercek_yeni += 1
            s, hits = score(it["title"], kw)
            print(f"  yeni [{s:+d}] {name}: {it['title'][:110]}{'  (TEST)' if test else ''}")
            if not seeding:
                yeni.append({"kaynak": name, "title": it["title"], "url": it["url"], "score": s, "hits": hits,
                             **({"test": True} if test else {})})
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
        # TÜM yeni başlıklar tek bir toplu çağrıyla Gemini'ye sorulur (anahtar kelime ön süzgeci yok).
        adaylar = yeni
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
            r = pipeline.safe_prepare(item)
            islenen += 1
            print(f"  -> {r['durum']} ({r['puan']}/10)")
            sayma = not item.get("test")
            if r["durum"] == "video":
                state["video_kuyruk"].append(r["is"])  # video ikinci aşamada (araçlar kurulunca) üretilir
            elif r["durum"] == "özet":
                notified += 1
                ist["ozet"] += sayma
            elif r["durum"] == "hata":
                ist["hata"] += sayma
            save_state(state)
        if state["kuyruk"]:
            print(f"  Kuyrukta {len(state['kuyruk'])} haber kaldı; sonraki çalışmada işlenecek.")

    # Video bekleyen iş varsa: GitHub'a "araçları kur ve videoyu üret" sinyali ver.
    # Araç kurulumu uzun süre başarısız olursa (≈1 saat) haberi yazılı ilet, kuyruktan çıkar.
    if state["video_kuyruk"]:
        import pipeline
        kalan = []
        for job in state["video_kuyruk"]:
            job["bekleme"] = job.get("bekleme", 0) + 1
            if job["bekleme"] > VIDEO_BEKLEME_SINIRI:
                pipeline.video_fallback(job, "araçlar uzun süre kurulamadı")
                ist["hata"] += not job["haber"].get("test")
            else:
                kalan.append(job)
        state["video_kuyruk"] = kalan
    video_gerekli = bool(state["video_kuyruk"])
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"video={'true' if video_gerekli else 'false'}\n")
    if video_gerekli:
        print(f"  Video bekleyen haber: {len(state['video_kuyruk'])} -> araçlar kurulacak.")

    ist["yeni"] += gercek_yeni
    gunluk_rapor(state)
    print(f"{now} - yeni: {new_total}, bildirilen: {notified}, süre: {int(time.monotonic() - t0)} sn")
    save_state(state)


def run_videos() -> None:
    """İkinci aşama (ffmpeg, edge-tts, Node kurulu): video kuyruğundaki işleri render edip gönderir."""
    import pipeline
    t0 = time.monotonic()
    state = load_state()
    ist = state.setdefault("istatistik", {})
    for key in ("video", "hata"):
        ist.setdefault(key, 0)
    kuyruk = state.get("video_kuyruk", [])
    while kuyruk and time.monotonic() - t0 < SURE_BUTCESI:
        job = kuyruk[0]
        title = job["haber"]["title"]
        try:
            pipeline.render_send(job)
            kuyruk.pop(0)
            ist["video"] += not job["haber"].get("test")
            print(f"  -> video gönderildi: {title[:90]}")
        except Exception as e:
            import traceback
            traceback.print_exc()
            job["deneme"] = job.get("deneme", 0) + 1
            print(f"  -> video hatası ({job['deneme']}. deneme): {e}")
            if job["deneme"] >= VIDEO_DENEME_SINIRI:
                pipeline.video_fallback(job, str(e))
                kuyruk.pop(0)
                ist["hata"] += not job["haber"].get("test")
            else:
                save_state(state)
                break  # araç/ağ sorunu olabilir: kalanları sonraki çalışmaya bırak
        save_state(state)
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
        f"🕗 Son kontrol: {simdi.strftime('%H:%M')} (sistem 10 dakikada bir çalışıyor)",
        f"📰 Yeni haber: {ist['yeni']}",
        f"🎬 Video: {ist['video']} · 📝 Özet: {ist['ozet']}",
        f"⚠️ Video hattı hatası: {ist['hata']} · Site kesintisi (10 dk+): {ist['kaynak_hata']}",
    ]
    if sorunlu:
        satirlar.append(f"🔴 Şu an okunamayan: {', '.join(sorunlu)}")
    if state.get("kuyruk"):
        satirlar.append(f"⏳ Sırada bekleyen haber: {len(state['kuyruk'])}")
    if state.get("video_kuyruk"):
        satirlar.append(f"🎬 Videosu hazırlanan haber: {len(state['video_kuyruk'])}")
    tg_send("\n".join(satirlar))


def run_demo(url: str, kaynak: str) -> None:
    """Belirli bir haber linki için uçtan uca video üret ve Telegram'a gönder (puandan bağımsız)."""
    import pipeline
    if re.search(r"\.pdf($|\?)", url, re.I):  # PDF duyuru: başlığı dosya adından çıkar
        ad = urllib.parse.unquote(url.split("?")[0].rsplit("/", 1)[-1])[:-4]
        ad = re.sub(r"^[0-9a-f]{20,}_", "", ad)  # MEB'in dosya adının başına eklediği kodu at
        title = ad.replace("_", " ").replace("-", " ").strip() or url
    else:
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
    elif "--video" in sys.argv:
        run_videos()
    elif "--demo" in sys.argv:
        i = sys.argv.index("--demo")
        run_demo(sys.argv[i + 1], sys.argv[i + 2] if len(sys.argv) > i + 2 else "MEB")
    else:
        run()
