/**
 * LumaVest Agent 主题：12 位 Agent 的身份、流派、专属色。
 *
 * 配色与立场语义遵循中国习惯：涨 / 看多 = 红，跌 / 看空 = 绿。
 * 所有组件只从这里取色，禁止在组件里硬编码颜色。
 */

export const AGENTS = {
  value: {
    id: 'value',
    name: '价值守夜人',
    emoji: '🏛',
    school: '巴菲特 / 格雷厄姆',
    lens: '长期估值',
    looks: ['PE/PB 分位', 'ROE', '自由现金流', '安全边际'],
    color: '#D4A24C',
    widgets: ['ValuationBand', 'MoatScore'],
  },
  growth: {
    id: 'growth',
    name: '成长猎手',
    emoji: '🚀',
    school: '彼得林奇 / ARK',
    lens: '赛道 β',
    looks: ['营收增速', '研发占比', 'TAM', '渗透率'],
    color: '#7C6BFF',
    widgets: ['GrowthRunway', 'MilestoneTimeline'],
  },
  technic: {
    id: 'technic',
    name: '技术官',
    emoji: '📉',
    school: '趋势 / 量价',
    lens: '右侧交易',
    looks: ['MA/EMA', 'MACD', 'RSI', '布林带', '支撑压力'],
    color: '#3B9EFF',
    widgets: ['TrendChart', 'SignalCard'],
  },
  macro: {
    id: 'macro',
    name: '宏观舵手',
    emoji: '🌊',
    school: '自上而下',
    lens: '资产配置',
    looks: ['利率', '汇率', 'PMI/CPI', '行业轮动'],
    color: '#4FB8A8',
    widgets: ['MacroDial', 'RotationMatrix'],
  },
  income: {
    id: 'income',
    name: '现金流官',
    emoji: '💰',
    school: '吃息策略',
    lens: '现金流为王',
    looks: ['股息率', '派息稳定性', '除权节奏', '覆盖倍数'],
    color: '#E8B33B',
    widgets: ['DividendCalendar', 'CashflowSim'],
  },
  risk: {
    id: 'risk',
    name: '风控官',
    emoji: '🧊',
    school: '组合风险',
    lens: '一票否决权',
    looks: ['集中度', '最大回撤', '波动率', '流动性'],
    color: '#FF7A6B',
    widgets: ['RiskRadar', 'ConcentrationBar'],
    veto: true,
  },
  quant: {
    id: 'quant',
    name: '交易执行员',
    emoji: '🎲',
    school: '战术执行',
    lens: '抠价格',
    looks: ['建仓价位', '分批比例', '止损止盈', '做 T 摊成本'],
    color: '#39C07A',
    widgets: ['ActionPlan', 'LadderGrid'],
  },
  contrarian: {
    id: 'contrarian',
    name: '逆向观察者',
    emoji: '🧘',
    school: '情绪极值',
    lens: '反向出题',
    looks: ['拥挤度', '换手冷热', '资金流', '负面密度'],
    color: '#B48CF0',
    widgets: ['SentimentDial', 'ContrarianNote'],
  },
  'financial-report': {
    id: 'financial-report',
    name: '财报分析员',
    emoji: '📑',
    school: '三表与财务质量',
    lens: '从报表找经营真相',
    looks: ['利润趋势', '资产质量', '现金流', '造假风险'],
    color: '#36B8C7',
    widgets: ['MetricTile', 'ComparisonTable', 'EvidenceList', 'MarkdownSummary'],
  },
  bull: {
    id: 'bull',
    name: '多头研究员',
    emoji: '🐂',
    school: '辩论正方',
    lens: '必须说满',
    looks: ['最强利多', '反驳空头'],
    color: '#F0544C',
    widgets: ['DebateStage'],
  },
  bear: {
    id: 'bear',
    name: '空头研究员',
    emoji: '🐻',
    school: '辩论反方',
    lens: '必须挑刺',
    looks: ['论据漏洞', '尾部风险', '证伪条件'],
    color: '#4CAF82',
    widgets: ['DebateStage'],
  },
  evidence: {
    id: 'evidence',
    name: '查证员',
    emoji: '🔍',
    school: '事实守门人',
    lens: '非观点',
    looks: ['数字出处', '时间戳新鲜度'],
    color: '#8A93A6',
    widgets: ['EvidenceList', 'FreshnessBadge'],
  },
  host: {
    id: 'host',
    name: '主持人',
    emoji: '🎙',
    school: '仲裁 / 控场',
    lens: '不给观点',
    looks: ['是否收敛', '分歧度', '是否加赛'],
    color: '#C9CFDB',
    widgets: ['RoundTimeline', 'VerdictCard'],
  },
};

export const AGENT_LIST = Object.values(AGENTS);

export const getAgent = (id) => AGENTS[id] || {
  id: id || 'unknown',
  name: id || '未知',
  emoji: '❓',
  school: '',
  lens: '',
  looks: [],
  color: '#8A93A6',
  widgets: [],
};

/** 六档裁决。颜色遵循中国语义：做多红，做空绿。 */
export const VERDICTS = {
  BUY: { label: '买入', tone: 'up', color: '#F0544C', desc: '建立新仓位' },
  ADD: { label: '加仓', tone: 'up', color: '#E8705F', desc: '在现有仓位上加码' },
  TRIM: { label: '减仓', tone: 'down', color: '#4CAF82', desc: '部分获利了结' },
  SELL: { label: '卖出', tone: 'down', color: '#2E9E6B', desc: '清仓或回避' },
  HOLD: { label: '持有', tone: 'flat', color: '#8A93A6', desc: '维持现状' },
  WAIT: { label: '观望', tone: 'flat', color: '#C9CFDB', desc: '暂不动作' },
};

export const getVerdict = (v) => VERDICTS[v] || { label: v || '—', tone: 'flat', color: '#8A93A6', desc: '' };

/** 分歧度分档。<25 共识，25-55 温和，>55 严重。 */
export const divergenceTier = (score) => {
  const s = Number(score) || 0;
  if (s < 25) return { tier: 'low', emoji: '🟢', label: '高度共识', color: '#39C07A' };
  if (s <= 55) return { tier: 'mid', emoji: '🟡', label: '温和分歧', color: '#E8B33B' };
  return { tier: 'high', emoji: '🔴', label: '严重分歧', color: '#FF7A6B' };
};

/** 涨红跌绿：数值符号决定颜色。 */
export const pnlColor = (v) => {
  const n = Number(v);
  if (!Number.isFinite(n) || n === 0) return '#8A93A6';
  return n > 0 ? '#F0544C' : '#2E9E6B';
};

export const ZONE_ORDER = ['hero', 'main', 'side', 'evidence'];
