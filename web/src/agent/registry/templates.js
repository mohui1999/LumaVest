/**
 * LumaVest Agent 组件模板库 + 预制栅格配方。
 *
 * 模板只描述 WidgetSpec，不绑定具体业务数据。后端 Agent、MCP 和 Skill
 * 都可以使用同一套 type/layout/visual/data 契约生成组件。
 * 栅格 token 见 gridSpec.js（与 backend widget_grid.py 对齐）。
 */

import { DEFAULT_VISUAL, GRID_RECIPE_META, normalizeVisual } from './gridSpec.js';

const base = (type, key, title, layout, data = {}, extra = {}) => ({
  id: `template-${key}`,
  type,
  version: '1.1',
  agent: extra.agent || 'host',
  topicKey: key,
  title,
  subtitle: extra.subtitle || '',
  layout,
  visual: normalizeVisual(extra.visual || DEFAULT_VISUAL),
  state: extra.state || 'ready',
  data,
  evidence: extra.evidence || [],
  actions: extra.actions || [],
  accessibility: { summary: extra.summary || title },
});

export const WIDGET_TEMPLATES = {
  welcome: () => base('NoteBlock', 'welcome', 'LumaVest Agent', { zone: 'hero', span: 12, order: 1 }, {
    text: '你的本地投研助手已就位。输入问题，Agent 会把分析结果整理成可视化组件。',
  }, { agent: 'host', subtitle: '投研助手', visual: { size: 'large', density: 'comfortable' } }),

  globalMarket: (rows = []) => base('MarketOverview', 'global-market', '全球市场行情', { zone: 'hero', span: 12, order: 5 }, {
    rows,
  }, { agent: 'macro', subtitle: '实时快照', summary: '全球主要市场指数实时行情', visual: { density: 'compact' } }),

  portfolioPositions: (rows = []) => base('PositionTable', 'positions', '持仓全景', { zone: 'main', span: 12, order: 10 }, {
    rows, showBroker: true,
  }, { agent: 'value', subtitle: '本地 SQLite 持仓数据', summary: '组合持仓明细和市值' }),

  pnlSummary: (metrics = {}) => base('MetricTile', 'pnl-summary', '收益概览', { zone: 'main', span: 12, order: 15 }, {
    metrics: [
      { label: '总资产', value: metrics.totalMarketValue ?? 0, format: 'currency', tone: 'neutral' },
      { label: '总投入', value: metrics.totalInvested ?? 0, format: 'currency', tone: 'neutral' },
      { label: '已实现盈亏', value: metrics.totalRealizedPnl ?? 0, format: 'currency', tone: 'pnl' },
      { label: '未实现盈亏', value: metrics.totalUnrealizedPnl ?? 0, format: 'currency', tone: 'pnl' },
      { label: '总收益率', value: metrics.totalPnlPercent ?? 0, format: 'percent', tone: 'pnl' },
    ],
  }, { agent: 'value', subtitle: '按本地账务口径计算', visual: { size: 'large', density: 'compact' }, summary: '组合资产和盈亏指标' }),

  riskRadar: (axes = []) => base('RiskRadar', 'risk', '风险雷达', { zone: 'side', span: 6, order: 20 }, {
    axes, note: '数值越高表示风险敞口越大。',
  }, { agent: 'risk', subtitle: '组合风险暴露', summary: '组合集中度、回撤和流动性风险', visual: { tone: 'warn', emphasis: 'strong' } }),

  returnTrend: (points = []) => base('TrendChart', 'return-trend', '资产与收益曲线', { zone: 'main', span: 12, order: 25 }, {
    series: points, xKey: 'date', lines: ['assetValue', 'pnl'],
  }, { agent: 'quant', subtitle: '历史快照', summary: '组合资产和收益历史趋势' }),

  verdict: (data = {}) => base('VerdictCard', 'verdict', 'Agent 综合结论', { zone: 'hero', span: 12, order: 30 }, data, {
    agent: 'host', subtitle: '多视角分析后的收敛结果', visual: { size: 'hero', density: 'comfortable', emphasis: 'strong' }, summary: 'Agent 对当前组合的综合判断',
  }),

  actionPlan: (actions = []) => base('ActionPlan', 'action-plan', '下一步行动', { zone: 'side', span: 6, order: 35 }, { rows: actions }, {
    agent: 'quant', subtitle: '可执行建议', summary: 'Agent 生成的可执行操作清单',
  }),

  evidence: (items = []) => base('EvidenceList', 'evidence', '数据溯源', { zone: 'evidence', span: 12, order: 90 }, { items }, {
    agent: 'evidence', subtitle: '来源、时间和计算口径', summary: '分析使用的数据来源和新鲜度',
  }),

  dividendCalendar: (rows = []) => base('Timeline', 'dividend-calendar', '股息日历', { zone: 'main', span: 6, order: 40 }, {
    items: rows,
  }, { agent: 'income', subtitle: '股息收入记录', summary: '股息记录和未来现金流时间线' }),

  // —— 扩展单卡预制 ——
  kpiStrip: (metrics = []) => base('MetricTile', 'kpi-strip', '关键指标', { zone: 'main', span: 12, order: 12 }, {
    metrics,
  }, { visual: { size: 'large', density: 'compact' }, summary: 'KPI 指标条' }),

  allocationBars: (items = []) => base('PercentageChart', 'allocation', '结构占比', { zone: 'main', span: 6, order: 22 }, {
    items, unit: '%', max: 100,
  }, { agent: 'quant', summary: '占比条形图' }),

  sentimentSnapshot: (score = 50) => base('SentimentDial', 'sentiment', '市场情绪', { zone: 'side', span: 4, order: 18 }, {
    score,
  }, { agent: 'contrarian', visual: { size: 'large', emphasis: 'strong' }, summary: '情绪仪表' }),

  insightBullets: (items = []) => base('InsightList', 'insights', '要点洞察', { zone: 'main', span: 6, order: 28 }, {
    items,
  }, { summary: '结构化洞察列表' }),

  comparisonMatrix: (payload = {}) => base('ComparisonTable', 'compare', '横向对比', { zone: 'main', span: 8, order: 32 }, payload, {
    summary: '多标的/多期对比表',
  }),

  timelineMilestones: (items = []) => base('Timeline', 'milestones', '关键里程碑', { zone: 'main', span: 6, order: 36 }, {
    items,
  }, { summary: '事件时间线' }),

  consensusMeter: (data = {}) => base('ConsensusGauge', 'consensus', '共识度', { zone: 'side', span: 4, order: 16 }, data, {
    visual: { size: 'large', emphasis: 'strong' }, summary: '多空共识仪表',
  }),

  debateBoard: (data = {}) => base('DebateStage', 'debate', '多空交锋', { zone: 'main', span: 8, order: 24 }, data, {
    visual: { size: 'large' }, summary: '辩论舞台',
  }),

  markdownBrief: (markdown = '') => base(
    String(markdown).length > 240 ? 'MarkdownDetail' : 'MarkdownSummary',
    'brief',
    '概要',
    { zone: 'hero', span: 12, order: 14 },
    { markdown, previewLimit: 240 },
    { visual: { size: 'large' }, summary: '可展开概要' },
  ),

  webHits: (results = []) => base('WebSearchResults', 'web-hits', '检索结果', { zone: 'main', span: 8, order: 26 }, {
    results,
  }, { agent: 'evidence', summary: '互联网检索结果' }),

  noteBrief: (text = '') => base('NoteBlock', 'note', '提示', { zone: 'side', span: 6, order: 80 }, {
    text,
  }, { visual: { chrome: 'bare', emphasis: 'quiet' }, summary: '短备注' }),
};

