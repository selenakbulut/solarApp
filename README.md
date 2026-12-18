# GES Üretim Tahmini

Güneş enerjisi santralleri (GES) için **saatlik ve 15 dakikalık üretim tahmini** yapan, üç hava
tahmini kaynağını karşılaştıran ve her tahmini gerçekleşen üretimle puanlayan web uygulaması.
FastAPI + SQLite backend, React/Vite arayüzü ve ölçüm/kalibrasyon için komut satırı araçlarından oluşur.
Staj sırasında, şirketin Türkiye ve Romanya'daki sahaları için geliştirildi.

*English summary: A solar PV production forecasting app (FastAPI, SQLite, React). It started as a
single-site hourly forecaster in Turkey and grew into a multi-site, multi-source system for plants in
Romania. It pulls forecasts from Open-Meteo, Visual Crossing and MET Norway, converts irradiance to the
panel plane, models production with temperature and loss terms, and scores every stored forecast
against metered output. Measured on real data: Visual Crossing was the most accurate source, and a
snow/frost loss rule calibrated from station observations reduced the error in 46 of 90 cases without
making any case worse. A clear-sky-index method for 15-minute forecasts is built and under evaluation.
Details: [docs/SONUCLAR.md](docs/SONUCLAR.md).*

## Projenin gelişimi

**1. Başlangıç: tek saha, Kentpark (Ankara) — Ekim–Kasım**
- Open-Meteo ile saatlik üretim tahmini. İlk sürüm Streamlit ile yazıldı, sonra FastAPI + React/Vite +
  SQLite mimarisine taşındı.
- Gerçek üretim yükleme (CSV/Excel, kWh/MWh, saat başı/sonu seçimi) ve tahmin–gerçek karşılaştırma
  ekranları: saatlik ve günlük başarı, MAE, RMSE, bias.
- Kentpark'ın kayıtlı tahminleri ve gerçek üretimiyle **model testi ekranı**. Gün batımı rampası,
  bulutlu öğle ve ikindi denemeleri burada sınandı; başarılı olanlar otomatik kural setine
  (`v2.1-kentpark-auto`) dönüştürüldü.

**2. Romanya sahaları ve çok kaynaklı yapı — Aralık**
- Butimanu Land 1, 2 ve 3 devreye girdi. Bu sahaların sayaç verisi TSİ, saha saati ise Romanya saati
  (yaz saati uygulanıyor). Bu yüzden zaman ekseni baştan **UTC tabanlı** kuruldu.
- **Visual Crossing** ve **MET Norway** ikinci ve üçüncü kaynak olarak eklendi. Her kaynak ortak
  bir biçime çeviren adaptörle bağlandı; ham hava verisi tahminle birlikte saklanıyor.
- Ticari kullanım için Open-Meteo'nun ücretli API'sine geçildi. Hava modeli `icon_seamless` olarak
  sabitlendi; Romanya'da `best_match` ile birebir aynı çıktı.
- Tahminleri 15 dakikada bir ya da belirli saatlerde (18:00 gün öncesi, 08:00 gün içi) toplayan,
  yalnızca hava verisi değişince kayıt açan araçlar yazıldı.

**3. Ölçüm, karar ve kalibrasyon**
- 3 saha × 5 gün × 2 çekim × 3 kaynak = 90 karşılaştırma ile kaynaklar puanlandı.
  **Karar: Visual Crossing birincil, Open-Meteo yedek kaynak.**
- Visual Crossing'in gün doğumu ve batımı saatlerindeki sistematik hatası düzeltildi.
- 14–16 Aralık'taki büyük fazla tahminin nedeni, istasyon gözlemleriyle **panel üzerindeki kar ve
  kırçta** bulundu. Bu gözlemlerden kalibre edilen **kar/buz kuralı** (`v2.1-kar-buz`) eklendi.

**4. 15 dakikalık tahmin**
- **Gözlem:** Romanya, Open-Meteo'nun gerçek 15 dakikalık modellerinin alanı dışında; oradaki
  `minutely_15` saatlik veriden ara değerleniyor. 15 dakikada bir yapılan çekimlerde de Open-Meteo
  verisi yaklaşık 3 saatte bir değişti.
