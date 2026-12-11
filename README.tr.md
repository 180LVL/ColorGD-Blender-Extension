<div align="center">

# ColorGD — Blender Extension

**Blender içinde profesyonel renk düzenleme (color grading) stüdyosu**
— fotoğraflar, video dosyaları ve Blender render'ları için.

[English](README.md) · [Kurulum](#kurulum) · [Kullanım kılavuzu (İngilizce)](colorgd/docs/USER_MANUAL.md) · [Sürüm notları](colorgd/docs/RELEASE_NOTES.md)

![ColorGD Studio](docs/images/studio.png)

</div>

ColorGD, Blender'ı bir renk düzenleme stüdyosuna çevirir: **F10**'a
bastığınızda medya havuzu, GPU görüntüleyici, renk tekerlekleri, eğriler,
ölçüm araçları (scope), zaman çizelgesi ve denetçi paneli açılır; hepsi
Blender'ın kendi alanlarıyla kurulmuştur. Her şey **tahribatsızdır**: kaynak
dosyalar asla değiştirilmez, Blender'ın renk yönetimine dokunulmaz.

## Özellikler

**Renk düzenleme**
- Lift / Gamma / Gain / Offset ve Log tekerlekleri, beyaz dengesi, kontrast ve pivot, HDR bölgeleri
- Eğriler ve Hue-vs eğrileri, renk karıştırıcı, seçici (HSL anahtarlama), klip başına dört maske (power window)
- LUT (`.cube` 1D / 3D), efektler (film görünümü, gren, parlama, halation, vinyet, keskinleştirme…), gamut sıkıştırma
- Uzamsal gürültü azaltma, cilt güzelleştirme ve kamera + nesne hareketini telafi eden **zamansal gürültü azaltma**
- Renk anahtar kareleri, hazır ayar kütüphanesi, ölçülen görüntü istatistiklerinden Otomatik Renk

**Takip ve çekimler**
- Maskelerde **düzlemsel takip**: konum, ölçek, dönüş veya tam perspektif; hareket tahmini, ani kamera savrulmasından sonra yeniden bulma, bulanık / kapanan karelerin köprülenmesi
- **Sahne tespiti**: sert kesmeler, geçişler (3–7 karelik kısa olanlar dahil), kararmalar ve silme (wipe) geçişleri videoyu kendi renkleri olan çekimlere böler
- Referans çekime **Çekim Eşleştirme**, tüm klip ve çekimlerin lightbox görünümü, referansla bölmeli karşılaştırma

**Renk bilimi ve teslim**
- 15 giriş / 9 çıkış renk uzayı, HDR10 (PQ) ve HLG çözme, ton eşleme, ST 2086 / MaxCLL meta verili 10-bit HDR dışa aktarma
- 24 yamalı **renk kartı kalibrasyonu** (ΔE2000 raporu) ve otomatik kart bulma — küçük, döndürülmüş veya kısmen kapalı kartlar dahil
- ASC CDL içe / dışa aktarma, printer lights, false color, kadraj kılavuzları, Teslim QC (EBU R103)
- PNG / JPEG / TIFF / EXR, sesli H.264 / H.265 / ProRes / DNxHR, HD'den 8K DCI'ya teslim boyutları, LUT dışa aktarma
- Blender'ın render ettiği her karenin renklendirilmiş kopyası; yeniden bağlama ve çökme kurtarmalı `.colorgd` projeleri
- İngilizce ve Türkçe arayüz

## Kurulum

1. [Releases](https://github.com/180LVL/ColorGD-Blender-Extension/releases) sayfasından `colorgd-1.0.1.zip` dosyasını indirin
   (veya aşağıdaki gibi kendiniz derleyin).
2. Blender → *Edit → Preferences → Get Extensions* → ▾ menüsü → **Install from Disk…** → ZIP'i seçin.
3. Video için [FFmpeg](https://ffmpeg.org/download.html) kurun; `PATH`'te değilse `bin` klasörünü
   *Preferences → ColorGD → Paths* bölümüne girin. Görseller FFmpeg olmadan çalışır.
4. **F10** ile ColorGD Studio'yu açın, *Media → Import Media* ile dosya ekleyin.
5. Türkçe arayüz için Blender dilini Türkçe yapın (*Preferences → Interface → Translation*).

## Gereksinimler

| | |
|---|---|
| Blender | 4.2 veya üstü (4.2'den 5.3'e kadar tüm sürümler test edildi, aşağıya bakın) |
| İşletim sistemi / GPU | Windows 10 (NVIDIA RTX 2070), OpenGL ve Vulkan ile test edildi; macOS, Linux ve Metal henüz test edilmedi |
| FFmpeg | İsteğe bağlı, video için |

## Test edilen Blender sürümleri

ColorGD, release ZIP'inden kurularak 4.2'den 5.3'e kadar bütün Blender
sürümlerinde baştan sona test edildi ve hepsinde çalışıyor:

| Blender | Sonuç |
|---|---|
| 4.2.23 LTS | ✅ çalışıyor |
| 4.3.2 | ✅ çalışıyor |
| 4.4.3 | ✅ çalışıyor |
| 4.5.17 LTS | ✅ çalışıyor |
| 5.0.1 | ✅ çalışıyor |
| 5.1.2 | ✅ çalışıyor |
| 5.2.5 LTS | ✅ çalışıyor |
| 5.3.1 | ✅ çalışıyor (orada Blender'ın varsayılan GPU arka ucu Vulkan) |

Her sürümde eklenti ZIP'i doğrulanıp kuruldu, ardından tüm Blender testleri hem
kurulu eklentiden hem kaynak koddan çalıştırıldı: her format ve codec'te görsel /
video içe ve dışa aktarma (geri okunup grade ile karşılaştırıldı), HDR10 / HLG,
render entegrasyonu, GPU/CPU uyumluluğu ve fare / klavye olaylarıyla 62 adımlı
stüdyo testi. Windows 10, NVIDIA RTX 2070.

## Testler

241 birim testi (Blender gerekmez), 19 arka plan testi, 101 GPU/CPU uyumluluk
testi ve fare / klavye olaylarıyla stüdyoyu kullanan 62 adımlı arayüz testi.
Ayrıntılar: [CONTRIBUTING.md](CONTRIBUTING.md#tests).

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest tests/unit -q
```

`tools/field_test.py` kendi görüntünüz üzerinde kesme tespiti, takip ve zamansal
gürültü azaltmayı çalıştırır; JSON rapor ve temas sayfaları yazar:

```powershell
python tools/field_test.py klibim.mp4 --out saha_raporu
```

## Bilinen sınırlamalar

Tam liste [sürüm notlarında](colorgd/docs/RELEASE_NOTES.md#known-limitations).
Kısaca: Blender'ın compositor düğümlerinde renk düzenleme yok; kesme tespiti,
pencere takibi ve zamansal gürültü azaltma bir gerçek kısa film (*Tears of
Steel*) ve bir test dizisi (*park_joy*) üzerinde denendi, kart bulma ve geçişler
yalnızca üretilmiş görüntülerle; yalnızca Windows / OpenGL test edildi.

## Lisans

ColorGD özgür yazılımdır; Blender gibi
[GNU GPL v3.0 veya sonrası](LICENSE) ile lisanslanmıştır.
