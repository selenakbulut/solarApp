# GES Saatlik Üretim Tahmini

Bu uygulama, güneş enerjisi santralleri için saatlik üretim tahmini oluşturur ve kayıtlı tahminleri gerçekleşen üretimle karşılaştırır. İlk sürüm Streamlit ile geliştirildi. Güncel sürümde FastAPI, React/Vite ve SQLite kullanılıyor.

## Kurulum

Windows üzerinde Python 3.12 ve Node.js 22.12 veya üzeri gerekir. PyCharm terminalini proje kökünde aç ve ilk kurulumda şu komutları çalıştır:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
cd web
npm install
cd ..
```

## Çalıştırma

**Terminal 1 · Backend**

Proje kökünde çalıştır:

```powershell
.\.venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000
```

**Terminal 2 · Frontend**

İkinci terminali de proje kökünde aç:

```powershell
cd web
npm run dev
```

### Visual Crossing ile çalıştırma

Visual Crossing’den veri almak için proje kökünde, `api.py` ile aynı klasörde
bir `.env` dosyası oluştur ve API anahtarını bu dosyada tanımla.

```dotenv
VISUAL_CROSSING_API_KEY=BURAYA_API_ANAHTARIN
```

Sanal ortam aktifken `python-dotenv` paketini bir kez kur.

```powershell
python -m pip install python-dotenv
```

Backend’i `.env` dosyasını yükleyerek başlat.

```powershell
python -m uvicorn api:app --host 127.0.0.1 --port 8000 --env-file .env
```

- Uygulama: <http://127.0.0.1:5173>
- Swagger API dokümantasyonu: <http://127.0.0.1:8000/docs>

Vite, `/api` isteklerini FastAPI’ye yönlendirir. Uygulamayı durdurmak için iki terminalde de `Ctrl+C` kullan.

## Kullanım

1. Bir santral seç veya yeni santral ekle.
2. İleri tahmin oluştur ya da geçmiş hava verilerinden üretim hesapla. Her başarılı hesaplama ayrı bir tahmin sürümü olarak kaydedilir.
3. Gerçek üretim verisini CSV veya Excel olarak yükle. Dosyanın enerji birimini ve saat etiketinin aralık başlangıcı mı, bitişi mi olduğunu seç.
4. Karşılaştırma ekranında kayıtlı tahmin ile gerçek üretimi incele. Saatlik ve günlük sonuçları, MAE, RMSE ve bias değerlerini görüntüle.

Tahmin ve gerçek üretim saatleri **aralık başlangıcını** gösterir. Örneğin `12:00`, yerel saatte 12:00 dahil, 13:00 hariç üretimdir. Normal sayaç dosyaları için “Saat başlangıcı”, önceden bir saat ileri kaydırılmış dosyalar için “Saat bitişi” seçilir. Daha önce doğru seçenekle yüklenen üretimi yeniden yüklemek gerekmez.

Yeni tahminler `v2.1-kar-buz` olarak kaydedilir (önceki: `v2.0-hourly-start`). SQLite üretim eşleştirme anahtarları ve Open-Meteo ışınım saatleri aralık bitişinde tutulur. API, ekran ve yeni dışa aktarımlar aynı aralığın başlangıcını verir. Eski sürümler kendi model kimliklerini korur. Çekim zamanları ve kWh değerleri bu dönüşümden etkilenmez.

## Üretim modeli ve hava verisi

### 15 dakikalık tahmin karşılaştırması

Romanya Open-Meteo'nun gerçek 15 dakikalık modellerinin alanı dışında olduğu için `minutely_15`
orada saatlik veriden ara değerlenir. `backend/services/quarter_hour.py` saatlik tahmini kendi
geometrimizle böler: açık gök indeksi (güneş alçakken bulut örtüsünden), saat ortaları arasında
kademeli geçiş, çeyreğin kendi güneş konumu ve saatlik enerjinin korunması.

```
# 18:00'de (önceki gün) ve 08:00'de (aynı gün) üç yöntem: OM_15dk, OM_akilli, VC_akilli
python -m tools.ceyrek_karsilastirma --sites 18 19 20 --hedef 2026-12-19 --at 18:00 "2026-12-19 08:00"
# 15 dk gerçek üretimle karşılaştırma (dosya yoksa uygulamadaki saatlik gerçek kullanılır)
python -m tools.ceyrek_degerlendirme --gercek ceyrek_gercek.xlsx
```


### Kar ve buz kuralı (v2.1)

`backend/services/winter_adjustments.py`, saatlik çarpanı panel üzerindeki kar ve kırağı/kırç için
düşürür; v2.0 kuralının çarpanıyla karşılaştırılıp küçük olan kullanılır.

| Kural | Koşul | Çarpan |
|---|---|---|
| Kar | T ≤ 1 °C'de düşen taze kar (0,5 cm paneli tamamen örter; daha sıcakta tutunmaz); kar yağmıyorken ve T > −ışınım/80 iken saatte %25 açılır | 1 − örtü |
| Kırağı/kırç | T ≤ 0 °C ve T − çiy noktası ≤ 1,5 °C | açık gökyüzü ×0,80 … kapalı ×0,25 |
| Erime | 0 °C üstündeki her saatte buz kaybı yarıya iner | |

Katsayılar Butimanu Land 1'in 13, 15 ve 16 Aralık 2026 gözlemlerinden (Visual Crossing istasyon
verisi + gerçek üretim) türetildi. `SOLAR_WINTER_RULES=0` ile kapatılır. Kayıtlı tahminlerde eski/yeni
karşılaştırması: `python -m tools.kar_buz_testi --baslangic 2026-12-12 --bitis 2026-12-16`.


- Fiziksel üretim hesabı `backend/model.py` içinde yapılır. Hesap panel düzlemindeki ışınımı, sıcaklığı, santral kapasitesini, panel yaşını, inverter verimini ve kayıpları kullanır.
- `backend/services/production_adjustments.py`, güneş konumu ve hava koşullarına göre saatlik düzeltmeleri uygular.
- Hava verisi Open-Meteo’dan alınır. Sayfa yenileme kayıtlı verileri okur. Yeni tahmin oluştururken eksik veya yenileme zamanı gelmiş saatler için dış istek yapılır.
- İleri tahmin hava verisi, yeniden istendiğinde 6 saat sonra yenilenebilir. Son 7 gündeki arşiv verisi için bu süre 24 saattir. Önceki tahminlerin kayıtlı girdileri kendi sürümlerinde saklanır.

Varsayılan veritabanı proje kökündeki `solar.db` dosyasıdır. Boş bir kurulumda tablolar açılışta oluşturulur. Başka bir veritabanı kullanmak için backend’i çalıştırmadan önce `SOLAR_DB_PATH` ortam değişkenini ayarla. Uygulamanın varsayılan günlük dış istek sınırı 50’dir ve `SOLAR_DAILY_API_LIMIT` ile değiştirilebilir.

## Proje yapısı

| Konum | İçerik |
| --- | --- |
| `api.py` | FastAPI giriş noktası |
| `backend/routes/` | API endpoint’leri |
| `backend/services/` | Hava verisi, tahmin ve karşılaştırma işlemleri |
| `backend/repositories/` | SQLite okuma ve yazma işlemleri |
| `backend/model.py` | Fiziksel üretim hesabı |
| `web/` | React/Vite arayüzü |
| `tests/` | Backend ve model testleri |

API yollarının tam listesi Swagger’da yer alır. Temel işlemler `GET /sites`, `POST /forecasts`, `POST /actuals/import` ve `GET /forecasts/{run_id}/comparison` üzerinden yapılır.

## Test

Proje kökünde çalıştır:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```
## Kaynak karşılaştırması (Open-Meteo, Visual Crossing, MET Norway)

