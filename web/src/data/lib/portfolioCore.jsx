import {
  BarChart3,
  Activity,
  TrendingUp,
  TrendingDown,
  Briefcase,
  Globe,
  History,
  Info,
} from 'lucide-react';

/**
 * portfolioCore 集中放置可复用的纯工具和轻量 UI helper。
 * 约定：
 * - marketKey: 'cn' | 'hk' | 'us'，用于决定货币、行情代码、交易时间和展示名称。
 * - rawData: 前端标准化后的 portfolio/securities/trades 三层数据。
 * - backendDataset: Spring Boot 后端返回的原始 portfolio 数据集。
 * - quoteDetails: 按 symbol 索引的行情快照，用于补充现价、涨跌额和盘前/盘后价格。
 */

export const VS_CHART_ITEM_ICONS = [BarChart3, Activity, TrendingUp, TrendingDown, Briefcase, Globe, History, Info];

/**
 * 根据股票 key 稳定选择一个 VS 图表列表图标。
 * @param {string} key 股票代码或 groupKey，用作稳定 hash 输入。
 * @returns {import('react').ComponentType} lucide-react 图标组件。
 */
export const getVsChartItemIcon = (key) => {
  const normalized = String(key || '');
  const hash = normalized.split('').reduce((sum, char) => sum + char.charCodeAt(0), 0);
  return VS_CHART_ITEM_ICONS[hash % VS_CHART_ITEM_ICONS.length];
};

export const shouldUseLocalStockName = (marketKey) => marketKey === 'cn' || marketKey === 'hk';

/**
 * 获取股票在列表/标题里的主显示名。
 * @param {object} item 持仓、证券或交易对象，通常包含 symbol/name/shortName/englishName。
 * @param {string} marketKey 市场 key；A 股/港股优先显示本地名称，美股优先显示代码。
 * @param {string} fallbackSymbol item 缺少 symbol 时的兜底代码。
 * @returns {string} 面向用户展示的股票名称。
 */
export const getStockDisplayName = (item, marketKey, fallbackSymbol = '') => {
  const symbol = fallbackSymbol || item?.symbol || '';
  return shouldUseLocalStockName(marketKey)
    ? (item?.shortName || item?.name || item?.englishName || symbol)
    : (symbol || item?.shortName || item?.name || item?.englishName || '');
};

// 格式化数字
export const formatCurrency = (value, currency = 'USD', locale = 'en-US', minimumFractionDigits = 2, maximumFractionDigits = 2) => {
  // 防止后端返回 null/空/非法币种导致 Intl.NumberFormat 抛 RangeError 使整页崩溃
  const safeCurrency = (typeof currency === 'string' && /^[A-Za-z]{3}$/.test(currency)) ? currency.toUpperCase() : 'USD';
  const safeValue = typeof value === 'number' && Number.isFinite(value) ? value : 0;
  return new Intl.NumberFormat(locale, {
    style: 'currency',
    currency: safeCurrency,
    minimumFractionDigits,
    maximumFractionDigits,
  }).format(safeValue);
};
export const formatNumber = (value) => new Intl.NumberFormat('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 4 }).format(value);
export const formatShares = (value, marketKey = 'us') => {
  const digits = (marketKey === 'cn' || marketKey === 'hk') ? 0 : 4;
  const numeric = Number(value || 0);
  const formatted = new Intl.NumberFormat('en-US', {
    minimumFractionDigits: 0,
    maximumFractionDigits: digits,
  }).format(numeric);
  return `${formatted} 股`;
};
export const formatPercent = (value) => new Intl.NumberFormat('en-US', { style: 'percent', minimumFractionDigits: 2, signDisplay: 'always' }).format(value / 100);
export const formatCompactNumber = (value) => new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 2 }).format(value);
export const hasValue = (value) => typeof value === 'number' && Number.isFinite(value);
export const toNumberOrNull = (value) => {
  if (value === null || value === undefined || value === '') {
    return null;
  }
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
};
export const getTodayBeijingDate = () => new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
}).format(new Date());
export const getNowBeijingTime = () => new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Shanghai',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
}).format(new Date());

export const marketConfigs = {
  cn: {
    key: 'cn',
    label: 'A股',
    vsLabel: 'CN Stock',
    portfolioName: 'A股投资组合',
    vsPortfolioName: 'CN Stock Portfolio',
    currency: 'CNY',
    locale: 'zh-CN',
  },
  hk: {
    key: 'hk',
    label: '港股',
    vsLabel: 'HK Stock',
    portfolioName: '港股投资组合',
    vsPortfolioName: 'HK Stock Portfolio',
    currency: 'HKD',
    locale: 'zh-HK',
  },
  us: {
    key: 'us',
    label: '美股',
    vsLabel: 'US Stock',
    portfolioName: '美股投资组合',
    vsPortfolioName: 'US Stock Portfolio',
    currency: 'USD',
    locale: 'en-US',
  },
};

export const STOCK_API_BASE_URL = import.meta.env.VITE_STOCK_API_BASE_URL || '/api/quote';
export const BACKEND_API_BASE_URL = import.meta.env.VITE_BACKEND_API_BASE_URL || '/api/backend';
export const TSELL_WATCHLIST_STORAGE_KEY = 'stock-portfolio-tsell-watchlist-v1';
export const MARKET_KEYS = Object.keys(marketConfigs);
export const createMarketMap = (factory) => Object.fromEntries(MARKET_KEYS.map((marketKey) => [marketKey, factory(marketConfigs[marketKey])]));

/** 本地单用户模式不发送认证头。 */
export const getAuthHeaders = () => ({});

/**
 * 获取数字小数位长度，用于根据后端/行情原始精度展示价格。
 * @param {number|string} value 待检测的数值。
 * @returns {number} 去除末尾 0 后的小数位数。
 */
export const getFractionDigits = (value) => {
  if (!hasValue(value)) {
    return 0;
  }

  const normalized = String(value);
  if (!normalized.includes('.')) {
    return 0;
  }

  return normalized.split('.')[1].replace(/0+$/, '').length;
};

/**
 * 归一化本地做T观察列表，过滤空值并去重。
 * @param {object} value localStorage 中解析出的观察列表对象。
 * @returns {{us: string[], hk: string[], cn: string[]}} 按市场分组的 symbol 列表。
 */
export const normalizeTsellWatchlist = (value) => {
  const base = createMarketMap(() => []);
  if (!value || typeof value !== 'object') {
    return base;
  }

  Object.keys(base).forEach((marketKey) => {
    const symbols = Array.isArray(value[marketKey]) ? value[marketKey] : [];
    base[marketKey] = [...new Set(symbols.map((symbol) => String(symbol || '').trim().toUpperCase()).filter(Boolean))];
  });

  return base;
};

/**
 * 从 localStorage 读取做T观察列表初始值。
 * @returns {{us: string[], cn: string[]}} 可直接放入 React state 的观察列表。
 */
export const getInitialTsellWatchlist = () => {
  if (typeof window === 'undefined') {
    return normalizeTsellWatchlist(null);
  }

  try {
    return normalizeTsellWatchlist(JSON.parse(window.localStorage.getItem(TSELL_WATCHLIST_STORAGE_KEY) || '{}'));
  } catch {
    return normalizeTsellWatchlist(null);
  }
};

export const marketStateMap = {
  PRE: '盘前',
  REGULAR: '盘中',
  POST: '盘后',
  CLOSED: '已收盘',
};

/**
 * 根据行情类型推断证券类别标签。
 * @param {object} quote 行情快照，可能包含 quoteType/typeDisp/longName/shortName。
 * @param {object} item 持仓或证券元数据。
 * @returns {'ETF'|'股票'} 当前 UI 使用的简化类型标签。
 */
export const getSecurityTypeLabel = (quote, item) => {
  const quoteType = String(quote?.quoteType || '').toUpperCase();
  const typeDisp = String(quote?.typeDisp || '');
  const displayName = `${item?.name || ''} ${item?.shortName || ''} ${quote?.longName || ''} ${quote?.shortName || ''}`.toUpperCase();

  if (quoteType === 'ETF' || typeDisp.toUpperCase() === 'ETF' || displayName.includes('ETF')) {
    return 'ETF';
  }

  if (quoteType === 'EQUITY') {
    return '股票';
  }

  return '股票';
};

/**
 * 把中文交易类型/方向归一化为系统动作。
 * @param {object} trade 交易记录，读取 type/order_type/orderType 字段。
 * @returns {'buy'|'sell'|'dividend'|'dividend_tax'|'bonus'|'other'} 标准交易动作。
 */
export const getTradeAction = (trade) => {
  const typeText = `${trade?.type || ''}${trade?.order_type || ''}`;

  if (/(扣税|差异扣税|股息税)/.test(typeText)) {
    return 'dividend_tax';
  }

  if (/(分红|派息|红利)/.test(typeText)) {
    return 'dividend';
  }

  if (/(送股|转增|配股)/.test(typeText)) {
    return 'bonus';
  }

  if (/(卖出|清仓|减仓|卖)/.test(typeText)) {
    return 'sell';
  }

  if (/(买入|建仓|加仓|买)/.test(typeText)) {
    return 'buy';
  }

  return 'other';
};

/**
 * 将后端交易记录整理成前端统一交易结构。
 * @param {object} trade 后端交易对象，支持新旧字段名。
 * @param {object} security 证券元数据，用于补齐名称。
 * @param {string} fallbackSymbol trade 缺少 symbol 时的兜底代码。
 * @returns {object} 标准化后的交易记录。
 */
