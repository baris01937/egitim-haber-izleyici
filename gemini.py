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
_model_cache: str | None = None


def enabled() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY"))


def _req(path: str, body: dict | None = None, timeout: int = 240) -> dict:
    key = os.environ["GEMINI_API_KEY"]
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{API}/{path}", data=data,
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 503) and attempt < 3:  # hız limiti / geçici hata: bekle, tekrar dene
                time.sleep(20 * (attempt + 1))
                continue
            raise GeminiHTTPError(e.code, e.read()[:400]) from None
        except (TimeoutError, urllib.error.URLError) as e:  # yavaş yanıt / ağ hatası: tekrar dene
            if attempt < 3:
                print(f"  Gemini zaman aşımı/ağ hatası ({e}); tekrar deneniyor...")
                time.sleep(5)
                continue
            raise RuntimeError(f"Gemini yanıt vermedi: {e}") from None
    raise RuntimeError("Gemini yanıt vermedi")


class GeminiHTTPError(RuntimeError):
    def __init__(self, code: int, body: bytes):
        super().__init__(f"Gemini HTTP {code}: {body!r}")
        self.code = code


def model() -> str:
    """En yeni kararlı 'flash' modelini seç (lite / önizleme / ses / görsel modelleri hariç)."""
    global _model_cache
    if _model_cache:
        return _model_cache
    if os.environ.get("GEMINI_MODEL"):
        _model_cache = os.environ["GEMINI_MODEL"]
        return _model_cache
    names = []
    for m in _req("models?pageSize=200").get("models", []):
        n = m["name"].removeprefix("models/")
        if "generateContent" not in m.get("supportedGenerationMethods", []):
            continue
        if "flash" not in n or re.search(r"lite|tts|image|audio|live|thinking|embedding|exp|preview|latest", n):
            continue
        v = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
        if v:
            names.append((float(v.group(1)), -len(n), n))
    if not names:
        raise RuntimeError("Uygun Gemini flash modeli bulunamadı; GEMINI_MODEL ile elle belirt.")
    _model_cache = max(names)[2]
    print(f"Gemini modeli: {_model_cache}")
    return _model_cache


def ask_json(prompt: str, schema: dict) -> dict:
    m = model()
    gen = {"temperature": 0.3, "responseMimeType": "application/json", "responseSchema": schema}
    # Düşünen modellerde düşünmeyi kıs: hem hızlı hem ücretsiz kotayı az harcar.
    # Model bu ayarı tanımazsa (HTTP 400) ayarsız tekrar denenir.
    thinking = [{"thinkingLevel": "low"}, {"thinkingBudget": 512}, None]
    for t in thinking:
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {**gen, **({"thinkingConfig": t} if t else {})}}
        try:
            r = _req(f"models/{m}:generateContent", body)
            break
        except GeminiHTTPError as e:
            if e.code != 400 or t is None:
                raise
            print(f"  thinkingConfig {t} desteklenmiyor, başka ayarla deneniyor")
    text = "".join(p.get("text", "") for p in r["candidates"][0]["content"]["parts"])
    return json.loads(text)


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
        "kapanis": {"type": "STRING", "description": "Kısa kapanış cümlesi, en fazla 14 kelime"},
    },
    "required": ["puan", "neden", "ozet", "baslik", "kanca", "maddeler", "kapanis"],
}

ANALIZ_PROMPT = """Sen "Matematikle Barış" adlı, ortaokul ve lise öğrencilerine yönelik bir eğitim hesabının içerik editörüsün.
Aşağıda resmi bir kurumun ({kaynak}) yayımladığı bir haber/duyuru var.

1) Bu haberin ortaokul-lise öğrencileri ve velileri için önemini 1-10 arası puanla.
   9-10: LGS/YKS tarihleri, sonuçlar, tatil/karne tarihleri, sınav sistemi veya müfredat değişikliği gibi doğrudan etkileyen gelişmeler.
   5-8: Faydalı ama acil olmayan bilgiler (örnek sorular, kılavuzlar, başvuru hatırlatmaları).
   1-4: Protokol, ziyaret, tören, personel, üniversite iç yönetmeliği gibi öğrenciyi doğrudan ilgilendirmeyen haberler.
2) 30-45 saniyelik dikey kısa video için Türkçe senaryo yaz: kanca, 2-4 madde, kapanış.

KESİN KURALLAR:
- Sadece haber metninde açıkça yazan bilgileri kullan. Tarih, saat, sayı, isim UYDURMA; metinde yoksa yazma.
- Tarihleri metindeki gibi yaz (örn. "13 Haziran 2027").
- Kişisel yorum, tahmin, siyasi ifade yok. Sade, samimi, öğrenciye hitap eden dil ("sen" dili).
- Kapanış cümlesi kaynağa yönlendirsin (örn. "Ayrıntılar MEB'in resmi sitesinde.") ve takip çağrısı içerebilir.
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


def analyze(kaynak: str, baslik: str, url: str, metin: str) -> dict:
    return ask_json(ANALIZ_PROMPT.format(kaynak=kaynak, baslik=baslik, url=url, metin=metin[:15000]),
                    ANALIZ_SEMA)


def verify(metin: str, senaryo: dict) -> dict:
    s = json.dumps({k: senaryo[k] for k in ("baslik", "kanca", "maddeler", "kapanis")}, ensure_ascii=False, indent=1)
    return ask_json(KONTROL_PROMPT.format(metin=metin[:15000], senaryo=s), KONTROL_SEMA)
