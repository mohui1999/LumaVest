import React, { useState, useMemo, useEffect, useRef, useCallback } from 'react';
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, ReferenceLine, ComposedChart, Area, Bar
} from 'recharts';
import {
  Briefcase,
  Search,
  Activity,
  History,
  Bell,
  Info,
  ChevronLeft,
  ChevronDown,
  ChevronRight,
  ChevronsUpDown,
  Folder,
  FolderOpen,
  Moon,
  SunMedium,
  BarChart3,
  TrendingUp,
  TrendingDown,
  ArrowRight,
  Globe,
  MoreHorizontal,
  Plus,
  User,
  Settings
} from 'lucide-react';
import ManagePage from './pages/ManagePage.jsx';
import MainPortfolioPage from './pages/MainPortfolioPage.jsx';
import DividendPage from './pages/DividendPage.jsx';
import WatchlistPage from './pages/WatchlistPage.jsx';
import DataNavigation from './components/DataNavigation.jsx';
import {
  getVsChartItemIcon, getStockDisplayName, formatCurrency, formatNumber,
  formatShares, formatPercent, formatCompactNumber, hasValue, getTodayBeijingDate, getNowBeijingTime,
  marketConfigs, STOCK_API_BASE_URL, BACKEND_API_BASE_URL, TSELL_WATCHLIST_STORAGE_KEY, getAuthHeaders, getFractionDigits,
  createMarketMap,
  normalizeTsellWatchlist, getInitialTsellWatchlist, marketStateMap, getSecurityTypeLabel, getTradeAction, normalizeBackendTradeRecord,
  getBeijingMinutes, getChinaMarketSession, getCnMarketSession, normalizeCnSymbol, getApiSymbol, resolveQuotePricing,
  emptyPortfolioData, normalizePortfolioData, normalizeBackendMarketDataset, getTradeRecordId, getHoldingGroupKey, getTsellWatchKey,
  getTradeDateTimeValue, buildTradeUidFallback, getBuyUnitCost, normalizeTsellBackendDetail, computeTsellMetrics, computeBackendPortfolioMetrics,
  computePortfolioMetrics, klineTimeframes, initialVisibleBarsMap, isIntradayInterval,
  getIntervalSeconds, loadLightweightCharts, formatChartTimestamp, formatHistoryAxisLabel, formatHistoryTooltipLabel, DetailedMarkerDot,
  SimpleTradeDot, getTradeTimestampSeconds, findNearestKlinePoint, normalizeKlineData, getInitialTheme, getInitialChartView,
  getInitialMarketKey, dashboardHistoryRanges, dashboardBenchmarkConfigs, getDashboardBenchmarkRequest, isCnTradingTimestamp,
  isUsVisibleTradingTimestamp, normalizeDashboardBenchmarkSeries, formatPercentValue, roundCostValue, roundMoneyValue,
  TRADE_TYPE_OPTIONS, TRADE_DIRECTION_OPTIONS, ensureOptionValue, calculateChartDomain, formatNewsTime, formatDashboardHistoryLabel,
  getVsFileKey, parseVsFileKey, toVsFileStem, toNumberOrNull,
} from './lib/portfolioCore.jsx';

const simpleChartTradeRangeOptions = [
  { key: '10', label: '最近 10 笔', limit: 10 },
  { key: '30', label: '最近 30 笔', limit: 30 },
  { key: '50', label: '最近 50 笔', limit: 50 },
  { key: 'all', label: '全部', limit: null },
];