export const normalizeBackendTradeRecord = (trade, security = {}, fallbackSymbol = '') => {
  const symbol = String(trade?.symbol || fallbackSymbol || '').trim();
  const normalizedTradeUid = String(trade?.tradeUid || '').trim() || null;
  const normalizedTradeId = trade?.id ?? trade?.externalTradeId ?? null;
  const normalizedAction = String(trade?.action || '').trim().toLowerCase();

  return {
    ...trade,
    id: normalizedTradeUid || normalizedTradeId,
    tradeUid: normalizedTradeUid,
    externalTradeId: normalizedTradeId,
    symbol,
    date: trade?.tradeDate || trade?.date || '',
    time: trade?.tradeTime || trade?.time || '00:00:00',
    order_type: trade?.orderType || trade?.order_type || '',
    shortName: security?.shortName || security?.name || symbol,
    englishName: security?.englishName || security?.name || security?.shortName || symbol,
    name: security?.name || security?.shortName || symbol,
    realizedPnl: Number(trade?.realizedPnl || 0),
    costAfterTrade: Number(trade?.costAfterTrade || 0),
    dilutedCostAfterTrade: toNumberOrNull(trade?.dilutedCostAfterTrade),
    quantity: Number(trade?.quantity || 0),
    price: Number(trade?.price || 0),
    amount: Number(trade?.amount || 0),
    commission: Number(trade?.commission || 0),
    action: ['buy', 'sell', 'dividend', 'bonus'].includes(normalizedAction)
      ? normalizedAction
      : getTradeAction({
          type: trade?.type,
          order_type: trade?.orderType || trade?.order_type,
        }),
  };
};

export const getBeijingMinutes = () => {
  const formatter = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Shanghai',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
  const parts = formatter.formatToParts(new Date());
  const hour = Number(parts.find(part => part.type === 'hour')?.value || 0);
  const minute = Number(parts.find(part => part.type === 'minute')?.value || 0);
  return hour * 60 + minute;
};

/**
 * 推断美股在北京时间下的展示交易时段。
 * @returns {{key: string, label: string, priceLabel: string}} 当前时段及价格文案。
 */
export const getChinaMarketSession = () => {
  const minutes = getBeijingMinutes();

  if (minutes >= 8 * 60 && minutes < 16 * 60) {
    return { key: 'overnight', label: '夜盘', priceLabel: '夜盘参考价' };
  }

  if (minutes >= 16 * 60 && minutes < 21 * 60 + 30) {
    return { key: 'pre', label: '盘前', priceLabel: '盘前参考价' };
  }

  if (minutes >= 21 * 60 + 30 || minutes < 4 * 60) {
    return { key: 'regular', label: '盘中', priceLabel: '盘中最新价' };
  }

  return { key: 'post', label: '盘后', priceLabel: '盘后参考价' };
};

/**
 * 推断 A 股在北京时间下的展示交易时段。
 * @returns {{key: string, label: string, priceLabel: string}} 当前时段及价格文案。
 */
export const getCnMarketSession = () => {
  const minutes = getBeijingMinutes();

  if ((minutes >= 9 * 60 + 30 && minutes < 11 * 60 + 30) || (minutes >= 13 * 60 && minutes < 15 * 60)) {
    return { key: 'regular', label: '盘中', priceLabel: '最新价' };
  }

  if (minutes < 9 * 60 + 30) {
    return { key: 'pre', label: '盘前', priceLabel: '参考价' };
  }

  return { key: 'closed', label: '已收盘', priceLabel: '收盘价' };
};

/**
 * 把 A 股代码转成 Yahoo 可识别的 .SS/.SZ 格式。
 * @param {string} symbol 原始 A 股代码，如 600000、000001.SZ。
 * @returns {string} 标准 Yahoo A 股代码。
 */
export const normalizeCnSymbol = (symbol) => {
  const raw = String(symbol || '').trim().toUpperCase();
  if (!raw) {
    return raw;
  }

  if (raw.endsWith('.SS') || raw.endsWith('.SZ') || raw.endsWith('.SH')) {
    return raw.replace('.SH', '.SS');
  }

  if (/^\d{6}$/.test(raw)) {
    if (raw.startsWith('6') || raw.startsWith('9') || raw.startsWith('5')) {
      return `${raw}.SS`;
    }

    return `${raw}.SZ`;
  }

  return raw;
};

/**
 * 根据市场生成行情接口使用的 symbol。
 * @param {string} symbol 页面/后端保存的股票代码。
 * @param {string} marketKey 市场 key。
 * @returns {string} 行情接口使用的代码，港股会补齐 4 位并加 .HK。
 */
export const getApiSymbol = (symbol, marketKey) => {
  if (marketKey === 'cn') return normalizeCnSymbol(symbol);
  if (marketKey === 'hk') {
    const num = parseInt(String(symbol || '').trim(), 10);
    return `${String(num).padStart(4, '0')}.HK`;
  }
  return String(symbol || '').trim().toUpperCase();
};

/**
 * 根据当前交易时段从行情快照中选择应展示的价格。
 * @param {object|null} quote 行情快照，含 regular/pre/post market 字段。
 * @param {{key: string, label: string, priceLabel: string}} session 当前市场时段。
 * @returns {{price: number|null, change: number|null, changePercent: number|null, priceLabel: string, sessionLabel: string}}
 */
export const resolveQuotePricing = (quote, session) => {
  if (!quote) {
    return {
      price: null,
      change: null,
      changePercent: null,
      priceLabel: session.priceLabel,
      sessionLabel: session.label,
    };
  }

  const fallback = {
    price: quote.regularMarketPrice,
    change: quote.regularMarketChange,
    changePercent: quote.regularMarketChangePercent,
  };

  if (session.key === 'pre') {
    return {
      price: hasValue(quote.preMarketPrice) ? quote.preMarketPrice : fallback.price,
      change: hasValue(quote.preMarketChange) ? quote.preMarketChange : fallback.change,
      changePercent: hasValue(quote.preMarketChangePercent) ? quote.preMarketChangePercent : fallback.changePercent,
      priceLabel: session.priceLabel,
      sessionLabel: session.label,
    };
  }

  if (session.key === 'post' || session.key === 'overnight') {
    return {
      price: hasValue(quote.postMarketPrice) ? quote.postMarketPrice : fallback.price,
      change: hasValue(quote.postMarketChange) ? quote.postMarketChange : fallback.change,
      changePercent: hasValue(quote.postMarketChangePercent) ? quote.postMarketChangePercent : fallback.changePercent,
      priceLabel: session.priceLabel,
      sessionLabel: session.label,
    };
  }

  return {
    price: fallback.price,
    change: fallback.change,
    changePercent: fallback.changePercent,
    priceLabel: session.priceLabel,
    sessionLabel: session.label,
  };
};

export const emptyPortfolioData = {
  portfolio: {
    name: '美股投资组合',
    created_at: '',
    updated_at: '',
  },
  securities: {},
  trades: [],
};

/**
 * 将本地/导入数据整理成统一的 portfolio + securities + trades 结构。
 * @param {object} marketData 原始市场数据。
 * @param {string} fallbackPortfolioName 缺少 portfolio.name 时使用的组合名。
 * @returns {{portfolio: object, securities: object, trades: object[]}} 标准化数据。
 */
export const normalizePortfolioData = (marketData, fallbackPortfolioName) => {
  const normalizedPortfolio = {
    ...emptyPortfolioData.portfolio,
    name: fallbackPortfolioName || emptyPortfolioData.portfolio.name,
    ...(marketData?.portfolio || {}),
  };

  const rawTrades = Array.isArray(marketData?.trades) ? marketData.trades : [];
  const rawSecurities = marketData?.securities && typeof marketData.securities === 'object'
    ? marketData.securities
    : {};

  const normalizedSecurities = Object.entries(rawSecurities).reduce((acc, [key, value]) => {
    const symbol = String(value?.symbol || key || '').trim();
    if (!symbol) {
      return acc;
    }

    acc[symbol] = {
      ...value,
      symbol,
      englishName: value?.englishName || value?.name || value?.shortName || symbol,
      shortName: value?.shortName || value?.name || symbol,
      name: value?.name || value?.shortName || symbol,
    };

    return acc;
  }, {});

  rawTrades.forEach((trade) => {
    const symbol = String(trade?.symbol || '').trim();
    if (!symbol) {
      return;
    }

    const existing = normalizedSecurities[symbol] || {};
    normalizedSecurities[symbol] = {
      ...existing,
      symbol,
      englishName: existing.englishName || trade.englishName || trade.name || trade.shortName || symbol,
      shortName: existing.shortName || trade.shortName || trade.name || symbol,
      name: existing.name || trade.name || trade.shortName || symbol,
    };
  });

  const normalizedTrades = rawTrades.map((trade) => {
    const symbol = String(trade?.symbol || '').trim();
    const security = normalizedSecurities[symbol] || {};

    return {
      ...trade,
      symbol,
      englishName: trade.englishName || security.englishName || security.name || trade.name || symbol,
      shortName: trade.shortName || security.shortName || security.name || symbol,
      name: trade.name || security.name || trade.shortName || symbol,
    };
  });

  return {
    portfolio: normalizedPortfolio,
    securities: normalizedSecurities,
    trades: normalizedTrades,
  };
};

/**
 * 将 Spring Boot 后端市场数据转换成前端使用的数据结构。
 * @param {object|null} dataset 后端 portfolio 接口返回的数据集。
 * @param {string} fallbackPortfolioName 缺少组合名时的兜底名称。
 * @returns {{rawData: object, dataset: object|null}} rawData 给前端图表/列表使用，dataset 保留后端摘要。
 */
