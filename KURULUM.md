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
