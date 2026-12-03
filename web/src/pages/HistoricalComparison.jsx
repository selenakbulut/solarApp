import React, { useState } from 'react';
import { createdLabel, number, runLabel, useApi } from '../api';
import { EnergyChart } from '../components/Charts';
import { Button, DataTable, Empty, ErrorState, Field, Loading, PageHeading, Panel, Tabs } from '../components/ui';

const directions = { high: 'Yüksek tahmin', low: 'Düşük tahmin', exact: 'Tam isabet' };

async function downloadHistory(data, archive, prediction, comparisons) {
  const XLSX = await import('xlsx');
  const workbook = XLSX.utils.book_new();
  const sheets = [
    ['Özet', [{
      'Arşiv kayıt ID': archive.id,
      'Tahmin kayıt ID': prediction.id,
      'Tahmin türü': comparisons[1].label,
      'Model sürümü': data.model_version,
      'Ortak saat': data.hourly.length,
      'Gerçek üretimle eşleşen saat': data.metrics.archive?.hour_count ?? 0,
      ...Object.fromEntries(comparisons.map(({ key, label }) =>
        [`${label} saatlik MAE (kWh)`, data.metrics[key]?.mae_kwh ?? null])),
    }]],
    ...[['Saatlik', data.hourly, false], ['Günlük', data.daily, true]].map(([title, rows, daily]) =>
      [title, rows.map(row => ({
        ...(daily ? { 'Üretim günü': row.date, 'Eşleşen saat': row.matched_hours, 'Ortak saat': row.forecast_hours }
          : { 'Saat başlangıcı': row.forecast_time }),
        'Gerçek üretim (kWh)': row.actual_energy_kwh,
        ...Object.fromEntries(comparisons.flatMap(({ key, label }) => [
          [`${label} (kWh)`, row[`${key}_kwh`]],
          [`${label} başarı (%)`, row[`${key}_success_percent`]],
          [`${label} sapma (kWh)`, row[`${key}_error_kwh`]],
          [`${label} tahmin yönü`, directions[row[`${key}_direction`]] ?? null],
        ])),
      }))]),
  ];
  for (const [title, rows] of sheets) {
    const sheet = XLSX.utils.json_to_sheet(rows);
    sheet['!cols'] = Object.keys(rows[0]).map(label => ({ wch: Math.max(18, label.length + 2) }));
    XLSX.utils.book_append_sheet(workbook, sheet, title);
  }
  XLSX.writeFile(workbook, `gecmis_performans_${archive.id}_${prediction.id}.xlsx`);
}

function HistoryResults({ archive, prediction, revision }) {
  const [exportError, setExportError] = useState('');
  const [mode, setMode] = useState('hourly');
  const path = `/history/compare?archive_run_id=${archive.id}&prediction_run_id=${prediction.id}`;
  const { data, loading, error, reload } = useApi(path, revision);
  const daily = mode === 'daily';
  const predictionLabel = prediction.source === 'forecast' ? 'Kayıtlı ileri tahmin' : '24 saat öncesi';
  const comparisons = [
    { key: 'archive', label: 'Arşiv hesabı', color: 'var(--color-energy)' },
    { key: 'prediction', label: predictionLabel, color: '#6556a3' },
  ];
  const series = comparisons.map(({ key, label, color }) => ({ key: `${key}_kwh`, label, color }));
  const columns = [
    daily ? 'date' : 'forecast_time',
    { key: 'actual_energy_kwh', label: 'Gerçek üretim (kWh)' },
    ...comparisons.flatMap(({ key, label }) => [
      { key: `${key}_kwh`, label: `${label} (kWh)` },
      { key: `${key}_success_percent`, label: `${label} başarı (%)`, render: value => number(value, 2) },
      { key: `${key}_direction`, label: `${label} sapması`, render: (value, row) =>
        value == null ? '—' : `${directions[value]} (${number(row[`${key}_error_kwh`], 2)} kWh)` },
    ]),
    ...(daily ? [{ key: 'matched_hours', label: 'Eşleşen saat', render: (value, row) => `${value} / ${row.forecast_hours}` }] : []),
  ];
  if (loading) return <Loading />;
  if (error) return <ErrorState error={error} onRetry={reload} />;
  if (!data) return null;
  const matched = data.metrics.archive?.hour_count ?? 0;
  if (matched) series.push({ key: 'actual_energy_kwh', label: 'Gerçek üretim', color: '#267653' });
  return <Panel title="Geçmiş üretim karşılaştırması" description={`Model ${data.model_version}`} action={
    <Tabs label="Geçmiş karşılaştırma görünümü" value={mode} onChange={setMode} options={[
      { value: 'hourly', label: 'Saatlik' }, { value: 'daily', label: 'Günlük' },
    ]} />
  }>
    <p className="muted">{prediction.source === 'forecast'
      ? `İleri tahmin kaydı ${createdLabel(data.prediction_created_at)} (TSİ) tarihinde oluşturuldu. Ufuk hedef saate göre değişir.`
      : '24 saatlik ufuk her hava satırının hedef saatine göredir. Komşu saatleri kullanan model kuralları nedeniyle bu hesap tek bir yayın anındaki tahmini yeniden kurmaz.'}</p>
    <p className="muted">{matched
      ? `${matched} / ${data.hourly.length} ortak saatte gerçek üretim var. Saatlik MAE — ${comparisons.map(({ key, label }) =>
        `${label}: ${number(data.metrics[key].mae_kwh, 2)} kWh`).join(' · ')}`
      : 'Ortak saatler için gerçek üretim kaydı bekleniyor.'}</p>
    <EnergyChart data={data[mode]} timeKey={daily ? 'date' : 'forecast_time'} series={series} />
    <Button onClick={async () => {
      setExportError('');
      try {
        await downloadHistory(data, archive, prediction, comparisons);
      } catch {
        setExportError('Excel dosyası indirilemedi. Tekrar dene.');
      }
    }}>Excel indir</Button>
    {exportError && <p role="alert">{exportError}</p>}
    <DataTable key={mode} rows={data[mode]} columns={columns} caption="Arşiv ve geçmiş tahmin karşılaştırması" />
    {daily && <p className="muted">Günlük başarı, gerçek üretimin bulunduğu ortak saatlerin toplamından hesaplanır.</p>}
  </Panel>;
}