export const normalizeBackendMarketDataset = (dataset, fallbackPortfolioName) => {
  if (!dataset || typeof dataset !== 'object') {
    return {
      rawData: normalizePortfolioData(emptyPortfolioData, fallbackPortfolioName),
      dataset: null,
    };
  }

  const securitiesArray = Array.isArray(dataset.securities) ? dataset.securities : [];
  const securities = securitiesArray.reduce((acc, security) => {
    const symbol = String(security?.symbol || '').trim();
    if (!symbol) {
      return acc;
    }
    acc[symbol] = {
      ...security,
      symbol,
      shortName: security?.shortName || security?.name || symbol,
      englishName: security?.englishName || security?.name || security?.shortName || symbol,
      name: security?.name || security?.shortName || symbol,
    };
    return acc;
  }, {});

  const trades = (Array.isArray(dataset.trades) ? dataset.trades : []).map((trade) => {
    const symbol = String(trade?.symbol || '').trim();
    const security = securities[symbol] || {};
    return normalizeBackendTradeRecord(trade, security, symbol);
  });

  return {
    rawData: normalizePortfolioData({
      portfolio: {
        name: dataset?.portfolio?.name || fallbackPortfolioName,
        created_at: dataset?.portfolio?.createdAt || '',
        updated_at: dataset?.portfolio?.updatedAt || '',
      },
      securities,
      trades,
    }, fallbackPortfolioName),
    dataset: {
      ...dataset,
      securities: securitiesArray,
      trades,
    },
  };
};

export const getTradeRecordId = (trade) => trade?.tradeUid ?? trade?.id ?? trade?.externalTradeId ?? null;
export const getHoldingGroupKey = (item) => (item?.brokerId ? `${item.symbol}_${item.brokerId}` : item?.symbol || '');
export const getTsellWatchKey = (symbol, brokerId) => getHoldingGroupKey({ symbol, brokerId });

/**
 * 把交易日期和时间转换为可排序时间戳。
 * @param {object} trade 交易对象，读取 date/tradeDate 和 time/tradeTime。
 * @returns {number} 毫秒时间戳；缺少日期时返回 0。
 */
export const getTradeDateTimeValue = (trade) => {
  const date = String(trade?.date || trade?.tradeDate || '').trim();
  const time = String(trade?.time || trade?.tradeTime || '00:00:00').trim() || '00:00:00';
  if (!date) {
    return 0;
  }

  const timestamp = new Date(`${date}T${time}+08:00`).getTime();
  return Number.isFinite(timestamp) ? timestamp : 0;
};

/**
 * 在后端没有 tradeUid 时生成稳定兜底 ID。
 * @param {object} trade 交易记录。
 * @returns {string} SYMBOL_YYYYMMDD_HHMMSS 或已有交易 ID。
 */
export const buildTradeUidFallback = (trade) => {
  const symbol = String(trade?.symbol || '').trim().toUpperCase();
  const date = String(trade?.date || trade?.tradeDate || '').replaceAll('-', '');
  const time = String(trade?.time || trade?.tradeTime || '00:00:00').replaceAll(':', '');
  if (!symbol || !date || !time) {
    return String(getTradeRecordId(trade) || '');
  }
  return `${symbol}_${date}_${time}`;
};

/**
 * 计算买入 lot 的单位成本。
 * @param {object} trade 买入交易，读取 quantity/price/amount/commission。
 * @returns {number} 单股含手续费成本。
 */
export const getBuyUnitCost = (trade) => {
  const quantity = Number(trade?.quantity || 0);
  const price = Number(trade?.price || 0);
  const amount = Number(trade?.amount || 0);
  const commission = Number(trade?.commission || 0);

  if (!Number.isFinite(quantity) || quantity <= 0) {
    return 0;
  }

  const grossAmount = Number.isFinite(amount) && amount > 0 ? amount : price * quantity;
  return (grossAmount + commission) / quantity;
};

/**
 * 将后端做T详情接口转换为页面展示模型。
 * @param {object} detail 后端 /tsell/{market}/symbols/{symbol} 返回详情。
 * @param {number|null} currentPrice 当前行情价格。
 * @param {string} marketKey 市场 key，用于格式化成本标签。
 * @returns {object} 做T详情页使用的汇总、lot 列表、图表数据和原始详情。
 */
export const normalizeTsellBackendDetail = (detail, currentPrice, marketKey) => {
  const security = detail?.security || {};
  const backendLots = Array.isArray(detail?.lots) ? detail.lots : [];
  const realizedTpnl = Number(detail?.totalRealizedTpnl || 0);
  const safeCurrentPrice = hasValue(currentPrice) ? Number(currentPrice) : 0;
  const allLots = backendLots.map((lot, index) => {
    const originalQuantity = Number(lot?.buyQuantity || 0);
    const remainingQuantity = Number(lot?.remainingQuantity || 0);
    const matchedSellQuantity = Number(lot?.matchedSellQuantity || 0);
    const costPerShare = Number(lot?.costPerShare || 0);
    const realizedLotTpnl = Number(lot?.realizedTpnl || 0);
    const lotKey = `${lot?.sourceTradeUid || security.symbol || 'lot'}:${index}`;

    return {
      lotKey,
      tradeUid: lot?.sourceTradeUid || null,
      symbol: security.symbol || '',
      date: lot?.buyTradeDate || '',
      time: lot?.buyTradeTime || '',
      type: '买入',
      buyPrice: Number(lot?.buyPrice || 0),
      costPerShare,
      originalQuantity,
      remainingQuantity,
      originalAmount: Number(lot?.buyPrice || 0) * originalQuantity,
      commission: 0,
      note: '',
      sellMatches: [],
      matchedSellQuantity,
      realizedTpnl: realizedLotTpnl,
      lastSellDate: lot?.lastSellDate || '',
      lastSellTime: lot?.lastSellTime || '',
      lastSellPrice: hasValue(Number(lot?.lastSellPrice)) ? Number(lot?.lastSellPrice) : null,
      done: Boolean(lot?.done),
    };
  });

  const openLots = allLots.filter((lot) => lot.remainingQuantity > 0);
  const chartData = openLots.map((lot, index) => ({
    lotKey: lot.lotKey,
    rank: `#${index + 1}`,
    costLabel: Number(lot.costPerShare || 0).toFixed(marketKey === 'cn' ? 3 : 3),
    label: `${lot.date} ${lot.time}`,
    costPerShare: lot.costPerShare,
    remainingQuantity: lot.remainingQuantity,
    unrealizedPnL: (safeCurrentPrice - lot.costPerShare) * lot.remainingQuantity,
  }));
  const totalQuantity = Number(detail?.remainingQuantity || openLots.reduce((sum, lot) => sum + lot.remainingQuantity, 0));
  const unrealizedTpnl = openLots.reduce((sum, lot) => sum + ((safeCurrentPrice - lot.costPerShare) * lot.remainingQuantity), 0);
  const totalTpnl = realizedTpnl;
  const costLots = openLots.length > 0 ? openLots : allLots;
  const lowestCost = costLots.length > 0 ? Math.min(...costLots.map((lot) => lot.costPerShare)) : 0;
  const highestCost = costLots.length > 0 ? Math.max(...costLots.map((lot) => lot.costPerShare)) : 0;

  return {
    symbol: String(security?.symbol || '').trim().toUpperCase(),
    shortName: security?.shortName || security?.name || security?.symbol || '',
    name: security?.name || security?.shortName || security?.symbol || '',
    englishName: security?.englishName || security?.name || security?.symbol || '',
    currentPrice: safeCurrentPrice,
    realizedTpnl,
    unrealizedTpnl,
    totalTpnl,
    totalQuantity,
    lowestCost,
    highestCost,
    warnings: [],
    chartData,
    allLots,
    openLots,
    matches: Array.isArray(detail?.matches) ? detail.matches : [],
    rawDetail: detail,
  };
};

/**
 * 基于交易流水在前端计算做T lot 指标。
 * 卖出时按最低成本 lot 优先匹配，用于未接入后端详情时的兜底计算。
 * @param {object[]} trades 当前股票交易流水。
 * @param {object} securityMeta 证券名称等元数据。
 * @param {number|null} currentPrice 当前价格。
 * @param {string} marketKey 市场 key。
 * @returns {object} 做T汇总、openLots、allLots、tradeRows、chartData、warnings。
 */
