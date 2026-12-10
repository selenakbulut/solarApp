import TableDownloads from '../components/TableDownloads';
import React, { useState } from 'react';
import { createdLabel, dateLabel, number, runLabel, useApi } from '../api';
import { EnergyChart } from '../components/Charts';
import { Button, DataTable, Empty, ErrorState, Field, Loading, PageHeading, Panel, Tabs } from '../components/ui';

const sources = [
  { id: 'open_meteo', label: 'Open‑Meteo', color: 'var(--color-energy)' },
  { id: 'visual_crossing', label: 'Visual Crossing', color: '#6556a3' },
  { id: 'met_norway', label: 'MET Norway', color: '#287598' },
];
const chartSeries = providers => [
  ...providers.map(({ id, label, color }) => ({ key: `${id}_kwh`, label, color })),
  { key: 'actual_energy_kwh', label: 'Gerçek üretim', color: '#267653' },
];
const directions = { high: 'Yüksek tahmin', low: 'Düşük tahmin', exact: 'Tam isabet' };
const weatherColumns = [
  { key: 'forecast_time', label: 'Saat başlangıcı' },
  { key: 'shortwave_radiation', label: 'Yatay ışınım (W/m²)' },
  { key: 'tilted_radiation', label: 'Eğimli ışınım (W/m²)' },
  { key: 'temperature', label: 'Sıcaklık (°C)' },
  { key: 'cloud_cover', label: 'Bulutluluk (%)' },
  { key: 'wind_speed', label: 'Rüzgâr (km/sa)' },
  { key: 'precipitation_mm', label: 'Yağış (mm)' },
  { key: 'rain', label: 'Yağmur (mm)' },
  { key: 'snowfall', label: 'Kar yağışı (cm)' },
  { key: 'snow_depth', label: 'Kar derinliği (m)', render: value => number(value, 3) },
  { key: 'dew_point_2m', label: 'Çiğ noktası (°C)' },
];

function SavedWeather({ runId, revision, day }) {
  const weather = useApi(`/forecasts/${runId}/weather-sources`, revision);
  if (weather.loading) return <Loading />;
  if (weather.error) return <ErrorState error={weather.error} onRetry={weather.reload} />;
  if (!weather.data) return null;
  return <Panel title="Saatlik hava verileri" description={`Saha koordinatları: ${weather.data.latitude}°, ${weather.data.longitude}°`}>
    <div className="stack">{sources.filter(({ id }) => weather.data.providers[id]).map(({ id, label }) => {
      const snapshot = weather.data.providers[id];
      const columns = [...weatherColumns, ...(id === 'met_norway' ? [
        { key: 'cloud_low', label: 'Alçak bulut (%)' },
        { key: 'cloud_medium', label: 'Orta bulut (%)' },
        { key: 'cloud_high', label: 'Yüksek bulut (%)' },
      ] : []), { key: 'weather_model', label: 'Hava modeli', render: value => value || '—' }];
      const rows = snapshot.hourly.filter(row => !day || row.weather_time.startsWith(day)).map(({ weather_time, ...hour }) => ({ ...hour, forecast_time: weather_time }));
      return <section className="stack" key={id}>
        <h3>{label}</h3>
        {id === 'met_norway' && <p className="muted"><a href="https://api.met.no/weatherapi/locationforecast/2.0/documentation">MET Norway Locationforecast</a> · <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. Yatay ışınım toplam bulutluluktan, eğimli ışınım panel yöneliminden modellenmiştir.</p>}
        <p className="muted">Veri çekimi {createdLabel(snapshot.fetched_at)} (TSİ).
          {id === 'visual_crossing' && ' Eğimli ışınım yatay ışınımdan hesaplandı.'}</p>
        <TableDownloads rows={rows} columns={columns} filename={`tahmin_${runId}_${id}_hava${day ? `_${day}` : ''}`} sheetName="Saatlik hava" />
        <DataTable key={day} rows={rows} columns={columns} caption={`${label} saatlik hava verileri`} />
      </section>;
    })}</div>
  </Panel>;
}