export default function HistoricalComparisonPage({ site, revision, onNavigate }) {
  const runs = useApi(site ? `/sites/${site.id}/forecasts` : null, revision);
  const [archiveId, setArchiveId] = useState('');
  const [predictionId, setPredictionId] = useState('');
  const archives = (runs.data || []).filter(run => run.source === 'historical');
  const archive = archives.find(run => String(run.id) === archiveId) ?? archives[0];
  const predictions = (runs.data || []).filter(run =>
    (run.source === 'forecast' || run.source === 'previous_day1') && archive &&
    run.model_version === archive.model_version &&
    run.first_time <= archive.last_time && run.last_time >= archive.first_time);
  const prediction = predictions.find(run => String(run.id) === predictionId) ??
    predictions.find(run => run.source === 'previous_day1') ?? predictions[0];
  return <div className="stack page-content">
    <PageHeading title="Arşiv Havası ve Hava Tahmini Karşılaştırması" description="Arşiv havasıyla ve önceden tahmin edilen havayla hesaplanan üretimi, aynı saatlerdeki gerçek üretimle karşılaştırın." />
    {runs.loading ? <Loading /> : runs.error ? <ErrorState error={runs.error} onRetry={runs.reload} /> : !archive
      ? <Empty title="Arşiv hesabı bulunamadı" action={site && <Button onClick={() => onNavigate('forecasts')}>Üretim tahminine git</Button>}>
        Aynı dönem için arşiv hesabı ve 24 saat öncesi model tahmini oluştur.
      </Empty> : <>
        <Panel title="Karşılaştırılacak kayıtlar" description={site.name}>
          <div className="form-grid">
            <Field label="Arşiv hesabı"><select value={archive.id} onChange={event => setArchiveId(event.target.value)}>
              {archives.map(run => <option key={run.id} value={run.id}>{runLabel(run)}</option>)}
            </select></Field>
            <Field label="Geçmiş tahmin"><select disabled={!prediction} value={prediction?.id ?? ''} onChange={event => setPredictionId(event.target.value)}>
              {!prediction && <option value="">Ortak saati olan aynı model sürümü bulunamadı</option>}
              {predictions.map(run => <option key={run.id} value={run.id}>{runLabel(run)}</option>)}
            </select></Field>
          </div>
        </Panel>
        {prediction
          ? <HistoryResults key={`${archive.id}-${prediction.id}`} archive={archive} prediction={prediction} revision={revision} />
          : <Empty title="Uygun geçmiş tahmin bulunamadı" action={<Button onClick={() => onNavigate('forecasts')}>Üretim tahminine git</Button>}>
            Arşiv hesabıyla ortak saatleri olan bir tahmin oluştur. Önceki model sürümüyle oluşturulmuş arşiv hesabını yeni modelle yeniden hesaplayabilirsin.
          </Empty>}
      </>}
  </div>;
}
