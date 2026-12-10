"""Google Gemini (AI Studio ücretsiz katman) ile haber değerlendirme ve video senaryosu.

Ortam değişkeni: GEMINI_API_KEY
İsteğe bağlı: GEMINI_MODEL (boşsa mevcut en yeni 'flash' modeli otomatik seçilir)
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

API = "https://generativelanguage.googleapis.com/v1beta"
_models_cache: list[str] | None = None
_working: str | None = None  # bu çalışmada yanıt veren model


def enabled() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY"))


class GeminiHTTPError(RuntimeError):
    def __init__(self, code: int, body: bytes):
        super().__init__(f"Gemini HTTP {code}: {body!r}")
        self.code = code


class GeminiBusy(RuntimeError):
    """Model yoğun / zaman aşımı: başka modele geçilmeli."""


def _req(path: str, body: dict | None = None, timeout: int = 100, tries: int = 2) -> dict:
    key = os.environ["GEMINI_API_KEY"]
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{API}/{path}", data=data,
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    last = ""
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 503, 504):  # hız limiti / yoğunluk
                last = f"HTTP {e.code}"
                if attempt < tries - 1:
                    time.sleep(10)
                continue
            raise GeminiHTTPError(e.code, e.read()[:400]) from None
        except (TimeoutError, urllib.error.URLError) as e:
            # Yavaş model: aynı modeli tekrar beklemek yerine hemen sıradaki modele geç
            raise GeminiBusy(f"zaman aşımı/ağ: {e}") from None
    raise GeminiBusy(last)


def models() -> list[str]:
    """Denenecek modeller: önce en yeni kararlı 'flash'lar, sonra 'flash-lite'lar (yedek)."""
    global _models_cache
    if _models_cache:
        return _models_cache
    if os.environ.get("GEMINI_MODEL"):
        _models_cache = [os.environ["GEMINI_MODEL"]]
        return _models_cache
    flash, lite = [], []
    for m in _req("models?pageSize=200", timeout=30, tries=3).get("models", []):
        n = m["name"].removeprefix("models/")
        if "generateContent" not in m.get("supportedGenerationMethods", []) or "flash" not in n:
            continue
        if re.search(r"tts|image|audio|live|thinking|embedding|exp|preview|latest", n):
            continue
        v = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
        if v:
            (lite if "lite" in n else flash).append((float(v.group(1)), -len(n), n))
    _models_cache = [n for *_, n in sorted(flash, reverse=True)[:3]] + [n for *_, n in sorted(lite, reverse=True)[:2]]
    if not _models_cache:
        raise RuntimeError("Uygun Gemini modeli bulunamadı; GEMINI_MODEL ile elle belirt.")
    print(f"Gemini modelleri (sırayla denenecek): {', '.join(_models_cache)}")
    return _models_cache


def _call(m: str, prompt: str, gen: dict, ekler: list | None = None) -> dict:
    # Düşünen modellerde düşünmeyi kıs (hızlı + kotayı az harcar). Ayar tanınmazsa (HTTP 400) ayarsız dene.
    for t in ({"thinkingLevel": "low"}, {"thinkingBudget": 512}, None):
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}] + (ekler or [])}],
                "generationConfig": {**gen, **({"thinkingConfig": t} if t else {})}}
        try:
            return _req(f"models/{m}:generateContent", body)
        except GeminiHTTPError as e:
            if e.code != 400 or t is None:
                raise
    raise RuntimeError("ulaşılamaz")


def ask_json(prompt: str, schema: dict, ekler: list | None = None) -> dict:
    global _working
    gen = {"temperature": 0.3, "responseMimeType": "application/json", "responseSchema": schema}
    sira = models()
    if _working in sira:  # önce bu çalışmada yanıt vermiş modeli dene
        sira = [_working] + [x for x in sira if x != _working]
    hatalar = []
    for m in sira:
        try:
            r = _call(m, prompt, gen, ekler)
        except (GeminiBusy, GeminiHTTPError) as e:
            print(f"  {m} kullanılamadı ({str(e)[:120]}); sıradaki model deneniyor")
            hatalar.append(f"{m}: {str(e)[:80]}")
            continue
        if _working != m:
            print(f"  Kullanılan Gemini modeli: {m}")
        _working = m
        text = "".join(p.get("text", "") for p in r["candidates"][0]["content"]["parts"])
        return json.loads(text)
    raise RuntimeError("Hiçbir Gemini modeli yanıt vermedi: " + " | ".join(hatalar))


# ---------------------------------------------------------------- görevler
ANALIZ_SEMA = {
    "type": "OBJECT",
    "properties": {
        "puan": {"type": "INTEGER", "description": "1-10 arası, ortaokul/lise öğrencisi ve velisi için önem"},
        "neden": {"type": "STRING"},
        "ozet": {"type": "STRING", "description": "Haberin 2-3 cümlelik tarafsız özeti"},
        "baslik": {"type": "STRING", "description": "Videonun ekran başlığı, en fazla 6 kelime"},
        "kanca": {"type": "STRING", "description": "Videonun ilk cümlesi, dikkat çekici, en fazla 12 kelime"},
        "maddeler": {
            "type": "ARRAY", "minItems": 2, "maxItems": 4,
            "items": {
                "type": "OBJECT",
                "properties": {
                    "ekran": {"type": "STRING", "description": "Ekranda yazacak kısa ifade, en fazla 7 kelime"},
                    "metin": {"type": "STRING", "description": "Seslendirilecek cümle, en fazla 25 kelime"},
                },
                "required": ["ekran", "metin"],
            },
        },
        "kapanis": {"type": "STRING", "description": "Velilere kısa tavsiye/hatırlatma, en fazla 14 kelime, site adresi içermez"},
        "ig_aciklama": {"type": "STRING",
                        "description": "Instagram Reels açıklaması: velilere hitap eden 2-4 kısa cümle, en önemli tarih/bilgi dahil, "
                                       "1-3 uygun emoji olabilir; site adresi ve hashtag YAZMA"},
        "hashtagler": {"type": "ARRAY", "minItems": 4, "maxItems": 8,
                       "items": {"type": "STRING", "description": "Türkçe hashtag, # işareti ve boşluk olmadan, örn. LGS2027"}},
    },
    "required": ["puan", "neden", "ozet", "baslik", "kanca", "maddeler", "kapanis", "ig_aciklama", "hashtagler"],
}

ANALIZ_PROMPT = """Sen "Matematikle Barış" adlı eğitim hesabının içerik editörüsün. Bu hesap, resmi eğitim haberlerini
VELİLERE sade ve güvenilir bir dille aktaran kısa videolar paylaşıyor.
Aşağıda resmi bir kurumun ({kaynak}) yayımladığı bir haber/duyuru var.

