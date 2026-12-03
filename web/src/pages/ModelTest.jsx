import React, { useState } from 'react';
import TableDownloads from '../components/TableDownloads';
import { dateLabel, number, runLabel, useApi } from '../api';
import { Button, DataTable, Empty, ErrorState, Field, Loading, Metric, Notice, PageHeading, Panel, Tabs } from '../components/ui';
import { EnergyChart } from '../components/Charts';

const series = [
  { key: 'predicted_energy_kwh', label: 'Kayıtlı tahmin', color: 'var(--color-energy)' },
  { key: 'candidate_kwh', label: 'Test adayı', color: '#6556a3' },
  { key: 'actual_energy_kwh', label: 'Gerçek üretim', color: '#267653' },
];
const scoreColumns = [
  { key: 'candidate_kwh', label: 'Test tahmini (kWh)' }, { key: 'actual_energy_kwh', label: 'Gerçekleşen (kWh)' },
  { key: 'success_percent', label: 'Başarı (%)', render: value => value == null ? 'Veri yok' : `%${number(value, 2)}` },
];
const hourColumn = { key: 'forecast_time', label: 'Saat başlangıcı' };
const hourlyScoreColumns = [
  hourColumn, ...scoreColumns, { key: 'test_error', label: 'Mutlak hata (kWh)' }, { key: 'rule', label: 'Uygulanan kural' },
];
const dailyScoreColumns = [
  { key: 'date', label: 'Üretim günü' }, ...scoreColumns,
  { key: 'matched_hours', label: 'Eşleşen saat' }, { key: 'forecast_hours', label: 'Tahmin edilen saat' },
];
const weatherColumns = [
  hourColumn, { key: 'temperature', label: 'Sıcaklık (°C)' }, { key: 'wind_speed', label: 'Rüzgâr hızı (km/sa)' },
  { key: 'cloud_cover', label: 'Bulutluluk (%)' }, { key: 'shortwave_radiation', label: 'Yatay ışınım (W/m²)' },
  { key: 'tilted_radiation', label: 'Eğimli ışınım (W/m²)' }, { key: 'precipitation_mm', label: 'Toplam yağış (mm)' },
  { key: 'rain', label: 'Yağmur (mm)' }, { key: 'snowfall', label: 'Kar yağışı (cm)' },
  { key: 'snow_depth', label: 'Yerdeki kar kalınlığı (m)' }, { key: 'dew_point_2m', label: 'Çiy noktası (°C)' },
];