function ProviderResults({ runId, revision }) {
  const [mode, setMode] = useState('hourly');
  const [day, setDay] = useState('');
  const [model, setModel] = useState('physical');
  const comparison = useApi(`/forecasts/${runId}/provider-comparison`, revision);
  if (comparison.loading) return <Loading />;
  if (comparison.error) return <ErrorState error={comparison.error} onRetry={comparison.reload} />;
  const saved = comparison.data;
  if (!saved) return null;
  const automaticLabel = saved.model_version === 'v2.1-kentpark-auto' ? 'Kentpark otomatik kuralları' : 'Kayıtlı üretim modeli';
  const data = model === 'physical' && saved.physical ? saved.physical : saved;
  const providers = sources.filter(({ id }) => id in data.metrics);
  const series = chartSeries(providers);
  const showGain = Boolean(saved.physical && data === saved);
  const daily = mode === 'daily';
  const days = [...new Set(data.hourly.map(row => row.forecast_time.slice(0, 10)))];
  const hourly = data.hourly.filter(row => !day || row.forecast_time.startsWith(day));
  const rows = daily ? data.daily.filter(row => !day || row.date === day) : hourly;
  const matched = hourly.filter(row => row.actual_energy_kwh != null);
  const columns = [
    { key: daily ? 'date' : 'forecast_time', label: daily ? 'Üretim günü' : 'Saat başlangıcı' },
    { key: 'actual_energy_kwh', label: 'Gerçek üretim (kWh)' },
    ...providers.flatMap(({ id, label }) => [
      { key: `${id}_kwh`, label: `${label} (kWh)` },
      { key: `${id}_success_percent`, label: `${label} başarı (%)`, render: value => number(value, 2) },
      { key: `${id}_direction`, label: `${label} sapması`, render: (value, row) =>
        value == null ? '—' : `${directions[value]} (${number(row[`${id}_error_kwh`], 2)} kWh)` },
      ...(showGain ? [{ key: `${id}_gain_kwh`, label: `${label} hata azalması (kWh)`, render: value => number(value, 2) }] : []),
    ]),
    ...(daily ? [{ key: 'matched_hours', label: 'Eşleşen saat', render: (value, row) => `${value} / ${row.forecast_hours}` }] : []),
  ];
  return <>
    <Panel title="Üretim karşılaştırması" description={`Kayıt #${runId} · Model ${data.model_version}`} action={
      <Tabs label="Karşılaştırma görünümü" value={mode} onChange={setMode} options={[
        { value: 'hourly', label: 'Saatlik' }, { value: 'daily', label: 'Günlük' },
      ]} />
    }>
      <Tabs label="Üretim hesabı" value={model === 'physical' && !saved.physical ? 'saved' : model} onChange={setModel} options={[
        ...(saved.physical ? [{ value: 'physical', label: 'Temel hesaplama' }] : []),
        { value: 'saved', label: automaticLabel },
      ]} />
      <Field label="Üretim günü"><select value={day} onChange={event => setDay(event.target.value)}>
        <option value="">Tüm günler</option>
        {days.map(date => <option key={date} value={date}>{dateLabel(date, { year: 'numeric' })}</option>)}
      </select></Field>
      {showGain && <p className="muted">Pozitif hata azalması, kayıtlı modelin temel hesaba göre gerçeğe yaklaştığını gösterir. Günlük değer, eşleşen saatlerin toplam üretim hatasındaki azalmadır.</p>}
      <p className="muted">{matched.length
        ? `${matched.length} / ${hourly.length} eşleşen saat. Saatlik MAE — ${providers.map(({ id, label }) => {
          const absoluteError = matched.reduce((total, row) => total + Math.abs(row[`${id}_error_kwh`]), 0);
          return `${label}: ${number(absoluteError / matched.length, 2)} kWh`;
        }).join(' · ')}`
        : 'Gerçek üretim kaydı bekleniyor. Kaynakların ortak saatlerdeki tahminleri aşağıda gösteriliyor.'}</p>
      <p className="muted">Karşılaştırma, kayıtlı kaynakların ortak tahmin saatlerini kapsar.</p>
      <EnergyChart data={rows} timeKey={daily ? 'date' : 'forecast_time'} series={matched.length ? series : series.slice(0, -1)} />
      {daily && <p className="muted">Gerçek üretim varsa günlük toplamlar ortak saatlerden hesaplanır. Gerçek üretim henüz yoksa tüm tahmin saatleri toplanır.</p>}
      <TableDownloads rows={rows.map(row => ({ ...row,
        ...Object.fromEntries(providers.map(({ id }) => [`${id}_direction`, directions[row[`${id}_direction`]] ?? null])),
      }))} columns={[...columns, ...providers.map(({ id, label }) => ({ key: `${id}_error_kwh`, label: `${label} sapma (kWh)` })),
        ...(daily ? [{ key: 'forecast_hours', label: 'Tahmin saati' }] : [])]}
        sheetName={daily ? 'Günlük sonuçlar' : 'Saatlik sonuçlar'}
        filename={`kaynak_${runId}_${data === saved ? "kayitli" : "temel"}_${mode}${day ? `_${day}` : ''}`} />
      <DataTable key={`${mode}-${day}`} rows={rows} columns={columns} caption={daily ? 'Günlük kaynak karşılaştırması' : 'Saatlik kaynak karşılaştırması'} />
      <p className="muted">Başarı, küçük değerin büyük değere oranıdır. İki değer de sıfırsa %100 gösterilir. Sapma, tahminden gerçek üretim çıkarılarak hesaplanır.</p>
      <Button onClick={() => { window.location.href = `/api/forecasts/${runId}/provider-comparison/export`; }}>Kayıtlı sonuçların tamamını Excel indir</Button>
    </Panel>
    <SavedWeather runId={runId} revision={revision} day={day} />
  </>;
}

