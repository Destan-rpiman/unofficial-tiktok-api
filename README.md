# unofficial-tiktok-api

Python ile TikTok özel mesajları ve medya ekleri için deneysel bir araç. Kendi hesabınızın Firefox/Cookie-Editor JSON dışa aktarımını okur; OpenClaw gerektirmez. TikTok'un resmi veya desteklenen API'si değildir.

**Textual terminal:** koyu tema, turkuaz/pembe vurgular, yerel JSON bekleme,
onaylı gönderim ve manuel sohbet geçmişi. Cookie bulunmadan ve **Bağlan**
seçilmeden TikTok'a istek yapılmaz. Firefox girişini ve eklenti kurulumunu
kullanıcı tamamlar; araç tarayıcı profilini veya panoyu okumaz.

## Kurulum

Windows, Linux veya macOS üzerinde Python 3.10 veya üzeri gerekir.

Windows / PowerShell (aktivasyon veya execution-policy değişikliği gerekmez):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe tiktok.py
```

Linux / macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python tiktok.py
```

## Terminal

`python tiktok.py` veya kurulumdan sonra `unofficial-tiktok-tui` terminali açar.
`python tiktok.py tui` de aynı arayüzü açar; eski CLI komutları korunmuştur.

- Soldaki **Firefox → TikTok** ve **Cookie-Editor eklentisi** düğmeleri yalnızca
  ilgili resmi sayfaları Firefox'ta açar. Firefox otomatik giriş yapmaz.
- Cookie JSON yolu değiştirilebilir. Dosya yokken, eksikken veya placeholder
  içerirken arayüz bekler. Hazır JSON bulmak, oturumun sunucuda geçerli olduğu
  anlamına gelmez; **Bağlan** bunu tek sefer doğrular.
- `@kullanici` yazıp **Doğrula** veya **Geçmişi oku** seçin. Geçmiş okuma manuel,
  tek sayfa ve en fazla 20 gelen mesajdır; anlık mesaj aboneliği değildir.
- Metin, fotoğraf veya deneysel ses seçin. Gönderimden önce alıcı/tür onayı
  gösterilir. Sunucu kabulü okunma/oynatılma kanıtı değildir.
- Belirsiz gönderimden sonra yeniden gönderim kilitlenir. Önce Firefox'ta
  sohbeti kontrol edin; yalnızca durum netleşince oturumu kilitleyip yeniden
  bağlanın. Uygulamayı zorla kapatmak teslimatı belirsiz bırakabilir.
- **Oturumu kilitle** ekrandaki geçmişi ve taslağı temizler; cookie dosyasını
  silmez, TikTok oturumunu sunucu tarafında iptal etmez.
- Kısayollar: `Ctrl+R` geçmiş, `Ctrl+S` gönderim onayı, `Ctrl+L` kilitle,
  `Ctrl+Q` çıkış. Ağ işlemi sürerken ikinci işlem başlatılmaz.

Geniş terminalde iki sütun, dar terminalde kaydırılabilir tek sütun kullanılır.
80×24 terminal kullanılabilir; 120×40 veya üzeri daha rahattır.

## Firefox ile cookie JSON'unu alın