function Results({ data, runId, noonTrial, setNoonTrial, afternoon, setAfternoon, morning, setMorning, sunset, setSunset, day, setDay }) {
  const [mode, setMode] = useState('hourly');
  const daily = mode === 'daily';
  const dates = [...new Set(data.hourly.map(row => row.forecast_time.slice(0, 10)))];
  const rows = data.hourly.filter(row => !day || row.forecast_time.startsWith(day)).map(row => ({
    ...row,
    saved_error: row.actual_energy_kwh == null ? null : Math.abs(row.predicted_energy_kwh - row.actual_energy_kwh),
    test_error: row.actual_energy_kwh == null || row.candidate_kwh == null ? null : Math.abs(row.candidate_kwh - row.actual_energy_kwh),
    trial_gain: row.actual_energy_kwh == null || row.trial_reference_kwh == null || row.candidate_kwh == null ? null
      : Math.abs(row.trial_reference_kwh - row.actual_energy_kwh) - Math.abs(row.candidate_kwh - row.actual_energy_kwh),
    reference_error: row.actual_energy_kwh == null || row.reference_kwh == null ? null : Math.abs(row.reference_kwh - row.actual_energy_kwh),
  }));
  const matched = rows.filter(row => row.test_error != null);
  const scoreRows = daily ? data.daily.filter(row => !day || row.date === day) : rows;
  const trialOn = morning || sunset;
  const columns = daily ? dailyScoreColumns : trialOn ? [...hourlyScoreColumns,
    { key: 'trial_reference_kwh', label: 'Yeni denemeler kapalı (kWh)' },
    { key: 'trial_gain', label: 'Mutlak hata azalması (kWh)' }] : hourlyScoreColumns;
  const prefix = `${data.profile}_tahmin_${runId}_${day || 'tum_gunler'}`;
  const mae = key => matched.length ? matched.reduce((sum, row) => sum + row[key], 0) / matched.length : null;
  const improved = matched.filter(row => row.saved_error - row.test_error > 0.01).length;
  const worse = matched.filter(row => row.test_error - row.saved_error > 0.01).length;
  return <>
    <Panel title={data.profile + ' kuralları'}>
      <details className="details"><summary>Hesaplama koşulları</summary>
        <ul>
          <li>Güneş öğlesinden iki saatten fazla önce, eğimli ışınım ≥300 W/m² ve bulutluluk ≥%60 ise temel tahmin ×0,75.</li>
          <li>Güneş alçalırken saat içinde gün ışığı varsa, orta noktadaki yükseklik ≤12° ve sonraki ışınım daha düşükse, ilk 375 kWh için %80 alınır. Aşan kısmın %25’i, sonraki saatin eğimli ışınımının bu saatin ışınımına oranıyla çarpılır.</li>
          <li>Bu akşam koşullarında güneş yüksekliği ≤0°, ışınım ≤15 W/m² ve sonraki ışınım sıfırsa aday 0 kWh.</li>
          <li>Diğer saatlerde temel üretim hesabı uygulanır. Hücre sıcaklığı fiziksel hesapta kullanılır. Yağış ve rüzgâr inceleme için gösterilir.</li>
        </ul>
      </details>
      <label><input type="checkbox" checked={noonTrial} onChange={e => setNoonTrial(e.target.checked)} /> Öğle ışınım denemesini ekle</label>
      {noonTrial && <p className="muted">Güneş öğlesinin iki saat çevresinde, bulut ≥%80 ve eğimli ışınım 0–200 W/m² arasındaysa, art arda iki artışta mevcut ışınıma %75, sonraki saate %25 ağırlık verilir.</p>}
      <Field label="Öğleden sonra denemesi"><select value={afternoon} onChange={event => setAfternoon(event.target.value)}>
        <option value="off">Kapalı</option>
        <option value="fixed">Üretimi 0,65 ile çarp</option>
        <option value="blend">Sonraki saatin ışınımına %65 ağırlık ver</option>
      </select></Field>
      {afternoon !== 'off' && <p className="muted">Güneş alçalırken yüksekliği 12° üstünde ve en fazla 20° ise, sonraki saatin eğimli ışınımı da düşüyorsa uygulanır.
        {afternoon === 'blend' && ' Sonraki ışınımla, bu saatin sıcaklığında hesaplanan üretim daha düşükse aradaki farkın %65’i tahminden çıkarılır.'}</p>}
      <label><input type="checkbox" checked={morning} onChange={e => setMorning(e.target.checked)} /> Sabah indirimini 300–600 W/m² arasında kademeli uygula</label>
      <label><input type="checkbox" checked={sunset} onChange={e => setSunset(e.target.checked)} /> Gün batımında ilk 300 kWh’yi sonraki ışınıma göre azalt</label>
    </Panel>
    <Panel title="Saatlik sonuçlar" action={<Field label="Üretim günü"><select value={day} onChange={e => setDay(e.target.value)}>
      <option value="">Tüm günler</option>{dates.map(date => <option key={date} value={date}>{dateLabel(date, { year: 'numeric' })}</option>)}
    </select></Field>}>
      <div className="metrics-row">
        <Metric label="Kayıtlı saatlik MAE" value={number(mae('saved_error'), 2)} unit="kWh" />
        <Metric label="Aday saatlik MAE" value={number(mae('test_error'), 2)} unit="kWh" />
        {trialOn && <Metric label="Yeni denemelerle saatlik hata azalması" value={matched.length ? number(mae('trial_gain'), 2) : 'Veri yok'} unit="kWh" note="Pozitif değer iyileşme, negatif değer kötüleşme. Diğer seçenekler sabit." />}
        {afternoon !== 'off' && !trialOn && <Metric label="Öğleden sonra denemesi kapalıyken MAE" value={number(mae('reference_error'), 2)} unit="kWh" />}
        <Metric label="Karşılaştırılan saat" value={matched.length} unit={'/ ' + rows.length} />
        <Metric label="Yaklaşan / uzaklaşan saat" value={improved + ' / ' + worse} note="0,01 kWh tolerans" />
      </div>
      <EnergyChart data={rows} series={series} />
    </Panel>
    <Panel title="Test tahmininin başarı skoru" action={<Tabs value={mode} onChange={setMode} label="Test başarısı görünümü"
      options={[{ value: 'hourly', label: 'Saatlik' }, { value: 'daily', label: 'Günlük' }]} />}>
      <TableDownloads rows={scoreRows} columns={columns} sheetName={daily ? 'Günlük başarı' : 'Saatlik başarı'}
        filename={`${prefix}_${daily ? 'gunluk' : 'saatlik'}_basari${noonTrial ? '_ogle_denemesi' : ''}${afternoon === 'off' ? '' : '_aksam_' + afternoon}${morning ? '_kademeli_sabah' : ''}${sunset ? '_kademeli_aksam' : ''}`} />
      <DataTable key={day + mode} rows={scoreRows} columns={columns}
        caption={daily ? 'Günlük test başarısı' : 'Saatlik test başarısı'} />
      <p className="muted">Başarı, test tahmini ve gerçek üretimden küçük olanın büyük olana oranıdır. İkisi de sıfırsa başarı %100’dür.</p>
      {daily && <p className="muted">Günlük skor eşleşen saatlerin toplamlarıyla hesaplanır. Gerçek üretim beklenirken yalnız tahmin toplamı gösterilir.</p>}
    </Panel>
    <Panel title="Saatlik Open-Meteo verileri" description="Tahmin oluşturulurken kaydedilen hava değerleri. Saatler santralin yerel saatinde aralığın başlangıcını gösterir."
      action={<TableDownloads rows={rows} columns={weatherColumns} sheetName="Saatlik hava" filename={prefix + '_saatlik_hava'} />}>
      <DataTable key={day} rows={rows} columns={weatherColumns} caption="Seçili tahminin saatlik hava verileri" />
    </Panel>
  </>;
}