export const computeTsellMetrics = (trades, securityMeta, currentPrice, marketKey) => {
  const orderedTrades = [...(trades || [])]
    .filter((trade) => trade?.symbol)
    .sort((a, b) => getTradeDateTimeValue(a) - getTradeDateTimeValue(b));
  const openLots = [];
  const tradeRows = [];
  const warnings = [];
  let realizedTpnl = 0;

  orderedTrades.forEach((trade, index) => {
    const action = trade.action || getTradeAction(trade);
    const quantity = Number(trade.quantity || 0);
    const price = Number(trade.price || 0);
    const amount = Number(trade.amount || 0);
    const commission = Number(trade.commission || 0);
    const holdingBefore = openLots.reduce((sum, lot) => sum + lot.remainingQuantity, 0);
    let holdingAfter = holdingBefore;
    let matchedCostPrice = null;
    let realizedPnL = null;
    let unmatchedQuantity = 0;
    let matchedLots = [];

    if (action === 'buy') {
      const unitCost = getBuyUnitCost(trade);
      if (quantity > 0) {
        openLots.push({
          lotKey: `${buildTradeUidFallback(trade)}:${index}`,
          tradeUid: trade.tradeUid || null,
          symbol: trade.symbol,
          date: trade.date,
          time: trade.time,
          type: trade.type || '买入',
          buyPrice: price,
          costPerShare: unitCost,
          originalQuantity: quantity,
          remainingQuantity: quantity,
          originalAmount: amount,
          commission,
          note: trade.note || '',
          sellMatches: [],
          matchedSellQuantity: 0,
          realizedTpnl: 0,
          lastSellDate: '',
          lastSellTime: '',
          lastSellPrice: null,
        });
        holdingAfter += quantity;
        matchedCostPrice = unitCost;
      }
    } else if (action === 'sell') {
      let quantityToSell = Math.max(0, quantity);
      const candidateLots = openLots
        .filter((lot) => lot.remainingQuantity > 0)
        .sort((a, b) => a.costPerShare - b.costPerShare || getTradeDateTimeValue(a) - getTradeDateTimeValue(b));
      let totalMatchedCost = 0;
      let totalMatchedQuantity = 0;

      candidateLots.forEach((lot) => {
        if (quantityToSell <= 0) {
          return;
        }
        const matchedQuantity = Math.min(lot.remainingQuantity, quantityToSell);
        if (matchedQuantity <= 0) {
          return;
        }
        lot.remainingQuantity -= matchedQuantity;
        quantityToSell -= matchedQuantity;
        totalMatchedQuantity += matchedQuantity;
        totalMatchedCost += matchedQuantity * lot.costPerShare;
        matchedLots.push({
          lot,
          lotKey: lot.lotKey,
          date: lot.date,
          time: lot.time,
          costPerShare: lot.costPerShare,
          quantity: matchedQuantity,
        });
      });

      unmatchedQuantity = quantityToSell;
      if (unmatchedQuantity > 0) {
        warnings.push(`${trade.symbol} 在 ${trade.date} ${trade.time} 有 ${formatNumber(unmatchedQuantity)} 股卖出未匹配到持仓。`);
      }

      if (totalMatchedQuantity > 0) {
        matchedCostPrice = totalMatchedCost / totalMatchedQuantity;
        realizedPnL = (price * totalMatchedQuantity) - totalMatchedCost - commission;
        realizedTpnl += realizedPnL;
        holdingAfter = Math.max(0, holdingBefore - totalMatchedQuantity);
        matchedLots.forEach((match) => {
          const allocatedCommission = commission * (match.quantity / totalMatchedQuantity);
          const matchPnL = (price - match.costPerShare) * match.quantity - allocatedCommission;
          match.lot.matchedSellQuantity += match.quantity;
          match.lot.realizedTpnl += matchPnL;
          match.lot.lastSellDate = trade.date;
          match.lot.lastSellTime = trade.time;
          match.lot.lastSellPrice = price;
          match.lot.sellMatches.push({
            tradeUid: trade.tradeUid || null,
            sellDate: trade.date,
            sellTime: trade.time,
            sellPrice: price,
            quantity: match.quantity,
            realizedTpnl: matchPnL,
          });
        });
      } else {
        holdingAfter = holdingBefore;
      }
    } else if (action === 'dividend') {
      // /tsell 只看单笔买入成本，不让分红改写 lot 成本。
      holdingAfter = holdingBefore;
    } else if (action === 'bonus') {
      if (quantity > 0) {
        openLots.push({
          lotKey: `${buildTradeUidFallback(trade)}:${index}`,
          tradeUid: trade.tradeUid || null,
          symbol: trade.symbol,
          date: trade.date,
          time: trade.time,
          type: trade.type || '送转',
          buyPrice: 0,
          costPerShare: 0,
          originalQuantity: quantity,
          remainingQuantity: quantity,
          originalAmount: 0,
          commission: 0,
          note: trade.note || '',
        });
        holdingAfter += quantity;
      }
    }

    tradeRows.push({
      ...trade,
      action,
      realizedTpnl: realizedPnL,
      matchedCostPrice,
      matchedLots,
      unmatchedQuantity,
      holdingAfterTrade: holdingAfter,
      datetimeValue: getTradeDateTimeValue(trade),
    });
  });

  const remainingLots = openLots
    .filter((lot) => lot.remainingQuantity > 0)
    .sort((a, b) => a.costPerShare - b.costPerShare || getTradeDateTimeValue(a) - getTradeDateTimeValue(b))
    .map((lot, index) => ({
      ...lot,
      rank: index + 1,
      totalCost: lot.costPerShare * lot.remainingQuantity,
      marketValue: (Number(currentPrice) || 0) * lot.remainingQuantity,
    }));
  const allLots = [...openLots]
    .sort((a, b) => a.costPerShare - b.costPerShare || getTradeDateTimeValue(a) - getTradeDateTimeValue(b))
    .map((lot, index) => ({
      ...lot,
      rank: index + 1,
      totalCost: lot.costPerShare * lot.remainingQuantity,
      marketValue: (Number(currentPrice) || 0) * lot.remainingQuantity,
    }));
  const totalQuantity = remainingLots.reduce((sum, lot) => sum + lot.remainingQuantity, 0);
  const totalCost = remainingLots.reduce((sum, lot) => sum + lot.totalCost, 0);
  const resolvedCurrentPrice = hasValue(currentPrice) ? currentPrice : remainingLots[0]?.costPerShare || 0;
  const marketValue = resolvedCurrentPrice * totalQuantity;
  const unrealizedTpnl = marketValue - totalCost;
  const totalTpnl = realizedTpnl;
  const totalTpnlPercent = totalCost > 0 ? (realizedTpnl / totalCost) * 100 : 0;
  const chartData = remainingLots.map((lot) => ({
    rank: `#${lot.rank}`,
    costPerShare: Number(lot.costPerShare.toFixed(4)),
    remainingQuantity: lot.remainingQuantity,
    totalCost: Number(lot.totalCost.toFixed(4)),
    unrealizedPnL: Number((lot.marketValue - lot.totalCost).toFixed(4)),
    label: `${lot.date} ${lot.time}`,
  }));

  return {
    symbol: orderedTrades[0]?.symbol || '',
    marketKey,
    name: securityMeta?.name || orderedTrades[0]?.name || orderedTrades[0]?.shortName || orderedTrades[0]?.symbol || '',
    shortName: securityMeta?.shortName || orderedTrades[0]?.shortName || orderedTrades[0]?.name || orderedTrades[0]?.symbol || '',
    englishName: securityMeta?.englishName || orderedTrades[0]?.englishName || orderedTrades[0]?.name || orderedTrades[0]?.symbol || '',
    currentPrice: resolvedCurrentPrice,
    totalQuantity,
    totalCost,
    marketValue,
    realizedTpnl,
    unrealizedTpnl,
    totalTpnl,
    totalTpnlPercent,
    lowestCost: remainingLots[0]?.costPerShare || 0,
    highestCost: remainingLots[remainingLots.length - 1]?.costPerShare || 0,
    allLots,
    openLots: remainingLots,
    tradeRows: [...tradeRows].sort((a, b) => b.datetimeValue - a.datetimeValue),
    chartData,
    warnings,
  };
};

/**
 * 根据后端数据集计算组合摘要、持仓列表和按 symbol 聚合的详情。
 * @param {object|null} backendDataset 后端 portfolio 数据集，包含 securities/trades/holdings/summary。
 * @param {object} rawData 前端标准 rawData，用于补证券名称。
 * @param {Record<string, number>} currentPrices 按 symbol 索引的当前价兜底值。
 * @param {Record<string, object>} quoteDetails 按 symbol 索引的行情快照。
 * @param {string} marketKey 市场 key。
 * @param {object} currentSession 当前交易时段，用于 resolveQuotePricing。
 * @returns {{summary: object, portfolioItems: object[], symbolStats: object}} 页面主列表和详情使用的组合指标。
 */
