# Eğitim Haber İzleyici: Kurulum (Faz 1)

MEB, ÖDSGM, ÖSYM, YÖK ve Resmî Gazete'yi her 10 dakikada bir kontrol eder. Önemli bir haber çıkarsa Telegram'a bildirim gönderir. Tamamen ücretsizdir ve GitHub'da çalışır, bilgisayarının açık olması gerekmez.

## Dosyalar
| Dosya | Görevi |
|---|---|
| `watcher.py` | İzleyici (ek kurulum gerektirmez, sadece Python) |
| `keywords.json` | Hangi haberin "önemli" sayılacağı. **Kelimeleri buradan düzenle.** |
| `.github/workflows/izleyici.yml` | Her 10 dakikada bir çalıştırır |
| `.github/workflows/erisim-testi.yml` | Sitelere GitHub'dan erişilebiliyor mu testi (elle çalıştırılır) |
| `state/seen.json` | Görülen haberler. İlk çalışmada kendiliğinden oluşur, dokunma. |

---

## 1. Telegram botu (5 dk)
1. Telegram'da **@BotFather**'a yaz, `/newbot` gönder, bota bir ad ver.
2. Verdiği **token**'ı kaydet (`123456:ABC...` gibi). Bu token bir şifredir, kimseyle paylaşma.
3. Yeni botunu aç ve ona herhangi bir mesaj yaz (örn. "merhaba").
4. Tarayıcıda şu adresi aç (TOKEN yerine kendi token'ını yaz):
   `https://api.telegram.org/botTOKEN/getUpdates`
   Çıkan yazıda `"chat":{"id":` kısmından sonraki sayı senin **chat id**'n.

## 2. GitHub deposu (5 dk)
1. github.com → sağ üstte **+** → **New repository**
2. Ad: örn. `egitim-haber-izleyici`, görünürlük **Public**. Public depoda Actions ücretsiz ve sınırsız. Token'lar Secrets'ta durduğu için başkaları göremez.
3. **Add file → Upload files** ile bu klasördeki her şeyi yükle. `.github` klasörü de yüklenmeli. Gizli klasör olduğu için Windows'ta görünmeyebilir; Dosya Gezgini'nde *Görünüm → Gizli öğeler* seçeneğini aç.

## 3. Gizli değişkenler
Depoda **Settings → Secrets and variables → Actions → New repository secret** ile iki değişken ekle:
- `TELEGRAM_BOT_TOKEN` → 1. adımdaki token
- `TELEGRAM_CHAT_ID` → 1. adımdaki chat id

## 4. Erişim testi
**Actions** sekmesi → soldan **Erişim testi** → **Run workflow**. Bir dakika sonra sonuca tıkla:
- 5 kaynağın hepsinde ✅ varsa her şey hazır.
- ❌ olan varsa o site GitHub'ın yurt dışındaki sunucularını engelliyor demektir. Sonucu bana gönder, o kaynağı başka yoldan izleriz.

## 5. Başlat
**Actions → Haber izleyici → Run workflow**. İlk çalışmada mevcut haberler bildirim gönderilmeden kaydedilir ve Telegram'a "✅ izleyici kuruldu" mesajı gelir. Bundan sonra her 10 dakikada bir kendiliğinden çalışır.

---

## Ayar yapmak
`keywords.json` dosyasını GitHub'da kalem simgesine basarak düzenleyebilirsin:
- `yuksek` (+3), `orta` (+1), `dislama` (-5). Toplam puan `esik` değerine ulaşırsa bildirim gelir.
- Gereksiz bildirim geliyorsa ilgili kelimeyi `dislama`'ya ekle ya da `esik`'i yükselt. Önemli bir haber kaçtıysa kelimesini `yuksek`'e ekle.

## Bilinen sınırlar
- GitHub zamanlamayı birkaç dakika (bazen 15–20 dk) geciktirebilir.
- Puanlama yalnızca başlığa bakar. Faz 2'de Gemini haberin içeriğini okuyup daha akıllı karar verecek.
- Bir kaynak art arda 6 kez okunamazsa Telegram'a uyarı gelir (site yapısı değişmiş olabilir).
- X (Twitter) hesapları izlenmiyor. Ücretsiz okuma yolu yok, duyurular zaten sitelerde de yayınlanıyor.

---

## Faz 2: Gemini + otomatik video
`GEMINI_API_KEY` secret'ı eklendiğinde izleyici şöyle çalışır:
1. Tüm yeni haberlerin başlıkları tek bir toplu çağrıyla Gemini'ye sorulur (ön eleme). Ön puanı 5+ olanlar tam incelenir. Gemini hiç yanıt vermezse anahtar kelime puanı `aday_esik` ve üstü olanlar işlenir; haber kaybolmaz.
2. Gemini haberin tam metnini okuyup 1–10 arası önem puanı verir:
   - **7 ve üstü:** Senaryo yazılır, ikinci bir Gemini çağrısı senaryoyu haberle karşılaştırır, edge-tts ile seslendirilir, HyperFrames ile 9:16 video render edilir, video Telegram'a gelir.
   - **5–6:** Yalnızca yazılı özet gelir.
   - **4 ve altı:** Atlanır (Actions kayıtlarında görünür).
3. Senaryoda haberle uyuşmayan bir bilgi bulunursa Telegram mesajında **⚠️ Kontrol uyarısı** çıkar. Yayınlamadan önce mutlaka bak.

**Elle deneme:** Actions → **Video deneme** → Run workflow → haber linkini yapıştır. Video Telegram'a gelir, ayrıca çalışma sayfasından indirilebilir.

| Dosya | Görevi |
|---|---|
| `pipeline.py` | Haber metni → Gemini → video → Telegram |
| `gemini.py` | Önem puanı, senaryo ve doğruluk kontrolü (model otomatik seçilir; `GEMINI_MODEL` ile sabitlenebilir) |
| `tts.py` | Türkçe seslendirme (ses: `tr-TR-AhmetNeural`, kadın sesi için `tr-TR-EmelNeural`) |
| `video.py` | Matematikle Barış tasarımında video şablonu |
| `video_assets/logo.png` | Videodaki MB logosu |
| `video_assets/fonts/` | Sitedeki yazı tipleri (Baloo 2, Nunito) |

Video tasarımı matematiklebaris.net ile aynıdır (kareli kâğıt zemin, nane/sarı vurgular). Senaryo velilere hitap eder; videonun sonunda haberin yayımlandığı site adresi söylenir ve ekranda gösterilir.

## Zamanlama ve raporlar
- İzleyiciyi **cron-job.org** her 10 dakikada bir başlatır (GitHub'ın kendi zamanlayıcısı güvenilmez çıktığı için kapatıldı).
- Yeni haber yoksa depoya kayıt atılmaz.
- Her gün 20:00'den sonraki ilk çalışmada Telegram'a günlük rapor gelir. Rapor gelmediyse cron-job.org'da görevin çalıştığını kontrol et.
- Test: Actions → Haber izleyici → Run workflow → "test_url" kutusuna bir haber linki yaz; sistem o haberi yeni çıkmış gibi işler.
