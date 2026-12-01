import React from 'react';
import { Radar, RadarChart, PolarGrid, PolarAngleAxis, PolarRadiusAxis, ResponsiveContainer } from 'recharts';
import WidgetFrame from './WidgetFrame.jsx';

/**
 * 风险雷达。axes: [{key, label, value, max}]
 * value 越大代表风险敞口越高。
 */
export default function RiskRadar({ spec }) {
  const d = spec.data || {};
  const axes = d.axes || [];
  const data = axes.map((a) => ({
    subject: a.label,
    value: Math.max(0, Math.min(100, Number(a.value) || 0)),
    full: Number(a.max) || 100,
  }));

  if (!data.length) {
    return (
      <WidgetFrame spec={spec}>
        <p className="radar-empty">暂无风险指标。</p>
      </WidgetFrame>
    );
  }

  return (
    <WidgetFrame spec={spec}>
      <div style={{ width: '100%', height: 240 }}>
        <ResponsiveContainer>
          <RadarChart data={data} outerRadius="72%">
            <PolarGrid stroke="rgba(140,130,170,0.22)" />
            <PolarAngleAxis dataKey="subject" tick={{ fill: '#a49bb8', fontSize: 11 }} />
            <PolarRadiusAxis angle={90} domain={[0, 100]} tick={false} axisLine={false} />
            <Radar
              dataKey="value"
              stroke="var(--agent-color)"
              fill="var(--agent-color)"
              fillOpacity={0.28}
            />
          </RadarChart>
        </ResponsiveContainer>
      </div>
      {d.note && <p className="radar-note">{d.note}</p>}
    </WidgetFrame>
  );
}