export const computeBackendPortfolioMetrics = (backendDataset, rawData, currentPrices, quoteDetails, marketKey, currentSession) => {
  if (!backendDataset) {
    return {
      summary: {
        totalInvested: 0,
        tradeCount: 0,
        holdingsCount: 0,
        totalMarketValue: 0,
        totalTodayPnl: 0,
        totalRealizedPnl: 0,
        totalUnrealizedPnl: 0,
        totalPnlAmount: 0,
        totalPnlPercent: 0,
      },
      portfolioItems: [],
      symbolStats: {},
    };
  }

  const securitiesMap = rawData?.securities || {};

  // 按 symbol 分组（用于 symbolStats / 详情面板）
  const tradesBySymbol = {};
  // 按 groupKey(symbol_brokerId) 分组（用于 portfolioItems / 列表展示）
  const tradesByGroup = {};

  (backendDataset.trades || []).forEach((trade) => {
    const enriched = {
      ...trade,
      action: trade.action || getTradeAction(trade),
      datetime: `${trade.date} ${trade.time}`,
    };

    if (!tradesBySymbol[trade.symbol]) {
      tradesBySymbol[trade.symbol] = [];
    }
    tradesBySymbol[trade.symbol].push(enriched);

    const groupKey = trade.brokerId ? `${trade.symbol}_${trade.brokerId}` : trade.symbol;
    if (!tradesByGroup[groupKey]) {
      tradesByGroup[groupKey] = [];
    }
    tradesByGroup[groupKey].push(enriched);
  });

  const sortTrades = (trades) => {
    trades.sort((a, b) => new Date(`${a.date} ${a.time}`) - new Date(`${b.date} ${b.time}`));
  };
  Object.values(tradesBySymbol).forEach(sortTrades);
  Object.values(tradesByGroup).forEach(sortTrades);

  // 按 symbol 的 holdingMap（用于 symbolStats）
  const holdingMap = Object.fromEntries((backendDataset.holdings || []).map((holding) => [holding.symbol, holding]));
  // 按 groupKey 的 holdingMap（用于 portfolioItems）
  const holdingMapByGroup = Object.fromEntries((backendDataset.holdings || []).map((holding) => {
    const groupKey = holding.brokerId ? `${holding.symbol}_${holding.brokerId}` : holding.symbol;
    return [groupKey, holding];
  }));

  // 计算 symbolStats（按 symbol 聚合，用于详情面板等）
  const symbolStats = {};
  const symbolSet = new Set([
    ...Object.keys(tradesBySymbol),
    ...Object.keys(holdingMap),
  ]);

  [...symbolSet].forEach((symbol) => {
    const security = securitiesMap[symbol] || {};
    const holding = holdingMap[symbol];
    const trades = tradesBySymbol[symbol] || [];
    const quote = quoteDetails[symbol];
    const pricing = resolveQuotePricing(quote, currentSession);

    const derivedQuantity = trades.reduce((sum, trade) => {
      if (trade.action === 'buy' || trade.action === 'bonus') {
        return sum + Number(trade.quantity || 0);
      }
      if (trade.action === 'sell') {
        return sum - Number(trade.quantity || 0);
      }
      return sum;
    }, 0);

    const totalQuantity = trades.length > 0
      ? Math.max(0, derivedQuantity)
      : Number(holding?.shares || 0);
    const lastTrade = trades[trades.length - 1];
    const avgCost = toNumberOrNull(holding?.avgCost) ?? toNumberOrNull(lastTrade?.costAfterTrade) ?? 0;
    const dilutedAvgCost = toNumberOrNull(holding?.dilutedAvgCost) ?? toNumberOrNull(lastTrade?.dilutedCostAfterTrade);
    const currentPrice = hasValue(pricing.price)
      ? pricing.price
      : Number(holding?.currentPrice || avgCost || 0);
    const totalCost = totalQuantity > 0
      ? avgCost * totalQuantity
      : Number(holding?.totalCost || 0);
    const totalDilutedCost = totalQuantity > 0 && hasValue(dilutedAvgCost)
      ? dilutedAvgCost * totalQuantity
      : toNumberOrNull(holding?.totalDilutedCost);
    const marketValue = totalQuantity * currentPrice;
    const todayPnl = hasValue(pricing.change)
      ? pricing.change * totalQuantity
      : Number(holding?.todayPnl || 0);
    const pnlAmount = marketValue - totalCost;
    const realizedPnl = Number(
      holding?.realizedPnl
      ?? trades.reduce((sum, trade) => sum + (Number(trade.realizedPnl || 0)), 0)
    );
    const pnlPercent = totalCost > 0 ? (pnlAmount / totalCost) * 100 : 0;

    symbolStats[symbol] = {
      market: marketKey,
      symbol,
      name: security.name || symbol,
      englishName: security.englishName || security.name || symbol,
      shortName: security.shortName || security.name || symbol,
      avgCost,
      dilutedAvgCost,
      avgPrice: avgCost,
      totalQuantity,
      boughtQuantity: totalQuantity,
      totalAmount: totalCost,
      totalCommission: trades.reduce((sum, trade) => sum + (Number(trade.commission || 0)), 0),
      totalDividend: trades
        .filter((trade) => trade.action === 'dividend')
        .reduce((sum, trade) => sum + Math.max(0, Number(trade.amount || 0) - Number(trade.commission || 0)), 0),
      realizedPnL: realizedPnl,
      trades,
      totalCost,
      totalDilutedCost,
      currentPrice,
      marketValue,
      todayPnl,
      pnlAmount,
      pnlPercent,
      dilutedPnlAmount: toNumberOrNull(holding?.dilutedUnrealizedPnl) ?? (hasValue(totalDilutedCost) ? marketValue - totalDilutedCost : null),
      dilutedPnlPercent: toNumberOrNull(holding?.dilutedPnlPercent) ?? (hasValue(totalDilutedCost) && totalDilutedCost !== 0 ? ((marketValue - totalDilutedCost) / Math.abs(totalDilutedCost)) * 100 : null),
      brokerIds: [...new Set(trades.map((t) => t.brokerId).filter(Boolean))],
    };
  });

  // 计算 portfolioItems（按 groupKey 分组，用于列表展示）
  const groupKeySet = new Set([
    ...Object.keys(tradesByGroup),
    ...Object.keys(holdingMapByGroup),
  ]);

  const portfolioItems = [...groupKeySet].map((groupKey) => {
    const holding = holdingMapByGroup[groupKey];
    const trades = tradesByGroup[groupKey] || [];
    const symbol = holding?.symbol || trades[0]?.symbol || groupKey;
    const brokerId = holding?.brokerId || trades[0]?.brokerId || null;
    const security = securitiesMap[symbol] || {};
    const quote = quoteDetails[symbol];
    const pricing = resolveQuotePricing(quote, currentSession);

    const derivedQuantity = trades.reduce((sum, trade) => {
      if (trade.action === 'buy' || trade.action === 'bonus') {
        return sum + Number(trade.quantity || 0);
      }
      if (trade.action === 'sell') {
        return sum - Number(trade.quantity || 0);
      }
      return sum;
    }, 0);

    const totalQuantity = trades.length > 0
      ? Math.max(0, derivedQuantity)
      : Number(holding?.shares || 0);
    const lastTrade = trades[trades.length - 1];
    const avgCost = toNumberOrNull(holding?.avgCost) ?? toNumberOrNull(lastTrade?.costAfterTrade) ?? 0;
    const dilutedAvgCost = toNumberOrNull(holding?.dilutedAvgCost) ?? toNumberOrNull(lastTrade?.dilutedCostAfterTrade);
    const currentPrice = hasValue(pricing.price)
      ? pricing.price
      : Number(holding?.currentPrice || avgCost || 0);
    const totalCost = totalQuantity > 0
      ? avgCost * totalQuantity
      : Number(holding?.totalCost || 0);
    const totalDilutedCost = totalQuantity > 0 && hasValue(dilutedAvgCost)
      ? dilutedAvgCost * totalQuantity
      : toNumberOrNull(holding?.totalDilutedCost);
    const marketValue = totalQuantity * currentPrice;
    const todayPnl = hasValue(pricing.change)
      ? pricing.change * totalQuantity
      : Number(holding?.todayPnl || 0);
    const pnlAmount = marketValue - totalCost;
    const realizedPnl = Number(
      holding?.realizedPnl
      ?? trades.reduce((sum, trade) => sum + (Number(trade.realizedPnl || 0)), 0)
    );
    const pnlPercent = totalCost > 0 ? (pnlAmount / totalCost) * 100 : 0;

    return {
      market: marketKey,
      symbol,
      brokerId,
      name: security.name || symbol,
      englishName: security.englishName || security.name || symbol,
      shortName: security.shortName || security.name || symbol,
      avgCost,
      dilutedAvgCost,
      avgPrice: avgCost,
      totalQuantity,
      boughtQuantity: totalQuantity,
      totalAmount: totalCost,
      totalCommission: trades.reduce((sum, trade) => sum + (Number(trade.commission || 0)), 0),
      totalDividend: trades
        .filter((trade) => trade.action === 'dividend')
        .reduce((sum, trade) => sum + Math.max(0, Number(trade.amount || 0) - Number(trade.commission || 0)), 0),
      realizedPnL: realizedPnl,
      trades,
      totalCost,
      totalDilutedCost,
      currentPrice,
      marketValue,
      todayPnl,
      pnlAmount,
      pnlPercent,
      dilutedPnlAmount: toNumberOrNull(holding?.dilutedUnrealizedPnl) ?? (hasValue(totalDilutedCost) ? marketValue - totalDilutedCost : null),
      dilutedPnlPercent: toNumberOrNull(holding?.dilutedPnlPercent) ?? (hasValue(totalDilutedCost) && totalDilutedCost !== 0 ? ((marketValue - totalDilutedCost) / Math.abs(totalDilutedCost)) * 100 : null),
      brokerIds: brokerId ? [brokerId] : [],
    };
  }).sort((a, b) => b.totalCost - a.totalCost);

  const totalInvested = Number(backendDataset.summary?.totalInvested || 0);
  const totalMarketValue = Number(backendDataset.summary?.totalAssets || 0);
  const totalTodayPnl = Number(backendDataset.summary?.todayPnl || 0);
  const totalRealizedPnl = Number(backendDataset.summary?.realizedPnl || 0);
  const totalUnrealizedPnl = Number(backendDataset.summary?.unrealizedPnl || 0);
  const totalPnlAmount = Number(backendDataset.summary?.totalPnl || 0);
  const totalPnlPercent = Number(backendDataset.summary?.totalPnlPercent || 0);

  return {
    summary: {
      totalInvested,
      tradeCount: Number(backendDataset.summary?.tradesCount || backendDataset.trades?.length || 0),
      holdingsCount: Number(backendDataset.summary?.holdingsCount || portfolioItems.filter((item) => item.totalQuantity > 0).length || 0),
      totalMarketValue,
      totalTodayPnl,
      totalRealizedPnl,
      totalUnrealizedPnl,
      totalPnlAmount,
      totalPnlPercent,
    },
    portfolioItems,
    symbolStats,
  };
};