/**
 * 预制栅格：返回一组 WidgetSpec（空 data 骨架，业务侧填数）。
 * 与后端 GRID_RECIPES 构图保持同名同构。
 */
export const GRID_RECIPES = {
  'research-board': (data = {}) => [
    WIDGET_TEMPLATES.verdict(data.verdict || {}),
    WIDGET_TEMPLATES.markdownBrief(data.summary?.markdown || data.summary || ''),
    WIDGET_TEMPLATES.kpiStrip(data.metrics?.metrics || data.metrics || []),
    WIDGET_TEMPLATES.allocationBars(data.allocation?.items || data.allocation || []),
  ],
  'quote-strip': (data = {}) => [
    WIDGET_TEMPLATES.globalMarket(data.quotes?.rows || data.quotes || []),
    WIDGET_TEMPLATES.kpiStrip(data['quote-kpis']?.metrics || data.kpis || []),
    WIDGET_TEMPLATES.returnTrend(data['quote-trend']?.series || data.series || []),
  ],
  'risk-cockpit': (data = {}) => [
    WIDGET_TEMPLATES.riskRadar(data.risk?.axes || data.axes || []),
    WIDGET_TEMPLATES.kpiStrip(data['risk-kpis']?.metrics || []),
    WIDGET_TEMPLATES.insightBullets(data['risk-insights']?.items || []),
    WIDGET_TEMPLATES.actionPlan(data.hedge?.rows || data.hedge || []),
  ],
  'debate-floor': (data = {}) => [
    WIDGET_TEMPLATES.verdict(data.verdict || {}),
    WIDGET_TEMPLATES.debateBoard(data.debate || {}),
    WIDGET_TEMPLATES.consensusMeter(data.consensus || {}),
    WIDGET_TEMPLATES.evidence(data.evidence?.items || data.evidence || []),
  ],
  'earnings-desk': (data = {}) => [
    WIDGET_TEMPLATES.kpiStrip(data['fin-kpis']?.metrics || []),
    WIDGET_TEMPLATES.comparisonMatrix(data['fin-compare'] || {}),
    WIDGET_TEMPLATES.insightBullets(data['fin-flags']?.items || []),
    WIDGET_TEMPLATES.markdownBrief(data['fin-summary']?.markdown || ''),
    WIDGET_TEMPLATES.evidence(data['fin-evidence']?.items || []),
  ],
  'income-calendar': (data = {}) => [
    WIDGET_TEMPLATES.kpiStrip(data['yield-kpis']?.metrics || []),
    WIDGET_TEMPLATES.dividendCalendar(data['div-calendar']?.items || []),
    WIDGET_TEMPLATES.allocationBars(data['div-mix']?.items || []),
    WIDGET_TEMPLATES.insightBullets(data['income-notes']?.items || []),
  ],
  'market-pulse': (data = {}) => [
    WIDGET_TEMPLATES.globalMarket(data.global?.rows || []),
    WIDGET_TEMPLATES.sentimentSnapshot(data.sentiment?.score ?? 50),
    WIDGET_TEMPLATES.insightBullets(data['macro-notes']?.items || []),
    WIDGET_TEMPLATES.kpiStrip(data['macro-kpis']?.metrics || []),
  ],
  'action-brief': (data = {}) => [
    WIDGET_TEMPLATES.verdict(data.verdict || {}),
    WIDGET_TEMPLATES.kpiStrip(data['brief-kpis']?.metrics || []),
    WIDGET_TEMPLATES.actionPlan(data.actions?.rows || data.actions || []),
    WIDGET_TEMPLATES.insightBullets(data.why?.items || []),
    WIDGET_TEMPLATES.evidence(data.evidence?.items || []),
  ],
  'position-mosaic': (data = {}) => [
    WIDGET_TEMPLATES.pnlSummary(data.pnl || data.metrics || {}),
    WIDGET_TEMPLATES.portfolioPositions(data.positions?.rows || data.positions || []),
    WIDGET_TEMPLATES.allocationBars(data.weights?.items || []),
    WIDGET_TEMPLATES.riskRadar(data.concentration?.axes || []),
  ],
  'deep-dive': (data = {}) => [
    WIDGET_TEMPLATES.verdict(data.verdict || {}),
    WIDGET_TEMPLATES.returnTrend(data.price?.series || []),
    WIDGET_TEMPLATES.kpiStrip(data.fundamentals?.metrics || []),
    WIDGET_TEMPLATES.comparisonMatrix(data.peers || {}),
    WIDGET_TEMPLATES.insightBullets(data.thesis?.items || []),
    WIDGET_TEMPLATES.markdownBrief(data.memo?.markdown || data.memo || ''),
    WIDGET_TEMPLATES.evidence(data.evidence?.items || []),
  ],
  'signal-board': (data = {}) => [
    WIDGET_TEMPLATES.returnTrend(data.chart?.series || []),
    WIDGET_TEMPLATES.kpiStrip(data.signals?.metrics || []),
    WIDGET_TEMPLATES.insightBullets(data.levels?.items || []),
    WIDGET_TEMPLATES.actionPlan(data.tactics?.rows || []),
  ],
  'news-radar': (data = {}) => [
    WIDGET_TEMPLATES.webHits(data.hits?.results || data.hits || []),
    WIDGET_TEMPLATES.insightBullets(data.takeaways?.items || []),
    WIDGET_TEMPLATES.sentimentSnapshot(data.buzz?.score ?? 50),
    WIDGET_TEMPLATES.markdownBrief(data.brief?.markdown || ''),
    WIDGET_TEMPLATES.evidence(data.sources?.items || []),
  ],
};