- **Karar:** Daha sık çekim tek başına başarı getirmiyor. Bu yüzden en iyi saatlik tahmini açık gök
  indeksiyle 15 dakikaya bölen bir yöntem geliştirildi. Yöntem bulut örtüsünü, kademeli geçişi,
  çeyreğin güneş konumunu ve enerji korunumunu hesaba katıyor.
- Yöntem Open-Meteo ve Visual Crossing ile, Open-Meteo'nun kendi 15 dakikalık verisine karşı
  karşılaştırılıyor. **Değerlendirme sürüyor;** sonuç için en az 5–7 günlük veri gerekiyor.

## Ölçülen sonuçlar

12–16 Aralık, Butimanu Land 1–3. Her gün için bir gün önceki 18:00 ve aynı gün 08:00 (TSİ) tahminleri
kullanıldı. Ayrıntılar, yöntem ve sınırlamalar: **[docs/SONUCLAR.md](docs/SONUCLAR.md)**.

| Ölçüm | Sonuç |
|---|---|
| Kaynak karşılaştırması, gün öncesi günlük sapma | **Visual Crossing %21** · Open-Meteo %32 · MET Norway %58 |
| Visual Crossing en iyi kaynak (günlük) | gün öncesi 11/15, gün içi 13/15 karşılaştırma |
| Kar/buz kuralı, geriye dönük test | 90 karşılaştırmanın 46'sında hata azaldı, **hiçbirinde artmadı** |
| Kar/buz kuralı, saatlik sapma | Visual Crossing %46 → %40 · Open-Meteo gün içi %59 → %48 |
| Kırç günü (16 Aralık), Open-Meteo gün içi | gerçek/tahmin %56 → %94 |
| 15 dakikalık yöntem | kuruldu, değerlendirme sürüyor |

## Yol haritası

1. **15 dk yöntem seçimi** — toplanan verilerle Open-Meteo ve Visual Crossing bölmesinin karşılaştırılması.
2. **Gün içi düzeltme (nowcasting)** — sahadan anlık 15 dk üretimle açık gök indeksinin kalıcılığı
   (smart persistence) ve tahminle harmanlama.
3. **İstatistiksel düzeltme (MOS)** — güneş yüksekliği × bulutluluk tablosu; son 14 günün hatasına göre
   dinamik kaynak ağırlıkları.
4. **Makine öğrenmesi** — fiziksel tahminin kalan hatası için LightGBM; mevsimlik yeniden eğitim.

## Üretim modeli

```
hava kaynağı (Open-Meteo / Visual Crossing / MET Norway)
   │  GHI, sıcaklık, bulut, çiy noktası, kar
   ▼
panel düzlemi ışınımı   Open-Meteo GTI ya da Erbs + Hay–Davies (VC, MET)
   ▼
fiziksel üretim         hücre sıcaklığı, yaşlanma, inverter kırpması, kayıplar  (backend/model.py)
   ▼
saatlik kural katmanı   gün batımı, soğuk sabah, artan bulut, kar/kırağı-kırç
   ▼
tahmin (saatlik)  ──►  akıllı bölme (backend/services/quarter_hour.py)  ──►  15 dakikalık tahmin
```

- **Saat:** Ekranda 12:00, sahanın yerel saatinde 12:00–12:59 üretimidir. İçeride saatler UTC
  tutulur; sağlayıcılardan UTC istenir. Sayaç saati farklıysa (ör. TSİ) `sites.meter_timezone`
  alanına yazılır.
- **Kar ve buz kuralı** (`backend/services/winter_adjustments.py`):

  | Kural | Koşul | Çarpan |
  |---|---|---|
  | Kar | T ≤ 1 °C'de düşen taze kar (0,5 cm paneli tamamen örter); kar yağmazken ve T > −ışınım/80 iken saatte %25 açılır | 1 − örtü |
  | Kırağı/kırç | T ≤ 0 °C ve T − çiy noktası ≤ 1,5 °C | açık gökyüzünde ×0,80 … kapalı havada ×0,25 |
  | Erime | 0 °C'nin üstündeki her saatte buz kaybı yarıya iner | |

  `SOLAR_WINTER_RULES=0` ile kapatılır.