/**
 * 使用本地 rawData 计算组合指标。
 * 这是旧数据/离线数据兜底路径；后端数据可用时优先使用 computeBackendPortfolioMetrics。
 * @param {object} rawData 标准化 portfolio/securities/trades 数据。
 * @param {Record<string, number>} currentPrices 当前价格 map。
 * @param {Record<string, object>} quoteDetails 行情快照 map。
 * @param {string} marketKey 市场 key。
 * @param {object} currentSession 当前交易时段。
 * @returns {{summary: object, portfolioItems: object[], symbolStats: object}} 组合摘要、持仓列表和 symbol 详情。
 */
export const computePortfolioMetrics = (rawData, currentPrices, quoteDetails, marketKey, currentSession) => {
  const trades = [...(rawData?.trades || [])].sort((a, b) => new Date(`${a.date} ${a.time}`) - new Date(`${b.date} ${b.time}`));
  const stats = {};

  trades.forEach((trade) => {
    if (!stats[trade.symbol]) {
      const securityMeta = rawData?.securities?.[trade.symbol] || {};
      stats[trade.symbol] = {
        market: marketKey,
        name: trade.name || securityMeta.name || trade.symbol,
        englishName: trade.englishName || securityMeta.englishName || trade.name || securityMeta.name || trade.symbol,
        shortName: trade.shortName || securityMeta.shortName || securityMeta.name || trade.symbol,
        avgCost: 0,
        dilutedAvgCost: 0,
        totalQuantity: 0,
        boughtQuantity: 0,
        totalAmount: 0,
        totalCommission: 0,
        totalDividend: 0,
        realizedPnL: 0,
        trades: [],
      };
    }

    const stat = stats[trade.symbol];
    const action = getTradeAction(trade);
    const quantity = Number(trade.quantity) || 0;
    const amount = Number(trade.amount) || 0;
    const commission = Number(trade.commission) || 0;
    const price = Number(trade.price) || 0;
    const previousQuantity = stat.totalQuantity;
    const previousAvgCost = stat.avgCost;
    const previousDilutedCost = stat.dilutedAvgCost;
    let realizedPnl = null;

    if (action === 'buy') {
      const nextQuantity = previousQuantity + quantity;
      stat.avgCost = nextQuantity > 0
        ? roundCostValue(((previousAvgCost * previousQuantity) + (price * quantity) + commission) / nextQuantity)
        : 0;
      stat.dilutedAvgCost = nextQuantity > 0
        ? roundCostValue(((previousDilutedCost * previousQuantity) + (price * quantity) + commission) / nextQuantity)
        : 0;
      stat.totalQuantity = nextQuantity;
      stat.boughtQuantity += quantity;
      stat.totalAmount += amount + commission;
      stat.totalCommission += commission;
    } else if (action === 'sell') {
      const quantitySold = Math.min(quantity, previousQuantity);
      const remainingQuantity = Math.max(0, previousQuantity - quantitySold);
      const netProceeds = roundMoneyValue((price * quantitySold) - commission);
      const soldCostBasis = roundMoneyValue(previousAvgCost * quantitySold);
      if (quantitySold > 0) {
        // 平均成本法：卖出只结转卖出数量对应的成本，剩余持仓成本不随卖出价改变。
        // 卖出价低于成本时也必须确认已实现亏损，不能把亏损“塞回”剩余持仓成本。
        realizedPnl = roundMoneyValue(netProceeds - soldCostBasis);
        stat.realizedPnL = roundMoneyValue(stat.realizedPnL + realizedPnl);
      } else {
        realizedPnl = 0;
      }
      stat.totalQuantity = remainingQuantity;
      stat.totalCommission += commission;
      if (stat.totalQuantity === 0) {
        stat.avgCost = 0;
        stat.dilutedAvgCost = 0;
      }
    } else if (action === 'dividend') {
      const netDividend = roundMoneyValue(Math.max(0, amount - commission));
      const perShareDividend = previousQuantity > 0 ? netDividend / previousQuantity : 0;
      stat.totalDividend += netDividend;
      stat.totalCommission += commission;
      stat.avgCost = roundCostValue(Math.max(0, previousAvgCost - perShareDividend));
      stat.dilutedAvgCost = roundCostValue(previousDilutedCost - perShareDividend);
    } else if (action === 'bonus') {
      stat.totalQuantity += quantity;
      if (stat.totalQuantity > 0) {
        stat.avgCost = roundCostValue((previousAvgCost * previousQuantity) / stat.totalQuantity);
        stat.dilutedAvgCost = roundCostValue((previousDilutedCost * previousQuantity) / stat.totalQuantity);
      }
    }

    stat.trades.push({
      ...trade,
      action,
      costAfterTrade: stat.avgCost,
      dilutedCostAfterTrade: stat.dilutedAvgCost,
      realizedPnl,
      datetime: `${trade.date} ${trade.time}`,
    });
  });

  let totalInvested = 0;
  let totalMarketValue = 0;
  let totalRealizedPnl = 0;
  let totalTodayPnl = 0;

  const items = Object.keys(stats).map((symbol) => {
    const stat = stats[symbol];
    stat.avgPrice = stat.totalAmount > 0 && stat.boughtQuantity > 0 ? stat.totalAmount / stat.boughtQuantity : stat.avgCost;
    stat.totalCost = roundMoneyValue(stat.avgCost * stat.totalQuantity);
    stat.totalDilutedCost = roundMoneyValue(stat.dilutedAvgCost * stat.totalQuantity);
    stat.currentPrice = currentPrices[symbol] || stat.avgCost || stat.avgPrice;
    stat.marketValue = roundMoneyValue(stat.totalQuantity * stat.currentPrice);
    const quote = quoteDetails[symbol];
    const pricing = resolveQuotePricing(quote, currentSession);
    stat.todayPnl = hasValue(pricing.change) ? roundMoneyValue(pricing.change * stat.totalQuantity) : 0;
    stat.pnlAmount = roundMoneyValue(stat.marketValue - stat.totalCost);
    stat.pnlPercent = stat.totalCost > 0 ? (stat.pnlAmount / stat.totalCost) * 100 : 0;
    stat.dilutedPnlAmount = roundMoneyValue(stat.marketValue - stat.totalDilutedCost);
    stat.dilutedPnlPercent = stat.totalDilutedCost !== 0 ? (stat.dilutedPnlAmount / Math.abs(stat.totalDilutedCost)) * 100 : 0;

    totalInvested += stat.totalCost;
    totalMarketValue += stat.marketValue;
    totalRealizedPnl += stat.realizedPnL;
    totalTodayPnl += stat.todayPnl;

    return {
      symbol,
      ...stat,
    };
  }).filter(item => item.totalQuantity > 0 || item.totalCost > 0 || item.totalDividend > 0 || item.realizedPnL !== 0)
    .sort((a, b) => b.totalCost - a.totalCost);

  const totalUnrealizedPnl = totalMarketValue - totalInvested;
  const totalPnlAmount = totalRealizedPnl + totalUnrealizedPnl;
  const totalPnlPercent = totalInvested > 0 ? (totalPnlAmount / totalInvested) * 100 : 0;

  return {
    summary: {
      totalInvested,
      tradeCount: trades.length,
      totalMarketValue,
      totalTodayPnl,
      totalRealizedPnl,
      totalUnrealizedPnl,
      totalPnlAmount,
      totalPnlPercent,
    },
    portfolioItems: items,
    symbolStats: stats,
  };
};

export const klineTimeframes = [
  { key: '1D', label: '分时', range: '5d', interval: '5m' },
  { key: '1W', label: '1周', range: '1mo', interval: '30m' },
  { key: '1M', label: '1月', range: '3mo', interval: '1d' },
  { key: '3M', label: '3月', range: '6mo', interval: '1d' },
  { key: '1Y', label: '1年', range: '1y', interval: '1wk' },
];

export const initialVisibleBarsMap = {
  '1D': 72,
  '1W': 60,
  '1M': 48,
  '3M': 56,
  '1Y': 40,
};

export const LIGHTWEIGHT_CHARTS_SCRIPT_ID = 'lightweight-charts-script';
export const LIGHTWEIGHT_CHARTS_SRC = 'https://unpkg.com/lightweight-charts@4.1.3/dist/lightweight-charts.standalone.production.js';

export const isIntradayInterval = (interval) => interval.includes('m') || interval.includes('h');

/**
 * 将 Yahoo interval 字符串转换为秒数。
 * @param {string} interval 例如 5m、1h、1d、1wk、1mo。
 * @returns {number} interval 对应秒数；无法识别时返回 0。
 */
export const getIntervalSeconds = (interval) => {
  const match = String(interval).match(/^(\d+)(m|h|d|wk|mo)$/);
  if (!match) {
    return 0;
  }

  const value = Number(match[1]);
  const unit = match[2];
  const unitSecondsMap = {
    m: 60,
    h: 60 * 60,
    d: 60 * 60 * 24,
    wk: 60 * 60 * 24 * 7,
    mo: 60 * 60 * 24 * 30,
  };

  return value * (unitSecondsMap[unit] || 0);
};

/**
 * 动态加载 lightweight-charts 全局脚本。
 * @returns {Promise<object>} resolve 为 window.LightweightCharts。
 */