export const WIDGET_TEMPLATE_META = Object.freeze({
  welcome: { label: '欢迎语', type: 'NoteBlock', category: '首页' },
  globalMarket: { label: '全球行情', type: 'MarketOverview', category: '行情' },
  portfolioPositions: { label: '持仓全景', type: 'PositionTable', category: '组合' },
  pnlSummary: { label: '收益概览', type: 'MetricTile', category: '组合' },
  riskRadar: { label: '风险雷达', type: 'RiskRadar', category: '风控' },
  returnTrend: { label: '收益曲线', type: 'TrendChart', category: '组合' },
  verdict: { label: '综合结论', type: 'VerdictCard', category: '结论' },
  actionPlan: { label: '行动清单', type: 'ActionPlan', category: '执行' },
  evidence: { label: '数据溯源', type: 'EvidenceList', category: '可信度' },
  dividendCalendar: { label: '股息日历', type: 'Timeline', category: '现金流' },
  kpiStrip: { label: 'KPI 条', type: 'MetricTile', category: '指标' },
  allocationBars: { label: '占比条', type: 'PercentageChart', category: '结构' },
  sentimentSnapshot: { label: '情绪仪', type: 'SentimentDial', category: '情绪' },
  insightBullets: { label: '洞察列表', type: 'InsightList', category: '洞察' },
  comparisonMatrix: { label: '对比表', type: 'ComparisonTable', category: '对比' },
  timelineMilestones: { label: '里程碑', type: 'Timeline', category: '时间线' },
  consensusMeter: { label: '共识度', type: 'ConsensusGauge', category: '结论' },
  debateBoard: { label: '辩论台', type: 'DebateStage', category: '辩论' },
  markdownBrief: { label: '概要卡', type: 'MarkdownSummary', category: '文本' },
  webHits: { label: '检索结果', type: 'WebSearchResults', category: '资讯' },
  noteBrief: { label: '短注', type: 'NoteBlock', category: '文本' },
});

export const createWidgetFromTemplate = (name, data) => {
  const factory = WIDGET_TEMPLATES[name];
  if (!factory) throw new Error(`未知 Widget 模板：${name}`);
  const widget = factory(data);
  return { ...widget, id: `${name}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}` };
};

export const createGridFromRecipe = (recipeId, data = {}) => {
  const factory = GRID_RECIPES[recipeId];
  if (!factory) throw new Error(`未知栅格配方：${recipeId}`);
  const stamp = Date.now().toString(36);
  return factory(data).map((widget, index) => ({
    ...widget,
    id: `${recipeId}-${index}-${stamp}`,
  }));
};

export const listWidgetTemplates = () => Object.entries(WIDGET_TEMPLATE_META).map(([id, meta]) => ({ id, ...meta }));
export const listGridRecipes = () => Object.entries(GRID_RECIPE_META).map(([id, meta]) => ({ id, ...meta }));