export default function ProviderComparisonPage({ site, revision, onNavigate }) {
  const [selection, setSelection] = useState(null);
  const runs = useApi(site ? `/sites/${site.id}/forecasts` : null, revision);
  const options = (runs.data || []).filter(run => run.has_provider_comparison);
  const selected = options.find(run => run.id === selection) ?? options[0];
  const runId = selected?.id;
  return <div className="stack page-content">
    <PageHeading title="Kaynak karşılaştırması" description="Hava kaynaklarından hesaplanan üretim tahminlerini gerçek üretimle karşılaştır." />
    {runs.loading ? <Loading /> : runs.error ? <ErrorState error={runs.error} onRetry={runs.reload} /> : !runId ?
      <Empty title="Çok kaynaklı üretim tahmini yok" action={site && <Button onClick={() => onNavigate('forecasts')}>Üretim tahminine git</Button>}>
        {site ? 'İleri tahmin veya arşiv hesabı oluştururken kaynak karşılaştırma seçeneğini işaretle.' : 'Karşılaştırma için önce bir santral seç.'}
      </Empty> : <>
        <Panel title="Kayıtlı tahmin" description={site.name}>
          <Field label="Çok kaynaklı tahmin sürümü"><select value={runId} onChange={event => setSelection(Number(event.target.value))}>
            {options.map(run => <option key={run.id} value={run.id}>{runLabel(run)}</option>)}
          </select></Field>
          {selected.source === 'historical' && <p className="muted">Bu kayıt geçmiş hava verileriyle hesaplandı. Yüzdeler arşiv hesabının gerçek üretimle uyumunu gösterir.</p>}
        </Panel>
        <ProviderResults key={runId} runId={runId} revision={revision} />
      </>}
  </div>;
}
