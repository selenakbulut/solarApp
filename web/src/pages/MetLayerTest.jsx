import React, { useState } from 'react';
import { api, number, runLabel, useApi } from '../api';
import { Button, DataTable, Empty, ErrorState, Field, Loading, PageHeading, Panel, Tabs } from '../components/ui';
import { EnergyChart } from '../components/Charts';
import TableDownloads from '../components/TableDownloads';

const series = [
  { key: 'baseline_kwh', label: 'Kayıtlı MET Norway', color: 'var(--color-energy)' },
  { key: 'candidate_kwh', label: 'Katmanlı test', color: '#6556a3' },
  { key: 'actual_energy_kwh', label: 'Gerçek üretim', color: '#267653' },
];
const modelColumns = [
  ...series.map(({ key, label }) => ({ key, label: label + ' (kWh)' })),
  { key: 'baseline_success_percent', label: 'Kayıtlı başarı (%)' },
  { key: 'candidate_success_percent', label: 'Test başarısı (%)' },
  { key: 'candidate_error_kwh', label: 'Test − gerçek (kWh)' },
];
const weatherColumns = [
  ['cloud_cover', 'Toplam bulut (%)'], ['cloud_low', 'Alçak bulut (%)'],
  ['cloud_medium', 'Orta bulut (%)'], ['cloud_high', 'Yüksek bulut (%)'],
  ['shortwave_radiation', 'Test yatay ışınımı (W/m²)'], ['tilted_radiation', 'Test eğimli ışınımı (W/m²)'],
  ['precipitation_mm', 'Toplam yağış (mm)'], ['precipitation_type', 'Yağış türü'],
  ['weather_symbol', 'MET hava simgesi'], ['layer_method', 'Işınım hesabı'], ['rule', 'Üretim kuralı'],
].map(([key, label]) => ({ key, label }));

function Results({ run, revision }) {
  const path = `/forecasts/${run.id}/met-layer-test`;
  const { data, loading, error, reload } = useApi(path, revision);
  const [mode, setMode] = useState('hourly');
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState('');
  async function freeze() {
    setSaving(true);
    setMessage('');
    try { await api(path, { method: 'POST' }); reload(); }
    catch (e) { setMessage(e.message); }
    finally { setSaving(false); }
  }
  if (loading) return <Loading />;
  if (error) return <ErrorState error={error} onRetry={reload} />;
  if (!data) return null;
  if (!data.ready) return <Panel title="Katmanlı test tahmini">
    <p>Bu tahminin kaydındaki hava verileriyle saatlik test üretimini hesaplayıp saklayın.</p>
    <Button onClick={freeze} disabled={saving}>Kayıtlı havayla test tahminini oluştur</Button>
    {message && <p role="alert">{message}</p>}
  </Panel>;
  const daily = mode === 'daily';
  const timeKey = daily ? 'date' : 'forecast_time';
  const columns = [{ key: timeKey, label: daily ? 'Üretim günü' : 'Saat başlangıcı' }, ...modelColumns,
    ...(daily ? [{ key: 'matched_hours', label: 'Eşleşen saat' }, { key: 'forecast_hours', label: 'Tahmin saati' }] : weatherColumns)];
  const matched = data.metrics.baseline?.hour_count ?? 0;
  return <Panel title="Üretim karşılaştırması" description={data.version} action={
    <Tabs label="Zaman aralığı" value={mode} onChange={setMode} options={[
      { value: 'hourly', label: 'Saatlik' }, { value: 'daily', label: 'Günlük' },
    ]} />}>
    <p className="muted">{matched ? `${matched} eşleşen saatte ortalama mutlak hata · Kayıtlı MET Norway ${number(data.metrics.baseline.mae_kwh, 2)} kWh · Katmanlı test ${number(data.metrics.candidate.mae_kwh, 2)} kWh` : 'Gerçek üretim bekleniyor.'}</p>
    <EnergyChart data={data[mode]} timeKey={timeKey} series={matched ? series : series.slice(0, 2)} />
    {daily && <p className="muted">Gerçek üretim geldiğinde günlük toplamlar eşleşen saatleri kapsar.</p>}
    <TableDownloads rows={data[mode]} columns={columns} filename={`met_katman_${run.id}_${mode}`} sheetName={daily ? 'Günlük' : 'Saatlik'} />
    <DataTable key={mode} rows={data[mode]} columns={columns} caption="MET Norway bulut katmanı model testi" />
  </Panel>;
}

export default function MetLayerTestPage({ site, revision }) {
  const runs = useApi(site ? `/sites/${site.id}/forecasts` : null, revision);
  const [id, setId] = useState('');
  const options = (runs.data || []).filter(r => r.has_met_norway && r.source === 'forecast' && r.model_version === 'v2.1-kentpark-auto');
  const run = options.find(r => String(r.id) === id) || options[0];
  return <div className="stack page-content">
    <PageHeading title="MET Norway bulut katmanlarına göre üretim" description="Model testi, aynı hava kaydında alçak, orta ve yüksek bulut örtüsüne göre ışınımı yeniden hesaplar. Her iki üretim tahminine de Kentpark otomatik kuralları uygulanır." />
    {runs.loading ? <Loading /> : runs.error ? <ErrorState error={runs.error} onRetry={runs.reload} /> : !run
      ? <Empty title="Uygun tahmin bulunamadı">Kentpark sahasında MET Norway verisi içeren bir ileri tahmin seçebilirsiniz.</Empty>
      : <><Panel title="Kayıtlı ileri tahmin"><Field label="Tahmin kaydı"><select value={run.id} onChange={e => setId(e.target.value)}>
        {options.map(r => <option key={r.id} value={r.id}>{runLabel(r)}</option>)}
      </select></Field></Panel><Results key={run.id} run={run} revision={revision} /></>}
  </div>;
}
