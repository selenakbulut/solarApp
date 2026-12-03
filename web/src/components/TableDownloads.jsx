import React from 'react';
import * as XLSX from 'xlsx';
import { downloadCsv } from '../api';
import { Button } from './ui';

export default function TableDownloads({ rows, columns, filename, sheetName }) {
  function download(format) {
    const records = rows.map(row => Object.fromEntries(columns.map(({ key, label }) => [label, row[key]])));
    if (format === 'csv') {
      downloadCsv(records, filename + '.csv');
      return;
    }
    const book = XLSX.utils.book_new();
    const sheet = XLSX.utils.json_to_sheet(records);
    sheet['!cols'] = columns.map(({ label, key }) => ({ wch: Math.max(label.length + 3, key === 'rule' ? 35 : 20) }));
    XLSX.utils.book_append_sheet(book, sheet, sheetName);
    XLSX.writeFile(book, filename + '.xlsx');
  }
  return <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
    <Button disabled={!rows.length} onClick={() => download('csv')}>CSV indir</Button>
    <Button disabled={!rows.length} onClick={() => download('xlsx')}>Excel indir</Button>
  </div>;
}