`POST /source-comparisons` seçilen kaynaklardan aynı saatler için üretim hesaplar ve kaydeder:

- **Saat:** Ekranda 12:00, sahanın yerel saatinde 12:00–12:59 üretimidir. İçeride saatler UTC
  tutulur; sağlayıcılar UTC (`timezone=GMT` / `timezone=Z`) istenir. Böylece Romanya gibi yaz
  saati uygulayan sahalarda da saatler kaymaz.
- **Eğik ışınım:** Kaynak kendi eğik ışınımını veriyorsa (Open-Meteo GTI) doğrudan kullanılır;
  vermiyorsa (Visual Crossing, MET) GHI'den Erbs/Hay–Davies ile hesaplanır.
- **Üretim:** Her kaynak için fiziksel (`physical-v1`) ve optimize (Kentpark'ta
  `v2.1-kentpark-auto`, diğer sahalarda `v2.1-kar-buz`) üretim ayrı hesaplanır.
- **Modeller:** Her kaynak için kullanılan veri servisi, hava modeli ve ışınım yöntemi kaydedilir.
- **Puanlama:** Tüm kaynakların ve sayacın verisi olan gündüz saatleri; MAE, RMSE, bias ve başarı yüzdesi.

| Mod | Open-Meteo | Visual Crossing | MET Norway |
| --- | --- | --- | --- |
| `live` | Forecast API | Timeline | Locationforecast |
| `historical_weather` | Archive API | Timeline geçmiş | ECMWF IFS (Open-Meteo) + MET bulut→GHI yöntemi (vekil) |
| `historical_forecast` (`lead_days` 1–7) | Previous Runs | `forecastBasisDay` (ücretli eklenti) | ECMWF IFS Previous Runs + MET yöntemi (vekil) |

Kayıtlar okunurken güncel sayaç verisiyle yeniden puanlanır: `GET /source-comparisons/{id}`.
İleri tahmin toplamak için `python -m tools.collect_source_comparisons --sites 12 13 14` komutunu
6 saatte bir çalıştırın. Sayaç saati saha saatinden farklıysa `sites.meter_timezone`
alanına yazın (ör. sabit UTC+3 için `Etc/GMT-3`).

### Ücretli Open-Meteo anahtarı

