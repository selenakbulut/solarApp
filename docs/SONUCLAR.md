# Ölçülen sonuçlar

Bu sayfa, projede **gerçek üretim verisiyle ölçülmüş** sonuçları, nasıl ölçüldüklerini ve
sınırlamalarını özetler. Sahalar: Butimanu Land 1, 2 ve 3 (Romanya, birbirine komşu). Üretim verisi
repoda yoktur; sonuçlar yüzde olarak verilmiştir.

## Ölçüm yöntemi

- **Dönem:** 12–16 Aralık 2026 (kış; 5 gün), Butimanu Land 1–3.
- **Çekimler:** her hedef gün için iki tahmin. Biri bir gün önce 18:00'de (gün öncesi), diğeri aynı
  gün 08:00'de (gün içi, yalnız sonraki saatler). Toplam 3 saha × 5 gün × 2 çekim × 3 kaynak =
  **90 karşılaştırma**.
- **Ölçütler:**
  - *gerçek/tahmin* = Σ gerçek / Σ tahmin. %100'ün üstü, modelin gerçeğin altında tahmin ettiğini
    gösterir.
  - *günlük sapma* = |1 − gerçek/tahmin|.
  - *saatlik sapma* = Σ |gerçek − tahmin| / Σ gerçek.
- **Saatler:** Romanya yerel saati, aralık başı. Sayaç verisi TSİ geldiği için saatler
  dönüştürüldü (kışın TSİ − 1 saat).

## 1. Hava tahmini kaynaklarının karşılaştırması

| Kaynak | Günlük sapma (gün öncesi 18:00) | Saatlik sapma (gün öncesi) | Günlük sapma (gün içi 08:00) | Saatlik sapma (gün içi) |
|---|---|---|---|---|
| **Visual Crossing** | **%21** | **%46** | **%20** | **%47** |
| Open-Meteo | %32 | %58 | %27 | %59 |
| MET Norway | %58 | %111 | — | — |

- Visual Crossing, günlük toplamda gün öncesi çekimlerin 11/15'inde, gün içi çekimlerin 13/15'inde
  en iyi kaynaktı.
- Kaynakların ortalaması (üçlü ya da Open-Meteo + Visual Crossing) Visual Crossing'i tek başına geçemedi.
- MET Norway Romanya'da ışınım vermiyor. Işınım bulut örtüsünden türetildiği için (Haurwitz +
  Kasten–Czeplak) sapması büyük.
- **Karar:** Visual Crossing birincil kaynak, Open-Meteo yedek kaynak oldu.

## 2. Kar ve buz kuralı (v2.1)

**Sorun:** 14–16 Aralık'ta bütün kaynaklar üretimi olduğundan fazla tahmin etti.

**Teşhis:** Visual Crossing'in geçmiş (istasyon gözlemli) verisi ile gerçek üretim karşılaştırıldı.
Land 1'de, temiz panel referansı olarak açık bir günün (13 Aralık) "üretim / panel ışınımı" oranı kullanıldı.
Bu oran gün boyunca ±%3 sabitti.

- **15 Aralık, kar:** Gece ve sabah 0–1 °C'de 1,1 cm kar yağdı. Kayıp oranı 08:00'de 0,16,
  09:00'da 0,49, 10:00'da 0,78 oldu; panel 11:00'e kadar açıldı.
- **16 Aralık, kırç:** Hava −1 °C, çiy noktasına yakın ve puslu/kapalıydı. Gözlenen ışınım açık güne
  yakındı ama üretim bunun dörtte biri kadardı. Kayıp oranı 0,20–0,30 arasında kaldı; sıcaklık
  0 °C'yi geçince normale döndü.

**Kural:**

- **Kar:** Yalnız 1 °C veya daha soğukken panelde birikir; 0,5 cm taze kar paneli tamamen örter.
  Kar yağmazken ve T > −ışınım/80 olduğunda (NREL kayma koşulu) saatte %25 açılır.
- **Kırağı/kırç:** T ≤ 0 °C ve T − çiy noktası ≤ 1,5 °C olduğunda devreye girer. Açık gökyüzünde
  çarpan ×0,80, kapalı havada ×0,25'tir. 0 °C'nin üstündeki her saatte kayıp yarıya iner.