export const loadLightweightCharts = () => new Promise((resolve, reject) => {
  if (window.LightweightCharts) {
    resolve(window.LightweightCharts);
    return;
  }

  const existingScript = document.getElementById(LIGHTWEIGHT_CHARTS_SCRIPT_ID);
  if (existingScript) {
    existingScript.addEventListener('load', () => resolve(window.LightweightCharts), { once: true });
    existingScript.addEventListener('error', reject, { once: true });
    return;
  }

  const script = document.createElement('script');
  script.id = LIGHTWEIGHT_CHARTS_SCRIPT_ID;
  script.src = LIGHTWEIGHT_CHARTS_SRC;
  script.async = true;
  script.onload = () => resolve(window.LightweightCharts);
  script.onerror = reject;
  document.body.appendChild(script);
});

/**
 * 格式化 lightweight-charts 的时间字段。
 * @param {number|string|object} time 秒级时间戳、字符串，或 {year, month, day}。
 * @returns {string} 图表 tooltip/轴标签可读时间。
 */
export const formatChartTimestamp = (time) => {
  if (typeof time === 'number') {
    return new Date(time * 1000).toLocaleString('zh-CN', {
      timeZone: 'Asia/Shanghai',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    });
  }

  if (typeof time === 'string') {
    return time;
  }

  if (time && typeof time === 'object' && 'year' in time && 'month' in time && 'day' in time) {
    return `${time.year}-${String(time.month).padStart(2, '0')}-${String(time.day).padStart(2, '0')}`;
  }

  return '';
};

/**
 * 格式化历史 K 线 X 轴标签。
 * @param {number} timestamp 秒级时间戳。
 * @param {string} interval Yahoo interval，用于判断是否展示小时分钟。
 * @returns {string} 轴标签。
 */
export const formatHistoryAxisLabel = (timestamp, interval) => {
  const date = new Date(timestamp * 1000);
  if (Number.isNaN(date.getTime())) {
    return '';
  }

  if (isIntradayInterval(interval)) {
    return date.toLocaleString('zh-CN', {
      timeZone: 'Asia/Shanghai',
      month: 'numeric',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    });
  }

  return date.toLocaleDateString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: 'numeric',
    day: 'numeric',
  });
};

/**
 * 格式化历史 K 线 tooltip 标题。
 * @param {number} timestamp 秒级时间戳。
 * @param {string} interval Yahoo interval。
 * @returns {string} tooltip 日期时间文本。
 */
export const formatHistoryTooltipLabel = (timestamp, interval) => {
  const date = new Date(timestamp * 1000);
  if (Number.isNaN(date.getTime())) {
    return '';
  }

  if (isIntradayInterval(interval)) {
    return date.toLocaleString('zh-CN', {
      timeZone: 'Asia/Shanghai',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    });
  }

  return date.toLocaleDateString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  });
};

/**
 * 详细走势图交易标记点。
 * @param {object} props Recharts dot props。
 * @returns {JSX.Element|null} 有 markerText 时绘制圆点。
 */
export const DetailedMarkerDot = ({ cx, cy, payload, mobile }) => {
  if (!payload?.markerText) {
    return null;
  }

  return (
    <g>
      <circle cx={cx} cy={cy} r={mobile ? 5 : 7} fill={payload.markerColor} stroke="#ffffff" strokeWidth={mobile ? 2 : 2.5} />
    </g>
  );
};

/**
 * 简易走势图交易点。
 * @param {object} props Recharts dot props；payload.action 决定颜色。
 * @returns {JSX.Element|null} buy/sell/dividend 等交易点。
 */
export const SimpleTradeDot = ({ cx, cy, payload, mobile }) => {
  if (!payload?.action) {
    return null;
  }

  const color = payload.action === 'buy'
    ? '#ef4444'
    : payload.action === 'sell'
      ? (payload.isClosePosition ? '#0e8f4f' : '#22c55e')
      : payload.action === 'dividend'
        ? '#f59e0b'
        : '#94a3b8';

  return <circle cx={cx} cy={cy} r={mobile ? 3.5 : 4.5} fill={color} stroke="none" />;
};

/**
 * 将交易时间转换为秒级时间戳，用于匹配 K 线点。
 * @param {object} trade 交易记录，读取 date/time。
 * @returns {number|null} 秒级时间戳。
 */
export const getTradeTimestampSeconds = (trade) => {
  if (!trade?.date) {
    return null;
  }

  const tradeTime = trade.time || '00:00:00';
  const iso = `${trade.date}T${tradeTime}+08:00`;
  const timestamp = new Date(iso).getTime();
  return Number.isFinite(timestamp) ? Math.floor(timestamp / 1000) : null;
};

/**
 * 找到距离交易时间最近的 K 线点。
 * @param {number} tradeTimestamp 秒级交易时间。
 * @param {object[]} data normalizeKlineData 输出的数据。
 * @param {string} interval Yahoo interval，用于计算容忍窗口。
 * @returns {object|null} 最近 K 线点；超出数据范围或容忍窗口时返回 null。
 */
export const findNearestKlinePoint = (tradeTimestamp, data, interval) => {
  if (!tradeTimestamp || data.length === 0) {
    return null;
  }

  const minTimestamp = data[0]?.originalTime;
  const maxTimestamp = data[data.length - 1]?.originalTime;
  if (!hasValue(minTimestamp) || !hasValue(maxTimestamp) || tradeTimestamp < minTimestamp || tradeTimestamp > maxTimestamp) {
    return null;
  }

  const nearestPoint = data.reduce((closest, current) => {
    const closestDiff = Math.abs((closest.originalTime || 0) - tradeTimestamp);
    const currentDiff = Math.abs((current.originalTime || 0) - tradeTimestamp);
    return currentDiff < closestDiff ? current : closest;
  }, data[0]);

  const intervalSeconds = getIntervalSeconds(interval);
  const tolerance = intervalSeconds > 0 ? intervalSeconds * 1.5 : 0;
  if (tolerance > 0 && Math.abs((nearestPoint.originalTime || 0) - tradeTimestamp) > tolerance) {
    return null;
  }

  return nearestPoint;
};

/**
 * 将 Yahoo chart API payload 转为 lightweight-charts 可用的 K 线数组。
 * @param {object} payload Yahoo chart result，包含 timestamp 和 quote。
 * @param {string} interval Yahoo interval。
 * @returns {object[]} 标准 K 线数据，含 time/originalTime/open/high/low/close/volume。
 */
export const normalizeKlineData = (payload, interval) => {
  if (!Array.isArray(payload?.timestamp) || !payload?.quote) {
    return [];
  }

  const { timestamp, quote } = payload;
  const intraday = isIntradayInterval(interval);

  return timestamp.map((time, index) => {
    const open = quote.open?.[index];
    const high = quote.high?.[index];
    const low = quote.low?.[index];
    const close = quote.close?.[index];
    const volume = quote.volume?.[index];

    if (![open, high, low, close].every(hasValue)) {
      return null;
    }

    return {
      time: intraday
        ? time
        : {
            year: new Date(time * 1000).getUTCFullYear(),
            month: new Date(time * 1000).getUTCMonth() + 1,
            day: new Date(time * 1000).getUTCDate(),
          },
      originalTime: time,
      open,
      high,
      low,
      close,
      volume: hasValue(volume) ? volume : 0,
    };
  }).filter(Boolean);
};

export const getInitialTheme = () => {
  if (typeof window === 'undefined') {
    return 'light';
  }

  const savedTheme = window.localStorage.getItem('portfolio-theme');
  if (savedTheme === 'light' || savedTheme === 'dark') {
    return savedTheme;
  }

  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
};

export const getInitialChartView = () => {
  if (typeof window === 'undefined') {
    return 'line';
  }

  const savedChartView = window.localStorage.getItem('portfolio-chart-view');
  if (savedChartView === 'line' || savedChartView === 'detailed') {
    return savedChartView;
  }

  return 'line';
};

export const getInitialMarketKey = () => {
  if (typeof window === 'undefined') {
    return 'cn';
  }

  const savedMarket = window.localStorage.getItem('portfolio-market');
  if (savedMarket === 'us' || savedMarket === 'cn' || savedMarket === 'hk') {
    return savedMarket;
  }

  return 'cn';
};

export const dashboardHistoryRanges = [
  { key: '1d', label: '日' },
  { key: '1w', label: '一周' },
  { key: '1m', label: '一月' },
  { key: '6m', label: '半年' },
  { key: '1y', label: '一年' },
];

export const dashboardBenchmarkConfigs = {
  us: [
    { key: 'portfolioRate', label: 'US Portfolio', color: '#22c55e', symbol: null },
    { key: 'nasdaqRate', label: 'Nasdaq', color: '#a855f7', symbol: '^IXIC' },
    { key: 'sp500Rate', label: 'S&P 500', color: '#3b82f6', symbol: '^GSPC' },
  ],
  hk: [
    { key: 'portfolioRate', label: 'HK Portfolio', color: '#14b8a6', symbol: null },
    { key: 'hangSengRate', label: '恒生指数', color: '#f97316', symbol: '^HSI' },
    { key: 'hsceiRate', label: '恒生国企', color: '#06b6d4', symbol: '^HSCE' },
  ],
  cn: [
    { key: 'portfolioRate', label: 'CN Portfolio', color: '#f59e0b', symbol: null },
    { key: 'shanghaiRate', label: '上证指数', color: '#fb7185', symbol: '000001.SS' },
    { key: 'shenzhenRate', label: '深证成指', color: '#38bdf8', symbol: '399001.SZ' },
    { key: 'chinextRate', label: '创业板指', color: '#34d399', symbol: '399006.SZ' },
  ],
};

/**
 * 根据 dashboard range 生成 Yahoo 历史行情请求参数。
 * @param {string} range dashboard 范围 key：1d/1w/1m/6m/1y。
 * @returns {{range: string, interval: string}} Yahoo chart API 参数。
 */
