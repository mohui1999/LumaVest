import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';

export default function ComparisonTable({ spec }) {
  const columns = spec.data?.columns || [];
  const rows = spec.data?.rows || [];
  return <WidgetFrame spec={spec}><div className="comparison-scroll"><table className="comparison-table"><thead><tr>{columns.map((c) => <th key={c.key || c}>{c.label || c}</th>)}</tr></thead><tbody>{rows.map((row, i) => <tr key={row.id || i}>{columns.map((c) => <td key={c.key || c}>{row[c.key || c] ?? '—'}</td>)}</tr>)}</tbody></table></div></WidgetFrame>;
}
