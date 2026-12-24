# VideoToSlide

YouTube'daki ders videolarında gösterilen slaytları bulup tek bir PDF'e çeviren macOS uygulaması.

## İndir

| Mac | Dosya |
| --- | --- |
| Apple işlemcili (M1 ve sonrası) | [VideoToSlide-AppleSilicon.dmg](https://github.com/kursatkaankara/videotoslide/releases/latest/download/VideoToSlide-AppleSilicon.dmg) |
| Intel işlemcili | [VideoToSlide-Intel.dmg](https://github.com/kursatkaankara/videotoslide/releases/latest/download/VideoToSlide-Intel.dmg) |

macOS 13 ya da daha yenisi gerekir. İşlemcini Apple menüsü → **Bu Mac Hakkında** ekranında görebilirsin.

## Kurulum

1. İndirdiğin `.dmg` dosyasını aç, **VideoToSlide**'ı **Applications** klasörüne sürükle.
2. Uygulamayı aç. macOS "Apple doğrulayamadı" diye uyarırsa **Bitti**'ye bas.
3. **Sistem Ayarları → Gizlilik ve Güvenlik** ekranının altında **Yine de Aç**'a bas. Bu yalnızca ilk açılışta gerekir.

Uyarının nedeni uygulamanın ücretli Apple geliştirici hesabıyla imzalanmamış olması. Aynı izni Terminal'den vermek istersen:

```bash
xattr -dr com.apple.quarantine /Applications/VideoToSlide.app
```

## Kullanım

1. Video bağlantılarını sol üstteki kutuya yapıştır. Her satıra bir bağlantı yazabilir ya da oynatma listesi verebilirsin.
2. **Slaytları çıkar**'a bas. Bitince PDF, İndirilenler klasörüne kaydedilir.
3. İstersen sonucu düzelt ve **PDF'i güncelle**'ye bas:
   - İşareti kaldırılan slaytlar PDF'ten çıkar.
   - **Kırp**, ekranda slaydın yanında konuşmacı ya da çerçeve varsa yalnızca slaydı bırakır. Eğik çekilmiş perdeyi de düzeltir.
   - **Bu andaki kareyi ekle**, atlanan bir slaydı verdiğin zamandan alır.

Zoom kayıtlarındaki gibi köşede sürekli konuşmacı görünüyorsa **Ayarlar → Konuşmacı resmini kapat** seçeneğini aç. Konuşmacının üstüne desen gelir, slaydın kalanı değişmez. Başta kapalıdır. Bitmiş bir videoda da açıp kapatabilirsin, sonra **PDF'i güncelle**'ye bas.

Çok fazla ya da çok az slayt çıkarsa **Ayarlar → Slayt ayırma** seçeneğini değiştirip **Slaytları yeniden bul**'a bas. Video yeniden indirilmez.

## Nasıl çalışır?

Düzenli aralıkla ekran görüntüsü almak aynı slaydı onlarca kez kaydeder. Uygulama bunun yerine videonun içeriğini karşılaştırır:

- Sürekli hareket eden bölgeleri (konuşmacı penceresi) yok sayar.
- Yalnızca *kalıcı* değişiklikleri yeni slayt sayar. Fare imleci ya da perdenin önünden geçen biri slayt değişimi sayılmaz.
- Maddeleri tek tek açılan slaytların son halini alır, geri dönülen slaytları tekrar eklemez.
- Her slayt için birkaç kareyi birleştirir. Böylece sıkıştırma bozuklukları ve imleç silinir.
- macOS'un metin tanımasıyla PDF'i aranabilir yapar. Türkçe tanıma macOS 15 ve sonrasında vardır.

Yalnızca görüntü indirilir, ses indirilmez. Video, uygulama kapanınca silinir. Açıklamada slayt dosyasına benzeyen bir bağlantı varsa uygulama onu da gösterir, çünkü slaytların aslı her zaman daha iyidir.

## Sorun giderme

- **"YouTube doğrulama istiyor":** Ayarlar → Tarayıcı oturumu'ndan YouTube'a giriş yaptığın tarayıcıyı seç.
- **Video indirilemiyor:** YouTube sık değişir. Uygulama, indirme motorunu (yt-dlp) açılışta kendisi günceller. Uygulamayı kapatıp açmak çoğu zaman yeter.
- **Kayıt dosyası:** `~/Library/Application Support/VideoToSlide/log.txt`

Videoları ve slaytları kendi çalışman için kullan. Paylaşmadan önce hak sahibinden izin al.

## Geliştirme

```bash
python3.13 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m videotoslide     # uygulamayı aç
python -m pytest -n 4      # testler
packaging/build.sh         # dist/ altında .app ve .dmg (yalnızca macOS)
```

Varsayılan dala gönderilen her kod değişikliği GitHub Actions'ta test edilir, iki Mac türü için derlenir ve `1.0.<derleme no>` sürümüyle [Releases](https://github.com/kursatkaankara/videotoslide/releases) altında yayınlanır. Yalnızca `.md` dosyaları değişirse yeni sürüm çıkmaz.

Uygulama [yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org) (GPL), [Deno](https://deno.com), [OpenCV](https://opencv.org), [ReportLab](https://www.reportlab.com), [pywebview](https://pywebview.flowrl.com) ve [DejaVu](https://dejavu-fonts.github.io) yazı tipini kullanır.