1) Bu haberin okul çağında çocuğu olan veliler (özellikle ortaokul-lise) için önemini 1-10 arası puanla.
   9-10: LGS/YKS tarihleri, sonuçlar, tatil/karne tarihleri, sınav sistemi, nakil-kayıt, müfredat değişikliği gibi doğrudan etkileyen gelişmeler.
   5-8: Faydalı ama acil olmayan bilgiler (örnek sorular, kılavuzlar, başvuru hatırlatmaları, burs).
   1-4: Protokol, ziyaret, tören, personel, akademisyen, üniversite iç yönetmeliği gibi veliyi doğrudan ilgilendirmeyen haberler.
2) 30-45 saniyelik dikey kısa video için Türkçe senaryo yaz: kanca, 2-4 madde, kapanış.
3) Videonun Instagram'da paylaşılacağı açıklamayı (ig_aciklama) ve 4-8 hashtag yaz.
   Hashtagler konuya özgü olsun (ör. LGS, LGS2027, YKS, MEB, KarneTatili, Veli, OrtakSınav); genel ve alakasız etiket kullanma.

ÜSLUP:
- Velilere hitap et: "Değerli veliler", "çocuğunuz", "öğrencilerimiz" gibi; saygılı "siz" dili; sakin, net, bilgilendirici.
- Kanca velinin dikkatini çeksin, örn. "Değerli veliler, 8. sınıf öğrencilerimizi ilgilendiren önemli bir duyuru var."
- Maddeler velinin bilmesi ve yapması gerekenleri anlatsın (tarih, kimleri kapsıyor, ne yapılmalı).
- Kapanış kısa bir tavsiye veya hatırlatma cümlesi olsun. Kapanışta site adresi YAZMA; adres videonun sonunda ayrıca söylenecek.

KESİN KURALLAR:
- Sadece haber metninde açıkça yazan bilgileri kullan. Tarih, saat, sayı, isim UYDURMA; metinde yoksa yazma.
- Tarihleri metindeki gibi yaz (örn. "13 Haziran 2027").
- Kişisel yorum, tahmin, siyasi ifade yok.
- Seslendirilecek metinlerde kısaltmaları doğal oku: "LGS" kalabilir; "vb." yerine "ve benzeri" yaz.

Başlık: {baslik}
Link: {url}
Metin:
\"\"\"
{metin}
\"\"\"
"""

KONTROL_SEMA = {
    "type": "OBJECT",
    "properties": {
        "dogru": {"type": "BOOLEAN"},
        "sorunlar": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["dogru", "sorunlar"],
}

KONTROL_PROMPT = """Bir video senaryosunun kaynak haberle tutarlı olup olmadığını denetliyorsun.
Senaryodaki HER tarih, sayı, isim ve iddiayı haber metniyle karşılaştır.
Haberde olmayan ya da haberle çelişen bir bilgi varsa dogru=false yap ve sorunları kısa maddeler halinde yaz.
Üslup veya eksik bilgi sorun değildir; sadece YANLIŞ veya UYDURMA bilgiler sorundur.