## Mimari

| Konum | İçerik |
| --- | --- |
| `api.py` | FastAPI giriş noktası |
| `backend/routes/` | REST uçları: sahalar, tahminler, gerçek üretim, kaynak karşılaştırma |
| `backend/services/` | Tahmin, panel ışınımı, kural katmanı, kar/buz, 15 dk bölme, karşılaştırma |
| `backend/sources/` | Open-Meteo, Visual Crossing ve MET Norway adaptörleri |
| `backend/repositories/` | SQLite okuma ve yazma |
| `backend/model.py` | Fiziksel üretim modeli |
| `web/` | React/Vite arayüzü |
| `tools/` | Toplama, kalibrasyon ve değerlendirme araçları (Excel raporları) |
| `tests/` | 134 pytest testi |

API yollarının tam listesi Swagger'da (`/docs`) bulunur.

## Kurulum

Windows üzerinde Python 3.12 ve Node.js 22.12 veya üzeri gerekir. Proje kökünde:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt python-dotenv
cd web
npm install
cd ..
```

API anahtarlarını proje kökündeki `.env` dosyasına yaz. Bu dosya git'e eklenmez; ayarların tam
listesi `.env.example` dosyasında:

```dotenv
VISUAL_CROSSING_API_KEY=...
OPEN_METEO_API_KEY=...      # boşsa ücretsiz Open-Meteo API kullanılır
```

## Çalıştırma

```powershell
# Terminal 1 · backend
.\.venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000 --env-file .env
# Terminal 2 · arayüz
cd web
npm run dev
```

Uygulama <http://127.0.0.1:5173>, API dokümantasyonu <http://127.0.0.1:8000/docs> adresindedir.

**Kullanım:** saha seç ya da ekle → ileri tahmin oluştur → gerçek üretimi CSV/Excel ile yükle →
karşılaştırma ve kaynak karşılaştırması ekranlarında sonuçları incele.

## Araçlar

| Komut | Ne yapar |
|---|---|
| `python -m tools.collect_forecasts --sites 18 19 20 --start yarin --at 18:00 "2026-12-19 08:00"` | Backend açıkken, üç kaynaktan belirli saatlerde (ya da 15 dakikada bir) ileri tahmin toplar |
| `python -m tools.ceyrek_karsilastirma --sites 18 19 20 --hedef 2026-12-19 --at 18:00 "2026-12-19 08:00"` | 15 dk tahmini üç yöntemle üretir (OM 15 dk, OM bölme, VC bölme) |
| `python -m tools.ceyrek_degerlendirme --gercek ceyrek_gercek.xlsx` | 15 dk yöntemlerini gerçek üretimle puanlar (Excel) |
| `python -m tools.kar_buz_testi --baslangic 2026-12-12 --bitis 2026-12-16` | Kayıtlı tahminleri eski ve yeni kural ile yeniden hesaplayıp karşılaştırır |
| `python -m tools.forecast_15min --sites 18 --start yarin` | Open-Meteo `minutely_15` ile 15 dk tahmin toplar |

Araçların çıktıları `logs/` klasörüne yazılır. Bu klasör git'e eklenmez.

## Sağlayıcı sınırları

Sınırlar `.env` dosyasından ayarlanır ve her sağlayıcı ayrı sayılır.

| Değişken | Varsayılan | Not |
| --- | --- | --- |
| `SOLAR_DAILY_API_LIMIT` | 5000 | Open-Meteo; anahtar tanımlıysa üst sınır kalkar |
| `SOLAR_VISUAL_CROSSING_RECORD_BUDGET` | 1000 | Visual Crossing: 24 saatte 1.000 kayıt |
| `SOLAR_MET_NORWAY_DAILY_API_LIMIT` | 500 | MET Norway: aynı istek en erken 3 saatte bir |

## Test

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```
