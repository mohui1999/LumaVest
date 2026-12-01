import React from 'react';
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, ReferenceLine } from 'recharts';
import WidgetFrame from './WidgetFrame.jsx';

/**
 * 走势图。必画黄线 = 用户的实际持仓均价，这是和外部工具最大的差异点。
 * candles/series 由后端给，前端只负责画，不插值不计算。
 */
export default function TrendChart({ spec }) {
  const d = spec.data || {};
  const series = d.series || [];
  const avgCost = Number(d.positionAvgCost);

  return (
    <WidgetFrame spec={spec}>
      <div style={{ width: '100%', height: 320 }}>
        {series.length === 0 ? (
          <p className="trend-empty">暂无走势数据。</p>
        ) : (
          <ResponsiveContainer>
            <LineChart data={series} margin={{ top: 8, right: 16, bottom: 4, left: 0 }}>
              <CartesianGrid stroke="rgba(140,130,170,0.16)" vertical={false} />
              <XAxis dataKey="t" tick={{ fill: '#a49bb8', fontSize: 11 }} axisLine={false} tickLine={false} />
              <YAxis domain={['auto', 'auto']} tick={{ fill: '#a49bb8', fontSize: 11 }} axisLine={false} tickLine={false} width={52} />
              <Tooltip
                contentStyle={{ background: 'rgba(31,27,48,0.92)', border: '1px solid rgba(201,181,247,0.18)', borderRadius: 10, fontSize: 12 }}
                labelStyle={{ color: '#a49bb8' }}
              />
              <Line type="monotone" dataKey="c" stroke="var(--agent-color)" strokeWidth={2} dot={false} name="价格" />
              {Number.isFinite(avgCost) && (
                <ReferenceLine
                  y={avgCost}
                  stroke="#E8B33B"
                  strokeDasharray="5 4"
                  strokeWidth={1.6}
                  label={{ value: `持仓均价 ${avgCost}`, position: 'insideTopRight', fill: '#E8B33B', fontSize: 11 }}
                />
              )}
              {(d.markers || []).map((m, i) => (
                <ReferenceLine
                  key={i}
                  x={m.t}
                  stroke={m.kind === 'buy' ? '#F0544C' : '#2E9E6B'}
                  strokeDasharray="3 3"
                  label={{ value: m.label || '', position: 'top', fill: '#a49bb8', fontSize: 10 }}
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>
      <div className="trend-legend">
        <span><i className="lg-line" style={{ background: 'var(--agent-color)' }} />价格</span>
        {Number.isFinite(avgCost) && <span><i className="lg-line" style={{ background: '#E8B33B' }} />持仓均价</span>}
        {d.range && <span className="trend-range">{d.range}</span>}
      </div>
    </WidgetFrame>
  );
}