1. [Firefox'u indirin](https://www.mozilla.org/firefox/new/).
2. Firefox için [Cookie-Editor eklentisini kurun](https://addons.mozilla.org/firefox/addon/cookie-editor/). Proje sitesi: [cookie-editor.com](https://cookie-editor.com/).
3. Firefox'ta [tiktok.com](https://www.tiktok.com/) adresini açıp kendi hesabınıza giriş yapın.
4. TikTok sekmesi açıkken Cookie-Editor'a tıklayın. **Export → JSON** ile bu sitenin cookie'lerini dışa aktarın.
5. Çıktıyı bu proje klasöründe **`cookies.json`** olarak kaydedin. Araç Cookie-Editor'ın `name`, `value`, `domain` alanlarını içeren JSON listesini doğrudan okur. Dışa aktarılan listenin tamamını kullanın.

`cookies.example.json` yalnızca placeholder içerir; gerçek oturum içermez. Dosyayı isterseniz şablon olarak kopyalayabilirsiniz, ancak çalışması için kendi dışa aktarımınız gerekir:

```bash
cp cookies.example.json cookies.json
# Ardından dosyanın içeriğini kendi Cookie-Editor JSON çıktınızla değiştirin.
chmod 600 cookies.json
```

Cookie'ler hesabınıza erişim sağlar. Bunları paylaşmayın veya GitHub'a yüklemeyin.
JSON'u terminale veya issue'ya yapıştırmayın; dosya yolunu seçin. `.gitignore`,
örnek hariç JSON'ları, tarayıcı profillerini, HAR dökümlerini, medya dosyalarını,
ortam dosyalarını ve özel işlem kayıtlarını dışarıda tutar. Başka isim/uzantıyla
kaydettiğiniz sırları otomatik tanımayı garanti etmez; `git add -f` kullanmayın.

POSIX'te yeni işlem/medya dosyaları özel izinlerle oluşturulur. Windows'ta dosya
koruması NTFS ACL'lerine dayanır; `chmod` özel ACL sağlamaz. Cookie ve özel
çıktıları yalnızca kendi kullanıcınızın eriştiği, paylaşılmayan bir klasörde
tutun. Sadece cookie dosyası belleğe alınır; terminal mesaj geçmişini diske
yazmaz. Gönderim koruması için `.state/` içinde kimlik/hash ve makbuz tutulur.

## Kullanım

Alıcıyla daha önce açılmış, hesabınıza ait özel bir TikTok sohbeti bulunmalıdır. Araç `@kullanıcı` adını bu sohbetlerdeki katılımcılardan doğrular; yeni sohbet veya grup oluşturmaz.

Metin gönderin:

```bash
python tiktok.py sendto @kullanici "Merhaba!"
```

Fotoğraf gönderin:

```bash
python tiktok.py sendto @kullanici --img ./foto.png
```

PNG/JPEG, en fazla 10 MiB. Fotoğraf ve metin aynı komutta birleştirilmez; bunları iki ayrı mesaj olarak gönderin.

Başka bir JSON dosyası seçin:

```bash
python tiktok.py --cookies /dosya/yolu/cookies.json sendto @kullanici "Merhaba!"
```

Mesaj göndermeden alıcıyı doğrulayın:

```bash
python tiktok.py sendto @kullanici "Merhaba!" --dry-run
```

Kararlı istek kimliği kullanın:

```bash
python tiktok.py sendto @kullanici "Merhaba!" --request-id merhaba-001
```

Aynı kimlik ve içerikle tekrar çağırırsanız kabul edilmiş işlem tekrar gönderilmez. Süre aşımı veya kesinti olmuşsa araç belirsiz işlemi otomatik tekrarlamaz. Kimlik belirtilmezse yeni bir tane üretilir ve gönderimden önce yazdırılır. `.state/` klasörünü silmek bu korumayı kaldırır.

Deneysel ses dosyası gönderimi:

```bash
python tiktok.py sendto @kullanici --voice ./ses.mp3
```

Bu yolun protokolü kaynaklardan uygulanmış ve çevrimdışı test edilmiştir; gerçek TikTok hesabında ses yükleme/gönderme ve karşı tarafta çalma **henüz doğrulanmadı**. MP3, Opus/Vorbis Ogg, WAV ve M4A girdileri desteklenir; en fazla 10 MiB. Bu araç ses sentezlemez; TTS ile hazırladığınız yerel dosyayı kullanabilirsiniz.

Gelen mesajları ve medya türlerini okuyun:

```bash
python tiktok.py receive @kullanici --limit 20
```

Yalnızca bu kişinin doğrulanan özel sohbetindeki son 1–50 mesajlık geçmiş
sayfası incelenir; sizin gönderdiğiniz mesajlar sonuçlara alınmaz. Varsayılan
çıktı metin, mesaj numarası, zaman ve medya türlerini içerir. İmzalı indirme
URL'leri, protobuf alanları ve şifre çözme anahtarları yazdırılmaz.

Fotoğraf, sticker görselleri ve desteklenen ses eklerini indirin:

```bash
python tiktok.py receive @kullanici --limit 50 --download-dir ./downloads
```

Fotoğraf şifresini çözme, PNG/JPEG/GIF/WebP sticker görselleri ve çözülmüş CDN
URL'si bulunan şifresiz ses dosyaları desteklenir. Dosyalar yalnızca seçilen
kişinin mesajlarından indirilir; oturum cookie'leri CDN'ye aktarılmaz.
Her mesajın toplam indirmesi en fazla 10 MiB'dır. Dosyalar özel izinlerle
kaydedilir; `downloads/` Git tarafından dışlanır. Sticker veya ses şifreliyse ya da mesaj
yalnızca çözümlenmemiş bir medya kimliği içeriyorsa indirme açık hata verir.
Bir ek indirilemezse diğer mesajlar çıktıda kalır, `state: "partial"` döner
ve komutun çıkış kodu 1 olur. Bu komut tek geçmiş okumasıdır; otomatik izleme
veya yeni mesajların kesintisiz yakalanması anlamına gelmez.

Yerel TikTok sticker gönderim komutu:

```bash
python tiktok.py sendto @kullanici --sticker 12345
```

**Bu sürümde yerel sticker gönderimi desteklenmiyor.** Tam sticker oluşturma
ve gönderim protokolü doğrulanmadığı için komut `STICKER_SEND_UNSUPPORTED`
hatası döndürür; fotoğraf göndererek sticker göndermiş gibi davranmaz.
Sticker alma ve sticker görselini indirme ayrı olarak desteklenir.

İsterseniz `tiktok.py` dosyasını `isim.py` olarak yeniden adlandırıp `python isim.py sendto @kullanici "mesaj"` şeklinde çalıştırabilirsiniz. `tiktok_api/` klasörü aynı yerde kalmalıdır. Kurulumdan sonra `unofficial-tiktok sendto ...` komutu da kullanılabilir.

## Doğrulama durumu

- Metin gönderimi: geliştirme hesabında TikTok sunucu makbuzuyla doğrulandı.
- PNG fotoğraf gönderimi: geliştirme hesabında sunucu makbuzu ve sohbet geçmişiyle doğrulandı. Alıcının resmi açtığı doğrulanmadı.
- Gelen görsel/ses/sticker eklerini ayıklama, fotoğraf şifresini çözme ve `receive` komutu: kaynaklara dayalı, ağ sınırları taklit edilerek test edildi; gerçek gelen medya dosyasıyla doğrulanmadı. Şifreli ses ve URL'si çözümlenmemiş ekler desteklenmiyor.
- Yerel ses mesajı gönderimi: deneysel; canlı doğrulama bekliyor.
- Yerel sticker gönderme ve TikTok genel sticker araması: desteklenmiyor. `search_stickers(..., catalog=...)` yalnızca çağıranın sağladığı gözlenmiş sticker kataloğunu arar.
- Gerçek zamanlı mesaj alımı: bu sürümün CLI kapsamına dahil değil. Eski WebSocket bağlantı parametreleri HTTP 400 verdi; anlık alım garantisi verilmez.
- TTS/STT motoru, bot, AI modeli veya OpenClaw bağımlılığı: yok.

Başarılı çıktı, TikTok sunucusunun mesajı kabul ettiğini gösterir; okunma veya oynatılma makbuzu değildir. Cookie süresi dolabilir ve TikTok'un belgelenmemiş protokolü değişebilir.

## Testler

```bash
python -m unittest discover -s tests -p 'test_*.py'
python tiktok.py --help
```

Testler sentetik cookie ve mesajlar kullanır; TikTok'a gerçek mesaj göndermez.
Textual headless testleri JSON bekleme, bağlantı onayı, hata gizleme,
gönderim onayı/iptali, belirsiz teslimat kilidi, manuel geçmiş ve dar terminali
kapsar. Windows'ta symlink oluşturma izni yoksa üç gerçek symlink testi atlanır;
reparse-point ve dosya kimliği kontrolleri ayrıca sentetik olarak test edilir.

## Kaynak ve lisans

MIT lisansı ve kaynak atıfları [LICENSE](LICENSE) ve [NOTICE.md](NOTICE.md) dosyalarında korunmuştur. Protokol kanıtları [PROTOCOL.md](PROTOCOL.md) dosyasındadır. Bu repo gerçek cookie, özel mesaj geçmişi, hesap numarası veya oturum veritabanı içermez.