**Kalibrasyon uyumu (gözlem verisiyle):**

| | Gözlenen kayıp | Kuralın verdiği |
|---|---|---|
| Kar, 08 / 09 / 10 | 0,16 / 0,49 / 0,78 | 0,25 / 0,50 / 0,75 |
| Kırç, 08–12 | 0,19–0,31 | 0,25 |

**Geriye dönük test (kayıtlı tahminler, aynı hava girdisi, yalnız kural değişti):**

| Kaynak, çekim | Saatlik sapma: eski → yeni | İyileşen / kötüleşen |
|---|---|---|
| Visual Crossing, gün öncesi | %46 → %40 | 9 / 0 |
| Visual Crossing, gün içi | %47 → %40 | 9 / 0 |
| Open-Meteo, gün içi | %59 → %48 | 9 / 0 |
| Open-Meteo, gün öncesi | %58 → %53 | 9 / 0 |
| MET Norway, gün içi | %57 → %52 | 3 / 0 |
| MET Norway, gün öncesi | %111 → %107 | 7 / 0 |

- Toplamda 90 karşılaştırmanın **46'sında hata azaldı, hiçbirinde artmadı**. Kuralın tetiklenmediği
  12 ve 14 Aralık'ta sonuçlar değişmedi.
- İlk sürüm, +3 °C'de kar gösteren bir tahminde yanlış tetiklendi. Bu yüzden kara "≤1 °C'de
  tutunur" koşulu eklendi.
- Örnek: 16 Aralık'ta Open-Meteo'nun gün içi tahmininde gerçek/tahmin oranı %56'dan %94'e çıktı.

## 3. Diğer bulgular ve düzeltmeler

- **Visual Crossing gün doğumu/batımı:** Batış saatinin ışınımı hep 0, doğuş saatininki ise çok
  yüksek geliyordu. Bu saatler, komşu saatin açıklık oranı × o saatin açık gök değeri ile yeniden
  hesaplanıyor.
- **Open-Meteo modeli:** `best_match` Romanya'da `icon_seamless` (ICON-EU) ile %100 aynı çıktı.
  Tutarlılık için model sabitlendi.
- **15 dakikalık veri:** Romanya, Open-Meteo'nun gerçek 15 dakikalık modellerinin (ICON-D2, AROME)
  alanı dışında; `minutely_15` saatlik veriden ara değerleniyor. Bu yüzden kendi bölme yöntemimiz
  geliştirildi.

## 4. Devam eden çalışma: 15 dakikalık tahmin

- Üç yöntem aynı anda üretiliyor: Open-Meteo'nun kendi 15 dakikalık verisi, Open-Meteo saatlik
  tahmininin akıllı bölmesi ve Visual Crossing saatlik tahmininin akıllı bölmesi.
- `tools/ceyrek_degerlendirme.py` bunları 15 dakikalık gerçek üretimle puanlıyor (nMAE, sapma,
  gerçek/tahmin).
- **Gözlem:** 15 dakikada bir yapılan çekimlerde Open-Meteo verisi yaklaşık 3 saatte bir değişti;
  yeni kayıtların çoğunu Visual Crossing güncellemeleri tetikledi. Daha sık çekim tek başına başarıyı
  artırmıyor.
- Veri toplama başlatıldı. **Henüz sonuç yok**; karar için en az 5–7 günlük veri gerekiyor.

## Sınırlamalar

- Yalnız 5 kış günü ve birbirine komşu 3 saha (hava koşulları neredeyse aynı). Sonuçlar mevsim ve
  bölge değiştikçe yeniden doğrulanmalı.
- Kar/buz kuralı, test edildiği günlerin ikisinden kalibre edildi. Bu yüzden geriye dönük test
  **iyimserdir**; asıl ölçüt yeni kış günleridir.
- İstasyonlar sahadan 23–26 km uzakta; parçalı bulutlu saatlerde saatlik ışınım sahayı tam temsil
  etmiyor.
