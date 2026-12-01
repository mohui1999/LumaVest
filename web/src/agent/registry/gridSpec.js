/**
 * Widget 栅格内部样式规范（与后端 lumavest/agents/widget_grid.py 对齐）。
 *
 * LLM / Agent 可在枚举内创新组合；越界值由 normalizeVisual / normalizeLayout 回落默认。
 */

export const VALID_ZONES = Object.freeze(['hero', 'main', 'side', 'evidence']);
export const VALID_SPANS = Object.freeze([3, 4, 6, 8, 12]);
export const SPAN_ALIASES = Object.freeze({
  quarter: 3, third: 4, half: 6, wide: 8, full: 12,
});

export const VALID_SIZES = Object.freeze(['compact', 'medium', 'large', 'hero']);
export const VALID_DENSITIES = Object.freeze(['compact', 'comfortable', 'dense']);
export const VALID_EMPHASIS = Object.freeze(['quiet', 'normal', 'strong']);
export const VALID_CHROME = Object.freeze(['glass', 'solid', 'bare']);
export const VALID_TONES = Object.freeze(['neutral', 'bull', 'bear', 'warn', 'info']);
export const VALID_ACCENTS = Object.freeze(['inherit', 'agent', 'verdict']);

export const DEFAULT_VISUAL = Object.freeze({
  size: 'medium',
  density: 'comfortable',
  emphasis: 'normal',
  chrome: 'glass',
  tone: 'neutral',
  accent: 'agent',
});

export const ZONE_GUIDE = Object.freeze({
  hero: '裁决/总览，通常 1–2 个宽组件',
  main: '主分析：图表、表格、对比',
  side: '辅助：雷达、情绪、行动清单',
  evidence: '溯源：证据链与来源',
});

export const REGISTERED_WIDGET_TYPES = Object.freeze({
  VerdictCard: { role: '结论', spans: [12, 8], zones: ['hero'] },
  ConsensusGauge: { role: '共识', spans: [6, 4], zones: ['hero', 'side'] },
  TrendChart: { role: '走势', spans: [12, 8, 6], zones: ['main'] },
  PercentageChart: { role: '占比', spans: [6, 4], zones: ['main', 'side'] },
  PositionTable: { role: '持仓表', spans: [12, 8], zones: ['main'] },
  RiskRadar: { role: '风险', spans: [6, 4], zones: ['side', 'main'] },
  SentimentDial: { role: '情绪', spans: [4, 3, 6], zones: ['side', 'main'] },
  DebateStage: { role: '辩论', spans: [12, 8], zones: ['main'] },
  ActionPlan: { role: '行动', spans: [6, 4, 8], zones: ['side', 'main'] },
  EvidenceList: { role: '溯源', spans: [12, 6], zones: ['evidence', 'side'] },
  NoteBlock: { role: '短注', spans: [12, 6], zones: ['side', 'main'] },
  MarketOverview: { role: '行情条', spans: [12, 8], zones: ['hero', 'main'] },
  MetricTile: { role: '指标组', spans: [12, 8, 6, 4], zones: ['main', 'hero', 'side'] },
  InsightList: { role: '洞察', spans: [6, 4, 8], zones: ['main', 'side'] },
  ComparisonTable: { role: '对比表', spans: [12, 8, 6], zones: ['main'] },
  Timeline: { role: '时间线', spans: [6, 4, 8], zones: ['main', 'side'] },
  MarkdownSummary: { role: '短概要', spans: [12, 8, 6], zones: ['hero', 'main'] },
  MarkdownDetail: { role: '长概要', spans: [12, 8], zones: ['hero', 'main'] },
  WebSearchResults: { role: '检索', spans: [12, 8, 6], zones: ['main', 'side'] },
});

/** 预制栅格配方元数据（构图由 templates.js / 后端 materialize_recipe 完成） */
export const GRID_RECIPE_META = Object.freeze({
  'research-board': { label: '投研裁决板', intent: '持仓/组合综合研判' },
  'quote-strip': { label: '行情快览条', intent: '查价/指数/多标的行情' },
  'risk-cockpit': { label: '风控驾驶舱', intent: '风险体检/集中度/回撤' },
  'debate-floor': { label: '多空辩论场', intent: '分歧大、需多空交锋' },
  'earnings-desk': { label: '财报工位', intent: '三表/财务质量' },
  'income-calendar': { label: '股息日历台', intent: '现金流/股息节奏' },
  'market-pulse': { label: '市场脉搏', intent: '宏观/情绪快照' },
  'action-brief': { label: '行动简报', intent: '结论+建议+证据' },
  'position-mosaic': { label: '持仓马赛克', intent: '持仓全景与结构' },
  'deep-dive': { label: '单股深挖台', intent: '单标的深挖' },
  'signal-board': { label: '信号看板', intent: '技术信号/进出场' },
  'news-radar': { label: '资讯雷达', intent: '新闻/舆情检索收口' },
});

export function resolveSpan(value, fallback = 6) {
  if (typeof value === 'string' && SPAN_ALIASES[value] != null) return SPAN_ALIASES[value];
  const n = Number(value);
  return VALID_SPANS.includes(n) ? n : fallback;
}

export function normalizeVisual(raw = {}) {
  const src = raw && typeof raw === 'object' ? raw : {};
  const pick = (key, allowed) => (allowed.includes(src[key]) ? src[key] : DEFAULT_VISUAL[key]);
  return {
    size: pick('size', VALID_SIZES),
    density: pick('density', VALID_DENSITIES),
    emphasis: pick('emphasis', VALID_EMPHASIS),
    chrome: pick('chrome', VALID_CHROME),
    tone: pick('tone', VALID_TONES),
    accent: pick('accent', VALID_ACCENTS),
  };
}

export function normalizeLayout(raw = {}) {
  const src = raw && typeof raw === 'object' ? raw : {};
  return {
    zone: VALID_ZONES.includes(src.zone) ? src.zone : 'main',
    span: resolveSpan(src.span, 6),
    order: Number.isFinite(Number(src.order)) ? Number(src.order) : 0,
    ...(src.collapsible != null ? { collapsible: Boolean(src.collapsible) } : {}),
  };
}

export function visualClassNames(visual) {
  const v = normalizeVisual(visual);
  return [
    `size-${v.size}`,
    `density-${v.density}`,
    `emphasis-${v.emphasis}`,
    `chrome-${v.chrome}`,
    `tone-${v.tone}`,
    `accent-${v.accent}`,
  ].join(' ');
}

export function listGridRecipes() {
  return Object.entries(GRID_RECIPE_META).map(([id, meta]) => ({ id, ...meta }));
}