HABER:
\"\"\"
{metin}
\"\"\"

SENARYO:
{senaryo}
"""


def pdf_eki(pdf: bytes | None) -> list:
    """Duyuru PDF ise dosyanın kendisi Gemini'ye eklenir (Gemini PDF okuyabiliyor)."""
    if not pdf:
        return []
    import base64
    return [{"inline_data": {"mime_type": "application/pdf", "data": base64.b64encode(pdf).decode()}}]


BASLIK_MODU_KURALI = """

ÖZEL DURUM — İÇERİK OKUNAMADI:
Bu duyurunun içeriği (PDF/sayfa) otomatik okunamadı; elinde YALNIZCA başlık var. Bu yüzden:
- Başlıkta açıkça yazmayan HİÇBİR tarih, saat, sayı, sınav adı, kural veya ayrıntı yazma. Tahmin etme.
- Video, duyurunun yayımlandığını haber versin ve velileri resmi metni incelemeye yönlendirsin.
- Maddeler yalnızca şunlardan oluşabilir: başlıktaki bilginin sade anlatımı, duyurunun kimleri ilgilendirebileceğine
  dair başlıktan çıkan genel bir ifade, "ayrıntılar resmi duyuruda" gibi yönlendirme ve genel tavsiye
  (ör. "Takvimi çocuğunuzla birlikte incelemenizi öneririz").
- 2-3 madde yeterli. Instagram açıklaması da aynı kurala uysun.
"""


def analyze(kaynak: str, baslik: str, url: str, metin: str, pdf: bytes | None = None,
            baslik_modu: bool = False) -> dict:
    if pdf:
        metin = "(Duyurunun tam metni ekteki PDF dosyasıdır; bilgileri oradan al.)"
    prompt = ANALIZ_PROMPT.format(kaynak=kaynak, baslik=baslik, url=url, metin=metin[:15000])
    if baslik_modu:
        prompt += BASLIK_MODU_KURALI
    return ask_json(prompt, ANALIZ_SEMA, pdf_eki(pdf))


def verify(metin: str, senaryo: dict, pdf: bytes | None = None) -> dict:
    s = json.dumps({k: senaryo[k] for k in ("baslik", "kanca", "maddeler", "kapanis", "ig_aciklama") if k in senaryo},
                   ensure_ascii=False, indent=1)
    if pdf:
        metin = "(Haberin tam metni ekteki PDF dosyasıdır.)"
    return ask_json(KONTROL_PROMPT.format(metin=metin[:15000], senaryo=s), KONTROL_SEMA, pdf_eki(pdf))


# ---------------------------------------------------------------- toplu ön eleme
ON_ELEME_SEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {"no": {"type": "INTEGER"}, "puan": {"type": "INTEGER"}},
        "required": ["no", "puan"],
    },
}

ON_ELEME_PROMPT = """Aşağıda resmi eğitim kurumlarının (MEB, ÖDSGM, ÖSYM, YÖK, Resmî Gazete) yeni yayımladığı haber başlıkları var.
Her başlık için, okul çağında (özellikle ortaokul-lise) çocuğu olan VELİLER açısından önemini 1-10 arası puanla.
9-10: LGS/YKS tarihleri ve sonuçları, tatil/karne/okul açılış tarihleri, sınav sistemi veya müfredat değişikliği, nakil-kayıt kuralları.
5-8: Örnek sorular, kılavuzlar, başvuru duyuruları, burslar, veliyi ilgilendiren yönetmelik değişiklikleri.
1-4: Bakan/heyet ziyaretleri, törenler, il/ilçe etkinlikleri, personel ve akademik kadro ilanları, üniversite iç yönetmelikleri,
     öğrenciyle ilgisi olmayan sınavlar (KPSS, ALES, TUS, icra, kaymakamlık vb.).
Emin değilsen bir üst puanı ver; önemli bir haberi kaçırmak, gereksiz bir haberi incelemekten daha kötüdür.
Her başlık için "no" ve "puan" döndür.

{liste}
"""


def triage(items: list[dict]) -> dict[int, int]:
    """items: [{"kaynak","title"}] -> {sıra_no: puan}. 60'arlı gruplar halinde sorar."""
    out: dict[int, int] = {}
    for bas in range(0, len(items), 60):
        grup = items[bas:bas + 60]
        liste = "\n".join(f"{bas + i}. [{it['kaynak']}] {it['title']}" for i, it in enumerate(grup))
        for r in ask_json(ON_ELEME_PROMPT.format(liste=liste), ON_ELEME_SEMA):
            try:
                out[int(r["no"])] = int(r["puan"])
            except (KeyError, TypeError, ValueError):
                pass
    eksik = [i for i in range(len(items)) if i not in out]
    if eksik:  # model bazı başlıkları atladıysa güvenli tarafta kal: tam incelemeye gönder
        for i in eksik:
            out[i] = 5
    return out