export default function App({ onAnalyzeHolding = null }) {
  const [marketKey, setMarketKey] = useState(getInitialMarketKey);
  const [brokerList, setBrokerList] = useState([]);
  // LumaVest 是本地单用户应用，不需要登录态。
  const authUser = { email: '本地用户' };
  const setAuthUser = () => {};
  const [dataLoading, setDataLoading] = useState(true);
  const [showUserMenu, setShowUserMenu] = useState(false);
  const userMenuRef = useRef(null);

  const [brokerFilter, setBrokerFilter] = useState('all');
  const [backendDatasetsByMarket, setBackendDatasetsByMarket] = useState({});
  const [selectedStockBackendDetail, setSelectedStockBackendDetail] = useState(null);
  const [rawData, setRawData] = useState(emptyPortfolioData);
  const [selectedGroupKey, setSelectedGroupKey] = useState(''); // format: "SYMBOL" or "SYMBOL_BROKERID"
  const selectedSymbol = useMemo(() => {
    if (!selectedGroupKey) return '';
    const parts = selectedGroupKey.split('_');
    // If last part is numeric and there are multiple parts, it's a brokerId suffix
    if (parts.length >= 2 && /^\d+$/.test(parts[parts.length - 1])) {
      return parts.slice(0, parts.length - 1).join('_');
    }
    return selectedGroupKey;
  }, [selectedGroupKey]);
  const selectedBrokerId = useMemo(() => {
    if (!selectedGroupKey) return null;
    const parts = selectedGroupKey.split('_');
    if (parts.length >= 2 && /^\d+$/.test(parts[parts.length - 1])) {
      return Number(parts[parts.length - 1]);
    }
    return null;
  }, [selectedGroupKey]);
  const [searchQuery, setSearchQuery] = useState('');
  const [currentPrices, setCurrentPrices] = useState({});
  const [quoteDetails, setQuoteDetails] = useState({});
  const [isUpdatingPrice, setIsUpdatingPrice] = useState(true);
  const [isMobileDetailVisible, setIsMobileDetailVisible] = useState(false);
  const [isUsingMockData, setIsUsingMockData] = useState(false);
  const [quoteError, setQuoteError] = useState('');
  const [theme, setTheme] = useState(getInitialTheme);
  const [dataTab, setDataTab] = useState(() => localStorage.getItem('lumavest.data-tab') || 'portfolio');
  const handleDataTabChange = useCallback((nextTab) => {
    setDataTab(nextTab);
    localStorage.setItem('lumavest.data-tab', nextTab);
  }, []);
  const [chartView, setChartView] = useState(getInitialChartView);
  const [simpleChartTradeRange, setSimpleChartTradeRange] = useState('all');
  const [selectedTimeframe, setSelectedTimeframe] = useState('1D');
  const [klineData, setKlineData] = useState([]);
  const [isKlineLoading, setIsKlineLoading] = useState(false);
  const [klineError, setKlineError] = useState('');
  const [isMobile, setIsMobile] = useState(false);
  const [tradePage, setTradePage] = useState(1);
  const [tradePageSize, setTradePageSize] = useState(10);
  const [openTradeMenuId, setOpenTradeMenuId] = useState(null);
  const [isTradeEditorOpen, setIsTradeEditorOpen] = useState(false);
  const [tradeEditorForm, setTradeEditorForm] = useState({
    tradeUid: '',
    symbol: '',
    brokerId: '',
    tradeDate: getTodayBeijingDate(),
    tradeTime: getNowBeijingTime(),
    type: '买入',
    orderType: '买入',
    quantity: '',
    price: '',
    priceCurrency: 'HKD',
    amount: '',
    amountCurrency: 'HKD',
    settlementAmount: '',
    settlementCurrency: 'USD',
    commission: '0',
    commissionCurrency: 'USD',
    note: '',
  });
  const [pnlSortOrder, setPnlSortOrder] = useState('totalDesc');
  const [vsOpenFiles, setVsOpenFiles] = useState(() => [getVsFileKey(getInitialMarketKey(), 'overview')]);
  const [vsActiveFile, setVsActiveFile] = useState(() => getVsFileKey(getInitialMarketKey(), 'overview'));
  const [vsSidebarMode, setVsSidebarMode] = useState('explorer');
  const [expandedMarkets, setExpandedMarkets] = useState(() => new Set([getInitialMarketKey()]));
  const [vsSearchQuery, setVsSearchQuery] = useState('');
  const [tsellWatchlist, setTsellWatchlist] = useState(getInitialTsellWatchlist);
  const [tsellSelectedWatchKey, setTsellSelectedWatchKey] = useState('');
  const [tsellSymbolInput, setTsellSymbolInput] = useState('');
  const [isTsellSymbolMenuOpen, setIsTsellSymbolMenuOpen] = useState(false);
  const [isTsellInputComposing, setIsTsellInputComposing] = useState(false);
  const [tsellNotice, setTsellNotice] = useState({ type: '', message: '' });
  const [tsellLotFilter, setTsellLotFilter] = useState('all');
  const [tsellWorkspacesByMarket, setTsellWorkspacesByMarket] = useState({});
  const [tsellDetailsByMarket, setTsellDetailsByMarket] = useState({});
  const [isLightweightChartsReady, setIsLightweightChartsReady] = useState(false);
  const [costTooltipVisible, setCostTooltipVisible] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [colorMode, setColorMode] = useState(() => {
    if (typeof window !== 'undefined') {
      return window.localStorage.getItem('stock-color-mode') || 'cn';
    }
    return 'cn';
  });

  // 涨跌颜色：cn=红涨绿跌，west=红跌绿涨
  const pnl = useMemo(() => {
    const isCn = colorMode === 'cn';
    return {
      up: isCn ? 'text-rose-600' : 'text-emerald-600',
      upBg: isCn ? 'bg-rose-50' : 'bg-emerald-50',
      upBadge: isCn ? 'bg-rose-50 text-rose-600' : 'bg-emerald-50 text-emerald-600',
      upIntense: isCn ? 'text-rose-500' : 'text-emerald-500',
      upFill: isCn ? '#e11d48' : '#059669',
      down: isCn ? 'text-emerald-600' : 'text-rose-600',
      downBg: isCn ? 'bg-emerald-50' : 'bg-rose-50',
      downBadge: isCn ? 'bg-emerald-50 text-emerald-600' : 'bg-rose-50 text-rose-600',
      downIntense: isCn ? 'text-emerald-500' : 'text-rose-500',
      downFill: isCn ? '#059669' : '#e11d48',
    };
  }, [colorMode]);
  const activeMarket = marketConfigs[marketKey] || marketConfigs.cn;
  const marketSnapshots = useMemo(() => Object.values(marketConfigs).reduce((acc, market) => {
    const normalized = backendDatasetsByMarket[market.key]?.rawData
      || normalizePortfolioData(emptyPortfolioData, market.portfolioName);
    const dataset = backendDatasetsByMarket[market.key]?.dataset;
    const holdings = Array.isArray(dataset?.holdings) ? dataset.holdings : [];
    const holdingSymbols = [...new Set(holdings
      .filter((h) => Number(h?.shares || 0) > 0)
      .map((h) => String(h?.symbol || '').trim())
      .filter(Boolean))];

    acc[market.key] = {
      ...market,
      portfolio: normalized.portfolio,
      securities: normalized.securities,
      holdingSymbols,
      holdingCount: holdingSymbols.length,
    };

    return acc;
  }, {}), [backendDatasetsByMarket]);
  const marketStockItems = useMemo(() => Object.values(marketConfigs).reduce((acc, market) => {
    const snapshot = marketSnapshots[market.key];
    const items = (snapshot?.holdingSymbols || []).map((symbol) => {
      const sec = snapshot?.securities?.[symbol] || {};
      return {
        symbol,
        shortName: sec.shortName || sec.name || symbol,
        name: sec.name || sec.shortName || symbol,
        englishName: sec.englishName || sec.name || sec.shortName || symbol,
      };
    });
    items.sort((a, b) => a.symbol.localeCompare(b.symbol));
    acc[market.key] = items;
    return acc;
  }, {}), [marketSnapshots]);
  const currentSession = marketKey === 'cn' ? getCnMarketSession() : getChinaMarketSession();
  const isDarkTheme = theme === 'dark';
  const chartContainerRef = useRef(null);
  const lightweightChartRef = useRef(null);
  const candleSeriesRef = useRef(null);
  const avgCostSeriesRef = useRef(null);
  const lightweightPriceLinesRef = useRef({});
  const tsellWorkspacesRef = useRef({});
  const axisCurrencySymbol = activeMarket.currency === 'CNY' ? '¥' : '$';
  const formatDisplayCurrency = useCallback((value, currencyOverride) => {
    const cur = (typeof currencyOverride === 'string' && /^[A-Za-z]{3}$/.test(currencyOverride))
      ? currencyOverride.toUpperCase()
      : activeMarket.currency;
    const locale = cur === 'CNY' ? 'zh-CN' : cur === 'USD' ? 'en-US' : activeMarket.locale;
    return formatCurrency(value, cur, locale);
  }, [activeMarket.currency, activeMarket.locale]);
  const formatDisplayPrice = useCallback((value, options = {}) => {
    const currencyOverride = options.currencyOverride || activeMarket.currency;
    const locale = currencyOverride === 'CNY' ? 'zh-CN' : currencyOverride === 'USD' ? 'en-US' : activeMarket.locale;
    const baseDigits = marketKey === 'cn' ? 3 : 3;
    const inferredDigits = getFractionDigits(value);
    const hintDigits = Number.isFinite(options.hint) ? options.hint : 0;
    const maximumFractionDigits = Math.max(baseDigits, Math.min(Math.max(inferredDigits, hintDigits), 4));
    const minimumFractionDigits = 0;

    return formatCurrency(value, currencyOverride, locale, minimumFractionDigits, maximumFractionDigits);
  }, [activeMarket.currency, activeMarket.locale, marketKey]);

  const activeTimeframe = klineTimeframes.find(item => item.key === selectedTimeframe) || klineTimeframes[2];
  const isDashboardMode = typeof window !== 'undefined' && window.location.pathname.startsWith('/dashboard');
  const isManageMode = typeof window !== 'undefined' && window.location.pathname.startsWith('/manage');
  const isRemindMode = typeof window !== 'undefined' && window.location.pathname.startsWith('/remind');
  const isTsellMode = typeof window !== 'undefined' && window.location.pathname.startsWith('/tsell');
  const isVsMode = typeof window !== 'undefined' && window.location.pathname.startsWith('/vs');
  const isDividendMode = typeof window !== 'undefined' && window.location.pathname.startsWith('/dividends');
  const [dashboardPricesByMarket, setDashboardPricesByMarket] = useState(() => createMarketMap(() => ({})));
  const [dashboardQuotesByMarket, setDashboardQuotesByMarket] = useState(() => createMarketMap(() => ({})));
  const [isDashboardLoading, setIsDashboardLoading] = useState(false);
  const [dashboardQuoteError, setDashboardQuoteError] = useState('');
  const [dashboardHistorySeries, setDashboardHistorySeries] = useState([]);
  const [dashboardBenchmarkSeriesByMarket, setDashboardBenchmarkSeriesByMarket] = useState(() => createMarketMap(() => []));
  const [dashboardNewsItems, setDashboardNewsItems] = useState([]);
  const [dashboardNewsError, setDashboardNewsError] = useState('');
  const [dashboardHistoryError, setDashboardHistoryError] = useState('');
  const [dashboardHistoryRange, setDashboardHistoryRange] = useState('1d');
  const [dashboardPanoramaMarket, setDashboardPanoramaMarket] = useState(marketKey);
  const [dashboardHistoryYear, setDashboardHistoryYear] = useState(new Date().getFullYear());
  const [dashboardHistoryYears, setDashboardHistoryYears] = useState([]);
  const [activeDashboardTab, setActiveDashboardTab] = useState('overview');
  const [backendDataError, setBackendDataError] = useState('');
  const [manageActiveTab, setManageActiveTab] = useState('trades');
  const [showManageModal, setShowManageModal] = useState(false);
  const openManageModal = useCallback((tab = 'trades') => {
    setManageActiveTab(tab);
    setShowManageModal(true);
  }, []);
  const closeManageModal = useCallback(() => setShowManageModal(false), []);
  const [brokerForm, setBrokerForm] = useState({
    brokerCode: '',
    brokerName: '',
    accountName: '',
    market: 'us',
  });
  const [brokerEditId, setBrokerEditId] = useState(null);
  const [brokerSubmitState, setBrokerSubmitState] = useState({ type: '', message: '' });
  const [manageSecurityForm, setManageSecurityForm] = useState({
    market: 'us',
    symbol: '',
    apiSymbol: '',
    shortName: '',
    englishName: '',
    name: '',
    currency: 'USD',
  });
  const [manageTradeForm, setManageTradeForm] = useState({
    market: 'us',
    tradeUid: '',
    symbol: '',
    brokerId: '',
    tradeDate: getTodayBeijingDate(),
    tradeTime: getNowBeijingTime(),
    type: '买入',
    orderType: '买入',
    quantity: '',
    price: '',
    priceCurrency: 'USD',
    convertedPrice: '',
    convertedPriceCurrency: 'USD',
    amount: '',
    amountCurrency: 'USD',
    settlementAmount: '',
    settlementCurrency: 'USD',
    commission: '0',
    commissionCurrency: 'USD',
    note: '',
  });
  const [isManageTradeSymbolMenuOpen, setIsManageTradeSymbolMenuOpen] = useState(false);
  const [manageSubmitState, setManageSubmitState] = useState({ type: '', message: '' });
  const [manageImportText, setManageImportText] = useState('');
  const [manageImportPreview, setManageImportPreview] = useState(null);
  const [isManageImporting, setIsManageImporting] = useState(false);

  useEffect(() => {
    setManageSecurityForm((current) => ({ ...current, currency: activeMarket.currency }));
    setManageTradeForm((current) => ({ ...current, priceCurrency: activeMarket.currency, amountCurrency: activeMarket.currency, settlementCurrency: current.settlementCurrency || activeMarket.currency, commissionCurrency: current.commissionCurrency || activeMarket.currency }));
  }, [activeMarket.currency]);

  const refreshBackendDatasets = useCallback(async (signal, brokerIdOverride) => {
    const settledEntries = await Promise.allSettled(Object.values(marketConfigs).map(async (market) => {
      const brokerParam = brokerIdOverride && brokerIdOverride !== 'all' ? `?broker=${brokerIdOverride}` : '';
      const cacheBust = `&_t=${Date.now()}`;
      const response = await fetch(`${BACKEND_API_BASE_URL}/portfolio/${market.key}/data${brokerParam}${brokerParam ? cacheBust : `?_t=${Date.now()}`}`, { signal, headers: { 'Cache-Control': 'no-cache', ...getAuthHeaders() } });
      if (!response.ok) {
        throw new Error(`Backend market data HTTP error: ${response.status}`);
      }
      const payload = await response.json();
      return [market.key, normalizeBackendMarketDataset(payload, market.portfolioName)];
    }));

    const successfulEntries = settledEntries
      .filter((result) => result.status === 'fulfilled' && result.value)
      .map((result) => result.value);
    const failedMarkets = settledEntries
      .map((result, index) => (result.status === 'rejected' ? Object.values(marketConfigs)[index].label : null))
      .filter(Boolean);

    if (successfulEntries.length > 0) {
      setBackendDatasetsByMarket((current) => ({
        ...current,
        ...Object.fromEntries(successfulEntries),
      }));
      setBackendDataError(failedMarkets.length > 0 ? `${failedMarkets.join(' / ')} 后端数据暂时不可用，已保留其余市场最新数据。` : '');
      return;
    }

    setBackendDataError(failedMarkets.length > 0 ? `${failedMarkets.join(' / ')} 后端数据获取失败，当前展示为空数据。` : '后端数据获取失败，当前展示为空数据。');
  }, []);

  const refreshTsellWorkspaces = useCallback(async (signal) => {
    const settledEntries = await Promise.allSettled(Object.values(marketConfigs).map(async (market) => {
      const response = await fetch(`${BACKEND_API_BASE_URL}/tsell/${market.key}`, { signal, headers: { ...getAuthHeaders() } });
      if (!response.ok) {
        throw new Error(`Tsell workspace HTTP error: ${response.status}`);
      }
      const payload = await response.json();
      return [market.key, payload];
    }));

    const entries = settledEntries
      .filter((result) => result.status === 'fulfilled' && result.value)
      .map((result) => result.value);

    const nextWorkspaces = Object.fromEntries(entries);
    tsellWorkspacesRef.current = nextWorkspaces;
    setTsellWorkspacesByMarket(nextWorkspaces);
    return nextWorkspaces;
  }, []);

  const refreshTsellDetails = useCallback(async (signal, workspacesOverride) => {
    const workspaceSource = workspacesOverride || tsellWorkspacesRef.current;
    const entries = await Promise.all(Object.values(marketConfigs).map(async (market) => {
      const watchlist = Array.isArray(workspaceSource?.[market.key]?.watchlist) ? workspaceSource[market.key].watchlist : [];
      const settledEntries = await Promise.allSettled(watchlist.map(async (item) => {
        const symbol = String(item?.symbol || '').trim().toUpperCase();
        const brokerId = item?.brokerId;
        if (!symbol) {
          return null;
        }
        const brokerParam = brokerId != null ? `?broker=${encodeURIComponent(brokerId)}` : '';
        const response = await fetch(`${BACKEND_API_BASE_URL}/tsell/${market.key}/symbols/${encodeURIComponent(symbol)}${brokerParam}`, { signal, headers: { ...getAuthHeaders() } });
        if (!response.ok) {
          throw new Error(`Tsell symbol detail HTTP error: ${response.status}`);
        }
        const payload = await response.json();
        return [getTsellWatchKey(symbol, brokerId), payload];
      }));
      const successfulEntries = settledEntries.flatMap((result) => {
        if (result.status === 'fulfilled') {
          return result.value ? [result.value] : [];
        }
        // Don't log AbortError - it's an expected cancellation
        if (result.reason?.name !== 'AbortError') {
          console.error(`获取 ${market.key.toUpperCase()} 做T详情失败:`, result.reason);
        }
        return [];
      });
      return [market.key, Object.fromEntries(successfulEntries)];
    }));

    setTsellDetailsByMarket(Object.fromEntries(entries));
  }, []);

  const refreshTsellState = useCallback(async (signal) => {
    const nextWorkspaces = await refreshTsellWorkspaces(signal);
    await refreshTsellDetails(signal, nextWorkspaces);
  }, [refreshTsellDetails, refreshTsellWorkspaces]);

  const refreshSingleTsellDetail = useCallback(async (marketKeyValue, symbolValue, brokerId, signal) => {
    const symbol = String(symbolValue || '').trim().toUpperCase();
    if (!symbol) {
      return;
    }
    const brokerParam = brokerId != null ? `?broker=${encodeURIComponent(brokerId)}` : '';
    const response = await fetch(`${BACKEND_API_BASE_URL}/tsell/${marketKeyValue}/symbols/${encodeURIComponent(symbol)}${brokerParam}`, { signal, headers: { ...getAuthHeaders() } });
    if (!response.ok) {
      throw new Error(`Tsell symbol detail HTTP error: ${response.status}`);
    }
    const payload = await response.json();
    const watchKey = getTsellWatchKey(symbol, brokerId);
    setTsellDetailsByMarket((current) => ({
      ...current,
      [marketKeyValue]: {
        ...(current[marketKeyValue] || {}),
        [watchKey]: payload,
      },
    }));
  }, []);

  useEffect(() => {
    let isMounted = true;
    const controller = new AbortController();

    const fetchAndStore = async () => {
      try {
        await refreshBackendDatasets(controller.signal, brokerFilter);
        if (isMounted) setDataLoading(false);
      } catch (error) {
        if (error.name === 'AbortError' || !isMounted) {
          return;
        }
        console.error('获取后端组合数据失败:', error);
        setBackendDataError('后端组合数据暂不可用，请检查后端服务与数据库连接。');
        if (isMounted) setDataLoading(false);
      }
    };

    fetchAndStore();
    const timer = setInterval(fetchAndStore, 30000);

    return () => {
      isMounted = false;
      controller.abort();
      clearInterval(timer);
    };
  }, [refreshBackendDatasets, brokerFilter]);

  useEffect(() => {
    let isMounted = true;
    const controller = new AbortController();

    const fetchWorkspace = async () => {
      try {
        await refreshTsellState(controller.signal);
      } catch (error) {
        if (error.name === 'AbortError' || !isMounted) {
          return;
        }
        console.error('获取做T工作区失败:', error);
      }
    };

    fetchWorkspace();

    return () => {
      isMounted = false;
      controller.abort();
    };
  }, [isTsellMode, refreshTsellState]);

  useEffect(() => {
    window.localStorage.setItem('portfolio-theme', theme);
    document.documentElement.style.colorScheme = theme;
  }, [theme]);

  useEffect(() => {
    window.localStorage.setItem('portfolio-market', marketKey);
  }, [marketKey]);

  // 获取券商列表
  useEffect(() => {
    const controller = new AbortController();

    const fetchBrokers = async () => {
      try {
        const response = await fetch(`${BACKEND_API_BASE_URL}/portfolio/${marketKey}/brokers`, {
          signal: controller.signal,
          headers: { ...getAuthHeaders() }
        });
        if (response.ok) {
          const data = await response.json();
          setBrokerList(Array.isArray(data) ? data : (Array.isArray(data?.brokers) ? data.brokers : []));
        }
      } catch (error) {
        if (error.name !== 'AbortError') {
          console.error('获取券商列表失败:', error);
        }
      }
    };

    fetchBrokers();

    return () => {
      controller.abort();
    };
  }, [marketKey]);

  useEffect(() => {
    window.localStorage.setItem(TSELL_WATCHLIST_STORAGE_KEY, JSON.stringify(normalizeTsellWatchlist(tsellWatchlist)));
  }, [tsellWatchlist]);

  useEffect(() => {
    window.localStorage.setItem('portfolio-chart-view', chartView);
  }, [chartView]);

  useEffect(() => {
    let isMounted = true;

    loadLightweightCharts()
      .then(() => {
        if (isMounted) {
          setIsLightweightChartsReady(true);
        }
      })
      .catch(() => {
        if (isMounted) {
          setKlineError('K线图脚本加载失败');
        }
      });

    return () => {
      isMounted = false;
    };
  }, []);

  useEffect(() => {
    const backendMarketData = backendDatasetsByMarket[marketKey]?.rawData;
    if (backendMarketData) {
      setRawData(backendMarketData);
      return;
    }
    setRawData(normalizePortfolioData(emptyPortfolioData, activeMarket.portfolioName));
  }, [marketKey, activeMarket.portfolioName, backendDatasetsByMarket]);

  useEffect(() => {
    const fetchPrices = async () => {
      const uniqueSymbols = [...new Set([
        ...rawData.trades.map((trade) => trade.symbol),
        ...rawData.holdings.map((holding) => holding.symbol),
      ].filter(Boolean))];
      if (uniqueSymbols.length === 0) {
        setCurrentPrices({});
        setQuoteDetails({});
        setIsUpdatingPrice(false);
        setQuoteError('');
        return;
      }

      setIsUpdatingPrice(true);
      try {
        const apiSymbols = uniqueSymbols.map(symbol => getApiSymbol(symbol, marketKey));
        const symbolLookup = new Map(apiSymbols.map((apiSymbol, index) => [apiSymbol, uniqueSymbols[index]]));
        const response = await fetch(`${BACKEND_API_BASE_URL}/market/quote?symbols=${encodeURIComponent(apiSymbols.join(','))}`, { headers: { ...getAuthHeaders() } });
        if (!response.ok) {
          throw new Error(`API HTTP Error: ${response.status}`);
        }
        const jsonData = await response.json();
        const livePrices = {};
        const liveQuotes = {};

        if (jsonData && Array.isArray(jsonData.data)) {
          jsonData.data.forEach(item => {
            const rawSymbol = symbolLookup.get(item.symbol) || symbolLookup.get(normalizeCnSymbol(item.symbol)) || item.symbol;
            if (rawSymbol && item.regularMarketPrice) {
              const pricing = resolveQuotePricing(item, currentSession);
              livePrices[rawSymbol] = hasValue(pricing.price) ? pricing.price : item.regularMarketPrice;
              liveQuotes[rawSymbol] = item;
            }
          });
        }

        if (Object.keys(livePrices).length > 0) {
          setCurrentPrices(livePrices);
          setQuoteDetails(liveQuotes);
          setIsUsingMockData(false);
          setQuoteError('');
        } else {
          throw new Error("未获取到有效的行情数据");
        }
      } catch (error) {
        console.error("通过 API 获取实时股价失败:", error);
        setIsUsingMockData(false);
        setQuoteError('实时行情暂不可用，当前展示后端持仓快照价格；若后端也不可用，则仅显示本地数据。');
      } finally {
        setIsUpdatingPrice(false);
      }
    };

    fetchPrices();
    const intervalId = setInterval(fetchPrices, 30000); // 30秒刷新一次
    return () => clearInterval(intervalId);
  }, [rawData, currentSession, marketKey]);

  useEffect(() => {
    if (!isDashboardMode) {
      return undefined;
    }

    let isMounted = true;

    const fetchDashboardQuotes = async () => {
      setIsDashboardLoading(true);

      try {
        const marketEntries = await Promise.all(Object.values(marketConfigs).map(async (market) => {
          const normalized = backendDatasetsByMarket[market.key]?.rawData
            || normalizePortfolioData(emptyPortfolioData, market.portfolioName);
          const uniqueSymbols = [...new Set([
            ...normalized.trades.map((trade) => trade.symbol),
            ...normalized.holdings.map((holding) => holding.symbol),
          ].filter(Boolean))];
          if (uniqueSymbols.length === 0) {
            return [market.key, { prices: {}, quotes: {} }];
          }

          const apiSymbols = uniqueSymbols.map((symbol) => getApiSymbol(symbol, market.key));
          const symbolLookup = new Map(apiSymbols.map((apiSymbol, index) => [apiSymbol, uniqueSymbols[index]]));
          const response = await fetch(`${BACKEND_API_BASE_URL}/market/quote?symbols=${encodeURIComponent(apiSymbols.join(','))}`, { headers: { ...getAuthHeaders() } });
          if (!response.ok) {
            throw new Error(`Dashboard quote HTTP error: ${response.status}`);
          }

          const payload = await response.json();
          const prices = {};
          const quotes = {};
          const session = market.key === 'cn' ? getCnMarketSession() : getChinaMarketSession();

          if (Array.isArray(payload?.data)) {
            payload.data.forEach((item) => {
              const rawSymbol = symbolLookup.get(item.symbol) || symbolLookup.get(normalizeCnSymbol(item.symbol)) || item.symbol;
              const pricing = resolveQuotePricing(item, session);
              if (rawSymbol && hasValue(pricing.price)) {
                prices[rawSymbol] = pricing.price;
                quotes[rawSymbol] = item;
              }
            });
          }

          return [market.key, { prices, quotes }];
        }));

        if (!isMounted) {
          return;
        }

        setDashboardPricesByMarket(Object.fromEntries(marketEntries.map(([key, value]) => [key, value.prices])));
        setDashboardQuotesByMarket(Object.fromEntries(marketEntries.map(([key, value]) => [key, value.quotes])));
        setDashboardQuoteError('');
      } catch (error) {
        console.error('获取 dashboard 行情失败:', error);
        if (isMounted) {
          setDashboardPricesByMarket(createMarketMap(() => ({})));
          setDashboardQuotesByMarket(createMarketMap(() => ({})));
          setDashboardQuoteError('实时行情暂不可用，Dashboard 当前只展示后端已计算出的快照与持仓结果。');
        }
      } finally {
        if (isMounted) {
          setIsDashboardLoading(false);
        }
      }
    };

    fetchDashboardQuotes();
    const timer = setInterval(fetchDashboardQuotes, 30000);

    return () => {
      isMounted = false;
      clearInterval(timer);
    };
  }, [isDashboardMode, backendDatasetsByMarket]);

  useEffect(() => {
    if (!isDashboardMode) {
      return undefined;
    }

    let isMounted = true;

    const fetchDashboardHistoryYears = async () => {
      try {
        const response = await fetch(`${BACKEND_API_BASE_URL}/dashboard/history/years`);
        if (!response.ok) {
          throw new Error(`Dashboard history years HTTP error: ${response.status}`);
        }

        const payload = await response.json();
        const years = Array.isArray(payload?.years)
          ? payload.years.map((item) => Number(item)).filter((item) => Number.isFinite(item)).sort((a, b) => b - a)
          : [];

        if (isMounted) {
          setDashboardHistoryYears(years);
          if (years.length > 0 && !years.includes(dashboardHistoryYear)) {
            setDashboardHistoryYear(years[0]);
          }
        }
      } catch (error) {
        if (isMounted) {
          setDashboardHistoryYears([]);
        }
      }
    };

    const fetchDashboardHistory = async () => {
      try {
        const params = new URLSearchParams({ range: dashboardHistoryRange });
        if (dashboardHistoryRange === '1y') {
          params.set('year', String(dashboardHistoryYear));
        }

        const response = await fetch(`${BACKEND_API_BASE_URL}/dashboard/history?${params.toString()}`);
        if (!response.ok) {
          throw new Error(`Dashboard history HTTP error: ${response.status}`);
        }

        const payload = await response.json();
        const series = Array.isArray(payload?.series) ? payload.series.map((item) => ({
          marketKey: item.marketKey,
          currency: item.currency,
          granularity: item.granularity,
          points: Array.isArray(item.points) ? item.points.map((point) => ({
            timestamp: point.snapshotAt || point.snapshotDate,
            date: formatDashboardHistoryLabel(point.snapshotAt || point.snapshotDate, dashboardHistoryRange),
            totalAssets: Number(point.totalAssets || 0),
            totalInvested: Number(point.totalInvested || 0),
            totalPnl: Number(point.totalPnl || 0),
            totalPnlRate: Number(point.totalPnlRate || 0),
            todayPnl: Number(point.todayPnl || 0),
            sessionLabel: point.sessionLabel || '',
          })) : [],
        })) : [];

        if (isMounted) {
          setDashboardHistorySeries(series);
          setDashboardHistoryError('');
        }
      } catch (error) {
        if (isMounted) {
          setDashboardHistorySeries([]);
          setDashboardHistoryError('后端资产快照接口暂不可用，启动 Spring Boot 服务并生成每日快照后，这里会显示资产变动曲线。');
        }
      }
    };

    fetchDashboardHistoryYears();
    fetchDashboardHistory();
    return () => {
      isMounted = false;
    };
  }, [isDashboardMode, dashboardHistoryRange, dashboardHistoryYear]);

  useEffect(() => {
    if (!isDashboardMode) {
      return undefined;
    }

    let isMounted = true;

    const fetchDashboardNews = async () => {
      try {
        const response = await fetch(`${BACKEND_API_BASE_URL}/dashboard/news?num=6`);
        if (!response.ok) {
          throw new Error(`Dashboard news HTTP error: ${response.status}`);
        }

        const payload = await response.json();
        const items = Array.isArray(payload?.items)
          ? payload.items.map((item, index) => ({
              id: item.url || item.mobileUrl || `${item.timestamp || ''}-${index}`,
              title: item.title || '',
              intro: item.intro || '',
              mediaName: item.mediaName || '新浪财经',
              url: item.url || item.mobileUrl || '',
              timeText: formatNewsTime(item.publishedAt || (item.timestamp ? new Date(item.timestamp * 1000).toISOString() : '')),
            }))
          : [];

        if (isMounted) {
          setDashboardNewsItems(items);
          setDashboardNewsError(items.length > 0 ? '' : '新闻接口当前没有返回内容。');
        }
      } catch (error) {
        console.error('获取 dashboard 快讯失败:', error);
        if (isMounted) {
          setDashboardNewsItems([]);
          setDashboardNewsError('新闻数据暂不可用，请稍后重试。');
        }
      }
    };

    fetchDashboardNews();
    const timer = setInterval(fetchDashboardNews, 60000);
    return () => {
      isMounted = false;
      clearInterval(timer);
    };
  }, [isDashboardMode]);

  useEffect(() => {
    if (!isDashboardMode) {
      return undefined;
    }

    let isMounted = true;
    const controller = new AbortController();

    const fetchDashboardBenchmarks = async () => {
      const request = getDashboardBenchmarkRequest(dashboardHistoryRange);

      try {
        const marketEntries = await Promise.all(Object.entries(dashboardBenchmarkConfigs).map(async ([market, configs]) => {
          const benchmarks = await Promise.all(configs
            .filter((item) => item.symbol)
            .map(async (item) => {
              const response = await fetch(
                `${BACKEND_API_BASE_URL}/market/chart?symbol=${encodeURIComponent(item.symbol)}&range=${encodeURIComponent(request.range)}&interval=${encodeURIComponent(request.interval)}`,
                { signal: controller.signal, headers: { ...getAuthHeaders() } }
              );
              if (!response.ok) {
                throw new Error(`Benchmark chart HTTP error: ${response.status}`);
              }

              const payload = await response.json();
              return {
                key: item.key,
                label: item.label,
                color: item.color,
                points: normalizeDashboardBenchmarkSeries(payload, dashboardHistoryRange, dashboardHistoryYear, market),
              };
            }));

          return [market, benchmarks];
        }));

        if (isMounted) {
          setDashboardBenchmarkSeriesByMarket(Object.fromEntries(marketEntries));
        }
      } catch (error) {
        if (error.name === 'AbortError' || !isMounted) {
          return;
        }
        console.error('获取 dashboard benchmark 数据失败:', error);
        setDashboardBenchmarkSeriesByMarket(createMarketMap(() => []));
      }
    };

    fetchDashboardBenchmarks();

    return () => {
      isMounted = false;
      controller.abort();
    };
  }, [isDashboardMode, dashboardHistoryRange, dashboardHistoryYear]);

  useEffect(() => {
    if (!selectedSymbol) {
      return;
    }

    setSelectedTimeframe('1D');
  }, [selectedSymbol]);

  useEffect(() => {
    if (chartView === 'line' || !selectedSymbol) {
      return;
    }

    const controller = new AbortController();

    const fetchKlineData = async () => {
      setIsKlineLoading(true);
      setKlineError('');

      try {
        const apiSymbol = getApiSymbol(selectedSymbol, marketKey);
        const targetUrl = `${BACKEND_API_BASE_URL}/market/chart?symbol=${encodeURIComponent(apiSymbol)}&range=${encodeURIComponent(activeTimeframe.range)}&interval=${encodeURIComponent(activeTimeframe.interval)}`;
        const response = await fetch(targetUrl, { signal: controller.signal, headers: { ...getAuthHeaders() } });
        if (!response.ok) {
          throw new Error(`Kline HTTP Error: ${response.status}`);
        }

        const payload = await response.json();
        const normalized = normalizeKlineData(payload, activeTimeframe.interval);

        if (normalized.length === 0) {
          throw new Error('未获取到有效的 K 线数据');
        }

        setKlineData(normalized);
        setKlineError('');
      } catch (error) {
        if (error.name === 'AbortError') {
          return;
        }

        console.error('获取 K 线数据失败:', error);
        setKlineData([]);
        setKlineError('K线数据加载失败');
      } finally {
        setIsKlineLoading(false);
      }
    };

    fetchKlineData();

    return () => controller.abort();
  }, [chartView, selectedSymbol, activeTimeframe.range, activeTimeframe.interval, marketKey]);

  // 监听窗口宽度变化，检测手机端
  useEffect(() => {
    const updateMobile = () => setIsMobile(window.innerWidth < 768);
    updateMobile();
    window.addEventListener('resize', updateMobile);
    return () => window.removeEventListener('resize', updateMobile);
  }, []);

  useEffect(() => {
    if (chartView !== 'candles' || !isLightweightChartsReady || !chartContainerRef.current || lightweightChartRef.current) {
      return;
    }

    const { createChart, CrosshairMode, LineStyle } = window.LightweightCharts;
    const chart = createChart(chartContainerRef.current, {
      width: chartContainerRef.current.clientWidth,
      height: chartContainerRef.current.clientHeight,
      layout: {
        background: { type: 'solid', color: isDarkTheme ? '#0B0E14' : '#ffffff' },
        textColor: isDarkTheme ? '#9ca3af' : '#64748b',
      },
      localization: {
        timeFormatter: formatChartTimestamp,
      },
      grid: {
        vertLines: { color: isDarkTheme ? 'rgba(43, 49, 57, 0.5)' : 'rgba(226, 232, 240, 0.9)' },
        horzLines: { color: isDarkTheme ? 'rgba(43, 49, 57, 0.5)' : 'rgba(226, 232, 240, 0.9)' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
      },
      rightPriceScale: {
        borderColor: isDarkTheme ? '#2b3139' : '#e2e8f0',
      },
      timeScale: {
        borderColor: isDarkTheme ? '#2b3139' : '#e2e8f0',
        timeVisible: isIntradayInterval(activeTimeframe.interval),
        secondsVisible: false,
      },
    });

    const candleSeries = chart.addCandlestickSeries({
      upColor: '#2ebd85',
      downColor: '#e0294a',
      borderDownColor: '#e0294a',
      borderUpColor: '#2ebd85',
      wickDownColor: '#e0294a',
      wickUpColor: '#2ebd85',
      priceLineVisible: false,
      lastValueVisible: false,
    });

    const avgCostSeries = chart.addLineSeries({
      color: '#3b82f6',
      lineWidth: 2,
      lineStyle: LineStyle.Dashed,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    chart.timeScale().applyOptions({
      rightOffset: 12,
      barSpacing: activeTimeframe.key === '1D' ? 6 : 10,
      minBarSpacing: 4,
    });

    const resizeObserver = new ResizeObserver(() => {
      chart.applyOptions({
        width: Math.max(chartContainerRef.current?.clientWidth || 0, 320),
        height: Math.max(chartContainerRef.current?.clientHeight || 0, 260),
      });
    });

    resizeObserver.observe(chartContainerRef.current);

    lightweightChartRef.current = chart;
    candleSeriesRef.current = candleSeries;
    avgCostSeriesRef.current = avgCostSeries;

    return () => {
      resizeObserver.disconnect();
      chart.remove();
      lightweightChartRef.current = null;
      candleSeriesRef.current = null;
      avgCostSeriesRef.current = null;
      lightweightPriceLinesRef.current = {};
    };
  }, [isLightweightChartsReady, chartView, isDarkTheme, activeTimeframe.interval, activeTimeframe.key]);

  useEffect(() => {
    if (!lightweightChartRef.current) {
      return;
    }

    lightweightChartRef.current.applyOptions({
      layout: {
        background: { type: 'solid', color: isDarkTheme ? '#0B0E14' : '#ffffff' },
        textColor: isDarkTheme ? '#9ca3af' : '#64748b',
      },
      grid: {
        vertLines: { color: isDarkTheme ? 'rgba(43, 49, 57, 0.5)' : 'rgba(226, 232, 240, 0.9)' },
        horzLines: { color: isDarkTheme ? 'rgba(43, 49, 57, 0.5)' : 'rgba(226, 232, 240, 0.9)' },
      },
      rightPriceScale: {
        borderColor: isDarkTheme ? '#2b3139' : '#e2e8f0',
      },
      timeScale: {
        borderColor: isDarkTheme ? '#2b3139' : '#e2e8f0',
        timeVisible: isIntradayInterval(activeTimeframe.interval),
        secondsVisible: false,
        rightOffset: 12,
        barSpacing: activeTimeframe.key === '1D' ? 6 : 10,
        minBarSpacing: 4,
      },
    });
  }, [isDarkTheme, activeTimeframe.interval, activeTimeframe.key]);

  // 处理和聚合数据
  const currentBackendDataset = backendDatasetsByMarket[marketKey]?.dataset || null;

  const { summary, portfolioItems, symbolStats } = useMemo(() => (
    computeBackendPortfolioMetrics(currentBackendDataset, rawData, currentPrices, quoteDetails, marketKey, currentSession)
  ), [currentBackendDataset, rawData, currentPrices, quoteDetails, marketKey, currentSession]);

  useEffect(() => {
    if (portfolioItems.length === 0) {
      setSelectedGroupKey('');
      return;
    }

    const availableGroupKeys = portfolioItems.map((item) => getHoldingGroupKey(item)).filter(Boolean);
    const firstGroupKey = availableGroupKeys[0] || '';

    if (!selectedGroupKey) {
      if (firstGroupKey) {
        setSelectedGroupKey(firstGroupKey);
      }
      return;
    }

    if (!availableGroupKeys.includes(selectedGroupKey) && firstGroupKey) {
      setSelectedGroupKey(firstGroupKey);
    }
  }, [portfolioItems, selectedGroupKey]);

  useEffect(() => {
    if (!selectedGroupKey || isTsellMode) {
      setSelectedStockBackendDetail(null);
      return undefined;
    }

    const controller = new AbortController();
    setSelectedStockBackendDetail(null);

    (async () => {
      try {
        const brokerParam = selectedBrokerId ? `?broker=${selectedBrokerId}` : '';
        const response = await fetch(`${BACKEND_API_BASE_URL}/portfolio/${marketKey}/stocks/${encodeURIComponent(selectedSymbol)}${brokerParam}`, {
          signal: controller.signal,
          headers: { ...getAuthHeaders() },
        });
        if (!response.ok) {
          throw new Error(`Selected stock detail HTTP error: ${response.status}`);
        }
        const payload = await response.json();
        const security = payload?.security || {};
        const normalizedTrades = (Array.isArray(payload?.trades) ? payload.trades : []).map((trade) => (
          normalizeBackendTradeRecord(trade, security, payload?.symbol || selectedSymbol)
        ));
        setSelectedStockBackendDetail({
          marketKey,
          symbol: String(payload?.symbol || selectedSymbol).trim(),
          brokerId: selectedBrokerId,
          holding: payload?.holding || null,
          trades: normalizedTrades,
        });
      } catch (error) {
        if (error.name !== 'AbortError') {
          setSelectedStockBackendDetail(null);
        }
      }
    })();

    return () => controller.abort();
  }, [selectedGroupKey, selectedSymbol, selectedBrokerId, marketKey, isTsellMode]);

  const dashboardPortfolios = useMemo(() => {
    return Object.values(marketConfigs).map((market) => {
      const normalized = backendDatasetsByMarket[market.key]?.rawData
        || normalizePortfolioData(emptyPortfolioData, market.portfolioName);
      const dataset = backendDatasetsByMarket[market.key]?.dataset || null;
      const session = market.key === 'cn' ? getCnMarketSession() : getChinaMarketSession();
      const metrics = computeBackendPortfolioMetrics(
        dataset,
        normalized,
        dashboardPricesByMarket[market.key] || {},
        dashboardQuotesByMarket[market.key] || {},
        market.key,
        session
      );

      return {
        market,
        rawData: normalized,
        session,
        ...metrics,
      };
    });
  }, [dashboardPricesByMarket, dashboardQuotesByMarket, backendDatasetsByMarket]);

  const dashboardAggregate = useMemo(() => {
    const allItems = dashboardPortfolios.flatMap((portfolio) => portfolio.portfolioItems.map((item) => ({
      ...item,
      marketKey: portfolio.market.key,
      currency: portfolio.market.currency,
      quote: dashboardQuotesByMarket[portfolio.market.key]?.[item.symbol],
    })));

    const byMarket = Object.fromEntries(dashboardPortfolios.map((portfolio) => [portfolio.market.key, portfolio]));
    const gainers = [...allItems]
      .filter((item) => hasValue(item.quote?.regularMarketChangePercent))
      .sort((a, b) => (b.quote?.regularMarketChangePercent || 0) - (a.quote?.regularMarketChangePercent || 0))
      .slice(0, 4);
    const losers = [...allItems]
      .filter((item) => hasValue(item.quote?.regularMarketChangePercent))
      .sort((a, b) => (a.quote?.regularMarketChangePercent || 0) - (b.quote?.regularMarketChangePercent || 0))
      .slice(0, 4);
    const activeItems = allItems.filter((item) => Number(item.totalQuantity || 0) > 0);
    const topPositions = [...allItems].sort((a, b) => b.totalCost - a.totalCost);
    const panoramaPositions = [...activeItems].sort((a, b) => b.pnlPercent - a.pnlPercent);
    const totalHoldings = allItems.length;
    const totalTrades = dashboardPortfolios.reduce((sum, portfolio) => sum + portfolio.summary.tradeCount, 0);

    return {
      byMarket,
      allItems,
      gainers,
      losers,
      topPositions,
      panoramaPositions,
      totalHoldings,
      totalTrades,
      totalTodayPnlByMarket: Object.fromEntries(dashboardPortfolios.map((portfolio) => [portfolio.market.key, portfolio.summary.totalTodayPnl])),
      missingData: {
        fxRate: '需要 USD/CNY 汇率接口，才能把 A股和美股统一汇总成单一币种总资产/总盈亏。',
        historicalNav: '后端已经支持从现在开始按日落库资产快照；如果要补齐后端上线前的历史资产曲线，还需要每只持仓的日线收盘价接口，或直接提供历史资产快照数据。',
        sectorExposure: '需要每只股票/ETF 的行业、主题、资产类别标签，才能做真实的板块分布和敞口分析。',
      },
    };
  }, [dashboardPortfolios, dashboardQuotesByMarket]);

  const dashboardHistorySeriesByMarket = useMemo(() => {
    const grouped = createMarketMap(() => []);
    dashboardHistorySeries.forEach((series) => {
      let points = (series.points || []).map((point) => ({
        ...point,
        sortValue: Number(new Date(point.timestamp).getTime()) || 0,
      }));

      if (series.marketKey === 'cn' && dashboardHistoryRange !== '1y') {
        points = points.filter((point) => isCnTradingTimestamp(point.timestamp));
      }

      if (series.marketKey === 'us' && dashboardHistoryRange !== '1y') {
        points = points.filter((point) => point.sessionLabel !== '夜盘' && isUsVisibleTradingTimestamp(point.timestamp));
      }

      grouped[series.marketKey] = points;
    });
    return grouped;
  }, [dashboardHistoryRange, dashboardHistorySeries]);

  const dashboardAssetHistoryByMarket = useMemo(() => (
    Object.fromEntries(Object.entries(dashboardHistorySeriesByMarket).map(([market, points]) => [
      market,
      points.map((point) => ({
        timestamp: point.timestamp,
        sortValue: point.sortValue,
        date: point.date,
        sessionLabel: point.sessionLabel,
        value: point.totalAssets,
      })),
    ]))
  ), [dashboardHistorySeriesByMarket]);

  const dashboardPnlHistoryByMarket = useMemo(() => (
    Object.fromEntries(Object.entries(dashboardHistorySeriesByMarket).map(([market, points]) => [
      market,
      points.map((point) => ({
        timestamp: point.timestamp,
        sortValue: point.sortValue,
        date: point.date,
        sessionLabel: point.sessionLabel,
        value: point.totalPnl,
      })),
    ]))
  ), [dashboardHistorySeriesByMarket]);

  const dashboardReturnHistoryByMarket = useMemo(() => (
    Object.fromEntries(Object.keys(marketConfigs).map((market) => {
      const rows = new Map();
      (dashboardHistorySeriesByMarket[market] || []).forEach((point) => {
        const key = market === 'us' && dashboardHistoryRange !== '1y' ? point.timestamp : point.date;
        if (!rows.has(key)) {
          rows.set(key, {
            timestamp: point.timestamp,
            sortValue: point.sortValue,
            date: point.date,
            sessionLabel: point.sessionLabel,
          });
        }
        rows.get(key).portfolioRate = point.totalPnlRate;
      });

      (dashboardBenchmarkSeriesByMarket[market] || []).forEach((benchmark) => {
        (benchmark.points || []).forEach((point) => {
          const key = market === 'us' && dashboardHistoryRange !== '1y' ? point.timestamp : point.date;
          if (!rows.has(key)) {
            rows.set(key, {
              timestamp: point.timestamp,
              sortValue: point.sortValue,
              date: point.date,
              sessionLabel: '',
            });
          }
          rows.get(key)[benchmark.key] = point.returnRate;
        });
      });

      return [
        market,
        [...rows.values()].sort((a, b) => a.sortValue - b.sortValue || String(a.timestamp).localeCompare(String(b.timestamp))),
      ];
    }))
  ), [dashboardBenchmarkSeriesByMarket, dashboardHistoryRange, dashboardHistorySeriesByMarket]);

  const dashboardAssetDomains = useMemo(() => (
    createMarketMap((market) => calculateChartDomain(dashboardAssetHistoryByMarket[market.key], ['value'], { padRatio: 0.08, minPad: 1 }))
  ), [dashboardAssetHistoryByMarket]);

  const dashboardPnlDomains = useMemo(() => (
    createMarketMap((market) => calculateChartDomain(dashboardPnlHistoryByMarket[market.key], ['value'], { padRatio: 0.1, minPad: 1 }))
  ), [dashboardPnlHistoryByMarket]);

  const dashboardReturnDomains = useMemo(() => (
    createMarketMap((market) => {
      const benchmarkKeys = (dashboardBenchmarkConfigs[market.key] || []).map((item) => item.key);
      return calculateChartDomain(dashboardReturnHistoryByMarket[market.key], benchmarkKeys, { padRatio: 0.12, minPad: 0.2 });
    })
  ), [dashboardReturnHistoryByMarket]);
  const dashboardPanoramaPositions = useMemo(
    () => dashboardAggregate.panoramaPositions.filter((item) => item.marketKey === dashboardPanoramaMarket),
    [dashboardAggregate.panoramaPositions, dashboardPanoramaMarket]
  );

  const dashboardAvailableYears = useMemo(() => {
    if (dashboardHistoryYears.length > 0) {
      return dashboardHistoryYears;
    }
    return [new Date().getFullYear()];
  }, [dashboardHistoryYears]);

  const renderDashboardHistoryControls = () => (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <div className="inline-flex rounded-full border border-[#232530] bg-[#181922] p-1">
        {dashboardHistoryRanges.map((item) => (
          <button
            key={item.key}
            type="button"
            onClick={() => setDashboardHistoryRange(item.key)}
            className={`rounded-full px-3 py-1.5 text-xs font-medium transition ${
              dashboardHistoryRange === item.key
                ? 'bg-white text-black'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>
      {dashboardHistoryRange === '1y' && (
        <select
          value={dashboardHistoryYear}
          onChange={(event) => setDashboardHistoryYear(Number(event.target.value))}
          className="rounded-full border border-[#232530] bg-[#181922] px-4 py-2 text-xs text-gray-200 focus:outline-none focus:ring-1 focus:ring-purple-500"
        >
          {dashboardAvailableYears.map((year) => (
            <option key={year} value={year}>
              {year} 年
            </option>
          ))}
        </select>
      )}
    </div>
  );

  // 持仓筛选状态：'all' | 'holding' | 'closed'
  const [holdingFilter, setHoldingFilter] = useState('holding');

  // 过滤左侧列表
  const filteredItems = useMemo(() => {
    const keyword = searchQuery.toLowerCase();
    let items = portfolioItems.filter(item =>
      item.symbol.toLowerCase().includes(keyword) ||
      item.name.toLowerCase().includes(keyword) ||
      String(item.shortName || '').toLowerCase().includes(keyword)
    );

    // 根据持仓状态筛选
    if (holdingFilter === 'holding') {
      items = items.filter(item => item.totalQuantity > 0);
    } else if (holdingFilter === 'closed') {
      items = items.filter(item => item.totalQuantity === 0);
    } else if (holdingFilter === 'todayTrades') {
      const today = getTodayBeijingDate();
      items = items.filter(item =>
        item.trades.some(trade => (trade.date || trade.tradeDate) === today)
      );
    }

    return [...items].sort((a, b) => {
      if (pnlSortOrder === 'totalDesc') {
        return b.pnlAmount - a.pnlAmount;
      }
      if (pnlSortOrder === 'totalAsc') {
        return a.pnlAmount - b.pnlAmount;
      }
      if (pnlSortOrder === 'todayDesc') {
        return b.todayPnl - a.todayPnl;
      }
      return a.todayPnl - b.todayPnl;
    });
  }, [portfolioItems, searchQuery, pnlSortOrder, holdingFilter]);

  // 当前选中股票的数据（按 groupKey 查找）
  const selectedItem = useMemo(() => {
    if (!selectedGroupKey) return null;
    return portfolioItems.find((item) => getHoldingGroupKey(item) === selectedGroupKey) || null;
  }, [portfolioItems, selectedGroupKey]);

  const selectedData = selectedItem;
  const resolvedSelectedData = useMemo(() => {
    if (!selectedData) {
      return null;
    }
    if (
      !selectedStockBackendDetail ||
      selectedStockBackendDetail.marketKey !== marketKey ||
      selectedStockBackendDetail.symbol !== selectedSymbol ||
      Number(selectedStockBackendDetail.brokerId || 0) !== Number(selectedBrokerId || 0)
    ) {
      return selectedData;
    }

    return {
      ...selectedData,
      trades: selectedStockBackendDetail.trades,
      totalQuantity: Number(selectedStockBackendDetail.holding?.shares ?? selectedData.totalQuantity),
      totalCost: Number(selectedStockBackendDetail.holding?.totalCost ?? selectedData.totalCost),
      totalDilutedCost: toNumberOrNull(selectedStockBackendDetail.holding?.totalDilutedCost) ?? toNumberOrNull(selectedData.totalDilutedCost),
      marketValue: Number(selectedStockBackendDetail.holding?.marketValue ?? selectedData.marketValue),
      currentPrice: Number(selectedStockBackendDetail.holding?.currentPrice ?? selectedData.currentPrice),
      dilutedAvgCost: toNumberOrNull(selectedStockBackendDetail.holding?.dilutedAvgCost) ?? toNumberOrNull(selectedData.dilutedAvgCost),
      todayPnl: Number(selectedStockBackendDetail.holding?.todayPnl ?? selectedData.todayPnl),
      pnlAmount: Number(selectedStockBackendDetail.holding?.unrealizedPnl ?? selectedData.pnlAmount),
      dilutedPnlAmount: toNumberOrNull(selectedStockBackendDetail.holding?.dilutedUnrealizedPnl) ?? toNumberOrNull(selectedData.dilutedPnlAmount),
      realizedPnL: Number(selectedStockBackendDetail.holding?.realizedPnl ?? selectedData.realizedPnL),
      pnlPercent: Number(selectedStockBackendDetail.holding?.pnlPercent ?? selectedData.pnlPercent),
      dilutedPnlPercent: toNumberOrNull(selectedStockBackendDetail.holding?.dilutedPnlPercent) ?? toNumberOrNull(selectedData.dilutedPnlPercent),
    };
  }, [selectedData, selectedStockBackendDetail, marketKey, selectedSymbol, selectedBrokerId]);
  const selectedQuote = selectedSymbol ? quoteDetails[selectedSymbol] : null;
  const selectedPricing = resolveQuotePricing(selectedQuote, currentSession);
  const currentTrades = useMemo(() => {
    if (!resolvedSelectedData) {
      return [];
    }

    let runningQuantity = 0;
    const ascendingTrades = [...resolvedSelectedData.trades].map((trade) => {
      const quantity = Number(trade.quantity || 0);

      if (trade.action === 'buy' || trade.action === 'bonus') {
        runningQuantity += quantity;
      } else if (trade.action === 'sell') {
        runningQuantity -= quantity;
      }

      return {
        ...trade,
        holdingAfterTrade: runningQuantity,
      };
    });

    return ascendingTrades.reverse();
  }, [resolvedSelectedData]);
  const totalTradePages = Math.max(1, Math.ceil(currentTrades.length / tradePageSize));
  const safeTradePage = Math.min(tradePage, totalTradePages);
  const pagedTrades = currentTrades.slice((safeTradePage - 1) * tradePageSize, safeTradePage * tradePageSize);
  const currentDealTrades = currentTrades.filter(trade => ['buy', 'sell'].includes(trade.action));
  const manageDataset = backendDatasetsByMarket[marketKey]?.dataset || null;
  const manageSecurities = useMemo(() => manageDataset?.securities || [], [manageDataset]);
  const manageTradeSymbolSuggestions = useMemo(() => {
    const query = (manageTradeForm.symbol || '').trim().toUpperCase();
    const items = [...manageSecurities].filter((security) => {
      const symbol = String(security.symbol || '').toUpperCase();
      const shortName = String(security.shortName || '').toUpperCase();
      const name = String(security.name || '').toUpperCase();
      const englishName = String(security.englishName || '').toUpperCase();

      if (!query) {
        return true;
      }

      return (
        symbol.includes(query)
        || shortName.includes(query)
        || name.includes(query)
        || englishName.includes(query)
      );
    });

    return items.slice(0, 12);
  }, [manageSecurities, manageTradeForm.symbol]);
  const manageTrades = useMemo(() => (
    [...(manageDataset?.trades || [])].sort((a, b) => new Date(`${b.date}T${b.time}`) - new Date(`${a.date}T${a.time}`))
  ), [manageDataset]);
  const brokerNameById = useMemo(() => (
    Object.fromEntries((brokerList || []).map((broker) => [String(broker.id), broker.brokerName || broker.accountName || `券商#${broker.id}`]))
  ), [brokerList]);
  const tsellAvailableSymbols = useMemo(() => {
    return portfolioItems
      .filter((item) => Number(item.totalQuantity || 0) > 0 && item.brokerId != null)
      .map((item) => ({
        watchKey: getTsellWatchKey(item.symbol, item.brokerId),
        symbol: String(item.symbol || '').trim().toUpperCase(),
        brokerId: item.brokerId,
        brokerName: brokerNameById[String(item.brokerId)] || `券商 #${item.brokerId}`,
        name: item.name || item.shortName || item.symbol,
        shortName: item.shortName || item.name || item.symbol,
        englishName: item.englishName || item.name || item.symbol,
        currentPrice: item.currentPrice,
        totalQuantity: item.totalQuantity,
      }))
      .sort((a, b) => Number(b.totalQuantity || 0) - Number(a.totalQuantity || 0));
  }, [brokerNameById, portfolioItems]);
  const tsellWatchItems = useMemo(() => (
    Array.isArray(tsellWorkspacesByMarket[marketKey]?.watchlist)
      ? tsellWorkspacesByMarket[marketKey].watchlist.map((item) => ({
          ...item,
          symbol: String(item?.symbol || '').trim().toUpperCase(),
          watchKey: getTsellWatchKey(item?.symbol, item?.brokerId),
          brokerName: brokerNameById[String(item?.brokerId)] || `券商 #${item?.brokerId}`,
        }))
      : []
  ), [brokerNameById, marketKey, tsellWorkspacesByMarket]);
  const tsellManagedWatchKeys = useMemo(() => (
    tsellWatchItems.map((item) => item.watchKey).filter(Boolean)
  ), [tsellWatchItems]);
  const tsellManagedWatchKeySet = useMemo(
    () => new Set(tsellManagedWatchKeys),
    [tsellManagedWatchKeys]
  );
  const tsellSymbolSuggestions = useMemo(() => {
    const query = String(tsellSymbolInput || '').trim().toUpperCase();
    return tsellAvailableSymbols
      .filter((item) => !tsellManagedWatchKeySet.has(item.watchKey))
      .filter((item) => {
        if (!query) {
          return true;
        }
        return (
          item.symbol.toUpperCase().includes(query)
          || String(item.name || '').toUpperCase().includes(query)
          || String(item.shortName || '').toUpperCase().includes(query)
          || String(item.englishName || '').toUpperCase().includes(query)
          || String(item.brokerName || '').toUpperCase().includes(query)
        );
      })
      .slice(0, 12);
  }, [tsellAvailableSymbols, tsellManagedWatchKeySet, tsellSymbolInput]);
  const tsellExactCandidate = useMemo(() => {
    const query = String(tsellSymbolInput || '').trim().toUpperCase();
    if (!query) {
      return null;
    }
    return tsellSymbolSuggestions.find((item) => (
      item.symbol === query
      || `${item.symbol} ${item.brokerName}`.toUpperCase() === query
      || String(item.shortName || '').toUpperCase() === query
      || String(item.name || '').toUpperCase() === query
    )) || (tsellSymbolSuggestions.length === 1 ? tsellSymbolSuggestions[0] : null);
  }, [tsellSymbolInput, tsellSymbolSuggestions]);
  const tsellMetricsByWatchKey = useMemo(() => (
    Object.fromEntries(tsellWatchItems.map((item) => {
      const detail = tsellDetailsByMarket[marketKey]?.[item.watchKey];
      const currentPrice = currentPrices[item.symbol] || symbolStats[item.symbol]?.currentPrice || symbolStats[item.symbol]?.avgCost || 0;
      return [item.watchKey, detail ? normalizeTsellBackendDetail(detail, currentPrice, marketKey) : null];
    }))
  ), [currentPrices, marketKey, symbolStats, tsellDetailsByMarket, tsellWatchItems]);
  const tsellPortfolioItems = useMemo(() => {
    return tsellWatchItems.map((item) => {
      const symbol = String(item?.symbol || '').trim().toUpperCase();
      const detail = tsellMetricsByWatchKey[item.watchKey];
      if (detail) {
        return {
          ...detail,
          watchKey: item.watchKey,
          brokerId: item?.brokerId,
          brokerName: item?.brokerName,
          shortName: item?.shortName || item?.name || detail.shortName,
          name: item?.name || item?.shortName || detail.name,
        };
      }
      return {
        watchKey: item.watchKey,
        symbol,
        shortName: item?.shortName || item?.name || symbol,
        name: item?.name || item?.shortName || symbol,
        englishName: item?.englishName || item?.name || symbol,
        brokerId: item?.brokerId,
        brokerName: item?.brokerName,
        currentPrice: currentPrices[symbol] || symbolStats[symbol]?.currentPrice || symbolStats[symbol]?.avgCost || 0,
        realizedTpnl: null,
        unrealizedTpnl: null,
        totalTpnl: null,
        totalQuantity: null,
        lowestCost: 0,
        highestCost: 0,
        warnings: [],
        chartData: [],
        allLots: [],
        openLots: [],
        matches: [],
        rawDetail: null,
        isDetailPending: true,
      };
    }).sort((a, b) => (Number(b.totalTpnl ?? Number.NEGATIVE_INFINITY) - Number(a.totalTpnl ?? Number.NEGATIVE_INFINITY)));
  }, [currentPrices, symbolStats, tsellMetricsByWatchKey, tsellWatchItems]);
  const tsellSelectedData = tsellSelectedWatchKey ? tsellMetricsByWatchKey[tsellSelectedWatchKey] : null;
  const tsellSelectedWorkspaceItem = useMemo(() => {
    return tsellWatchItems.find((item) => item.watchKey === tsellSelectedWatchKey) || null;
  }, [tsellSelectedWatchKey, tsellWatchItems]);
  const tsellChartDomain = useMemo(() => (
    tsellSelectedData
      ? calculateChartDomain(tsellSelectedData.chartData, ['costPerShare'], { padRatio: 0.08, minPad: 0.01 })
      : ['auto', 'auto']
  ), [tsellSelectedData]);
  const tsellVisibleLots = useMemo(() => {
    if (!tsellSelectedData) {
      return [];
    }

    const baseLots = tsellSelectedData.allLots || [];
    if (tsellLotFilter === 'done') {
      return baseLots.filter((lot) => Number(lot.matchedSellQuantity || 0) > 0);
    }
    if (tsellLotFilter === 'pending') {
      return baseLots.filter((lot) => Number(lot.matchedSellQuantity || 0) <= 0);
    }
    return baseLots;
  }, [tsellLotFilter, tsellSelectedData]);

  const resetManageTradeForm = useCallback(() => {
    setManageTradeForm({
      tradeUid: '',
      symbol: selectedSymbol || '',
      brokerId: '',
      tradeDate: getTodayBeijingDate(),
      tradeTime: getNowBeijingTime(),
      type: '买入',
      orderType: '买入',
      quantity: '',
      price: '',
      priceCurrency: activeMarket.currency,
      convertedPrice: '',
      convertedPriceCurrency: 'USD',
      amount: '',
      amountCurrency: activeMarket.currency,
      settlementAmount: '',
      settlementCurrency: activeMarket.currency,
      commission: '0',
      commissionCurrency: activeMarket.currency,
      note: '',
    });
    setIsManageTradeSymbolMenuOpen(false);
  }, [selectedSymbol, activeMarket.currency]);

  const addTsellSymbol = useCallback(async (symbol, brokerId) => {
    const normalizedSymbol = String(symbol || '').trim().toUpperCase();
    if (!normalizedSymbol) {
      setTsellNotice({ type: 'error', message: '请选择要加入做T管理的股票。' });
      return;
    }
    if (brokerId == null) {
      setTsellNotice({ type: 'error', message: '请选择要加入做T管理的券商。' });
      return;
    }

    if (!tsellAvailableSymbols.some((item) => item.symbol === normalizedSymbol)) {
      setTsellNotice({ type: 'error', message: `当前市场找不到 ${normalizedSymbol} 的历史交易记录。` });
      return;
    }

    try {
      const response = await fetch(`${BACKEND_API_BASE_URL}/tsell/${marketKey}/watchlist`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
        body: JSON.stringify({ symbol: normalizedSymbol, brokerId: Number(brokerId) }),
      });
      if (!response.ok) {
        throw new Error(`做T观察列表保存失败 (${response.status})`);
      }
      await refreshTsellState();
      setTsellSelectedWatchKey(getTsellWatchKey(normalizedSymbol, brokerId));
      setTsellSymbolInput('');
      setIsTsellSymbolMenuOpen(false);
      setTsellNotice({ type: 'success', message: `${normalizedSymbol} 已按券商加入做T观察列表。` });
    } catch (error) {
      setTsellNotice({ type: 'error', message: error.message || '做T观察列表保存失败。' });
    }
  }, [marketKey, refreshTsellState, tsellAvailableSymbols]);

  const removeTsellSymbol = useCallback(async (symbol, brokerId) => {
    if (brokerId == null) {
      setTsellNotice({ type: 'error', message: '做T观察列表项缺少券商信息，无法移除。' });
      return;
    }
    try {
      const response = await fetch(`${BACKEND_API_BASE_URL}/tsell/${marketKey}/watchlist/${encodeURIComponent(symbol)}?broker=${encodeURIComponent(brokerId)}`, {
        method: 'DELETE',
        headers: { ...getAuthHeaders() },
      });
      if (!response.ok) {
        throw new Error(`做T观察列表删除失败 (${response.status})`);
      }
      await refreshTsellState();
      if (tsellSelectedWatchKey === getTsellWatchKey(symbol, brokerId)) {
        setTsellSelectedWatchKey('');
      }
      setTsellNotice({ type: 'success', message: `${symbol} 已从做T观察列表移除。` });
    } catch (error) {
      setTsellNotice({ type: 'error', message: error.message || '做T观察列表删除失败。' });
    }
  }, [marketKey, refreshTsellState, tsellSelectedWatchKey]);

  useEffect(() => {
    if (!isTsellMode) {
      return;
    }

    if (Object.keys(tsellWorkspacesByMarket).length === 0) {
      return;
    }

    const currentWatchCount = Array.isArray(tsellWorkspacesByMarket[marketKey]?.watchlist)
      ? tsellWorkspacesByMarket[marketKey].watchlist.length
      : 0;

    if (currentWatchCount > 0) {
      return;
    }

    const fallbackMarket = Object.values(marketConfigs).find((market) => {
      const watchlist = tsellWorkspacesByMarket[market.key]?.watchlist;
      return Array.isArray(watchlist) && watchlist.length > 0;
    });

    if (fallbackMarket && fallbackMarket.key !== marketKey) {
      setMarketKey(fallbackMarket.key);
    }
  }, [isTsellMode, marketKey, tsellWorkspacesByMarket]);

  useEffect(() => {
    if (tsellManagedWatchKeys.length === 0) {
      setTsellSelectedWatchKey('');
      return;
    }

    if (!tsellSelectedWatchKey || !tsellManagedWatchKeys.includes(tsellSelectedWatchKey)) {
      setTsellSelectedWatchKey(tsellManagedWatchKeys[0]);
    }
  }, [tsellManagedWatchKeys, tsellSelectedWatchKey]);

  useEffect(() => {
    if (!isTsellMode || !tsellSelectedWorkspaceItem) {
      return;
    }
    if (tsellDetailsByMarket[marketKey]?.[tsellSelectedWorkspaceItem.watchKey]) {
      return;
    }

    const controller = new AbortController();
    refreshSingleTsellDetail(
      marketKey,
      tsellSelectedWorkspaceItem.symbol,
      tsellSelectedWorkspaceItem.brokerId,
      controller.signal
    ).catch((error) => {
      if (error.name === 'AbortError') {
        return;
      }
      console.error(`补拉 ${marketKey.toUpperCase()} ${tsellSelectedWorkspaceItem.symbol} 做T详情失败:`, error);
    });
    return () => controller.abort();
  }, [isTsellMode, marketKey, refreshSingleTsellDetail, tsellDetailsByMarket, tsellSelectedWorkspaceItem]);

  // --- Broker Management ---
  const resetBrokerForm = useCallback(() => {
    setBrokerForm({ brokerCode: '', brokerName: '', accountName: '', market: marketKey });
    setBrokerEditId(null);
    setBrokerSubmitState({ type: '', message: '' });
  }, [marketKey]);

  const handleBrokerSubmit = useCallback(async (event) => {
    event.preventDefault();
    setBrokerSubmitState({ type: '', message: '' });
    const method = brokerEditId ? 'PUT' : 'POST';
    const selectedMarket = brokerForm.market || marketKey;
    const url = brokerEditId
      ? `${BACKEND_API_BASE_URL}/portfolio/${selectedMarket}/brokers/${brokerEditId}`
      : `${BACKEND_API_BASE_URL}/portfolio/${selectedMarket}/brokers`;
    try {
      const brokerPayload = {
        brokerName: brokerForm.brokerName.trim(),
        accountName: brokerForm.accountName.trim(),
        market: selectedMarket,
        currency: marketConfigs[selectedMarket]?.currency || activeMarket.currency,
      };
      const response = await fetch(url, {
        method,
        headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
        body: JSON.stringify(brokerPayload),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      setBrokerSubmitState({ type: 'success', message: `券商${brokerEditId ? '更新' : '创建'}成功` });
      resetBrokerForm();
      // Refresh broker list
      const listResp = await fetch(`${BACKEND_API_BASE_URL}/portfolio/${marketKey}/brokers`, { headers: getAuthHeaders() });
      if (listResp.ok) {
        const payload = await listResp.json();
        setBrokerList(Array.isArray(payload) ? payload : (Array.isArray(payload?.brokers) ? payload.brokers : []));
      }
    } catch (e) {
      setBrokerSubmitState({ type: 'error', message: `操作失败: ${e.message}` });
    }
  }, [activeMarket.currency, brokerForm, brokerEditId, marketKey, resetBrokerForm]);

  const handleBrokerEdit = useCallback((broker) => {
    setBrokerForm({
      brokerCode: broker.brokerCode || broker.code || '',
      brokerName: broker.brokerName || '',
      accountName: broker.accountName || broker.account_name || '',
    });
    setBrokerEditId(broker.id);
  }, []);

  const handleBrokerDelete = useCallback(async (id) => {
    if (!window.confirm('确认删除该券商？')) return;
    try {
      const resp = await fetch(`${BACKEND_API_BASE_URL}/portfolio/${marketKey}/brokers/${id}`, {
        method: 'DELETE',
        headers: getAuthHeaders(),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const listResp = await fetch(`${BACKEND_API_BASE_URL}/portfolio/${marketKey}/brokers`, { headers: getAuthHeaders() });
      if (listResp.ok) {
        const payload = await listResp.json();
        setBrokerList(Array.isArray(payload) ? payload : (Array.isArray(payload?.brokers) ? payload.brokers : []));
      }
    } catch (e) {
      console.error('删除券商失败:', e);
    }
  }, [marketKey]);

  const handleManageSecuritySubmit = useCallback(async (event) => {
    event.preventDefault();
    setManageSubmitState({ type: '', message: '' });

    try {
      const payload = Object.fromEntries(Object.entries({
        symbol: manageSecurityForm.symbol.trim().toUpperCase(),
        apiSymbol: manageSecurityForm.apiSymbol.trim() || undefined,
        shortName: manageSecurityForm.shortName.trim() || undefined,
        englishName: manageSecurityForm.englishName.trim() || undefined,
        name: manageSecurityForm.name.trim(),
        currency: manageSecurityForm.currency.trim() || undefined,
      }).filter(([, value]) => value !== undefined && value !== ''));

      const response = await fetch(`${BACKEND_API_BASE_URL}/portfolio/${manageSecurityForm.market || marketKey}/securities`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        throw new Error(`证券保存失败 (${response.status})`);
      }

      await Promise.all([
        refreshBackendDatasets(undefined, brokerFilter),
        refreshTsellState(),
      ]);
      setManageSubmitState({ type: 'success', message: `证券 ${payload.symbol} 已保存。` });
      setManageSecurityForm((current) => ({
        ...current,
        symbol: '',
        apiSymbol: '',
        shortName: '',
        englishName: '',
        name: '',
      }));
    } catch (error) {
      setManageSubmitState({ type: 'error', message: error.message || '证券保存失败。' });
    }
  }, [manageSecurityForm, marketKey, refreshBackendDatasets, refreshTsellState, brokerFilter]);

  const handleManageTradeSubmit = useCallback(async (event) => {
    event.preventDefault();
    setManageSubmitState({ type: '', message: '' });

    try {
      const isEditing = Boolean(manageTradeForm.tradeUid);
      const payload = Object.fromEntries(Object.entries({
        tradeUid: manageTradeForm.tradeUid.trim() || undefined,
        symbol: manageTradeForm.symbol.trim().toUpperCase(),
        brokerId: manageTradeForm.brokerId ? Number(manageTradeForm.brokerId) : undefined,
        tradeDate: manageTradeForm.tradeDate,
        tradeTime: manageTradeForm.tradeTime,
        type: manageTradeForm.type.trim(),
        orderType: manageTradeForm.orderType.trim() || undefined,
        quantity: manageTradeForm.quantity === '' ? undefined : Number(manageTradeForm.quantity),
        price: manageTradeForm.price === '' ? undefined : Number(manageTradeForm.price),
        priceCurrency: manageTradeForm.priceCurrency,
        convertedPrice: manageTradeForm.convertedPrice === '' ? undefined : Number(manageTradeForm.convertedPrice),
        convertedPriceCurrency: manageTradeForm.convertedPriceCurrency || undefined,
        amount: manageTradeForm.amount === '' ? undefined : Number(manageTradeForm.amount),
        amountCurrency: manageTradeForm.amountCurrency,
        commission: manageTradeForm.commission === '' ? 0 : Number(manageTradeForm.commission),
        commissionCurrency: manageTradeForm.commissionCurrency,
        note: manageTradeForm.note.trim() || undefined,
      }).filter(([, value]) => value !== undefined && value !== ''));

      const response = await fetch(`${BACKEND_API_BASE_URL}/portfolio/${manageTradeForm.market || marketKey}/trades`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        throw new Error(`交易保存失败 (${response.status})`);
      }

      await Promise.all([
        refreshBackendDatasets(undefined, brokerFilter),
        refreshTsellState(),
      ]);
      setManageSubmitState({
        type: 'success',
        message: isEditing ? '交易已更新并完成联动重算。' : '交易已新增并完成联动重算。',
      });
      resetManageTradeForm();
    } catch (error) {
      setManageSubmitState({ type: 'error', message: error.message || '交易保存失败。' });
    }
  }, [manageTradeForm, marketKey, refreshBackendDatasets, refreshTsellState, resetManageTradeForm, brokerFilter]);

  const handleManageTradeEdit = useCallback((trade) => {
    setManageTradeForm({
      tradeUid: trade.tradeUid || '',
      symbol: String(trade.symbol || ''),
      brokerId: trade.brokerId ? String(trade.brokerId) : '',
      tradeDate: trade.date || getTodayBeijingDate(),
      tradeTime: trade.time || getNowBeijingTime(),
      type: trade.type || '买入',
      orderType: trade.order_type || trade.type || '买入',
      quantity: String(trade.quantity ?? ''),
      price: String(trade.price ?? ''),
      priceCurrency: trade.priceCurrency || activeMarket.currency,
      convertedPrice: String(trade.convertedPrice ?? ''),
      convertedPriceCurrency: trade.convertedPriceCurrency || 'USD',
      amount: String(trade.amount ?? ''),
      amountCurrency: trade.amountCurrency || activeMarket.currency,
      settlementAmount: String(trade.settlementAmount ?? ''),
      settlementCurrency: trade.settlementCurrency || activeMarket.currency,
      commission: String(trade.commission ?? '0'),
      commissionCurrency: trade.commissionCurrency || activeMarket.currency,
      note: trade.note || '',
    });
    setManageSubmitState({ type: '', message: '' });
  }, [activeMarket.currency]);

  const handleManageTradeDelete = useCallback(async (trade) => {
    const tradeRecordId = getTradeRecordId(trade);
    if (tradeRecordId == null) {
      setManageSubmitState({ type: 'error', message: '当前交易缺少可删除的记录标识，请刷新后重试。' });
      return;
    }
    const confirmed = window.confirm(`确定删除 ${trade.symbol} ${trade.date} ${trade.time} 这笔交易吗？删除后会联动重算成本、收益和持仓。`);
    if (!confirmed) {
      return;
    }

    setManageSubmitState({ type: '', message: '' });
    try {
      const deleteUrl = trade.tradeUid
        ? `${BACKEND_API_BASE_URL}/portfolio/${marketKey}/trades/by-uid/${encodeURIComponent(trade.tradeUid)}`
        : `${BACKEND_API_BASE_URL}/portfolio/${marketKey}/trades/${tradeRecordId}`;
      const response = await fetch(deleteUrl, {
        method: 'DELETE',
        headers: { ...getAuthHeaders() },
      });
      if (!response.ok) {
        throw new Error(`交易删除失败 (${response.status})`);
      }
      await Promise.all([
        refreshBackendDatasets(undefined, brokerFilter),
        refreshTsellState(),
      ]);
      setManageSubmitState({ type: 'success', message: '交易已删除并完成联动重算。' });
      if (String(manageTradeForm.tradeUid || '') === String(trade.tradeUid || '')) {
        resetManageTradeForm();
      }
    } catch (error) {
      setManageSubmitState({ type: 'error', message: error.message || '交易删除失败。' });
    }
  }, [brokerFilter, manageTradeForm.tradeUid, marketKey, refreshBackendDatasets, refreshTsellState, resetManageTradeForm]);

  const handleManageJsonPreview = useCallback((jsonText) => {
    setManageSubmitState({ type: '', message: '' });
    try {
      const parsed = typeof jsonText === 'string' ? JSON.parse(jsonText) : jsonText;
      const payload = Array.isArray(parsed) ? { trades: parsed } : parsed;
      if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
        throw new Error('JSON 顶层必须是对象，或直接提供交易数组。');
      }
      if (payload.trades !== undefined && !Array.isArray(payload.trades)) {
        throw new Error('trades 必须是数组。');
      }
      if (payload.securities !== undefined && !Array.isArray(payload.securities) && typeof payload.securities !== 'object') {
        throw new Error('securities 必须是数组或对象。');
      }
      const securities = Array.isArray(payload.securities) ? payload.securities : Object.values(payload.securities || {});
      const trades = Array.isArray(payload.trades) ? payload.trades : [];
      if (securities.length === 0 && trades.length === 0) {
        throw new Error('未发现可导入的 securities 或 trades 数据。');
      }
      const preview = {
        payload,
        securitiesCount: securities.length,
        tradesCount: trades.length,
        brokerCount: Array.isArray(payload.brokers) ? payload.brokers.length : 0,
      };
      setManageImportPreview(preview);
      setManageSubmitState({ type: 'success', message: 'JSON 解析成功，请确认摘要后再导入。' });
      return preview;
    } catch (error) {
      setManageImportPreview(null);
      setManageSubmitState({ type: 'error', message: error.message || 'JSON 解析失败。' });
      return null;
    }
  }, []);

  const handleManageJsonImport = useCallback(async (input) => {
    setManageSubmitState({ type: '', message: '' });
    setIsManageImporting(true);
    try {
      const parsed = typeof input === 'string' ? JSON.parse(input) : input;
      const payload = Array.isArray(parsed) ? { trades: parsed } : parsed;
      if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
        throw new Error('JSON 顶层必须是对象，或直接提供交易数组。');
      }
      const response = await fetch(`${BACKEND_API_BASE_URL}/portfolio/${marketKey}/import`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
        body: JSON.stringify(payload),
      });
      if (!response.ok) {
        let detail = '';
        try {
          const errorPayload = await response.json();
          detail = Array.isArray(errorPayload?.detail) ? errorPayload.detail.join('；') : String(errorPayload?.detail || '');
        } catch {
          // 非 JSON 错误响应仍保留状态码提示。
        }
        throw new Error(`JSON 导入失败 (${response.status})${detail ? `：${detail}` : ''}`);
      }
      const responsePayload = await response.json();
      await Promise.all([
        refreshBackendDatasets(undefined, brokerFilter),
        refreshTsellState(),
      ]);
      setManageImportText('');
      setManageImportPreview(null);
      setManageSubmitState({
        type: 'success',
        message: `JSON 导入成功：新增/更新 ${responsePayload.securities || 0} 条证券，${responsePayload.trades || 0} 条交易，并已联动重算。`,
      });
    } catch (error) {
      setManageSubmitState({ type: 'error', message: error.message || 'JSON 导入失败。' });
    } finally {
      setIsManageImporting(false);
    }
  }, [marketKey, refreshBackendDatasets, refreshTsellState, brokerFilter]);

  const handleManageJsonFileChange = useCallback(async (event) => {
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }
    try {
      const text = await file.text();
      setManageImportText(text);
      handleManageJsonPreview(text);
    } catch (error) {
      setManageSubmitState({ type: 'error', message: error.message || '读取 JSON 文件失败。' });
    } finally {
      event.target.value = '';
    }
  }, [handleManageJsonPreview]);

  const handleRepairLedger = useCallback(async () => {
    setManageSubmitState({ type: '', message: '' });
    try {
      const response = await fetch(`${BACKEND_API_BASE_URL}/admin/repair-ledger?market=${encodeURIComponent(marketKey)}`, {
        method: 'POST',
        headers: { ...getAuthHeaders() },
      });
      if (!response.ok) {
        throw new Error(`历史成本重算失败 (${response.status})`);
      }
      const payload = await response.json();
      await Promise.all([
        refreshBackendDatasets(undefined, brokerFilter),
        refreshTsellState(),
      ]);
      setManageSubmitState({
        type: 'success',
        message: `历史成本已重算：${(payload.markets || []).join(', ') || marketKey.toUpperCase()}，包含加权平均与摊薄成本。`,
      });
    } catch (error) {
      setManageSubmitState({ type: 'error', message: error.message || '历史成本重算失败。' });
    }
  }, [marketKey, refreshBackendDatasets, refreshTsellState, brokerFilter]);

  const getManageImportExamples = useCallback(() => {
    const sampleSymbol = marketKey === 'cn' ? '601288' : 'AAPL';
    const sampleTrade = {
      symbol: sampleSymbol,
      brokerId: marketKey === 'cn' ? 2 : (marketKey === 'hk' ? 10 : 1),
      tradeDate: '2026-05-20',
      tradeTime: '10:15:00',
      type: '买入',
      orderType: '买入',
      quantity: 100,
      price: marketKey === 'cn' ? 6.58 : 198.25,
      amount: marketKey === 'cn' ? 658.0 : 19825.0,
      commission: marketKey === 'cn' ? 0.1 : 0.99,
      note: '示例交易'
    };

    const sampleFull = {
      portfolio: {
        name: activeMarket.portfolioName,
        baseCurrency: activeMarket.currency,
      },
      securities: {
        [sampleSymbol]: {
          symbol: sampleSymbol,
          apiSymbol: getApiSymbol(sampleSymbol, marketKey),
          shortName: marketKey === 'cn' ? '农业银行' : 'Apple',
          englishName: marketKey === 'cn' ? 'Agricultural Bank of China' : 'Apple Inc.',
          name: marketKey === 'cn' ? '农业银行' : 'Apple Inc.',
          currency: activeMarket.currency,
        }
      },
      trades: [sampleTrade],
    };

    return {
      sampleTrade,
      sampleTrades: [sampleTrade],
      sampleFull,
    };
  }, [activeMarket.currency, activeMarket.portfolioName, marketKey]);

  const manageSamplePreview = useMemo(() => {
    const { sampleFull } = getManageImportExamples();
    return JSON.stringify(sampleFull, null, 2);
  }, [getManageImportExamples]);

  const copyManageSamplePreview = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(manageSamplePreview);
      setManageSubmitState({ type: 'success', message: '示例 JSON 已复制到剪贴板。' });
    } catch (error) {
      setManageSubmitState({ type: 'error', message: '复制失败，请手动选择示例 JSON。' });
    }
  }, [manageSamplePreview]);

  const downloadManageExampleJson = useCallback((kind = 'full') => {
    const { sampleFull, sampleTrades } = getManageImportExamples();

    const content = kind === 'trades'
      ? JSON.stringify(sampleTrades, null, 2)
      : JSON.stringify(sampleFull, null, 2);
    const blob = new Blob([content], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = kind === 'trades'
      ? `trade-import-example-${marketKey}.json`
      : `portfolio-import-example-${marketKey}.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  }, [getManageImportExamples, marketKey]);

  const openTradeEditor = useCallback((trade) => {
    setTradeEditorForm({
      tradeUid: trade.tradeUid || '',
      symbol: String(trade.symbol || ''),
      brokerId: String(trade.brokerId ?? ''),
      tradeDate: trade.date || getTodayBeijingDate(),
      tradeTime: trade.time || getNowBeijingTime(),
      type: trade.type || '买入',
      orderType: trade.order_type || trade.type || '买入',
      quantity: String(trade.quantity ?? ''),
      price: String(trade.price ?? ''),
      amount: String(trade.amount ?? ''),
      commission: String(trade.commission ?? '0'),
      note: trade.note || '',
    });
    setOpenTradeMenuId(null);
    setIsTradeEditorOpen(true);
  }, []);

  const openNewTradeEditor = useCallback(() => {
    const fallbackPrice = hasValue(selectedQuote?.regularMarketPrice)
      ? selectedQuote.regularMarketPrice
      : (hasValue(selectedData?.currentPrice) ? selectedData.currentPrice : '');

    setTradeEditorForm({
      tradeUid: '',
      symbol: String(selectedSymbol || ''),
      brokerId: '',
      tradeDate: getTodayBeijingDate(),
      tradeTime: getNowBeijingTime(),
      type: '买入',
      orderType: '买入',
      quantity: '',
      price: fallbackPrice === '' ? '' : String(fallbackPrice),
      amount: '',
      commission: '0',
      note: '',
    });
    setOpenTradeMenuId(null);
    setIsTradeEditorOpen(true);
  }, [selectedData?.currentPrice, selectedQuote?.regularMarketPrice, selectedSymbol]);

  const handleTradeEditorSubmit = useCallback(async (event) => {
    event.preventDefault();
    try {
      const isEditing = Boolean(tradeEditorForm.tradeUid);
      const payload = Object.fromEntries(Object.entries({
        tradeUid: tradeEditorForm.tradeUid.trim() || undefined,
        symbol: tradeEditorForm.symbol.trim().toUpperCase(),
        brokerId: tradeEditorForm.brokerId ? Number(tradeEditorForm.brokerId) : undefined,
        tradeDate: tradeEditorForm.tradeDate,
        tradeTime: tradeEditorForm.tradeTime,
        type: tradeEditorForm.type.trim(),
        orderType: tradeEditorForm.orderType.trim() || undefined,
        quantity: tradeEditorForm.quantity === '' ? undefined : Number(tradeEditorForm.quantity),
        price: tradeEditorForm.price === '' ? undefined : Number(tradeEditorForm.price),
        amount: tradeEditorForm.amount === '' ? undefined : Number(tradeEditorForm.amount),
        commission: tradeEditorForm.commission === '' ? 0 : Number(tradeEditorForm.commission),
        note: tradeEditorForm.note.trim() || undefined,
      }).filter(([, value]) => value !== undefined && value !== ''));

      const response = await fetch(`${BACKEND_API_BASE_URL}/portfolio/${marketKey}/trades`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
        body: JSON.stringify(payload),
      });
      if (!response.ok) {
        throw new Error(`交易更新失败 (${response.status})`);
      }
      await Promise.all([
        refreshBackendDatasets(undefined, brokerFilter),
        refreshTsellState(),
      ]);
      setIsTradeEditorOpen(false);
      setManageSubmitState({
        type: 'success',
        message: isEditing
          ? '交易已更新并完成联动重算。'
          : '新交易已录入并完成联动重算。'
      });
    } catch (error) {
      setManageSubmitState({ type: 'error', message: error.message || '交易更新失败。' });
    }
  }, [tradeEditorForm, marketKey, refreshBackendDatasets, refreshTsellState, brokerFilter]);

  const togglePnlSort = () => {
    setPnlSortOrder((current) => {
      if (current === 'totalDesc') return 'totalAsc';
      if (current === 'totalAsc') return 'todayDesc';
      if (current === 'todayDesc') return 'todayAsc';
      return 'totalDesc';
    });
  };

  const chartData = useMemo(() => resolvedSelectedData ? (() => {
    const base = resolvedSelectedData.trades
      .filter(t => ['buy', 'sell', 'dividend'].includes(t.action))
      .map(t => {
        const dilutedCost = toNumberOrNull(t.dilutedCostAfterTrade);
        return {
          time: `${t.date.slice(5)} ${t.time.slice(0, 5)}`,
          price: t.price,
          costAfterTrade: t.costAfterTrade > 0 ? t.costAfterTrade : undefined,
          dilutedCostAfterTrade: dilutedCost !== null && dilutedCost !== 0 ? dilutedCost : undefined,
          isClosePosition: t.action === 'sell' && t.costAfterTrade === 0,
          amount: t.amount,
          action: t.action,
          tradeType: t.type,
        };
      });
    const selectedRange = simpleChartTradeRangeOptions.find((option) => option.key === simpleChartTradeRange)
      || simpleChartTradeRangeOptions.find((option) => option.key === 'all');
    const visibleBase = selectedRange.limit ? base.slice(-selectedRange.limit) : base;
    const buildSegmentIndexMap = (points, valueKey) => {
      const segments = [];
      let current = [];
      points.forEach((point) => {
        if (point[valueKey] !== undefined) {
          current.push(point);
        } else if (current.length > 0) {
          segments.push([...current]);
          current = [];
        }
      });
      if (current.length > 0) segments.push(current);
      const segmentIndexMap = new Map();
      segments.forEach((seg, segIdx) => {
        seg.forEach(p => segmentIndexMap.set(p, segIdx));
      });
      return segmentIndexMap;
    };
    const weightedSegmentIndexMap = buildSegmentIndexMap(visibleBase, 'costAfterTrade');
    const dilutedSegmentIndexMap = buildSegmentIndexMap(visibleBase, 'dilutedCostAfterTrade');
    return visibleBase.map(p => {
      const weightedSegIdx = weightedSegmentIndexMap.get(p);
      const dilutedSegIdx = dilutedSegmentIndexMap.get(p);
      const result = { ...p };
      if (weightedSegIdx !== undefined) {
        result[`costSeg_${weightedSegIdx}`] = p.costAfterTrade;
      }
      if (dilutedSegIdx !== undefined) {
        result[`dilutedCostSeg_${dilutedSegIdx}`] = p.dilutedCostAfterTrade;
      }
      return result;
    });
  })() : [], [resolvedSelectedData, simpleChartTradeRange]);

  const vsFiles = useMemo(() => ([
    { key: getVsFileKey(marketKey, 'overview'), label: `portfolio.${marketKey}.config.js`, icon: 'js', marketKey, type: 'overview' },
    { key: getVsFileKey(marketKey, 'positions'), label: `positions.${marketKey}.json`, icon: 'json', marketKey, type: 'positions' },
    ...portfolioItems.map((item) => ({
      key: getVsFileKey(marketKey, 'stock', item.symbol),
      symbol: item.symbol,
      label: marketKey === 'cn'
        ? `${toVsFileStem(item.englishName || item.name || item.shortName || item.symbol, item.symbol)}.stock.ts`
        : `${item.symbol}.stock.ts`,
      icon: 'ts',
      marketKey,
      type: 'stock',
    })),
  ]), [marketKey, portfolioItems]);
  const vsFilesBySymbol = useMemo(() => vsFiles.reduce((acc, file) => {
    if (file.symbol) {
      acc[file.symbol] = file;
    }
    return acc;
  }, {}), [vsFiles]);

  useEffect(() => {
    if (!vsOpenFiles.includes(vsActiveFile)) {
      const fallbackFile = getVsFileKey(marketKey, 'overview');
      setVsActiveFile(fallbackFile);
      setVsOpenFiles((current) => current.includes(fallbackFile) ? current : [...current, fallbackFile]);
    }
  }, [marketKey, vsActiveFile, vsOpenFiles]);

  const resolveVsFileDescriptor = useCallback((fileKey) => {
    const currentMatch = vsFiles.find((file) => file.key === fileKey);
    if (currentMatch) {
      return currentMatch;
    }

    const parsed = parseVsFileKey(fileKey);
    const market = marketConfigs[parsed.market] || activeMarket;
    const snapshot = marketSnapshots[parsed.market];

    if (parsed.type === 'overview') {
      return {
        key: fileKey,
        label: `portfolio.${parsed.market}.config.js`,
        icon: 'js',
        marketKey: parsed.market,
        type: 'overview',
      };
    }

    if (parsed.type === 'positions') {
      return {
        key: fileKey,
        label: `positions.${parsed.market}.json`,
        icon: 'json',
        marketKey: parsed.market,
        type: 'positions',
      };
    }

    const security = snapshot?.securities?.[parsed.symbol];
    return {
      key: fileKey,
      symbol: parsed.symbol,
      label: parsed.market === 'cn'
        ? `${toVsFileStem(security?.englishName || security?.name || security?.shortName || parsed.symbol, parsed.symbol)}.stock.ts`
        : `${parsed.symbol}.stock.ts`,
      icon: 'ts',
      marketKey: parsed.market,
      type: 'stock',
    };
  }, [activeMarket, marketSnapshots, vsFiles]);

  const openVsFile = (file) => {
    if (!file?.key) {
      return;
    }

    setVsOpenFiles((current) => current.includes(file.key) ? current : [...current, file.key]);
    setVsActiveFile(file.key);
  };

  const closeVsFile = (fileKey) => {
    setVsOpenFiles((current) => {
      if (current.length <= 1) {
        return current;
      }

      const index = current.indexOf(fileKey);
      if (index === -1) {
        return current;
      }

      const next = current.filter((key) => key !== fileKey);
      if (vsActiveFile === fileKey) {
        const fallbackKey = next[Math.max(0, index - 1)] || next[0];
        setVsActiveFile(fallbackKey);
        const parsed = parseVsFileKey(fallbackKey);
        if (parsed.market && parsed.market !== marketKey) {
          setMarketKey(parsed.market);
        }
        if (parsed.type === 'stock' && parsed.symbol) {
          setSelectedGroupKey(parsed.symbol);
        }
      }
      return next;
    });
  };

  const vsTabFiles = useMemo(() => vsOpenFiles.map(resolveVsFileDescriptor), [vsOpenFiles, resolveVsFileDescriptor]);

  const vsSearchResults = useMemo(() => {
    const keyword = vsSearchQuery.trim().toLowerCase();
    if (!keyword) {
      return [];
    }

    return portfolioItems.filter((item) => (
      String(item.symbol || '').toLowerCase().includes(keyword) ||
      String(item.shortName || '').toLowerCase().includes(keyword) ||
      String(item.name || '').toLowerCase().includes(keyword) ||
      String(item.englishName || '').toLowerCase().includes(keyword)
    ));
  }, [portfolioItems, vsSearchQuery]);
  const vsChartItems = useMemo(() => (
    portfolioItems
      .filter((item) => Number(item.totalQuantity || 0) > 0)
      .sort((a, b) => (b.marketValue || 0) - (a.marketValue || 0))
  ), [portfolioItems]);

  const activeVsParsed = parseVsFileKey(vsActiveFile);
  const vsFocusSymbol = activeVsParsed.type === 'stock' ? activeVsParsed.symbol : (selectedSymbol || portfolioItems[0]?.symbol || '');
  const vsFocusItem = vsFocusSymbol ? symbolStats[vsFocusSymbol] : null;
  const vsFocusQuote = vsFocusSymbol ? quoteDetails[vsFocusSymbol] : null;
  const vsFocusPricing = resolveQuotePricing(vsFocusQuote, currentSession);

  const vsCodeMarkup = useMemo(() => {
    const escapeHtml = (value) => String(value ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');

    const line = (content, index) => `
      <div class="vs-code-line">
        <div class="vs-line-number">${index + 1}</div>
        <div class="vs-line-content">${content || '&nbsp;'}</div>
      </div>
    `;

    const token = (text, className) => `<span class="${className}">${escapeHtml(text)}</span>`;
    const stockValue = (text, value) => token(text, value > 0 ? 'vs-stock-up' : value < 0 ? 'vs-stock-down' : 'vs-token-number');
    const money = (value, currency = activeMarket.currency) => escapeHtml(formatDisplayCurrency(value, currency));
    const price = (value, options = {}) => escapeHtml(formatDisplayPrice(value, options));
    const pct = (value) => escapeHtml(formatPercent(value));

    const lines = [];

    if (activeVsParsed.type === 'overview') {
      lines.push(`${token('/**', 'vs-token-comment')}`);
      lines.push(`${token(` * ${(activeMarket.vsPortfolioName || rawData.portfolio.name)} / VS Code Mode`, 'vs-token-comment')}`);
      lines.push(`${token(` * updatedAt: ${rawData.portfolio.updated_at || '--'}`, 'vs-token-comment')}`);
      lines.push(`${token(' */', 'vs-token-comment')}`);
      lines.push('');
      lines.push(`${token('export', 'vs-token-keyword')} ${token('const', 'vs-token-keyword')} ${token('portfolio', 'vs-token-variable')} ${token('=', 'vs-token-operator')} {`);
      lines.push(`  ${token('market', 'vs-token-variable')}: ${token(`"${activeMarket.vsLabel || activeMarket.label}"`, 'vs-token-string')},`);
      lines.push(`  ${token('currency', 'vs-token-variable')}: ${token(`"${activeMarket.currency}"`, 'vs-token-string')},`);
      lines.push(`  ${token('overview', 'vs-token-variable')}: {`);
      lines.push(`    ${token('totalAssets', 'vs-token-variable')}: ${token(`"${money(summary.totalMarketValue)}"`, 'vs-token-string')},`);
      lines.push(`    ${token('totalInvested', 'vs-token-variable')}: ${token(`"${money(summary.totalInvested)}"`, 'vs-token-string')},`);
      lines.push(`    ${token('todayPnL', 'vs-token-variable')}: ${stockValue(`"${summary.totalTodayPnl > 0 ? '+' : ''}${money(summary.totalTodayPnl)}"`, summary.totalTodayPnl)},`);
      lines.push(`    ${token('realizedPnL', 'vs-token-variable')}: ${stockValue(`"${summary.totalRealizedPnl > 0 ? '+' : ''}${money(summary.totalRealizedPnl)}"`, summary.totalRealizedPnl)},`);
      lines.push(`    ${token('unrealizedPnL', 'vs-token-variable')}: ${stockValue(`"${summary.totalUnrealizedPnl > 0 ? '+' : ''}${money(summary.totalUnrealizedPnl)}"`, summary.totalUnrealizedPnl)},`);
      lines.push(`    ${token('totalPnL', 'vs-token-variable')}: ${stockValue(`"${summary.totalPnlAmount > 0 ? '+' : ''}${money(summary.totalPnlAmount)} (${pct(summary.totalPnlPercent)})"`, summary.totalPnlAmount)}`);
      lines.push(`  },`);
      lines.push(`  ${token('holdings', 'vs-token-variable')}: [`);
      portfolioItems.forEach((item, index) => {
        const quote = quoteDetails[item.symbol];
        lines.push(`    {`);
        lines.push(`      ${token('symbol', 'vs-token-variable')}: ${token(`"${item.symbol}"`, 'vs-token-string')},`);
        lines.push(`      ${token('name', 'vs-token-variable')}: ${token(`"${marketKey === 'cn' ? (item.englishName || item.shortName || item.name) : item.name}"`, 'vs-token-string')},`);
        lines.push(`      ${token('currentPrice', 'vs-token-variable')}: ${token(`"${price(item.currentPrice, { hint: quote?.priceHint, currencyOverride: quote?.currency || activeMarket.currency })}"`, 'vs-token-string')},`);
        lines.push(`      ${token('avgCost', 'vs-token-variable')}: ${token(`"${price(item.avgCost)}"`, 'vs-token-string')},`);
        lines.push(`      ${token('shares', 'vs-token-variable')}: ${token(formatNumber(item.totalQuantity), 'vs-token-number')},`);
        lines.push(`      ${token('marketValue', 'vs-token-variable')}: ${token(`"${money(item.marketValue)}"`, 'vs-token-string')},`);
        lines.push(`      ${token('todayPnL', 'vs-token-variable')}: ${stockValue(`"${item.todayPnl > 0 ? '+' : ''}${money(item.todayPnl)}"`, item.todayPnl)},`);
        lines.push(`      ${token('unrealizedPnL', 'vs-token-variable')}: ${stockValue(`"${item.pnlAmount > 0 ? '+' : ''}${money(item.pnlAmount)} (${pct(item.pnlPercent)})"`, item.pnlAmount)}${index === portfolioItems.length - 1 ? '' : ','}`);
        lines.push(`    }${index === portfolioItems.length - 1 ? '' : ','}`);
      });
      lines.push(`  ]`);
      lines.push(`};`);
    } else if (activeVsParsed.type === 'positions') {
      lines.push(`${token('{', 'vs-token-operator')}`);
      lines.push(`  ${token('"market"', 'vs-token-string')}: ${token(`"${activeMarket.vsLabel || activeMarket.label}"`, 'vs-token-string')},`);
      lines.push(`  ${token('"portfolio"', 'vs-token-string')}: ${token(`"${activeMarket.vsPortfolioName || rawData.portfolio.name}"`, 'vs-token-string')},`);
      lines.push(`  ${token('"securities"', 'vs-token-string')}: ${token(String(Object.keys(rawData.securities).length), 'vs-token-number')},`);
      lines.push(`  ${token('"trades"', 'vs-token-string')}: ${token(String(rawData.trades.length), 'vs-token-number')},`);
      lines.push(`  ${token('"todayPnL"', 'vs-token-string')}: ${stockValue(`"${summary.totalTodayPnl > 0 ? '+' : ''}${money(summary.totalTodayPnl)}"`, summary.totalTodayPnl)},`);
      lines.push(`  ${token('"positions"', 'vs-token-string')}: [`);
      portfolioItems.forEach((item, index) => {
        const quote = quoteDetails[item.symbol];
        lines.push(`    {`);
        lines.push(`      ${token('"symbol"', 'vs-token-string')}: ${token(`"${item.symbol}"`, 'vs-token-string')},`);
        lines.push(`      ${token('"name"', 'vs-token-string')}: ${token(`"${marketKey === 'cn' ? (item.englishName || item.name || item.shortName) : item.name}"`, 'vs-token-string')},`);
        lines.push(`      ${token('"currentPrice"', 'vs-token-string')}: ${token(`"${price(item.currentPrice, { hint: quote?.priceHint, currencyOverride: quote?.currency || activeMarket.currency })}"`, 'vs-token-string')},`);
        lines.push(`      ${token('"avgCost"', 'vs-token-string')}: ${token(`"${price(item.avgCost)}"`, 'vs-token-string')},`);
        lines.push(`      ${token('"shares"', 'vs-token-string')}: ${token(formatNumber(item.totalQuantity), 'vs-token-number')},`);
        lines.push(`      ${token('"marketValue"', 'vs-token-string')}: ${token(`"${money(item.marketValue)}"`, 'vs-token-string')},`);
        lines.push(`      ${token('"todayPnL"', 'vs-token-string')}: ${stockValue(`"${item.todayPnl > 0 ? '+' : ''}${money(item.todayPnl)}"`, item.todayPnl)},`);
        lines.push(`      ${token('"realizedPnL"', 'vs-token-string')}: ${stockValue(`"${item.realizedPnL > 0 ? '+' : ''}${money(item.realizedPnL)}"`, item.realizedPnL)},`);
        lines.push(`      ${token('"unrealizedPnL"', 'vs-token-string')}: ${stockValue(`"${item.pnlAmount > 0 ? '+' : ''}${money(item.pnlAmount)} (${pct(item.pnlPercent)})"`, item.pnlAmount)}`);
        lines.push(`    }${index === portfolioItems.length - 1 ? '' : ','}`);
      });
      lines.push(`  ]`);
      lines.push(`${token('}', 'vs-token-operator')}`);
    } else if (vsFocusItem) {
      const recentTrades = [...vsFocusItem.trades].slice(-8);
      lines.push(`${token('/**', 'vs-token-comment')}`);
      lines.push(`${token(` * ${vsFocusItem.shortName || vsFocusItem.name} / ${vsFocusSymbol}`, 'vs-token-comment')}`);
      lines.push(`${token(' */', 'vs-token-comment')}`);
      lines.push('');
      lines.push(`${token('export', 'vs-token-keyword')} ${token('default', 'vs-token-keyword')} {`);
      lines.push(`  ${token('symbol', 'vs-token-variable')}: ${token(`"${vsFocusSymbol}"`, 'vs-token-string')},`);
      lines.push(`  ${token('name', 'vs-token-variable')}: ${token(`"${vsFocusItem.name}"`, 'vs-token-string')},`);
      lines.push(`  ${token('session', 'vs-token-variable')}: ${token(`"${vsFocusPricing.sessionLabel}"`, 'vs-token-string')},`);
      lines.push(`  ${token('price', 'vs-token-variable')}: ${token(`"${price(vsFocusItem.currentPrice, { hint: vsFocusQuote?.priceHint, currencyOverride: vsFocusQuote?.currency || activeMarket.currency })}"`, 'vs-token-string')},`);
      lines.push(`  ${token('change', 'vs-token-variable')}: ${stockValue(`"${hasValue(vsFocusPricing.change) && vsFocusPricing.change > 0 ? '+' : ''}${price(vsFocusPricing.change || 0, { hint: vsFocusQuote?.priceHint, currencyOverride: vsFocusQuote?.currency || activeMarket.currency })} (${pct(vsFocusPricing.changePercent || 0)})"`, vsFocusPricing.change || 0)},`);
      lines.push(`  ${token('todayPnL', 'vs-token-variable')}: ${stockValue(`"${vsFocusItem.todayPnl > 0 ? '+' : ''}${money(vsFocusItem.todayPnl)}"`, vsFocusItem.todayPnl)},`);
      lines.push(`  ${token('avgCost', 'vs-token-variable')}: ${token(`"${price(vsFocusItem.avgCost)}"`, 'vs-token-string')},`);
      lines.push(`  ${token('quantity', 'vs-token-variable')}: ${token(formatNumber(vsFocusItem.totalQuantity), 'vs-token-number')},`);
      lines.push(`  ${token('marketValue', 'vs-token-variable')}: ${token(`"${money(vsFocusItem.marketValue)}"`, 'vs-token-string')},`);
      lines.push(`  ${token('realizedPnL', 'vs-token-variable')}: ${stockValue(`"${vsFocusItem.realizedPnL > 0 ? '+' : ''}${money(vsFocusItem.realizedPnL)}"`, vsFocusItem.realizedPnL)},`);
      lines.push(`  ${token('unrealizedPnL', 'vs-token-variable')}: ${stockValue(`"${vsFocusItem.pnlAmount > 0 ? '+' : ''}${money(vsFocusItem.pnlAmount)}"`, vsFocusItem.pnlAmount)},`);
      lines.push(`  ${token('recentTrades', 'vs-token-variable')}: [`);
      recentTrades.forEach((trade, index) => {
        lines.push(`    { ${token('type', 'vs-token-variable')}: ${token(`"${trade.type}"`, 'vs-token-string')}, ${token('time', 'vs-token-variable')}: ${token(`"${trade.date} ${trade.time}"`, 'vs-token-string')}, ${token('price', 'vs-token-variable')}: ${token(`"${price(trade.price)}"`, 'vs-token-string')}, ${token('costAfterTrade', 'vs-token-variable')}: ${token(`"${price(trade.costAfterTrade)}"`, 'vs-token-string')} }${index === recentTrades.length - 1 ? '' : ','}`);
      });
      lines.push(`  ]`);
      lines.push(`};`);
    }

    return lines.map((content, index) => line(content, index)).join('');
  }, [
    activeMarket.currency,
    activeMarket.label,
    activeMarket.vsLabel,
    activeMarket.vsPortfolioName,
    formatDisplayCurrency,
    formatDisplayPrice,
    marketKey,
    portfolioItems,
    quoteDetails,
    rawData.portfolio.name,
    rawData.portfolio.updated_at,
    rawData.securities,
    rawData.trades,
    summary.totalMarketValue,
    summary.totalPnlAmount,
    summary.totalPnlPercent,
    summary.totalRealizedPnl,
    summary.totalInvested,
    summary.totalTodayPnl,
    summary.totalUnrealizedPnl,
    vsFocusItem,
    vsFocusPricing,
    vsFocusQuote,
    vsFocusSymbol
    , activeVsParsed.type
  ]);

  const costLineSegments = useMemo(() => {
    if (chartData.length === 0) return [];
    const keys = [...new Set(chartData.flatMap(p =>
      Object.keys(p).filter(k => k.startsWith('costSeg_'))
    ))].sort((a, b) => {
      const na = parseInt(a.split('_')[1]);
      const nb = parseInt(b.split('_')[1]);
      return na - nb;
    });
    return keys;
  }, [chartData]);

  const dilutedCostLineSegments = useMemo(() => {
    if (chartData.length === 0) return [];
    const keys = [...new Set(chartData.flatMap(p =>
      Object.keys(p).filter(k => k.startsWith('dilutedCostSeg_'))
    ))].sort((a, b) => {
      const na = parseInt(a.split('_')[1]);
      const nb = parseInt(b.split('_')[1]);
      return na - nb;
    });
    return keys;
  }, [chartData]);

  const klineSummary = useMemo(() => {
    if (klineData.length === 0) {
      return null;
    }

    const lastPoint = klineData[klineData.length - 1];
    const prevPoint = klineData[klineData.length - 2] || { close: lastPoint.open };
    const change = lastPoint.close - prevPoint.close;
    const changePercent = prevPoint.close ? (change / prevPoint.close) * 100 : 0;

    return {
      price: lastPoint.close,
      change,
      changePercent,
      open: lastPoint.open,
      high: lastPoint.high,
      low: lastPoint.low,
      close: lastPoint.close,
      volume: lastPoint.volume,
    };
  }, [klineData]);

  const klineMarkers = useMemo(() => {
    if (klineData.length === 0 || currentDealTrades.length === 0) {
      return [];
    }

    return currentDealTrades.map((trade, index) => {
      const tradeTimestamp = getTradeTimestampSeconds(trade);
      if (!tradeTimestamp) {
        return null;
      }

      const nearestPoint = findNearestKlinePoint(tradeTimestamp, klineData, activeTimeframe.interval);
      if (!nearestPoint) {
        return null;
      }

      const isSell = trade.action === 'sell' || trade.action === 'SELL' || String(trade.type || '').includes('卖') || String(trade.type || '').includes('清仓');
      const duplicateOffset = currentDealTrades
        .slice(0, index)
        .filter((item) => {
          const previousTimestamp = getTradeTimestampSeconds(item);
          if (!previousTimestamp) {
            return false;
          }

          const previousPoint = findNearestKlinePoint(previousTimestamp, klineData, activeTimeframe.interval);
          if (!previousPoint) {
            return false;
          }

          const previousIsSell = String(item.type || '').includes('卖');
          return previousPoint.time === nearestPoint.time && previousIsSell === isSell;
        }).length;

        const isClosePosition = isSell && trade.costAfterTrade === 0;
        return {
          time: nearestPoint.time,
          position: duplicateOffset > 0 ? 'inBar' : isSell ? 'aboveBar' : 'belowBar',
          color: isClosePosition ? '#0e8f4f' : isSell ? '#e0294a' : '#2ebd85',
          shape: 'circle',
          text: isClosePosition ? 'C' : isSell ? 'S' : 'B',
        };
    }).filter(Boolean).sort((a, b) => {
      const aTime = typeof a.time === 'object' ? Date.UTC(a.time.year, a.time.month - 1, a.time.day) : a.time;
      const bTime = typeof b.time === 'object' ? Date.UTC(b.time.year, b.time.month - 1, b.time.day) : b.time;
      return aTime - bTime;
    });
  }, [klineData, currentDealTrades, activeTimeframe.interval]);

  const detailedHistoryData = useMemo(() => {
    if (klineData.length === 0) {
      return [];
    }

    const tradeMarkerMap = new Map();

    currentDealTrades.forEach((trade) => {
      const tradeTimestamp = getTradeTimestampSeconds(trade);
      if (!tradeTimestamp) {
        return;
      }

      const nearestPoint = findNearestKlinePoint(tradeTimestamp, klineData, activeTimeframe.interval);
      if (!nearestPoint) {
        return;
      }

      const isSell = trade.action === 'sell' || trade.action === 'SELL' || String(trade.type || '').includes('卖') || String(trade.type || '').includes('清仓');
      const isClosePosition = isSell && trade.costAfterTrade === 0;
      const key = nearestPoint.originalTime;
      const existing = tradeMarkerMap.get(key);

      if (!existing) {
        tradeMarkerMap.set(key, {
          markerValue: nearestPoint.close,
          markerColor: isClosePosition ? '#0e8f4f' : isSell ? '#22c55e' : '#ef4444',
          markerText: isSell ? '卖' : '买',
          tradeText: isSell ? '卖出' : '买入',
          tradePrice: trade.price,
          tradeQuantity: trade.quantity,
          markerCount: 1,
        });
        return;
      }

      existing.markerCount += 1;
      existing.markerText = `${existing.tradeText === '卖出' ? '卖' : '买'}${existing.markerCount}`;
      existing.tradePrice = trade.price;
      existing.tradeQuantity += trade.quantity;
    });

    return klineData.map((item) => {
      const marker = tradeMarkerMap.get(item.originalTime);

      return {
        timestamp: item.originalTime,
        label: formatHistoryAxisLabel(item.originalTime, activeTimeframe.interval),
        tooltipLabel: formatHistoryTooltipLabel(item.originalTime, activeTimeframe.interval),
        close: item.close,
        avgCost: selectedData?.avgCost ?? null,
        dilutedAvgCost: toNumberOrNull(selectedData?.dilutedAvgCost),
        currentPrice: selectedData?.currentPrice ?? null,
        markerValue: marker?.markerValue ?? null,
        markerColor: marker?.markerColor ?? null,
        markerText: marker?.markerText ?? '',
        tradeText: marker?.tradeText ?? '',
        tradePrice: marker?.tradePrice ?? null,
        tradeQuantity: marker?.tradeQuantity ?? null,
      };
    });
  }, [klineData, currentDealTrades, activeTimeframe.interval, selectedData]);

  useEffect(() => {
    if (!candleSeriesRef.current || !avgCostSeriesRef.current || chartView !== 'candles') {
      return;
    }

    candleSeriesRef.current.setData(klineData);
    candleSeriesRef.current.setMarkers(klineMarkers);
    Object.values(lightweightPriceLinesRef.current).forEach((line) => {
      candleSeriesRef.current?.removePriceLine(line);
    });
    lightweightPriceLinesRef.current = {};

    const priceRange = klineData.reduce((acc, item) => ({
      min: Math.min(acc.min, item.low),
      max: Math.max(acc.max, item.high),
    }), { min: Number.POSITIVE_INFINITY, max: Number.NEGATIVE_INFINITY });

    avgCostSeriesRef.current.setData([]);

    const createPriceLine = (key, priceValue, color, title) => {
      if (!hasValue(priceValue) || priceValue <= 0 || klineData.length === 0) {
        return;
      }
      lightweightPriceLinesRef.current[key] = candleSeriesRef.current.createPriceLine({
        price: priceValue,
        color,
        lineWidth: 2,
        lineStyle: window.LightweightCharts.LineStyle.Dashed,
        axisLabelVisible: true,
        title,
      });
    };

    createPriceLine('avgCost', selectedData?.avgCost, isDarkTheme ? '#60a5fa' : '#2563eb', '加权');
    createPriceLine('dilutedCost', toNumberOrNull(selectedData?.dilutedAvgCost), isDarkTheme ? '#22d3ee' : '#0891b2', '摊薄');
    createPriceLine('currentPrice', toNumberOrNull(selectedData?.currentPrice), isDarkTheme ? '#fbbf24' : '#f59e0b', '实时');

    if (klineData.length > 0 && Number.isFinite(priceRange.min) && Number.isFinite(priceRange.max)) {
      const extraPrices = [
        selectedData?.avgCost,
        toNumberOrNull(selectedData?.dilutedAvgCost),
        toNumberOrNull(selectedData?.currentPrice),
      ].filter(hasValue);
      if (extraPrices.length > 0) {
        const minPrice = Math.min(priceRange.min, ...extraPrices);
        const maxPrice = Math.max(priceRange.max, ...extraPrices);
        const padding = Math.max((maxPrice - minPrice) * 0.08, maxPrice * 0.01, 0.02);
        candleSeriesRef.current.applyOptions({
          autoscaleInfoProvider: () => ({
            priceRange: {
              minValue: minPrice - padding,
              maxValue: maxPrice + padding,
            },
          }),
        });
      }
    }

    if (klineData.length > 0) {
      const visibleBars = initialVisibleBarsMap[activeTimeframe.key] || 48;
      const to = klineData.length + 1.5;
      const from = Math.max(klineData.length - visibleBars, 0);
      lightweightChartRef.current?.timeScale().setVisibleLogicalRange({ from, to });
    }
  }, [klineData, klineMarkers, selectedData, chartView, activeTimeframe.key, isDarkTheme]);


  // 页面拆分后的过渡上下文：App 仍集中管理数据、effects 和事件处理，
  // 各 pages 只负责渲染。后续继续重构时，可以把这里的大对象收窄成按页面定制的 props。
  const pageContext = {
    activeDashboardTab,
    activeMarket,
    activeTimeframe,
    activeVsParsed,
    Activity,
    addTsellSymbol,
    Area,
    ArrowRight,
    authUser,
    avgCostSeriesRef,
    axisCurrencySymbol,
    BACKEND_API_BASE_URL,
    backendDataError,
    backendDatasetsByMarket,
    Bar,
    BarChart3,
    Bell,
    Briefcase,
    brokerEditId,
    brokerFilter,
    brokerForm,
    brokerList,
    brokerNameById,
    brokerSubmitState,
    buildTradeUidFallback,
    calculateChartDomain,
    candleSeriesRef,
    CartesianGrid,
    chartContainerRef,
    chartData,
    chartView,
    ChevronDown,
    ChevronLeft,
    ChevronRight,
    ChevronsUpDown,
    closeVsFile,
    colorMode,
    ComposedChart,
    computeBackendPortfolioMetrics,
    computePortfolioMetrics,
    computeTsellMetrics,
    copyManageSamplePreview,
    costLineSegments,
    costTooltipVisible,
    dilutedCostLineSegments,
    currentBackendDataset,
    currentDealTrades,
    currentPrices,
    currentSession,
    currentTrades,
    dashboardAggregate,
    dashboardAssetDomains,
    dashboardAssetHistoryByMarket,
    dashboardAvailableYears,
    dashboardBenchmarkConfigs,
    dashboardBenchmarkSeriesByMarket,
    dashboardHistoryError,
    dashboardHistoryRange,
    dashboardHistoryRanges,
    dashboardHistorySeries,
    dashboardHistorySeriesByMarket,
    dashboardHistoryYear,
    dashboardHistoryYears,
    dashboardNewsError,
    dashboardNewsItems,
    dashboardPanoramaMarket,
    dashboardPanoramaPositions,
    dashboardPnlDomains,
    dashboardPnlHistoryByMarket,
    dashboardPortfolios,
    dashboardPricesByMarket,
    dashboardQuoteError,
    dashboardQuotesByMarket,
    dashboardReturnDomains,
    dashboardReturnHistoryByMarket,
    dataLoading,
    detailedHistoryData,
    DetailedMarkerDot,
    downloadManageExampleJson,
    emptyPortfolioData,
    ensureOptionValue,
    expandedMarkets,
    filteredItems,
    findNearestKlinePoint,
    Folder,
    FolderOpen,
    formatChartTimestamp,
    formatCompactNumber,
    formatCurrency,
    formatDashboardHistoryLabel,
    formatDisplayCurrency,
    formatDisplayPrice,
    formatHistoryAxisLabel,
    formatHistoryTooltipLabel,
    formatNewsTime,
    formatNumber,
    formatPercent,
    formatPercentValue,
    formatShares,
    getApiSymbol,
    getAuthHeaders,
    getBeijingMinutes,
    getBuyUnitCost,
    getChinaMarketSession,
    getCnMarketSession,
    getDashboardBenchmarkRequest,
    getFractionDigits,
    getHoldingGroupKey,
    getInitialChartView,
    getInitialMarketKey,
    getInitialTheme,
    getInitialTsellWatchlist,
    getIntervalSeconds,
    getManageImportExamples,
    getNowBeijingTime,
    getSecurityTypeLabel,
    getStockDisplayName,
    getTodayBeijingDate,
    getTradeAction,
    getTradeDateTimeValue,
    getTradeRecordId,
    getTradeTimestampSeconds,
    getTsellWatchKey,
    getVsChartItemIcon,
    getVsFileKey,
    Globe,
    handleBrokerDelete,
    handleBrokerEdit,
    handleBrokerSubmit,
    handleManageJsonFileChange,
    handleManageJsonImport,
    handleManageJsonPreview,
    handleManageSecuritySubmit,
    handleManageTradeDelete,
    handleManageTradeEdit,
    handleManageTradeSubmit,
    handleTradeEditorSubmit,
    hasValue,
    History,
    holdingFilter,
    Info,
    initialVisibleBarsMap,
    isCnTradingTimestamp,
    isDarkTheme,
    isDashboardLoading,
    isDashboardMode,
    isDividendMode,
    isIntradayInterval,
    isKlineLoading,
    isLightweightChartsReady,
    isManageMode,
    isManageTradeSymbolMenuOpen,
    isMobile,
    isMobileDetailVisible,
    isRemindMode,
    isTradeEditorOpen,
    isTsellInputComposing,
    isTsellMode,
    isTsellSymbolMenuOpen,
    isUpdatingPrice,
    isUsingMockData,
    isUsVisibleTradingTimestamp,
    isVsMode,
    handleRepairLedger,
    klineData,
    klineError,
    klineMarkers,
    klineSummary,
    klineTimeframes,
    lightweightChartRef,
    Line,
    LineChart,
    loadLightweightCharts,
    manageActiveTab,
    showManageModal,
    openManageModal,
    closeManageModal,
    manageDataset,
    manageImportText,
    manageImportPreview,
    isManageImporting,
    setManageImportPreview,
    manageSamplePreview,
    manageSecurities,
    manageSecurityForm,
    manageSubmitState,
    manageTradeForm,
    manageTrades,
    manageTradeSymbolSuggestions,
    marketConfigs,
    marketKey,
    marketSnapshots,
    marketStateMap,
    marketStockItems,
    Moon,
    MoreHorizontal,
    normalizeBackendMarketDataset,
    normalizeBackendTradeRecord,
    normalizeCnSymbol,
    normalizeDashboardBenchmarkSeries,
    normalizeKlineData,
    normalizePortfolioData,
    normalizeTsellBackendDetail,
    normalizeTsellWatchlist,
    openNewTradeEditor,
    openTradeEditor,
    openTradeMenuId,
    openVsFile,
    pagedTrades,
    parseVsFileKey,
    pnl,
    Plus,
    pnlSortOrder,
    portfolioItems,
    quoteDetails,
    quoteError,
    rawData,
    React,
    ReferenceLine,
    refreshBackendDatasets,
    refreshSingleTsellDetail,
    refreshTsellDetails,
    refreshTsellState,
    refreshTsellWorkspaces,
    removeTsellSymbol,
    renderDashboardHistoryControls,
    resetBrokerForm,
    resetManageTradeForm,
    resolvedSelectedData,
    resolveQuotePricing,
    resolveVsFileDescriptor,
    ResponsiveContainer,
    roundCostValue,
    roundMoneyValue,
    safeTradePage,
    Search,
    searchQuery,
    selectedBrokerId,
    selectedData,
    selectedGroupKey,
    selectedItem,
    selectedPricing,
    selectedQuote,
    selectedStockBackendDetail,
    selectedSymbol,
    selectedTimeframe,
    setActiveDashboardTab,
    setAuthUser,
    setBackendDataError,
    setBackendDatasetsByMarket,
    setBrokerEditId,
    setBrokerFilter,
    setBrokerForm,
    setBrokerList,
    setBrokerSubmitState,
    setChartView,
    setColorMode,
    setCostTooltipVisible,
    setCurrentPrices,
    setDashboardBenchmarkSeriesByMarket,
    setDashboardHistoryError,
    setDashboardHistoryRange,
    setDashboardHistorySeries,
    setDashboardHistoryYear,
    setDashboardHistoryYears,
    setDashboardNewsError,
    setDashboardNewsItems,
    setDashboardPanoramaMarket,
    setDashboardPricesByMarket,
    setDashboardQuoteError,
    setDashboardQuotesByMarket,
    setDataLoading,
    setExpandedMarkets,
    setHoldingFilter,
    setIsDashboardLoading,
    setIsKlineLoading,
    setIsLightweightChartsReady,
    setIsManageTradeSymbolMenuOpen,
    setIsMobile,
    setIsMobileDetailVisible,
    setIsTradeEditorOpen,
    setIsTsellInputComposing,
    setIsTsellSymbolMenuOpen,
    setIsUpdatingPrice,
    setIsUsingMockData,
    setKlineData,
    setKlineError,
    setManageActiveTab,
    setManageImportText,
    setManageSecurityForm,
    setManageSubmitState,
    setManageTradeForm,
    setMarketKey,
    setOpenTradeMenuId,
    setPnlSortOrder,
    setQuoteDetails,
    setQuoteError,
    setRawData,
    setSearchQuery,
    setSelectedGroupKey,
    setSelectedStockBackendDetail,
    setSelectedTimeframe,
    setShowSettings,
    setShowUserMenu,
    setSimpleChartTradeRange,
    setTheme,
    Settings,
    setTradeEditorForm,
    setTradePage,
    setTradePageSize,
    setTsellDetailsByMarket,
    setTsellLotFilter,
    setTsellNotice,
    setTsellSelectedWatchKey,
    setTsellSymbolInput,
    setTsellWatchlist,
    setTsellWorkspacesByMarket,
    setVsActiveFile,
    setVsOpenFiles,
    setVsSearchQuery,
    setVsSidebarMode,
    showSettings,
    showUserMenu,
    simpleChartTradeRange,
    simpleChartTradeRangeOptions,
    SimpleTradeDot,
    STOCK_API_BASE_URL,
    summary,
    SunMedium,
    symbolStats,
    theme,
    togglePnlSort,
    Tooltip,
    totalTradePages,
    toVsFileStem,
    TRADE_DIRECTION_OPTIONS,
    TRADE_TYPE_OPTIONS,
    tradeEditorForm,
    tradePage,
    tradePageSize,
    TrendingDown,
    TrendingUp,
    TSELL_WATCHLIST_STORAGE_KEY,
    tsellAvailableSymbols,
    tsellChartDomain,
    tsellDetailsByMarket,
    tsellExactCandidate,
    tsellLotFilter,
    tsellManagedWatchKeys,
    tsellManagedWatchKeySet,
    tsellMetricsByWatchKey,
    tsellNotice,
    tsellPortfolioItems,
    tsellSelectedData,
    tsellSelectedWatchKey,
    tsellSelectedWorkspaceItem,
    tsellSymbolInput,
    tsellSymbolSuggestions,
    tsellVisibleLots,
    tsellWatchItems,
    tsellWatchlist,
    tsellWorkspacesByMarket,
    tsellWorkspacesRef,
    useCallback,
    useEffect,
    useMemo,
    User,
    useRef,
    userMenuRef,
    useState,
    vsActiveFile,
    vsChartItems,
    vsCodeMarkup,
    vsFiles,
    vsFilesBySymbol,
    vsFocusItem,
    vsFocusPricing,
    vsFocusQuote,
    vsFocusSymbol,
    vsOpenFiles,
    vsSearchQuery,
    vsSearchResults,
    vsSidebarMode,
    vsTabFiles,
    XAxis,
    YAxis,
  };

  if (isManageMode) {
    return <ManagePage ctx={pageContext} />;
  }

  if (isDividendMode) {
    return <DividendPage ctx={pageContext} />;
  }

  if (dataLoading) {
    return (
      <div className={`portfolio-app ${isDarkTheme ? 'portfolio-theme-dark' : 'portfolio-theme-light'} flex h-[100dvh] items-center justify-center ${isDarkTheme ? 'bg-slate-900' : 'bg-slate-50'}`}>
        <div className="text-center">
          <div className="inline-block w-8 h-8 border-4 border-blue-500/30 border-t-blue-500 rounded-full animate-spin mb-4" />
          <p className={`text-base ${isDarkTheme ? 'text-slate-300' : 'text-slate-600'}`}>数据加载中…</p>
        </div>
      </div>
    );
  }

  if (dataTab === 'watchlist') {
    return <WatchlistPage isDarkTheme={isDarkTheme} onChangeTab={handleDataTabChange} />;
  }

  if (dataTab === 'dividends') {
    return (
      <>
        <DataNavigation activeTab="dividends" onChange={handleDataTabChange} isDarkTheme={isDarkTheme} />
        <DividendPage ctx={pageContext} />
      </>
    );
  }

  const hasLocalData = Boolean(
    (currentBackendDataset?.holdings?.length || 0)
      + (currentBackendDataset?.trades?.length || 0)
      + (currentBackendDataset?.securities?.length || 0)
      + (currentBackendDataset?.dividends?.length || 0)
  );

  if (!hasLocalData && !isDashboardMode && !isManageMode) {
    return (
      <>
      <DataNavigation activeTab="portfolio" onChange={handleDataTabChange} isDarkTheme={isDarkTheme} />
      <div className={`portfolio-app ${isDarkTheme ? 'portfolio-theme-dark' : 'portfolio-theme-light'} flex min-h-[100dvh] items-center justify-center bg-slate-50 px-6 py-12 text-slate-800`}>
        <div className="w-full max-w-2xl rounded-3xl border border-violet-100 bg-white/90 p-8 text-center shadow-xl shadow-violet-100/50 backdrop-blur md:p-12">
          <img src="/lumavest-logo.png" alt="LumaVest" className="mx-auto mb-5 h-20 w-20 rounded-3xl shadow-lg shadow-violet-200" />
          <p className="mb-2 text-xs font-semibold uppercase tracking-[0.24em] text-violet-500">LumaVest · 流明投研</p>
          <h1 className="text-3xl font-bold tracking-tight text-slate-900">开始建立你的本地投资档案</h1>
          <p className="mx-auto mt-3 max-w-lg text-sm leading-6 text-slate-500">
            当前数据库还是空的。录入第一笔交易、证券或导入已有数据后，资产、收益、股息和行情会在这里统一展示。
          </p>
          <div className="mt-8 grid gap-3 text-left sm:grid-cols-3">
            {[
              ['01', '录入证券', '先建立股票或 ETF 基础信息'],
              ['02', '录入交易', '填写买入、卖出和手续费'],
              ['03', '查看资产', '自动计算持仓、盈亏和图表'],
            ].map(([step, title, desc]) => (
              <div key={step} className="rounded-2xl border border-slate-100 bg-slate-50 p-4">
                <span className="text-xs font-bold text-violet-500">{step}</span>
                <p className="mt-2 text-sm font-semibold text-slate-800">{title}</p>
                <p className="mt-1 text-xs leading-5 text-slate-500">{desc}</p>
              </div>
            ))}
          </div>
          <button type="button" onClick={() => openManageModal('trades')} className="mt-8 inline-flex items-center rounded-xl bg-violet-600 px-6 py-3 text-sm font-semibold text-white shadow-lg shadow-violet-200 transition hover:bg-violet-700">
            打开数据录入
          </button>
          <p className="mt-4 text-xs text-slate-400">数据只保存在本机 SQLite，不需要登录。</p>
        </div>
      </div>
      {showManageModal && <ManagePage ctx={pageContext} isModal />}
      </>
    );
  }

  return (
    <>
      <DataNavigation activeTab="portfolio" onChange={handleDataTabChange} isDarkTheme={isDarkTheme} />
      <MainPortfolioPage ctx={{ ...pageContext, onAnalyzeHolding }} />
      {showManageModal && <ManagePage ctx={pageContext} isModal />}
    </>
  );
}