Şirket kullanımı ticari olduğu için ücretli Open-Meteo aboneliği gerekir. Anahtarı `.env`
dosyasına ekle (git'e gitmez) ve backend'i yeniden başlat:

```dotenv
OPEN_METEO_API_KEY=BURAYA_OPEN_METEO_ANAHTARIN
```

Anahtar tanımlıyken istekler `customer-api.open-meteo.com` gibi ücretli adreslere gider,
anahtar `raw_api_responses` tablosuna ve hata mesajlarına yazılmaz, `SOLAR_DAILY_API_LIMIT`
için 10.000 üst sınırı kalkar. Uygulamanın kullandığı geçmiş hava ve önceki çalıştırma
servisleri Standard planda yoktur; Professional plan gerekir.

Hava modeli `SOLAR_OPEN_METEO_MODEL` ile seçilir (varsayılan `icon_seamless`; Romanya
sahalarında best_match ile birebir aynı). Geçmiş hava arşivinde ICON olmadığından orada
model gönderilmez.

### Sağlayıcı sınırları

Sınırlar `.env` dosyasından ayarlanır; her sağlayıcı ayrı sayılır.

| Değişken | Varsayılan | Sağlayıcının ücretsiz sınırı |
| --- | --- | --- |
| `SOLAR_DAILY_API_LIMIT` | 5000 | Open-Meteo: günde 10.000 istek (ücretsiz, ticari olmayan kullanım); anahtarla günlük sınır yok |
| `SOLAR_VISUAL_CROSSING_DAILY_API_LIMIT` | 1000 | — |
| `SOLAR_VISUAL_CROSSING_RECORD_BUDGET` | 1000 | Visual Crossing: 24 saatte 1.000 kayıt; ileri tahmin isteği 1 kayıt |
| `SOLAR_MET_NORWAY_DAILY_API_LIMIT` | 500 | MET Norway: sabit sınır yok; aynı istek en erken 3 saatte bir (önbellek) |

### İleri tahmini otomatik toplama (15 dakikada bir)

Backend açıkken ayrı bir terminalde, tarihleri seçerek:

```powershell
.\.venv\Scripts\python.exe -m tools.collect_forecasts --sites 18 19 20                    # bugün
.\.venv\Scripts\python.exe -m tools.collect_forecasts --sites 18 19 20 --start yarin      # yarın
.\.venv\Scripts\python.exe -m tools.collect_forecasts --sites 18 19 20 --start 2026-12-12 --end 2026-12-13
```

`--start` / `--end`: `bugun`, `yarin`, `+2` (2 gün sonra) ya da `2026-12-12`; yalnızca ileri tarih,
en fazla 7 gün. Script 15 dakikada bir (:00, :15, :30, :45) üç kaynaktan seçilen günlerin kalan
saatlerini çeker. `only_if_changed` sayesinde üç kaynaktan en az birinin verisi değiştiyse yeni
tahmin kaydedilir (üç kaynağın en son verisiyle; Üretim tahmini ve Kaynak karşılaştırması
ekranlarında görünür), değişmediyse kayıt oluşmaz. Karşılaştırma yalnızca aynı saatleri kapsayan
önceki tahminle yapılır; bu yüzden bugün ve yarın için iki ayrı terminalde aynı anda çalıştırılabilir.
Her kontrol `logs/tahmin_kontrol_<günler>.csv` dosyasına yazılır. Varsayılan durma zamanı son tahmin
gününün 18:00'idir (TSİ); `--until 21:00` ya da `--until "2026-12-12 09:00"` ile değiştirilir.
`--interval`, deneme için `--once` / `--dry-run` seçenekleri vardır. Belirli saatlerde birer kez çekmek için `--at` kullanılır
(ör. `--start 2026-12-15 --at 18:00 "2026-12-15 08:00"`: bugün 18:00 ve yarın 08:00); hava verisi
değişmese de her çekimde kayıt açmak için `--her-seferinde-kaydet` eklenir. Eski komut
`tools.collect_today_forecasts` bugün için aynı şekilde çalışmaya devam eder.

### Çeyrek saatlik (15 dk) üretim tahmini

```powershell
.\.venv\Scripts\python.exe -m tools.forecast_15min --sites 18 19 20 --start yarin --end 2026-12-14 --until "2026-12-14 09:00"
```

Backend gerektirmez. 15 dakikada bir Open-Meteo `minutely_15` verisini (ücretli anahtarla) çeker ve
seçilen günlerin her çeyrek saati için üretim tahmini hesaplar; bir saatin 4 çeyreğinin toplamı o saatin
üretimidir. Veri değiştiyse bütün çeyrekler `logs/ceyrek_tahmin_<günler>.csv` dosyasına yazılır, her
kontrol `logs/ceyrek_kontrol_<günler>.csv` dosyasına. Yalnızca Open-Meteo kullanılır (Visual Crossing'in
15 dakikalık verisi ücretsiz planda yok, MET Norway saatlik). Romanya'da 15 dakikalık ışınım ICON-EU'nun
saatlik verisinden ara değerlenir.