export default function ModelTestPage({ site, revision }) {
  const [selection, setSelection] = useState('');
  const [day, setDay] = useState('');
  const [noonTrial, setNoonTrial] = useState(false);
  const [morning, setMorning] = useState(false);
  const [sunset, setSunset] = useState(false);
  const [afternoon, setAfternoon] = useState('off');
  const runs = useApi(site ? '/sites/' + site.id + '/forecasts' : null, revision);
  const run = runs.data?.find(item => String(item.id) === selection) || runs.data?.[0];
  const test = useApi(run ? `/forecasts/${run.id}/model-test?noon_trial=${noonTrial}&afternoon_trial=${afternoon}&morning_ramp=${morning}&sunset_ramp=${sunset}` : null, revision);
  return <>
    <PageHeading title="Model testi" description="Üst menüden santrali seçin. Test, seçilen sürümün kayıtlı hava verilerini kullanır." />
    {!site ? <Empty title="Santral seçin" /> : runs.loading ? <Loading /> : runs.error ? <ErrorState error={runs.error} onRetry={runs.reload} /> :
      !run ? <Empty title="Bu santralde kayıtlı tahmin yok" /> : <>
        <Panel title={site.name}>
          <Field label="Kayıtlı tahmin"><select value={run.id} onChange={e => { setSelection(e.target.value); setDay(''); }}>
            {runs.data.map(item => <option key={item.id} value={item.id}>{runLabel(item)}</option>)}
          </select></Field>
          {run.source === 'historical' && <Notice>Bu sürüm geçmiş hava verileriyle hesaplandı.</Notice>}
        </Panel>
        {test.error ? <ErrorState error={test.error} onRetry={test.reload} /> : test.loading ? <Loading /> :
          test.data?.available ? <Results key={run.id} runId={run.id} data={test.data} day={day} setDay={setDay} noonTrial={noonTrial} setNoonTrial={setNoonTrial}
            morning={morning} setMorning={setMorning} sunset={sunset} setSunset={setSunset} afternoon={afternoon} setAfternoon={setAfternoon} /> :
          <Notice>{test.data?.reason}</Notice>}
      </>}
  </>;
}