export const getDashboardBenchmarkRequest = (range) => {
  if (range === '1d') {
    return { range: '1d', interval: '5m' };
  }

  if (range === '1w') {
    return { range: '5d', interval: '5m' };
  }

  if (range === '1m') {
    return { range: '1mo', interval: '1d' };
  }

  if (range === '6m') {
    return { range: '6mo', interval: '1d' };
  }

  return { range: 'max', interval: '1d' };
};

/**
 * 判断时间点是否位于 A 股日内可展示交易时段。
 * @param {string|number|Date} timestamp 可传给 Date 的时间值。
 * @returns {boolean} 是否落在 09:30-11:30 或 13:00-15:00。
 */
export const isCnTradingTimestamp = (timestamp) => {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) {
    return false;
  }

  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Shanghai',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(date);
  const hour = Number(parts.find((part) => part.type === 'hour')?.value || 0);
  const minute = Number(parts.find((part) => part.type === 'minute')?.value || 0);
  const totalMinutes = hour * 60 + minute;

  return (
    (totalMinutes >= 9 * 60 + 30 && totalMinutes <= 11 * 60 + 30)
    || (totalMinutes >= 13 * 60 && totalMinutes <= 15 * 60)
  );
};

/**
 * 把任意时间转换为北京时间当天分钟数。
 * @param {string|number|Date} timestamp 可传给 Date 的时间值。
 * @returns {number|null} 0-1439 的分钟数；非法时间返回 null。
 */
export const getBeijingMinutesForTimestamp = (timestamp) => {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) {
    return null;
  }

  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Shanghai',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(date);
  const hour = Number(parts.find((part) => part.type === 'hour')?.value || 0);
  const minute = Number(parts.find((part) => part.type === 'minute')?.value || 0);
  return hour * 60 + minute;
};

/**
 * 判断美股日期是否处于夏令时区间。
 * @param {string|number|Date} timestamp 可传给 Date 的时间值。
 * @returns {boolean} true 表示使用夏令时交易窗口。
 */
export const isUsSummerTradingDate = (timestamp) => {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) {
    return true;
  }

  const year = date.getUTCFullYear();
  const marchFirst = new Date(Date.UTC(year, 2, 1));
  const novemberFirst = new Date(Date.UTC(year, 10, 1));
  const marchFirstWeekday = marchFirst.getUTCDay();
  const novemberFirstWeekday = novemberFirst.getUTCDay();
  const secondSundayInMarch = 1 + ((7 - marchFirstWeekday) % 7) + 7;
  const firstSundayInNovember = 1 + ((7 - novemberFirstWeekday) % 7);

  const month = date.getUTCMonth() + 1;
  const day = date.getUTCDate();

  if (month < 3 || month > 11) {
    return false;
  }
  if (month > 3 && month < 11) {
    return true;
  }
  if (month === 3) {
    return day >= secondSundayInMarch;
  }
  return day < firstSundayInNovember;
};

/**
 * 判断时间点是否位于美股按北京时间换算后的可展示交易时段。
 * @param {string|number|Date} timestamp 可传给 Date 的时间值。
 * @returns {boolean} 是否在美股盘中窗口内。
 */
export const isUsVisibleTradingTimestamp = (timestamp) => {
  const totalMinutes = getBeijingMinutesForTimestamp(timestamp);
  if (totalMinutes == null) {
    return false;
  }

  const isSummer = isUsSummerTradingDate(timestamp);
  if (isSummer) {
    return totalMinutes < 8 * 60 || totalMinutes >= 16 * 60;
  }

  return totalMinutes < 9 * 60 || totalMinutes >= 17 * 60;
};

/**
 * 将指数历史行情转换成 dashboard 收益率基准序列。
 * @param {object} payload Yahoo chart payload。
 * @param {string} range dashboard 范围 key。
 * @param {number} targetYear 年视图目标年份。
 * @param {string} marketKey 市场 key，用于过滤交易时段。
 * @returns {object[]} 含 close、returnRate、date/timestamp 的基准曲线点。
 */
export const normalizeDashboardBenchmarkSeries = (payload, range, targetYear, marketKey) => {
  if (!Array.isArray(payload?.timestamp) || !Array.isArray(payload?.quote?.close)) {
    return [];
  }

  const points = payload.timestamp
    .map((time, index) => {
      const close = Number(payload.quote.close[index]);
      if (!Number.isFinite(close)) {
        return null;
      }

      const date = new Date(time * 1000);
      if (Number.isNaN(date.getTime())) {
        return null;
      }

      return {
        timestamp: date.toISOString(),
        sortValue: date.getTime(),
        year: date.getUTCFullYear(),
        date: formatDashboardHistoryLabel(date.toISOString(), range),
        close,
      };
    })
    .filter(Boolean);

  let filtered = range === '1y'
    ? points.filter((point) => point.year === targetYear)
    : points;

  if (marketKey === 'cn' && range !== '1y') {
    filtered = filtered.filter((point) => isCnTradingTimestamp(point.timestamp));
  }

  if (marketKey === 'us' && range !== '1y') {
    filtered = filtered.filter((point) => isUsVisibleTradingTimestamp(point.timestamp));
  }

  if (filtered.length === 0) {
    return [];
  }

  const baseClose = filtered[0].close;
  return filtered.map((point) => ({
    timestamp: point.timestamp,
    sortValue: point.sortValue,
    date: point.date,
    close: point.close,
    returnRate: baseClose > 0 ? ((point.close - baseClose) / baseClose) * 100 : 0,
  }));
};

export const formatPercentValue = (value) => `${value > 0 ? '+' : ''}${Number(value || 0).toFixed(2)}%`;
export const roundCostValue = (value) => Number.isFinite(Number(value)) ? Number(Number(value).toFixed(4)) : 0;
export const roundMoneyValue = (value) => Number.isFinite(Number(value)) ? Number(Number(value).toFixed(2)) : 0;
export const TRADE_TYPE_OPTIONS = ['买入', '建仓', '卖出', '清仓', '分红', '扣税', '送股', '转增', '配股'];
export const TRADE_DIRECTION_OPTIONS = ['买入', '卖出', '分红', '扣税', '送股', '转增', '配股'];
export const ensureOptionValue = (value, options) => (!value || options.includes(value) ? options : [value, ...options]);

/**
 * 根据数据点计算 Recharts Y 轴 domain。
 * @param {object[]} rows 图表数据行。
 * @param {string[]} keys 参与计算的数值字段。
 * @param {{minPad?: number, padRatio?: number}} options 最小 padding 和按区间比例 padding。
 * @returns {[number|string, number|string]} Recharts domain；无有效值时返回 ['auto', 'auto']。
 */
export const calculateChartDomain = (rows, keys, options = {}) => {
  const values = rows
    .flatMap((row) => keys.map((key) => Number(row?.[key])))
    .filter((value) => Number.isFinite(value));

  if (values.length === 0) {
    return ['auto', 'auto'];
  }

  const min = Math.min(...values);
  const max = Math.max(...values);
  const minPad = options.minPad ?? 0;
  const padRatio = options.padRatio ?? 0.08;

  if (min === max) {
    const pad = Math.max(Math.abs(min) * padRatio, minPad || 1);
    return [min - pad, max + pad];
  }

  const span = max - min;
  const pad = Math.max(span * padRatio, minPad);
  return [min - pad, max + pad];
};

/**
 * 格式化新闻时间。
 * @param {string|number|Date} timestamp 可传给 Date 的时间值。
 * @returns {string} 北京时间短日期时间。
 */
export const formatNewsTime = (timestamp) => {
  if (!timestamp) {
    return '';
  }
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) {
    return '';
  }
  return date.toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
};

/**
 * 格式化 dashboard 资产历史横轴标签。
 * @param {string|number|Date} timestamp 快照时间。
 * @param {string} range dashboard 范围 key。
 * @returns {string} 日内范围显示日期时间，长周期显示日期。
 */
export const formatDashboardHistoryLabel = (timestamp, range) => {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) {
    return String(timestamp || '');
  }

  if (range === '1d' || range === '1w') {
    return date.toLocaleString('zh-CN', {
      timeZone: 'Asia/Shanghai',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    });
  }

  return date.toLocaleDateString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
  });
};

/**
 * 生成仿 VSCode 页面内部文件 key。
 * @param {string} market 市场 key。
 * @param {'overview'|'positions'|'stock'} type 文件类型。
 * @param {string} symbol 股票文件使用的代码。
 * @returns {string} 例如 cn:stock:600000。
 */
export const getVsFileKey = (market, type, symbol = '') => (
  type === 'stock' ? `${market}:stock:${symbol}` : `${market}:${type}`
);

/**
 * 解析仿 VSCode 页面内部文件 key。
 * @param {string} key getVsFileKey 生成的 key。
 * @returns {{market: string, type: string, symbol: string}} 文件所属市场、类型和股票代码。
 */
export const parseVsFileKey = (key) => {
  const [market, type, ...rest] = String(key || '').split(':');
  return {
    market,
    type,
    symbol: type === 'stock' ? rest.join(':') : '',
  };
};

/**
 * 将股票名称转换成 VS 文件名安全片段。
 * @param {string} value 原始名称。
 * @param {string} fallback 清洗后为空时使用的兜底名称。
 * @returns {string} 小写、短横线分隔的文件名片段。
 */
export const toVsFileStem = (value, fallback = 'stock') => {
  const normalized = String(value || '')
    .trim()
    .replace(/[^a-zA-Z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .toLowerCase();

  return normalized || fallback;
};
