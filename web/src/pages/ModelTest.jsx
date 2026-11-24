import React, { useState } from 'react';
import { dateLabel, number, runLabel, useApi } from '../api';
import { DataTable, Empty, ErrorState, Field, Loading, Metric, Notice, PageHeading, Panel } from '../components/ui';
import { EnergyChart } from '../components/Charts';

const series = [
  { key: 'predicted_energy_kwh', label: 'Kayıtlı tahmin', color: 'var(--color-energy)' },
  { key: 'candidate_kwh', label: 'Test adayı', color: '#6556a3' },
  { key: 'actual_energy_kwh', label: 'Gerçek üretim', color: '#267653' },
];
const columns = [
  'forecast_time', 'predicted_energy_kwh', { key: 'candidate_kwh', label: 'Test adayı (kWh)' }, 'actual_energy_kwh',
  { key: 'saved_error', label: 'Kayıtlı mutlak hata (kWh)' }, { key: 'test_error', label: 'Aday mutlak hata (kWh)' },
  { key: 'rule', label: 'Uygulanan kural' }, 'tilted_radiation', 'cloud_cover', 'precipitation_mm', 'wind_speed',
];

function Results({ data, noonTrial, setNoonTrial, day, setDay }) {
  const dates = [...new Set(data.hourly.map(row => row.forecast_time.slice(0, 10)))];
  const rows = data.hourly.filter(row => !day || row.forecast_time.startsWith(day)).map(row => ({
    ...row,
    saved_error: row.actual_energy_kwh == null ? null : Math.abs(row.predicted_energy_kwh - row.actual_energy_kwh),
    test_error: row.actual_energy_kwh == null || row.candidate_kwh == null ? null : Math.abs(row.candidate_kwh - row.actual_energy_kwh),
  }));
  const matched = rows.filter(row => row.test_error != null);
  const mae = key => matched.length ? matched.reduce((sum, row) => sum + row[key], 0) / matched.length : null;
  const improved = matched.filter(row => row.saved_error - row.test_error > 0.01).length;
  const worse = matched.filter(row => row.test_error - row.saved_error > 0.01).length;
  return <>
    <Panel title={data.profile + ' kuralları'}>
      <details className="details"><summary>Hesaplama koşulları</summary>
        <ul>
          <li>Güneş öğlesinden iki saatten fazla önce, eğimli ışınım ≥300 W/m² ve bulutluluk ≥%60 ise temel tahmin ×0,75.</li>
          <li>Güneş alçalırken saat içinde gün ışığı varsa, orta noktadaki yükseklik ≤12° ve sonraki ışınım daha düşükse, ilk 375 kWh ×0,80 ve aşan kısım ×0,25.</li>
          <li>Bu akşam koşullarında güneş yüksekliği ≤0°, ışınım ≤15 W/m² ve sonraki ışınım sıfırsa aday 0 kWh.</li>
          <li>Diğer saatlerde temel üretim hesabı uygulanır. Hücre sıcaklığı fiziksel hesapta kullanılır. Yağış ve rüzgâr inceleme için gösterilir.</li>
        </ul>
      </details>
      <label><input type="checkbox" checked={noonTrial} onChange={e => setNoonTrial(e.target.checked)} /> Öğle ışınım denemesini ekle</label>
      {noonTrial && <p className="muted">Güneş öğlesinin iki saat çevresinde, bulut ≥%80 ve eğimli ışınım 0–200 W/m² arasındaysa, art arda iki artışta mevcut ışınıma %75, sonraki saate %25 ağırlık verilir.</p>}
    </Panel>
    <Panel title="Saatlik sonuçlar" action={<Field label="Üretim günü"><select value={day} onChange={e => setDay(e.target.value)}>
      <option value="">Tüm günler</option>{dates.map(date => <option key={date} value={date}>{dateLabel(date, { year: 'numeric' })}</option>)}
    </select></Field>}>
      <div className="metrics-row">
        <Metric label="Kayıtlı saatlik MAE" value={number(mae('saved_error'), 2)} unit="kWh" />
        <Metric label="Aday saatlik MAE" value={number(mae('test_error'), 2)} unit="kWh" />
        <Metric label="Karşılaştırılan saat" value={matched.length} unit={'/ ' + rows.length} />
        <Metric label="Yaklaşan / uzaklaşan saat" value={improved + ' / ' + worse} note="0,01 kWh tolerans" />
      </div>
      <EnergyChart data={rows} series={series} />
      <DataTable key={day} rows={rows} columns={columns} caption="Saat başına test adayı ve uygulanan kural" />
    </Panel>
  </>;
}

export default function ModelTestPage({ site, revision }) {
  const [selection, setSelection] = useState('');
  const [day, setDay] = useState('');
  const [noonTrial, setNoonTrial] = useState(false);
  const runs = useApi(site ? '/sites/' + site.id + '/forecasts' : null, revision);
  const run = runs.data?.find(item => String(item.id) === selection) || runs.data?.[0];
  const test = useApi(run ? '/forecasts/' + run.id + '/model-test?noon_trial=' + noonTrial : null, revision);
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
          test.data?.available ? <Results key={run.id} data={test.data} day={day} setDay={setDay} noonTrial={noonTrial} setNoonTrial={setNoonTrial} /> :
          <Notice>{test.data?.reason}</Notice>}
      </>}
  </>;
}
