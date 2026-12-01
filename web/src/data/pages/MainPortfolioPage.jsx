import React from 'react';

/**
 * 主投资组合界面。
 * @param {{ctx: object}} props ctx 由 App.jsx 注入，包含主列表、详情、走势图、主题和移动端交互状态。
 */
export default function MainPortfolioPage({ ctx }) {
  const {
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
    manageDataset,
    manageImportText,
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
    openManageModal,
    onAnalyzeHolding,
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
  } = ctx;

  const detailScrollRef = useRef(null);
  const [showMobileBackToTop, setShowMobileBackToTop] = useState(false);
  const [isTradeSimulatorOpen, setIsTradeSimulatorOpen] = useState(false);
  const [tradeSimulatorForm, setTradeSimulatorForm] = useState({
    action: 'buy',
    price: '',
    quantity: '',
  });
  const closeMobileDetail = useCallback(() => {
    setIsMobileDetailVisible(false);
    setShowMobileBackToTop(false);
    detailScrollRef.current?.scrollTo({ top: 0 });
  }, [setIsMobileDetailVisible]);
  const scrollMobileDetailToTop = useCallback(() => {
    detailScrollRef.current?.scrollTo({ top: 0, behavior: 'smooth' });
  }, []);
  const handleDetailScroll = useCallback((event) => {
    setShowMobileBackToTop(event.currentTarget.scrollTop > 560);
  }, []);

  useEffect(() => {
    if (!isMobileDetailVisible) {
      setShowMobileBackToTop(false);
    }
  }, [isMobileDetailVisible, selectedGroupKey]);

  const simulatorPriceSeed = useMemo(() => {
    if (hasValue(selectedPricing?.price)) {
      return selectedPricing.price;
    }
    if (hasValue(selectedQuote?.regularMarketPrice)) {
      return selectedQuote.regularMarketPrice;
    }
    if (hasValue(selectedData?.currentPrice)) {
      return selectedData.currentPrice;
    }
    return '';
  }, [hasValue, selectedData?.currentPrice, selectedPricing?.price, selectedQuote?.regularMarketPrice]);

  const openTradeSimulator = useCallback(() => {
    setTradeSimulatorForm({
      action: 'buy',
      price: simulatorPriceSeed === '' ? '' : String(simulatorPriceSeed),
      quantity: '',
    });
    setIsTradeSimulatorOpen(true);
  }, [simulatorPriceSeed]);

  const simulatedTradeResult = useMemo(() => {
    if (!selectedData) {
      return null;
    }

    const inputPrice = Number(tradeSimulatorForm.price);
    const inputQuantity = Number(tradeSimulatorForm.quantity);
    const price = Number.isFinite(inputPrice) && inputPrice > 0 ? inputPrice : 0;
    const requestedQuantity = Number.isFinite(inputQuantity) && inputQuantity > 0 ? inputQuantity : 0;
    const previousQuantity = Number(selectedData.totalQuantity || 0);
    const previousAvgCost = Number(selectedData.avgCost || 0);
    const previousDilutedCost = hasValue(selectedData.dilutedAvgCost)
      ? Number(selectedData.dilutedAvgCost)
      : previousAvgCost;
    const action = tradeSimulatorForm.action === 'sell' ? 'sell' : 'buy';

    if (!price || !requestedQuantity) {
      return {
        action,
        previousQuantity,
        previousAvgCost,
        previousDilutedCost,
        nextQuantity: previousQuantity,
        nextAvgCost: previousAvgCost,
        nextDilutedCost: previousDilutedCost,
        realizedPnl: null,
        amount: 0,
        quantityUsed: 0,
        isValid: false,
        warning: '',
      };
    }

    if (action === 'buy') {
      const nextQuantity = previousQuantity + requestedQuantity;
      const grossAmount = roundMoneyValue(price * requestedQuantity);

      return {
        action,
        previousQuantity,
        previousAvgCost,
        previousDilutedCost,
        nextQuantity,
        nextAvgCost: nextQuantity > 0
          ? roundCostValue(((previousAvgCost * previousQuantity) + grossAmount) / nextQuantity)
          : 0,
        nextDilutedCost: nextQuantity > 0
          ? roundCostValue(((previousDilutedCost * previousQuantity) + grossAmount) / nextQuantity)
          : 0,
        realizedPnl: 0,
        amount: grossAmount,
        quantityUsed: requestedQuantity,
        isValid: true,
        warning: '',
      };
    }

    const quantitySold = Math.min(requestedQuantity, Math.max(0, previousQuantity));
    const remainingQuantity = Math.max(0, previousQuantity - quantitySold);
    const netProceeds = roundMoneyValue(price * quantitySold);
    const soldCostBasis = roundMoneyValue(previousAvgCost * quantitySold);
    let nextAvgCost = previousAvgCost;
    let realizedPnl = 0;

    if (quantitySold > 0) {
      if (netProceeds >= soldCostBasis || remainingQuantity === 0) {
        realizedPnl = roundMoneyValue(netProceeds - soldCostBasis);
      } else {
        const remainingTotalCost = (previousAvgCost * previousQuantity) - netProceeds;
        nextAvgCost = roundCostValue(remainingTotalCost / remainingQuantity);
      }
    }

    const nextDilutedCost = quantitySold > 0 && remainingQuantity > 0
      ? roundCostValue(((previousDilutedCost * previousQuantity) - netProceeds) / remainingQuantity)
      : 0;

    return {
      action,
      previousQuantity,
      previousAvgCost,
      previousDilutedCost,
      nextQuantity: remainingQuantity,
      nextAvgCost: remainingQuantity > 0 ? nextAvgCost : 0,
      nextDilutedCost: remainingQuantity > 0 ? nextDilutedCost : 0,
      realizedPnl,
      amount: netProceeds,
      quantityUsed: quantitySold,
      isValid: quantitySold > 0,
      warning: requestedQuantity > previousQuantity
        ? `当前持仓 ${formatShares(previousQuantity, marketKey)}，已按可卖数量模拟。`
        : '',
    };
  }, [formatShares, hasValue, marketKey, roundCostValue, roundMoneyValue, selectedData, tradeSimulatorForm.action, tradeSimulatorForm.price, tradeSimulatorForm.quantity]);

  return (
    <div className={`portfolio-app ${isDarkTheme ? 'portfolio-theme-dark' : 'portfolio-theme-light'} flex h-[100dvh] bg-slate-50 text-slate-800 font-sans overflow-hidden relative`}>
      {isMobileDetailVisible && selectedData && (
        <button
          type="button"
          onClick={closeMobileDetail}
          className={`absolute left-4 top-4 z-30 inline-flex h-9 w-9 items-center justify-center rounded-full border shadow-lg backdrop-blur transition-all hover:-translate-y-0.5 hover:shadow-xl md:hidden ${isDarkTheme ? 'border-slate-700 bg-slate-800/90 text-slate-300' : 'border-slate-200 bg-white/90 text-slate-700 shadow-slate-200/50'}`}
          aria-label="返回持仓列表"
        >
          <ChevronLeft size={19} strokeWidth={2.4} />
        </button>
      )}
      <button
        type="button"
        onClick={() => setShowUserMenu(!showUserMenu)}
        ref={userMenuRef}
        className={`absolute right-4 top-4 z-30 inline-flex items-center justify-center rounded-full border w-9 h-9 shadow-lg backdrop-blur transition-all hover:-translate-y-0.5 hover:shadow-xl md:right-6 md:top-6 ${isDarkTheme ? 'border-slate-700 bg-slate-800/90' : 'border-slate-200 bg-white/90 shadow-slate-200/50'}`}
        aria-label="用户菜单"
      >
        <span className={`text-sm font-bold ${isDarkTheme ? 'text-slate-300' : 'text-slate-600'}`}>
          LV
        </span>
      </button>
      <button
        type="button"
        onClick={() => openManageModal('trades')}
        className={`absolute right-[4.5rem] top-4 z-30 inline-flex items-center justify-center rounded-full border w-9 h-9 shadow-lg backdrop-blur transition-all hover:-translate-y-0.5 hover:shadow-xl md:right-[5.5rem] md:top-6 ${isDarkTheme ? 'border-slate-700 bg-slate-800/90 text-slate-300 hover:bg-blue-600 hover:text-white hover:border-blue-600' : 'border-slate-200 bg-white/90 text-slate-700 hover:bg-blue-600 hover:text-white hover:border-blue-600'}`}
        aria-label="管理"
      >
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
      </button>
      <button
        type="button"
        onClick={() => setTheme(isDarkTheme ? 'light' : 'dark')}
        className={`absolute right-[8rem] top-4 z-30 inline-flex items-center justify-center rounded-full border w-9 h-9 shadow-lg backdrop-blur transition-all hover:-translate-y-0.5 hover:shadow-xl md:right-[9rem] md:top-6 ${isDarkTheme ? 'border-slate-700 bg-slate-800/90 text-slate-300' : 'border-slate-200 bg-white/90 text-slate-700'}`}
        aria-label={isDarkTheme ? '切换到浅色模式' : '切换到暗黑模式'}
      >
        {isDarkTheme ? <SunMedium size={16} /> : <Moon size={16} />}
      </button>
      {showUserMenu && (
        <div className={`absolute right-4 top-14 z-50 w-48 rounded-xl border shadow-xl py-1 md:right-6 md:top-[4.5rem] ${isDarkTheme ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'}`}
          ref={userMenuRef}
        >
          <div className={`px-4 py-3 border-b ${isDarkTheme ? 'border-slate-700' : 'border-slate-100'}`}>
            <p className={`text-sm font-semibold truncate ${isDarkTheme ? 'text-slate-200' : 'text-slate-800'}`}>LumaVest</p>
            <p className={`text-xs mt-0.5 ${isDarkTheme ? 'text-slate-500' : 'text-slate-400'}`}>本地单用户模式</p>
          </div>
          <button
            type="button"
            onClick={() => { setShowUserMenu(false); setShowSettings(true); }}
            className={`w-full flex items-center gap-3 px-4 py-2.5 text-sm transition-colors ${isDarkTheme ? 'text-slate-300 hover:bg-slate-700' : 'text-slate-600 hover:bg-slate-50'}`}
          >
            <Settings size={16} />
            设置
          </button>
        </div>
      )}
      {showSettings && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/40 backdrop-blur-sm px-4" onClick={() => setShowSettings(false)}>
          <div className={`w-full max-w-sm rounded-2xl border p-6 shadow-2xl ${isDarkTheme ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'}`} onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between mb-5">
              <h3 className={`text-lg font-semibold ${isDarkTheme ? 'text-slate-200' : 'text-slate-800'}`}>设置</h3>
              <button onClick={() => setShowSettings(false)} className={`rounded-full p-1 transition-colors ${isDarkTheme ? 'text-slate-500 hover:text-slate-300' : 'text-slate-400 hover:text-slate-600'}`}>
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M18 6L6 18M6 6l12 12"/></svg>
              </button>
            </div>
            <div className="space-y-4">
              <div>
                <p className={`text-xs font-medium mb-2 ${isDarkTheme ? 'text-slate-400' : 'text-slate-500'}`}>涨跌颜色</p>
                <div className="grid grid-cols-2 gap-2">
                  {[
                    { key: 'cn', label: '红涨绿跌', desc: '中国习惯', upColor: 'bg-rose-500', downColor: 'bg-emerald-500' },
                    { key: 'west', label: '红跌绿涨', desc: '国际习惯', upColor: 'bg-emerald-500', downColor: 'bg-rose-500' },
                  ].map((opt) => (
                    <button
                      key={opt.key}
                      type="button"
                      onClick={() => { setColorMode(opt.key); window.localStorage.setItem('stock-color-mode', opt.key); }}
                      className={`rounded-xl border p-3 text-left transition-all ${colorMode === opt.key ? (isDarkTheme ? 'border-blue-500 bg-blue-500/10' : 'border-blue-500 bg-blue-50') : (isDarkTheme ? 'border-slate-600 hover:border-slate-500' : 'border-slate-200 hover:border-slate-300')}`}
                    >
                      <p className={`text-sm font-semibold ${isDarkTheme ? 'text-slate-200' : 'text-slate-800'}`}>{opt.label}</p>
                      <p className={`text-xs mt-0.5 ${isDarkTheme ? 'text-slate-500' : 'text-slate-400'}`}>{opt.desc}</p>
                      <div className="mt-2 flex items-center gap-1.5 text-[10px]">
                        <span className={`inline-block w-3 h-3 rounded-full ${opt.upColor}`}></span>涨
                        <span className={`inline-block w-3 h-3 rounded-full ${opt.downColor}`}></span>跌
                      </div>
                      {colorMode === opt.key && (
                        <span className="mt-1.5 inline-block text-[10px] text-blue-500 font-medium">✓ 当前</span>
                      )}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 左侧：类似 TradingView 的自选股/持仓列表 */}
      <div className={`portfolio-sidebar w-full md:w-80 lg:w-96 bg-white border-r border-slate-200 flex-col h-full shrink-0 z-10 overflow-y-auto md:overflow-hidden customized-scrollbar shadow-[4px_0_24px_rgba(0,0,0,0.02)] ${isMobileDetailVisible ? 'hidden md:flex' : 'flex'}`}>
        {/* 侧边栏头部 - 账户总览 */}
        <div className="portfolio-sidebar-header p-5 border-b border-slate-200 bg-slate-50/50">
          <div className="mb-3">
            <h1 className="text-sm font-semibold text-slate-500 flex items-center gap-2">
              <Briefcase size={16} className="text-blue-600"/>
              {rawData.portfolio.name}
            </h1>
          </div>
          <div className={`hidden md:inline-flex shrink-0 items-center rounded-lg border p-1 shadow-sm ${isDarkTheme ? 'border-slate-700 bg-slate-900' : 'border-slate-200 bg-white'}`}>
              {Object.values(marketConfigs).map((market) => (
                <button
                  key={market.key}
                  type="button"
                  onClick={() => setMarketKey(market.key)}
                  className={`rounded-md px-2.5 py-1 text-[11px] font-semibold transition-colors ${marketKey === market.key ? 'bg-blue-600 text-white' : isDarkTheme ? 'text-slate-400 hover:text-white' : 'text-slate-500 hover:text-slate-900'}`}
                >
                  {market.label}
                </button>
              ))}
            </div>
          <div className={`mb-4 inline-flex md:hidden items-center rounded-lg border p-1 shadow-sm ${isDarkTheme ? 'border-slate-700 bg-slate-900' : 'border-slate-200 bg-white'}`}>
            {Object.values(marketConfigs).map((market) => (
              <button
                key={market.key}
                type="button"
                onClick={() => setMarketKey(market.key)}
                className={`rounded-md px-2.5 py-1 text-[11px] font-semibold transition-colors ${marketKey === market.key ? 'bg-blue-600 text-white' : isDarkTheme ? 'text-slate-400 hover:text-white' : 'text-slate-500 hover:text-slate-900'}`}
              >
                {market.label}
              </button>
            ))}
          </div>
          {(backendDataError || quoteError) && (
            <div className="mb-4 space-y-2">
              {backendDataError && (
                <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs font-medium text-amber-700">
                  {backendDataError}
                </div>
              )}
              {quoteError && (
                <div className="rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-xs font-medium text-sky-700">
                  {quoteError}
                </div>
              )}
            </div>
          )}
          <div className="portfolio-sidebar-assets flex justify-between items-end">
            <div>
              <p className="text-[11px] font-medium text-slate-400 uppercase tracking-wider mb-1">总资产市值</p>
              <p className="text-2xl font-bold tracking-tight text-slate-900">
                {isUpdatingPrice && summary.totalMarketValue === summary.totalInvested ? '获取中...' : formatDisplayCurrency(summary.totalMarketValue)}
              </p>
            </div>
            <div className="text-right pb-1">
              <p className="text-[11px] font-medium text-slate-400 mb-1">今日盈亏</p>
              <p className={`text-sm font-semibold ${summary.totalTodayPnl >= 0 ? pnl.upIntense : pnl.downIntense}`}>
                {summary.totalTodayPnl > 0 ? '+' : ''}{formatDisplayCurrency(summary.totalTodayPnl)}
              </p>
            </div>
          </div>

          {/* 总盈亏模块 */}
          <div className="portfolio-sidebar-summary mt-4 grid grid-cols-2 gap-3 rounded-lg border border-slate-100 bg-white p-3 shadow-sm">
            <div className="min-w-0">
              <p className="text-[11px] font-medium text-slate-400">总投入本金 <span className="lowercase font-normal text-[10px]">(含手续费)</span></p>
              <p className="mt-1 text-sm font-bold text-slate-800">{formatDisplayCurrency(summary.totalInvested)}</p>
            </div>
            <div className="min-w-0">
              <p className="text-[11px] font-medium text-slate-400">已实现盈亏</p>
              {isUpdatingPrice && summary.totalPnlAmount === 0 ? (
                <p className="mt-1 text-sm font-medium text-slate-400">...</p>
              ) : (
                <p className={`mt-1 text-sm font-bold ${summary.totalRealizedPnl >= 0 ? pnl.upIntense : pnl.downIntense}`}>
                  {summary.totalRealizedPnl > 0 ? '+' : ''}{formatDisplayCurrency(summary.totalRealizedPnl)}
                </p>
              )}
            </div>
            <div className="min-w-0">
              <p className="text-[11px] font-medium text-slate-400">未实现盈亏</p>
              {isUpdatingPrice && summary.totalPnlAmount === 0 ? (
                <p className="mt-1 text-sm font-medium text-slate-400">...</p>
              ) : (
                <p className={`mt-1 text-sm font-bold ${summary.totalUnrealizedPnl >= 0 ? pnl.upIntense : pnl.downIntense}`}>
                  {summary.totalUnrealizedPnl > 0 ? '+' : ''}{formatDisplayCurrency(summary.totalUnrealizedPnl)}
                </p>
              )}
            </div>
            <div className="min-w-0">
              <p className="text-[11px] font-medium text-slate-400">总盈亏</p>
              {isUpdatingPrice && summary.totalPnlAmount === 0 ? (
                <p className="mt-1 text-sm font-medium text-slate-400">...</p>
              ) : (
                <p className={`mt-1 text-sm font-bold ${summary.totalPnlAmount >= 0 ? pnl.upIntense : pnl.downIntense}`}>
                  {summary.totalPnlAmount > 0 ? '+' : ''}{formatDisplayCurrency(summary.totalPnlAmount)}
                  <span className="ml-1 text-[10px] opacity-80">({formatPercent(summary.totalPnlPercent)})</span>
                </p>
              )}
            </div>
          </div>

          {/* 搜索框 */}
          <div className="mt-4 relative">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              placeholder="搜索代码或名称..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full bg-white border border-slate-200 text-sm rounded-lg pl-9 pr-4 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500 transition-all"
            />
          </div>

          {/* 持仓筛选选项 */}
          <div className="portfolio-holding-filter mt-3 flex gap-1.5">
            <button
              type="button"
              onClick={() => setHoldingFilter('all')}
              className={`flex-1 rounded-md px-3 py-1.5 text-xs font-medium transition-all ${
                holdingFilter === 'all'
                  ? 'bg-blue-600 text-white shadow-sm'
                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              全部
            </button>
            <button
              type="button"
              onClick={() => setHoldingFilter('holding')}
              className={`flex-1 rounded-md px-3 py-1.5 text-xs font-medium transition-all ${
                holdingFilter === 'holding'
                  ? 'bg-blue-600 text-white shadow-sm'
                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              持仓中
            </button>
            <button
              type="button"
              onClick={() => setHoldingFilter('closed')}
              className={`flex-1 rounded-md px-3 py-1.5 text-xs font-medium transition-all ${
                holdingFilter === 'closed'
                  ? 'bg-blue-600 text-white shadow-sm'
                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              已清仓
            </button>
            <button
              type="button"
              onClick={() => setHoldingFilter('todayTrades')}
              className={`flex-1 rounded-md px-3 py-1.5 text-xs font-medium transition-all ${
                holdingFilter === 'todayTrades'
                  ? 'bg-blue-600 text-white shadow-sm'
                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              今日交易
            </button>
          </div>

          {/* 券商筛选 */}
          <div className="mt-3 flex-shrink-0">
            <select
              value={brokerFilter}
              onChange={(e) => setBrokerFilter(e.target.value)}
              className="w-full rounded-md border border-slate-200 px-2 py-1.5 text-xs bg-white focus:border-blue-300 focus:outline-none"
            >
              <option value="all">全部券商</option>
              {brokerList.map((broker) => (
                <option key={broker.id} value={broker.id}>
                  {broker.brokerName}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* 持仓列表 */}
        <div className="portfolio-holding-list flex-none overflow-visible md:flex-1 md:overflow-y-auto md:overflow-x-hidden md:customized-scrollbar">
          <div className="portfolio-holding-list-header flex text-[11px] font-medium text-slate-400 uppercase tracking-wider px-5 py-2 border-b border-slate-100 bg-white md:sticky md:top-0 md:z-10">
            <div className="flex-1">代码 / 名称</div>
            <div className="flex items-center justify-end gap-2 text-right">
              <button
                type="button"
                onClick={togglePnlSort}
                className={`inline-flex h-5 w-5 items-center justify-center rounded transition-colors ${
                  pnlSortOrder ? 'text-blue-600 hover:bg-blue-50' : 'text-slate-400 hover:bg-slate-100 hover:text-slate-600'
                }`}
                title={
                  pnlSortOrder === 'totalDesc'
                    ? '按照总盈亏倒序，点击切换为按照总盈亏顺序'
                    : pnlSortOrder === 'totalAsc'
                      ? '按照总盈亏顺序，点击切换为按照当日盈亏倒序'
                      : pnlSortOrder === 'todayDesc'
                        ? '按照当日盈亏倒序，点击切换为按照当日盈亏顺序'
                        : '按照当日盈亏顺序，点击切换为按照总盈亏倒序'
                }
                aria-label="切换盈亏排序"
              >
                <ChevronsUpDown size={13} />
              </button>
              <span>
                {pnlSortOrder === 'totalDesc'
                  ? '按照总盈亏倒序'
                  : pnlSortOrder === 'totalAsc'
                    ? '按照总盈亏顺序'
                    : pnlSortOrder === 'todayDesc'
                      ? '按照当日盈亏倒序'
                      : '按照当日盈亏顺序'}
              </span>
            </div>
          </div>

          <div className="divide-y divide-slate-50">
            {filteredItems.map(item => {
              const itemGroupKey = getHoldingGroupKey(item);
              const isActive = selectedGroupKey === itemGroupKey;
              return (
                <div
                  key={itemGroupKey}
                  onClick={() => {
                    setSelectedGroupKey(itemGroupKey);
                    setTradePage(1);
                    setIsMobileDetailVisible(true);
                  }}
                  className={`portfolio-holding-row px-5 py-3 cursor-pointer transition-colors group
                    ${isActive ? 'bg-blue-50/60' : 'hover:bg-slate-50'}`}
                >
                  <div className="portfolio-holding-row-inner flex items-start justify-between gap-4">
                  <div className="portfolio-holding-main flex flex-col relative min-w-0 flex-1 justify-between self-stretch">
                    {/* 激活指示条 */}
                    {isActive && <div className="absolute -left-5 top-0 bottom-0 w-1 bg-blue-600 rounded-r-md" />}

                    {marketKey === 'cn' ? (
                      <>
                        <div className="flex flex-wrap items-center gap-1 min-w-0">
                          <span className={`font-bold text-sm whitespace-nowrap shrink-0 ${isActive ? 'text-blue-700' : 'text-slate-800'}`}>
                            {item.shortName || item.name}
                          </span>
                          {tsellManagedWatchKeySet.has(itemGroupKey) ? (
                            <span
                              className={`inline-flex items-center rounded-full border px-1 py-0.5 text-[10px] font-semibold tracking-[0.08em] ${
                                isActive
                                  ? 'border-cyan-500/40 bg-cyan-500/12 text-cyan-700'
                                  : 'border-cyan-500/25 bg-cyan-500/8 text-cyan-600'
                              }`}
                            >
                              做T
                            </span>
                          ) : null}
                          {item.brokerId ? (
                            <span className={`inline-flex items-center rounded-full border px-1 py-0.5 text-[10px] font-semibold ${
                              isActive
                                ? 'border-purple-500/40 bg-purple-500/12 text-purple-700'
                                : 'border-purple-500/25 bg-purple-500/8 text-purple-600'
                            }`}>
                              {brokerList.find((b) => b.id === item.brokerId)?.brokerName || `券商#${item.brokerId}`}
                            </span>
                          ) : null}
                        </div>
                        <span className="text-[11px] text-slate-500 truncate mt-0.5" title={`${item.name} / ${item.symbol}`}>
                          {item.name} / {item.symbol}
                        </span>
                      </>
                    ) : (
                      <>
                        <div className="flex flex-wrap items-center gap-1 min-w-0">
                          <span className={`font-bold text-sm shrink-0 ${isActive ? 'text-blue-700' : 'text-slate-800'}`}>
                            {item.symbol}
                          </span>
                          {tsellManagedWatchKeySet.has(itemGroupKey) ? (
                            <span
                              className={`inline-flex items-center rounded-full border px-1 py-0.5 text-[10px] font-semibold tracking-[0.08em] ${
                                isActive
                                  ? 'border-cyan-500/40 bg-cyan-500/12 text-cyan-700'
                                  : 'border-cyan-500/25 bg-cyan-500/8 text-cyan-600'
                              }`}
                            >
                              做T
                            </span>
                          ) : null}
                          {item.brokerId ? (
                            <span className={`inline-flex items-center rounded-full border px-1 py-0.5 text-[10px] font-semibold ${
                              isActive
                                ? 'border-purple-500/40 bg-purple-500/12 text-purple-700'
                                : 'border-purple-500/25 bg-purple-500/8 text-purple-600'
                            }`}>
                              {brokerList.find((b) => b.id === item.brokerId)?.brokerName || `券商#${item.brokerId}`}
                            </span>
                          ) : null}
                        </div>
                        <span className="text-[11px] text-slate-500 truncate mt-0.5" title={item.name}>
                          {item.name}
                        </span>
                      </>
                    )}
                    <div className="mt-3 grid gap-1 text-[11px] leading-tight">
                      <div className="flex min-w-0 items-center justify-between gap-2">
                        <span className="shrink-0 text-slate-400">现价</span>
                        <span className="truncate font-semibold text-slate-700">{formatDisplayPrice(item.currentPrice, { hint: quoteDetails[item.symbol]?.priceHint, currencyOverride: quoteDetails[item.symbol]?.currency || activeMarket.currency })}</span>
                      </div>
                      <div className="flex min-w-0 items-center justify-between gap-2">
                        <span className="shrink-0 text-blue-400">加权</span>
                        <span className="truncate font-semibold text-blue-600">{formatDisplayPrice(item.avgCost)}</span>
                      </div>
                      <div className="flex min-w-0 items-center justify-between gap-2">
                        <span className="shrink-0 text-cyan-400">摊薄</span>
                        <span className="truncate font-semibold text-cyan-600">
                          {hasValue(item.dilutedAvgCost) ? formatDisplayPrice(item.dilutedAvgCost) : '--'}
                        </span>
                      </div>
                    </div>
                  </div>

                  <div className="portfolio-holding-metrics flex min-w-[132px] flex-col items-end justify-between self-stretch text-right">
                    <div className="flex flex-col items-end self-end text-right gap-2">
                      {/* 持仓盈亏 */}
                      <div className="flex flex-col items-end self-end text-right">
                        <p className={`text-base font-semibold leading-none ${item.pnlAmount >= 0 ? pnl.up : pnl.down}`}>
                          {item.pnlAmount > 0 ? '+' : ''}{formatDisplayCurrency(item.pnlAmount)}
                        </p>
                        <span className={`mt-1 inline-flex self-end rounded px-1.5 py-0.5 text-[9px] font-semibold leading-none ${item.pnlAmount >= 0 ? pnl.upBadge : pnl.downBadge}`}>
                          {formatPercent(item.pnlPercent)}
                        </span>
                        <span className={`mt-1 text-[11px] font-semibold leading-none ${item.todayPnl >= 0 ? pnl.up : pnl.down}`}>
                          当日 {item.todayPnl > 0 ? '+' : ''}{formatDisplayCurrency(item.todayPnl)}
                        </span>
                      </div>
                    </div>
                    <div className="mt-2 grid w-full gap-1 text-[11px] font-medium leading-tight text-slate-500">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-slate-400">已实现收益</span>
                        <span className={`truncate font-semibold ${item.realizedPnL > 0 ? pnl.up : item.realizedPnL < 0 ? pnl.down : 'text-slate-500'}`}>
                          {item.realizedPnL > 0 ? '+' : ''}{formatDisplayCurrency(item.realizedPnL)}
                        </span>
                      </div>
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-slate-400">资产</span>
                        <span className="truncate">{formatDisplayCurrency(item.marketValue)}</span>
                      </div>
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-slate-400">股数</span>
                        <span className="truncate">{formatNumber(item.totalQuantity)} 股</span>
                      </div>
                      {onAnalyzeHolding && (
                        <button
                          type="button"
                          className="mt-2 inline-flex items-center justify-center rounded-md bg-violet-600 px-2.5 py-1 text-[11px] font-semibold text-white transition hover:bg-violet-700"
                          onClick={(event) => {
                            event.stopPropagation();
                            onAnalyzeHolding({ ...item, market: marketKey });
                          }}
                          aria-label={`分析 ${item.symbol}`}
                        >
                          分析
                        </button>
                      )}
                    </div>
                  </div>
                  </div>
                </div>
              )
            })}

            {filteredItems.length === 0 && (
              <div className="p-8 text-center text-sm text-slate-400">
                未找到匹配的股票
              </div>
            )}
          </div>
        </div>
      </div>

      {/* 右侧：详细分析面板 */}
      <div className={`portfolio-detail-panel flex-1 flex-col h-full overflow-hidden ${isDarkTheme ? 'bg-slate-950' : 'bg-[#f8fafc]'} ${isMobileDetailVisible ? 'flex' : 'hidden md:flex'}`}>
        <div
          ref={detailScrollRef}
          onScroll={handleDetailScroll}
          className="flex-1 overflow-y-auto px-4 pb-4 pt-20 md:px-6 md:pb-6 md:pt-24 lg:px-8 lg:pb-8 lg:pt-24 customized-scrollbar"
        >
          {selectedData ? (
            <div className="w-full space-y-6">

              {/* 顶部：选中股票的统计数据 */}
              <div className="bg-white rounded-xl shadow-sm border border-slate-200 p-5 md:p-6">
                <div className="flex flex-col gap-5 xl:flex-row xl:items-center xl:justify-between">
                  <div className="flex items-start gap-1 min-w-0 xl:flex-1">
                    <div className="min-w-0 w-full">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="text-3xl font-bold text-slate-900 tracking-tight">
                          {marketKey === 'cn' ? (selectedData.shortName || selectedData.name) : selectedSymbol}
                        </h2>
                        {marketKey === 'cn' && (
                          <span className="px-2.5 py-1 rounded-md bg-slate-100 text-slate-500 font-medium">
                            {selectedSymbol}
                          </span>
                        )}
                        <span className="px-2.5 py-1 rounded-md bg-slate-100 text-slate-500 font-medium">
                          {getSecurityTypeLabel(selectedQuote, selectedData)}
                        </span>
                        {selectedData?.brokerId ? (
                          <span className="px-2.5 py-1 rounded-md bg-purple-50 text-purple-700 font-medium">
                            {brokerList.find((broker) => broker.id === selectedData.brokerId)?.brokerName || `券商#${selectedData.brokerId}`}
                          </span>
                        ) : null}
                      </div>
                      <p className="text-sm text-slate-500 mt-3 truncate">{selectedData.name}</p>
                      {selectedQuote && (
                        <div className="mt-4 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                          <span className="px-2 py-1 rounded-full bg-emerald-50 text-emerald-700 font-semibold">
                            {currentSession.label}
                          </span>
                          <span className="px-2 py-1 rounded-full bg-slate-100">
                            {marketStateMap[selectedQuote.marketState] || selectedQuote.marketState || '行情中'}
                          </span>
                          <span>{selectedQuote.fullExchangeName || selectedQuote.exchange}</span>
                          {selectedQuote.currency && <span>{selectedQuote.currency}</span>}
                        </div>
                      )}
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 xl:min-w-[960px] xl:max-w-[1020px] shrink-0">
                    <div className={`rounded-2xl border px-3 py-3 md:px-4 md:py-4 ${isDarkTheme ? 'border-slate-700 bg-slate-950/70' : 'border-slate-200 bg-slate-50/70'}`}>
                      <p className="text-[11px] font-medium text-slate-400 uppercase mb-2">
                        {selectedPricing.priceLabel}
                        <span className="text-[10px] lowercase hidden sm:inline ml-1">
                          (Yahoo)
                        </span>
                      </p>
                      <p className="text-lg sm:text-xl xl:text-2xl font-bold text-slate-900 leading-none">
                        {isUpdatingPrice && selectedData.currentPrice === selectedData.avgPrice ? '...' : formatDisplayPrice(selectedData.currentPrice, { hint: selectedQuote?.priceHint, currencyOverride: selectedQuote?.currency || activeMarket.currency })}
                      </p>
                      {quoteError && (
                        <span className="mt-2 inline-flex text-[10px] bg-amber-100 text-amber-700 px-1.5 py-0.5 rounded font-medium whitespace-nowrap">
                          实时行情不可用，显示后端快照价
                        </span>
                      )}
                      {selectedQuote && hasValue(selectedPricing.change) && hasValue(selectedPricing.changePercent) && (
                        <p className={`mt-2 text-[11px] sm:text-xs xl:text-sm font-semibold ${selectedPricing.change >= 0 ? pnl.up : pnl.down}`}>
                          {selectedPricing.change >= 0 ? '+' : ''}{formatDisplayPrice(selectedPricing.change, { hint: selectedQuote?.priceHint, currencyOverride: selectedQuote?.currency || activeMarket.currency })}
                          <span className="ml-1">{formatPercent(selectedPricing.changePercent)}</span>
                        </p>
                      )}
                    </div>

                    <div className={`rounded-2xl border px-3 py-3 md:px-4 md:py-4 ${isDarkTheme ? 'border-slate-700 bg-slate-950/70' : 'border-slate-200 bg-slate-50/70'}`}>
                      <p className="text-[11px] font-medium text-slate-400 uppercase mb-2 flex items-center gap-1.5">
                        加权持仓成本
                        <span className="relative">
                          <button
                            type="button"
                            onClick={() => setCostTooltipVisible((v) => !v)}
                            className="inline-flex h-3.5 w-3.5 items-center justify-center rounded-full border border-slate-300 text-[9px] leading-none text-slate-400 hover:border-slate-400 hover:text-slate-600 transition-colors"
                          >!</button>
                          {costTooltipVisible && (
                            <div className={`absolute bottom-full left-1/2 -translate-x-1/2 mb-2 z-30 w-56 rounded-xl border p-3 shadow-xl ${isDarkTheme ? 'border-slate-600 bg-slate-800' : 'border-slate-200 bg-white'}`}>
                              <p className="text-xs font-semibold text-slate-400 uppercase mb-1.5">成本口径</p>
                              <ul className="space-y-1 text-[10px] text-slate-400 leading-relaxed">
                                <li>· 买入：新成本与持仓加权平均</li>
                                <li>· 加权平均：盈利卖出成本不变，亏损卖出摊回剩余持仓</li>
                                <li>· 摊薄成本：卖出盈亏全部摊入剩余持仓成本</li>
                                <li>· 分红：成本减分红金额（摊薄）</li>
                                <li>· 送股：总成本不变，摊薄每股</li>
                              </ul>
                              <div className={`absolute left-1/2 -bottom-1 h-2 w-2 -translate-x-1/2 rotate-45 border-b border-r ${isDarkTheme ? 'border-slate-600 bg-slate-800' : 'border-slate-200 bg-white'}`}></div>
                            </div>
                          )}
                        </span>
                      </p>
                      <p className="text-lg sm:text-xl xl:text-2xl font-bold text-blue-600 leading-none">
                        {formatDisplayPrice(selectedData.avgCost)}
                      </p>
                      <p className="mt-2 text-[11px] sm:text-xs xl:text-sm font-semibold text-cyan-600">
                        摊薄 {hasValue(selectedData.dilutedAvgCost) ? formatDisplayPrice(selectedData.dilutedAvgCost) : '--'}
                      </p>
                      <p className="mt-1 text-[11px] sm:text-xs xl:text-sm font-medium text-slate-500">
                        持仓 {formatNumber(selectedData.totalQuantity)} 股
                      </p>
                    </div>

                    <div className={`rounded-2xl border px-3 py-3 md:px-4 md:py-4 ${isDarkTheme ? 'border-slate-700 bg-slate-950/70' : 'border-slate-200 bg-slate-50/70'}`}>
                      <p className="text-[11px] font-medium text-slate-400 uppercase mb-2">收益拆分</p>
                      <div className="space-y-2">
                        <div className="flex items-center justify-between gap-3">
                          <span className="text-[11px] sm:text-xs text-slate-500">已实现</span>
                          <span className={`text-sm sm:text-base font-semibold ${selectedData.realizedPnL >= 0 ? pnl.upIntense : pnl.downIntense}`}>
                            {selectedData.realizedPnL > 0 ? '+' : ''}{formatDisplayCurrency(selectedData.realizedPnL)}
                          </span>
                        </div>
                        <div className="flex items-center justify-between gap-3">
                          <span className="text-[11px] sm:text-xs text-slate-500">未实现</span>
                          <span className={`text-sm sm:text-base font-semibold ${selectedData.pnlAmount >= 0 ? pnl.upIntense : pnl.downIntense}`}>
                            {selectedData.pnlAmount > 0 ? '+' : ''}{formatDisplayCurrency(selectedData.pnlAmount)}
                          </span>
                        </div>
                      </div>
                    </div>

                    <div className={`rounded-2xl border px-3 py-3 md:px-4 md:py-4 ${isDarkTheme ? 'border-slate-700 bg-slate-950/70' : 'border-slate-200 bg-slate-50/70'}`}>
                      <p className="text-[11px] font-medium text-slate-400 uppercase mb-2">总盈亏 / 当日盈亏</p>
                      {isUpdatingPrice && selectedData.pnlAmount === 0 ? (
                        <p className="text-lg sm:text-xl xl:text-2xl font-bold text-slate-400">...</p>
                      ) : (
                        <>
                          <p className={`text-lg sm:text-xl xl:text-2xl font-bold leading-none ${(selectedData.realizedPnL + selectedData.pnlAmount) >= 0 ? pnl.upIntense : pnl.downIntense}`}>
                            {(selectedData.realizedPnL + selectedData.pnlAmount) > 0 ? '+' : ''}{formatDisplayCurrency(selectedData.realizedPnL + selectedData.pnlAmount)}
                          </p>
                          <div className="mt-2 space-y-1">
                            <p className={`text-[11px] sm:text-xs xl:text-sm font-medium ${selectedData.todayPnl >= 0 ? pnl.up : pnl.down}`}>
                              当日 {selectedData.todayPnl > 0 ? '+' : ''}{formatDisplayCurrency(selectedData.todayPnl)}
                            </p>
                            <p className={`text-[10px] sm:text-[11px] xl:text-xs font-medium ${(selectedData.realizedPnL + selectedData.pnlAmount) >= 0 ? pnl.up : pnl.down}`}>
                              {selectedData.totalCost > 0 ? formatPercent((selectedData.realizedPnL + selectedData.pnlAmount) / selectedData.totalCost * 100) : '--'}
                            </p>
                          </div>
                        </>
                      )}
                    </div>
                  </div>
                </div>
              </div>

              {/* 中间：走势图 / K线图 */}
              <div className="portfolio-chart-card bg-white rounded-2xl shadow-sm border border-slate-200 overflow-hidden">
                <div className={`border-b px-5 py-3 md:px-6 ${isDarkTheme ? 'border-slate-700 bg-slate-950/80' : 'border-slate-200 bg-slate-50/60'}`}>
                  <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
                    <div className="flex flex-wrap items-center gap-3">
                      <div className={`inline-flex items-center rounded-lg border p-1 shadow-sm ${isDarkTheme ? 'border-slate-700 bg-slate-900' : 'border-slate-200 bg-white'}`}>
                        <button
                          type="button"
                          onClick={() => setChartView('line')}
                          className={`rounded-md px-3 py-1.5 text-xs font-semibold transition-colors ${chartView === 'line' ? 'bg-slate-900 text-white' : isDarkTheme ? 'text-slate-400 hover:text-white' : 'text-slate-500 hover:text-slate-900'}`}
                        >
                          简易走势图
                        </button>
                        <button
                          type="button"
                          onClick={() => setChartView('detailed')}
                          className={`rounded-md px-3 py-1.5 text-xs font-semibold transition-colors ${chartView === 'detailed' ? 'bg-slate-900 text-white' : isDarkTheme ? 'text-slate-400 hover:text-white' : 'text-slate-500 hover:text-slate-900'}`}
                        >
                          详细走势图
                        </button>
                      </div>

                      <div className="flex items-center gap-2">
                        <BarChart3 size={16} className="text-blue-500" />
                        <span className="font-semibold text-slate-800">
                          {chartView === 'line'
                            ? '简易交易走势图'
                            : chartView === 'detailed'
                              ? `${marketKey === 'cn' ? (selectedData?.shortName || selectedData?.name || selectedSymbol) : selectedSymbol} 详细走势图`
                              : `${marketKey === 'cn' ? (selectedData?.shortName || selectedData?.name || selectedSymbol) : selectedSymbol} 历史行情`}
                        </span>
                      </div>

                      {(chartView === 'candles' || chartView === 'detailed') && klineSummary && (
                        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] font-medium">
                          <span className="font-mono text-base text-slate-900">{formatDisplayPrice(klineSummary.price, { hint: selectedQuote?.priceHint, currencyOverride: selectedQuote?.currency || activeMarket.currency })}</span>
                          <span className={klineSummary.change >= 0 ? pnl.upIntense : pnl.downIntense}>
                            {klineSummary.change >= 0 ? '+' : ''}{formatDisplayPrice(klineSummary.change, { hint: selectedQuote?.priceHint, currencyOverride: selectedQuote?.currency || activeMarket.currency })}
                          </span>
                          <span className={klineSummary.change >= 0 ? pnl.upIntense : pnl.downIntense}>
                            {formatPercent(klineSummary.changePercent)}
                          </span>
                          <span className="text-slate-500">O <span className="font-mono text-slate-700">{klineSummary.open.toFixed(2)}</span></span>
                          <span className="text-slate-500">H <span className="font-mono text-slate-700">{klineSummary.high.toFixed(2)}</span></span>
                          <span className="text-slate-500">L <span className="font-mono text-slate-700">{klineSummary.low.toFixed(2)}</span></span>
                          <span className="text-slate-500">C <span className="font-mono text-slate-700">{klineSummary.close.toFixed(2)}</span></span>
                          <span className="text-slate-500">VOL <span className="font-mono text-slate-700">{formatCompactNumber(klineSummary.volume)}</span></span>
                        </div>
                      )}
                    </div>

                    {chartView === 'candles' || chartView === 'detailed' ? (
                      <div className={`flex items-center gap-1 rounded-lg border p-1 overflow-x-auto ${isDarkTheme ? 'border-slate-700 bg-slate-900' : 'border-slate-200 bg-white'}`}>
                        {klineTimeframes.map(timeframe => (
                          <button
                            key={timeframe.key}
                            type="button"
                            onClick={() => setSelectedTimeframe(timeframe.key)}
                            className={`rounded-md px-3 py-1.5 text-xs font-semibold whitespace-nowrap transition-colors ${selectedTimeframe === timeframe.key ? 'bg-blue-600 text-white shadow-sm' : isDarkTheme ? 'text-slate-400 hover:text-white' : 'text-slate-500 hover:text-slate-900'}`}
                          >
                            {timeframe.label}
                          </button>
                        ))}
                      </div>
                    ) : (
                      <div className="flex flex-col items-start gap-2 lg:items-end">
                        <label className="relative block w-full sm:hidden">
                          <span className="sr-only">简易走势图范围</span>
                          <select
                            value={simpleChartTradeRange}
                            onChange={(event) => setSimpleChartTradeRange(event.target.value)}
                            className={`w-full appearance-none rounded-lg border px-3 py-2 pr-9 text-xs font-semibold shadow-sm ${isDarkTheme ? 'border-slate-700 bg-slate-900 text-slate-200' : 'border-slate-200 bg-white text-slate-700'}`}
                          >
                            {simpleChartTradeRangeOptions.map((option) => (
                              <option key={option.key} value={option.key}>{option.label}</option>
                            ))}
                          </select>
                          <ChevronDown className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-slate-400" size={14} />
                        </label>
                        <div className={`hidden max-w-full items-center gap-1 overflow-x-auto rounded-lg border p-1 sm:flex ${isDarkTheme ? 'border-slate-700 bg-slate-900' : 'border-slate-200 bg-white'}`}>
                          {simpleChartTradeRangeOptions.map((option) => (
                            <button
                              key={option.key}
                              type="button"
                              onClick={() => setSimpleChartTradeRange(option.key)}
                              className={`rounded-md px-3 py-1.5 text-xs font-semibold whitespace-nowrap transition-colors ${simpleChartTradeRange === option.key ? 'bg-blue-600 text-white shadow-sm' : isDarkTheme ? 'text-slate-400 hover:text-white' : 'text-slate-500 hover:text-slate-900'}`}
                            >
                              {option.label}
                            </button>
                          ))}
                        </div>
                        <div className="flex items-center gap-4 text-xs font-medium flex-wrap lg:justify-end">
                          <span className="flex items-center gap-1.5 text-slate-600">
                            <span className="w-3 border-t-2 border-[#7c3aed]"></span> 交易价格
                          </span>
                          <span className="flex items-center gap-1.5 text-slate-600">
                            <span className="w-2.5 h-2.5 rounded-full bg-rose-500"></span> 买入点
                          </span>
                          <span className="flex items-center gap-1.5 text-slate-600">
                            <span className="w-2.5 h-2.5 rounded-full bg-emerald-500"></span> 卖出点
                          </span>
                          <span className="flex items-center gap-1.5 text-slate-600">
                            <span className="w-2.5 h-2.5 rounded-full bg-amber-500"></span> 分红点
                          </span>
                          <span className="flex items-center gap-1.5 text-slate-600">
                            <span className="w-3 border-t-2 border-blue-500"></span> 加权平均成本
                          </span>
                          <span className="flex items-center gap-1.5 text-slate-600">
                            <span className="w-3 border-t-2 border-cyan-500"></span> 摊薄成本
                          </span>
                          <span className="flex items-center gap-1.5 text-slate-600">
                            <span className="w-3 border-t-2 border-dashed border-blue-500"></span> 当前加权成本
                          </span>
                          <span className="flex items-center gap-1.5 text-slate-600">
                            <span className="w-3 border-t-2 border-dashed border-cyan-500"></span> 当前摊薄成本
                          </span>
                          <span className="flex items-center gap-1.5 text-slate-600">
                            <span className="w-3 border-t-2 border-dashed border-amber-500"></span> 当前市价 {quoteError ? '(后端快照)' : ''}
                          </span>
                        </div>
                      </div>
                    )}
                  </div>
                </div>

                <div className={chartView === 'candles' ? '' : 'portfolio-chart-plot p-5 md:p-6'}>
                  {chartView === 'line' ? (
                    <div className="h-[360px] w-full">
                      <ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={360}>
                        <LineChart data={chartData} margin={{ top: 10, right: 10, left: -20, bottom: 0 }}>
                          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke={isDarkTheme ? '#475064' : '#f1f5f9'} />
                          <XAxis
                            dataKey="time"
                            tick={{ fill: isDarkTheme ? '#b8c1d9' : '#94a3b8', fontSize: 11 }}
                            tickLine={false}
                            axisLine={false}
                            dy={10}
                          />
                          <YAxis
                            domain={[
                              dataMin => Math.min(dataMin, selectedData.currentPrice, selectedData.avgCost || dataMin, hasValue(selectedData.dilutedAvgCost) ? selectedData.dilutedAvgCost : dataMin) * 0.95,
                              dataMax => Math.max(dataMax, selectedData.currentPrice, selectedData.avgCost || dataMax, hasValue(selectedData.dilutedAvgCost) ? selectedData.dilutedAvgCost : dataMax) * 1.05
                            ]}
                            tick={{ fill: isDarkTheme ? '#b8c1d9' : '#94a3b8', fontSize: 11 }}
                            tickLine={false}
                            axisLine={false}
                            tickFormatter={(val) => `${axisCurrencySymbol}${val.toFixed(2)}`}
                          />
                          <Tooltip
                            contentStyle={{ borderRadius: '8px', border: `1px solid ${isDarkTheme ? '#334155' : '#e2e8f0'}`, boxShadow: isDarkTheme ? '0 10px 30px rgb(2 6 23 / 0.55)' : '0 4px 6px -1px rgb(0 0 0 / 0.05)', fontSize: '12px', backgroundColor: isDarkTheme ? '#0f172a' : '#ffffff', color: isDarkTheme ? '#e2e8f0' : '#0f172a' }}
                            labelStyle={{ color: isDarkTheme ? '#cbd5e1' : '#0f172a' }}
                            formatter={(value, name, item) => {
                              const dataKey = item?.dataKey || name;
                              if (dataKey === 'price') {
                                return [formatDisplayPrice(value), `${item?.payload?.tradeType || '交易'}价格`];
                              }
                              if (dataKey === 'costAfterTrade' || String(dataKey).startsWith('costSeg_') || name === '加权平均成本') {
                                return [formatDisplayPrice(value), '加权平均成本'];
                              }
                              if (dataKey === 'dilutedCostAfterTrade' || String(dataKey).startsWith('dilutedCostSeg_') || name === '摊薄成本') {
                                return [formatDisplayPrice(value), '摊薄成本'];
                              }
                              return [formatDisplayPrice(value), name];
                            }}
                          />
                          {selectedData.avgCost > 0 && (
                          <ReferenceLine
                            y={selectedData.avgCost}
                            stroke={isDarkTheme ? '#93c5fd' : '#3b82f6'}
                            strokeDasharray="4 4"
                            strokeWidth={1.5}
                            label={{ position: 'insideBottomLeft', value: `加权 ${formatDisplayPrice(selectedData.avgCost)}`, fill: isDarkTheme ? '#bfdbfe' : '#3b82f6', fontSize: 11, fontWeight: 600 }}
                          />
                          )}
                          {hasValue(selectedData.dilutedAvgCost) && (
                          <ReferenceLine
                            y={selectedData.dilutedAvgCost}
                            stroke={isDarkTheme ? '#22d3ee' : '#06b6d4'}
                            strokeDasharray="4 4"
                            strokeWidth={1.5}
                            label={{ position: 'insideBottomRight', value: `摊薄 ${formatDisplayPrice(selectedData.dilutedAvgCost)}`, fill: isDarkTheme ? '#67e8f9' : '#0891b2', fontSize: 11, fontWeight: 600 }}
                          />
                          )}
                          {selectedData.currentPrice && (
                            <ReferenceLine
                              y={selectedData.currentPrice}
                              stroke={isDarkTheme ? '#fbbf24' : '#f59e0b'}
                              strokeDasharray="4 4"
                              strokeWidth={1.5}
                              label={{ position: 'insideTopLeft', value: `市价 ${formatDisplayPrice(selectedData.currentPrice, { hint: selectedQuote?.priceHint, currencyOverride: selectedQuote?.currency || activeMarket.currency })}`, fill: isDarkTheme ? '#fde68a' : '#f59e0b', fontSize: 11, fontWeight: 600 }}
                            />
                          )}
                          <Line
                            type="monotone"
                            dataKey="price"
                            name="交易价格"
                            stroke={isDarkTheme ? '#c4b5fd' : '#7c3aed'}
                            strokeWidth={isDarkTheme ? 2.8 : 2}
                            dot={<SimpleTradeDot mobile={isMobile} />}
                            activeDot={{ r: isMobile ? 4.5 : 6, stroke: '#7c3aed', strokeWidth: 0, fill: '#7c3aed' }}
                            isAnimationActive={true}
                          />
                          {costLineSegments.map((segment, segIdx) => (
                          <Line
                            key={segIdx}
                            type="monotone"
                            dataKey={`costSeg_${segIdx}`}
                            name="加权平均成本"
                            stroke={isDarkTheme ? '#60a5fa' : '#3b82f6'}
                            strokeWidth={isDarkTheme ? 2.6 : 2}
                            dot={{ r: 3, strokeWidth: 1.5, fill: isDarkTheme ? '#111827' : '#fff', stroke: isDarkTheme ? '#60a5fa' : '#3b82f6' }}
                            activeDot={{ r: 5, stroke: isDarkTheme ? '#60a5fa' : '#3b82f6', strokeWidth: 0, fill: isDarkTheme ? '#60a5fa' : '#3b82f6' }}
                            isAnimationActive={true}
                            legendType="none"
                          />
                          ))}
                          {dilutedCostLineSegments.map((segment) => (
                            <Line
                              key={segment}
                              type="monotone"
                              dataKey={segment}
                              name="摊薄成本"
                              stroke={isDarkTheme ? '#22d3ee' : '#06b6d4'}
                              strokeWidth={isDarkTheme ? 2.6 : 2}
                              dot={{ r: 3, strokeWidth: 1.5, fill: isDarkTheme ? '#111827' : '#fff', stroke: isDarkTheme ? '#22d3ee' : '#06b6d4' }}
                              activeDot={{ r: 5, stroke: isDarkTheme ? '#22d3ee' : '#06b6d4', strokeWidth: 0, fill: isDarkTheme ? '#22d3ee' : '#06b6d4' }}
                              isAnimationActive={true}
                              legendType="none"
                            />
                          ))}
                        </LineChart>
                      </ResponsiveContainer>
                    </div>
                  ) : chartView === 'detailed' ? (
                    <div className="h-[340px] w-full md:h-[420px]">
                      <ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={340}>
                        <ComposedChart data={detailedHistoryData} margin={{ top: 12, right: 14, left: -18, bottom: 0 }}>
                          <defs>
                            <linearGradient id="detailedLineFill" x1="0" y1="0" x2="0" y2="1">
                              <stop offset="0%" stopColor={isDarkTheme ? '#a78bfa' : '#ef4444'} stopOpacity={isDarkTheme ? 0.32 : 0.18} />
                              <stop offset="100%" stopColor={isDarkTheme ? '#38bdf8' : '#ef4444'} stopOpacity={isDarkTheme ? 0.05 : 0.02} />
                            </linearGradient>
                          </defs>
                          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke={isDarkTheme ? '#475064' : '#f1f5f9'} />
                          <XAxis
                            dataKey="label"
                            minTickGap={32}
                            tick={{ fill: isDarkTheme ? '#b8c1d9' : '#94a3b8', fontSize: 11 }}
                            tickLine={false}
                            axisLine={false}
                            dy={10}
                          />
                          <YAxis
                            domain={[
                              (dataMin) => {
                                const priceFloor = Math.min(dataMin, selectedData.avgCost || dataMin, hasValue(selectedData.dilutedAvgCost) ? selectedData.dilutedAvgCost : dataMin, selectedData.currentPrice || dataMin);
                                const dynamicPadding = Math.max(priceFloor * 0.015, 0.02);
                                return priceFloor - dynamicPadding;
                              },
                              (dataMax) => {
                                const priceCeiling = Math.max(dataMax, selectedData.avgCost || dataMax, hasValue(selectedData.dilutedAvgCost) ? selectedData.dilutedAvgCost : dataMax, selectedData.currentPrice || dataMax);
                                const dynamicPadding = Math.max(priceCeiling * 0.015, 0.02);
                                return priceCeiling + dynamicPadding;
                              }
                            ]}
                            tick={{ fill: isDarkTheme ? '#b8c1d9' : '#94a3b8', fontSize: 11 }}
                            tickLine={false}
                            axisLine={false}
                            tickFormatter={(val) => `${axisCurrencySymbol}${val.toFixed(marketKey === 'cn' ? 2 : 0)}`}
                          />
                          <Tooltip
                            contentStyle={{ borderRadius: '8px', border: `1px solid ${isDarkTheme ? '#334155' : '#e2e8f0'}`, boxShadow: isDarkTheme ? '0 10px 30px rgb(2 6 23 / 0.55)' : '0 4px 6px -1px rgb(0 0 0 / 0.05)', fontSize: '12px', backgroundColor: isDarkTheme ? '#0f172a' : '#ffffff', color: isDarkTheme ? '#e2e8f0' : '#0f172a' }}
                            labelFormatter={(_, payload) => payload?.[0]?.payload?.tooltipLabel || ''}
                            formatter={(value, name, item) => {
                              const dataKey = item?.dataKey || name;
                              if (dataKey === 'close') {
                                return [formatDisplayPrice(value, { hint: selectedQuote?.priceHint, currencyOverride: selectedQuote?.currency || activeMarket.currency }), '历史价格'];
                              }
                              if (dataKey === 'avgCost' || name === '加权平均成本') {
                                return [formatDisplayPrice(value), '加权平均成本'];
                              }
                              if (dataKey === 'dilutedAvgCost' || name === '摊薄成本') {
                                return [formatDisplayPrice(value), '摊薄成本'];
                              }
                              if (dataKey === 'currentPrice') {
                                return [formatDisplayPrice(value, { hint: selectedQuote?.priceHint, currencyOverride: selectedQuote?.currency || activeMarket.currency }), '当前市价'];
                              }
                              if (item?.payload?.markerText) {
                                return [`${item.payload.tradeText} · ${formatDisplayPrice(item.payload.tradePrice)} · ${formatNumber(item.payload.tradeQuantity)} 股`, '交易点'];
                              }
                              return [value, name];
                            }}
                          />
                          <Area
                            type="monotone"
                            dataKey="close"
                            stroke="none"
                            fill="url(#detailedLineFill)"
                          />
                          <Line
                            type="monotone"
                            dataKey="close"
                            name="历史价格"
                            stroke={isDarkTheme ? '#c7d2fe' : '#7c859f'}
                            strokeWidth={isDarkTheme ? 3 : 2.2}
                            dot={<DetailedMarkerDot mobile={isMobile} />}
                            activeDot={{ r: isMobile ? 3 : 4, strokeWidth: 0, fill: isDarkTheme ? '#c7d2fe' : '#7c859f' }}
                          />
                          <Line
                            type="monotone"
                            dataKey="avgCost"
                            name="加权平均成本"
                            stroke={isDarkTheme ? '#60a5fa' : '#2563eb'}
                            strokeDasharray="6 4"
                            strokeWidth={isDarkTheme ? 2.4 : 2}
                            dot={false}
                            activeDot={{ r: 4, strokeWidth: 0, fill: isDarkTheme ? '#60a5fa' : '#2563eb' }}
                            connectNulls
                          />
                          <Line
                            type="monotone"
                            dataKey="dilutedAvgCost"
                            name="摊薄成本"
                            stroke={isDarkTheme ? '#22d3ee' : '#0891b2'}
                            strokeDasharray="6 4"
                            strokeWidth={isDarkTheme ? 2.4 : 2}
                            dot={false}
                            activeDot={{ r: 4, strokeWidth: 0, fill: isDarkTheme ? '#22d3ee' : '#0891b2' }}
                            connectNulls
                          />
                          <Line
                            type="monotone"
                            dataKey="currentPrice"
                            name="当前市价"
                            stroke={isDarkTheme ? '#fbbf24' : '#f59e0b'}
                            strokeDasharray="4 4"
                            strokeWidth={isDarkTheme ? 2.4 : 2}
                            dot={false}
                            activeDot={false}
                            connectNulls
                          />
                        </ComposedChart>
                      </ResponsiveContainer>
                    </div>
                  ) : (
                    <div className="relative h-[340px] w-full overflow-hidden md:h-[420px]">
                        <div ref={chartContainerRef} className="h-full w-full" />

                        {isKlineLoading && (
                          <div className={`absolute inset-0 flex items-center justify-center backdrop-blur-sm ${isDarkTheme ? 'bg-slate-950/50' : 'bg-white/70'}`}>
                            <div className="h-8 w-8 rounded-full border-2 border-blue-200 border-t-blue-500 animate-spin" />
                          </div>
                        )}

                        {!isKlineLoading && klineError && (
                          <div className={`absolute inset-0 flex items-center justify-center backdrop-blur-sm ${isDarkTheme ? 'bg-slate-950/50' : 'bg-white/70'}`}>
                            <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 text-sm text-slate-500 shadow-sm">
                              {klineError}
                            </div>
                          </div>
                        )}
                    </div>
                  )}
                </div>
              </div>

              {/* 底部：详细购买记录 */}
              <div className="bg-white rounded-xl shadow-sm border border-slate-200 overflow-hidden">
                <div className="p-5 md:p-6 border-b border-slate-100 flex justify-between items-center bg-slate-50/30">
                  <h3 className="font-semibold text-slate-800 flex items-center gap-2">
                    <History size={18} className="text-slate-500" />
                    购买记录流水
                  </h3>
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-medium text-slate-500 bg-white border border-slate-200 px-2.5 py-1 rounded">
                      共 {currentTrades.length} 笔
                    </span>
                    <button
                      type="button"
                      onClick={openTradeSimulator}
                      className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-600 hover:border-blue-200 hover:bg-blue-50 hover:text-blue-700"
                    >
                      模拟
                    </button>
                    <button
                      type="button"
                      onClick={openNewTradeEditor}
                      className="rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700"
                    >
                      新增
                    </button>
                  </div>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left text-sm whitespace-nowrap">
                    <thead>
                      <tr className="bg-white text-slate-400 text-xs uppercase tracking-wider border-b border-slate-200">
                        <th className="px-6 py-4 font-medium">交易时间</th>
                        <th className="px-6 py-4 font-medium">方向</th>
                        <th className="px-6 py-4 font-medium text-right">成交数量</th>
                        <th className="px-6 py-4 font-medium text-right">成交价</th>
                        <th className="px-6 py-4 font-medium text-right">交易后持仓</th>
                        <th className="px-6 py-4 font-medium text-right">加权平均</th>
                        <th className="px-6 py-4 font-medium text-right">摊薄成本</th>
                        <th className="px-6 py-4 font-medium text-right">本次收益</th>
                        <th className="px-6 py-4 font-medium text-right">纯成交额</th>
                        <th className="px-6 py-4 font-medium text-right">手续费</th>
                        <th className="px-6 py-4 font-medium text-right">操作</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {pagedTrades.map((trade, tradeIndex) => {
                        const badgeClass = trade.action === 'buy'
                          ? 'bg-emerald-100 text-emerald-700'
                          : trade.action === 'sell'
                            ? 'bg-rose-100 text-rose-700'
                            : trade.action === 'dividend'
                              ? 'bg-amber-100 text-amber-700'
                              : 'bg-slate-100 text-slate-600';
                        const shouldShowTradeRealizedPnl = trade.action === 'sell' && hasValue(trade.realizedPnl);
                        const shouldShowConvertedPrice = Number(trade.convertedPrice) > 0
                          && trade.convertedPriceCurrency
                          && String(trade.convertedPriceCurrency).toUpperCase() !== String(trade.priceCurrency || '').toUpperCase();
                        const tradeMenuKey = `${getTradeRecordId(trade) ?? 'no-id'}-${trade.symbol ?? 'no-symbol'}-${trade.date ?? 'no-date'}-${trade.time ?? 'no-time'}-${tradeIndex}`;

                        return (
                        <tr key={tradeMenuKey} className="hover:bg-slate-50/80 transition-colors">
                          <td className="px-6 py-4">
                            <div className="font-medium text-slate-700">{trade.date}</div>
                            <div className="text-[11px] text-slate-400">{trade.time}</div>
                          </td>
                          <td className="px-6 py-4">
                            <span className={`inline-flex items-center px-2 py-0.5 rounded text-[11px] font-bold ${badgeClass}`}>
                              {trade.type}
                            </span>
                          </td>
                          <td className="px-6 py-4 text-right font-medium text-slate-700">
                            {formatShares(trade.quantity, marketKey).replace(' 股', '')}
                          </td>
                          <td className="px-6 py-4 text-right font-medium text-slate-900">
                            <div>{formatDisplayPrice(trade.price, { currencyOverride: trade.priceCurrency })}</div>
                            {shouldShowConvertedPrice && (
                              <div className="mt-0.5 text-[11px] font-normal text-slate-400">
                                ≈ {formatDisplayPrice(trade.convertedPrice, { currencyOverride: trade.convertedPriceCurrency })}
                              </div>
                            )}
                          </td>
                          <td className="px-6 py-4 text-right font-medium text-slate-700">
                            {formatNumber(trade.holdingAfterTrade)} 股
                          </td>
                          <td className="px-6 py-4 text-right font-medium text-purple-600">
                            {hasValue(trade.costAfterTrade) ? formatDisplayPrice(trade.costAfterTrade) : '--'}
                          </td>
                          <td className="px-6 py-4 text-right font-medium text-cyan-600">
                            {hasValue(trade.dilutedCostAfterTrade) ? formatDisplayPrice(trade.dilutedCostAfterTrade) : '--'}
                          </td>
                          <td className={`px-6 py-4 text-right font-semibold ${shouldShowTradeRealizedPnl ? (trade.realizedPnl >= 0 ? pnl.up : pnl.down) : 'text-slate-400'}`}>
                            {shouldShowTradeRealizedPnl ? `${trade.realizedPnl > 0 ? '+' : ''}${formatDisplayCurrency(trade.realizedPnl)}` : '-'}
                          </td>
                          <td className="px-6 py-4 text-right font-semibold text-slate-700">
                            {formatDisplayCurrency(trade.amount, trade.amountCurrency)}
                          </td>
                          <td className="px-6 py-4 text-right text-slate-500">
                            {formatDisplayCurrency(trade.commission, trade.commissionCurrency)}
                          </td>
                          <td className="px-6 py-4 text-right">
                            <div className="relative inline-flex">
                              <button
                                type="button"
                                onClick={() => setOpenTradeMenuId((current) => current === tradeMenuKey ? null : tradeMenuKey)}
                                className="inline-flex h-8 w-8 items-center justify-center rounded-full border border-slate-200 text-slate-500 hover:bg-slate-100"
                              >
                                <MoreHorizontal size={14} />
                              </button>
                              {openTradeMenuId === tradeMenuKey && (
                                <div className="absolute right-0 top-10 z-20 min-w-[120px] rounded-xl border border-slate-200 bg-white p-1 shadow-lg">
                                  <button
                                    type="button"
                                    onClick={() => openTradeEditor(trade)}
                                    className="block w-full rounded-lg px-3 py-2 text-left text-xs font-semibold text-slate-700 hover:bg-slate-50"
                                  >
                                    编辑
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => handleManageTradeDelete(trade)}
                                    className="block w-full rounded-lg px-3 py-2 text-left text-xs font-semibold text-rose-600 hover:bg-rose-50"
                                  >
                                    删除
                                  </button>
                                </div>
                              )}
                            </div>
                          </td>
                        </tr>
                      )})}
                    </tbody>
                  </table>
                </div>
                {currentTrades.length > 10 && (
                  <div className="flex items-center justify-between px-6 py-3 border-t border-slate-200 bg-slate-50/30 text-sm">
                    <div className="flex items-center gap-2 text-slate-500">
                      每页
                      <select
                        value={tradePageSize}
                        onChange={e => { setTradePageSize(Number(e.target.value)); setTradePage(1); }}
                        className="border border-slate-300 rounded px-2 py-1 text-xs bg-white"
                      >
                        <option value={10}>10</option>
                        <option value={15}>15</option>
                        <option value={20}>20</option>
                      </select>
                      条
                    </div>
                    <div className="flex items-center gap-1">
                      <button
                        onClick={() => setTradePage(p => Math.max(1, p - 1))}
                        disabled={safeTradePage <= 1}
                        className="px-3 py-1 rounded border border-slate-300 text-xs disabled:opacity-40 hover:bg-slate-100"
                      >上一页</button>
                      <span className="px-3 text-xs text-slate-600">{safeTradePage} / {totalTradePages}</span>
                      <button
                        onClick={() => setTradePage(p => Math.min(totalTradePages, p + 1))}
                        disabled={safeTradePage >= totalTradePages}
                        className="px-3 py-1 rounded border border-slate-300 text-xs disabled:opacity-40 hover:bg-slate-100"
                      >下一页</button>
                    </div>
                  </div>
                )}
              </div>

              {isTradeSimulatorOpen && (
                <div className="fixed inset-0 z-40 flex items-end justify-center overflow-y-auto bg-slate-950/45 px-3 pb-[max(12px,env(safe-area-inset-bottom))] pt-8 backdrop-blur-sm sm:items-center sm:px-4 sm:py-6">
                  <div className="flex w-full max-w-[38rem] flex-col overflow-hidden rounded-[28px] border border-slate-200 bg-white shadow-2xl max-h-[88dvh] sm:max-h-[92vh] sm:rounded-3xl">
                    <div className="sticky top-0 z-10 border-b border-slate-100 bg-white px-4 py-4 sm:px-6">
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0 flex-1">
                          <h3 className="text-lg font-semibold text-slate-900">模拟买入卖出</h3>
                          <p className="mt-1 text-xs leading-6 text-slate-500 sm:text-sm">
                            {marketKey === 'cn' ? (selectedData.shortName || selectedData.name) : selectedSymbol}
                            <span className="mx-1">·</span>
                            当前价 {simulatorPriceSeed === '' ? '--' : formatDisplayPrice(simulatorPriceSeed, { hint: selectedQuote?.priceHint, currencyOverride: selectedQuote?.currency || activeMarket.currency })}
                          </p>
                        </div>
                        <button
                          type="button"
                          onClick={() => setIsTradeSimulatorOpen(false)}
                          className="shrink-0 rounded-full border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-500 sm:text-sm"
                        >
                          关闭
                        </button>
                      </div>
                    </div>
                    <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-4 sm:px-6">
                      <div className="space-y-4">
                        <div className="grid grid-cols-2 gap-2 rounded-xl border border-slate-200 bg-slate-50 p-1">
                          <button
                            type="button"
                            onClick={() => setTradeSimulatorForm((current) => ({ ...current, action: 'buy' }))}
                            className={`rounded-lg px-3 py-2 text-sm font-semibold transition-colors ${tradeSimulatorForm.action === 'buy' ? 'bg-emerald-600 text-white shadow-sm' : 'text-slate-500 hover:bg-white hover:text-slate-800'}`}
                          >
                            买入
                          </button>
                          <button
                            type="button"
                            onClick={() => setTradeSimulatorForm((current) => ({ ...current, action: 'sell' }))}
                            className={`rounded-lg px-3 py-2 text-sm font-semibold transition-colors ${tradeSimulatorForm.action === 'sell' ? 'bg-rose-600 text-white shadow-sm' : 'text-slate-500 hover:bg-white hover:text-slate-800'}`}
                          >
                            卖出
                          </button>
                        </div>

                        <div className="grid grid-cols-2 gap-2 sm:gap-3">
                          <label className="block">
                            <span className="mb-1 block text-xs font-medium text-slate-400">价格</span>
                            <input
                              type="number"
                              step="0.0001"
                              min="0"
                              value={tradeSimulatorForm.price}
                              onChange={(event) => setTradeSimulatorForm((current) => ({ ...current, price: event.target.value }))}
                              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900"
                            />
                          </label>
                          <label className="block">
                            <span className="mb-1 block text-xs font-medium text-slate-400">数量</span>
                            <input
                              type="number"
                              step="0.0001"
                              min="0"
                              value={tradeSimulatorForm.quantity}
                              onChange={(event) => setTradeSimulatorForm((current) => ({ ...current, quantity: event.target.value }))}
                              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900"
                            />
                          </label>
                        </div>

                        {simulatedTradeResult?.warning && (
                          <div className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs font-medium text-amber-700">
                            {simulatedTradeResult.warning}
                          </div>
                        )}

                        <div className="grid grid-cols-2 gap-2 sm:gap-3">
                          <div className="min-w-0 rounded-xl border border-slate-200 bg-white p-3">
                            <p className="text-[11px] font-medium text-slate-400">模拟成交额</p>
                            <p className="mt-2 truncate text-sm font-bold text-slate-900 sm:text-base">
                              {simulatedTradeResult?.isValid ? formatDisplayCurrency(simulatedTradeResult.amount) : '--'}
                            </p>
                          </div>
                          <div className="min-w-0 rounded-xl border border-slate-200 bg-white p-3">
                            <p className="text-[11px] font-medium text-slate-400">交易后持仓</p>
                            <p className="mt-2 truncate text-sm font-bold text-slate-900 sm:text-base">
                              {simulatedTradeResult ? formatShares(simulatedTradeResult.nextQuantity, marketKey) : '--'}
                            </p>
                          </div>
                          <div className="min-w-0 rounded-xl border border-slate-200 bg-white p-3">
                            <p className="text-[11px] font-medium text-slate-400">本次收益</p>
                            <p className={`mt-2 truncate text-sm font-bold sm:text-base ${simulatedTradeResult?.action === 'sell' && simulatedTradeResult?.isValid ? (simulatedTradeResult.realizedPnl >= 0 ? pnl.up : pnl.down) : 'text-slate-400'}`}>
                              {simulatedTradeResult?.action === 'sell' && simulatedTradeResult?.isValid
                                ? `${simulatedTradeResult.realizedPnl > 0 ? '+' : ''}${formatDisplayCurrency(simulatedTradeResult.realizedPnl)}`
                                : '-'}
                            </p>
                          </div>
                          <div className="col-span-2 min-w-0 rounded-xl border border-blue-100 bg-blue-50/70 p-3 sm:p-4">
                            <p className="text-xs font-semibold text-blue-500">加权平均成本</p>
                            <div className="mt-3 flex items-end justify-between gap-3">
                              <div className="min-w-0">
                                <p className="text-[11px] font-medium text-slate-400">当前</p>
                                <p className="mt-1 truncate text-sm font-semibold text-slate-600">{formatDisplayPrice(simulatedTradeResult?.previousAvgCost ?? selectedData.avgCost)}</p>
                              </div>
                              <ArrowRight size={16} className="mb-1 shrink-0 text-blue-300" />
                              <div className="min-w-0 text-right">
                                <p className="text-[11px] font-medium text-slate-400">模拟后</p>
                                <p className="mt-1 truncate text-lg font-bold text-blue-600 sm:text-xl">
                                  {simulatedTradeResult?.isValid ? formatDisplayPrice(simulatedTradeResult.nextAvgCost) : '--'}
                                </p>
                              </div>
                            </div>
                          </div>
                          <div className="col-span-2 min-w-0 rounded-xl border border-cyan-100 bg-cyan-50/70 p-3 sm:p-4">
                            <p className="text-xs font-semibold text-cyan-600">摊薄成本</p>
                            <div className="mt-3 flex items-end justify-between gap-3">
                              <div className="min-w-0">
                                <p className="text-[11px] font-medium text-slate-400">当前</p>
                                <p className="mt-1 truncate text-sm font-semibold text-slate-600">
                                  {hasValue(simulatedTradeResult?.previousDilutedCost) ? formatDisplayPrice(simulatedTradeResult.previousDilutedCost) : '--'}
                                </p>
                              </div>
                              <ArrowRight size={16} className="mb-1 shrink-0 text-cyan-300" />
                              <div className="min-w-0 text-right">
                                <p className="text-[11px] font-medium text-slate-400">模拟后</p>
                                <p className="mt-1 truncate text-lg font-bold text-cyan-600 sm:text-xl">
                                  {simulatedTradeResult?.isValid ? formatDisplayPrice(simulatedTradeResult.nextDilutedCost) : '--'}
                                </p>
                              </div>
                            </div>
                          </div>
                        </div>
                      </div>
                    </div>
                    <div className="sticky bottom-0 border-t border-slate-100 bg-white px-4 py-3 sm:px-6">
                      <button
                        type="button"
                        onClick={() => setIsTradeSimulatorOpen(false)}
                        className="w-full rounded-xl bg-slate-900 px-4 py-3 text-sm font-semibold text-white hover:bg-slate-800"
                      >
                        完成
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {isTradeEditorOpen && (
                <div className="fixed inset-0 z-40 flex items-end justify-center overflow-y-auto bg-slate-950/45 px-3 pb-[max(12px,env(safe-area-inset-bottom))] pt-8 backdrop-blur-sm sm:items-center sm:px-4 sm:py-6">
                  <div className="flex w-full max-w-[42rem] flex-col overflow-hidden rounded-[28px] border border-slate-200 bg-white shadow-2xl max-h-[88dvh] sm:max-h-[92vh] sm:rounded-3xl">
                    <div className="sticky top-0 z-10 border-b border-slate-100 bg-white px-4 py-4 sm:px-6">
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0 flex-1">
                          <h3 className="text-lg font-semibold text-slate-900">{tradeEditorForm.tradeUid ? '编辑交易流水' : '新增交易流水'}</h3>
                          <p className="mt-1 text-xs leading-6 text-slate-500 sm:text-sm">
                            {tradeEditorForm.tradeUid
                              ? '保存后会联动重算这只股票的成本价、收益和持仓。'
                              : '已自动回填当前股票代码和当前时间，唯一交易标识将由后端自动生成，保存后会联动重算这只股票的成本价、收益和持仓。'}
                          </p>
                        </div>
                        <button
                          type="button"
                          onClick={() => setIsTradeEditorOpen(false)}
                          className="shrink-0 rounded-full border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-500 sm:text-sm"
                        >
                          关闭
                        </button>
                      </div>
                    </div>
                    <form onSubmit={handleTradeEditorSubmit} className="flex min-h-0 flex-1 flex-col">
                      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-4 sm:px-6">
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                          <label className="block sm:col-span-2">
                            <span className="mb-1 block text-xs font-medium text-slate-400">股票代码</span>
                            <input
                              type="text"
                              value={tradeEditorForm.symbol}
                              onChange={(event) => setTradeEditorForm((current) => ({ ...current, symbol: event.target.value }))}
                              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900"
                            />
                            {tradeEditorForm.symbol && (() => {
                              const matched = rawData?.securities?.[tradeEditorForm.symbol.toUpperCase()];
                              return matched ? (
                                <div className="mt-1 text-xs text-slate-500">
                                  {matched.shortName || matched.name}
                                  {matched.currency ? ` · ${matched.currency}` : ''}
                                </div>
                              ) : null;
                            })()}
                          </label>

                          <label className="block">
                            <span className="mb-1 block text-xs font-medium text-slate-400">交易日期</span>
                            <input
                              type="date"
                              value={tradeEditorForm.tradeDate}
                              onChange={(event) => setTradeEditorForm((current) => ({ ...current, tradeDate: event.target.value }))}
                              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900"
                            />
                          </label>
                          <label className="block">
                            <span className="mb-1 block text-xs font-medium text-slate-400">交易时间</span>
                            <input
                              type="time"
                              step="1"
                              value={tradeEditorForm.tradeTime}
                              onChange={(event) => setTradeEditorForm((current) => ({ ...current, tradeTime: event.target.value }))}
                              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900"
                            />
                          </label>

                          <label className="block">
                            <span className="mb-1 block text-xs font-medium text-slate-400">类型</span>
                            <select
                              value={tradeEditorForm.type}
                              onChange={(event) => setTradeEditorForm((current) => ({ ...current, type: event.target.value }))}
                              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900"
                            >
                              {ensureOptionValue(tradeEditorForm.type, TRADE_TYPE_OPTIONS).map((option) => (
                                <option key={option} value={option}>{option}</option>
                              ))}
                            </select>
                          </label>
                          <label className="block">
                            <span className="mb-1 block text-xs font-medium text-slate-400">方向</span>
                            <select
                              value={tradeEditorForm.orderType}
                              onChange={(event) => setTradeEditorForm((current) => ({ ...current, orderType: event.target.value }))}
                              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900"
                            >
                              {ensureOptionValue(tradeEditorForm.orderType, TRADE_DIRECTION_OPTIONS).map((option) => (
                                <option key={option} value={option}>{option}</option>
                              ))}
                            </select>
                          </label>

                          <label className="block">
                            <span className="mb-1 block text-xs font-medium text-slate-400">数量</span>
                            <input
                              type="number"
                              step="0.0001"
                              value={tradeEditorForm.quantity}
                              onChange={(event) => setTradeEditorForm((current) => ({ ...current, quantity: event.target.value }))}
                              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900"
                            />
                          </label>
                          <label className="block">
                            <span className="mb-1 block text-xs font-medium text-slate-400">价格</span>
                            <input
                              type="number"
                              step="0.0001"
                              value={tradeEditorForm.price}
                              onChange={(event) => setTradeEditorForm((current) => ({ ...current, price: event.target.value }))}
                              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900"
                            />
                          </label>

                          <label className="block">
                            <span className="mb-1 block text-xs font-medium text-slate-400">纯成交额</span>
                            <input
                              type="number"
                              step="0.0001"
                              value={tradeEditorForm.amount}
                              onChange={(event) => setTradeEditorForm((current) => ({ ...current, amount: event.target.value }))}
                              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900"
                            />
                          </label>
                          <label className="block">
                            <span className="mb-1 block text-xs font-medium text-slate-400">手续费</span>
                            <input
                              type="number"
                              step="0.0001"
                              value={tradeEditorForm.commission}
                              onChange={(event) => setTradeEditorForm((current) => ({ ...current, commission: event.target.value }))}
                              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900"
                            />
                          </label>

                          <label className="block sm:col-span-2">
                            <span className="mb-1 block text-xs font-medium text-slate-400">备注</span>
                            <input
                              type="text"
                              value={tradeEditorForm.note}
                              onChange={(event) => setTradeEditorForm((current) => ({ ...current, note: event.target.value }))}
                              className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-900"
                            />
                          </label>
                        </div>
                      </div>
                      <div className="sticky bottom-0 border-t border-slate-100 bg-white px-4 py-3 sm:px-6">
                        <div className="grid grid-cols-2 gap-3">
                          <button type="button" onClick={() => setIsTradeEditorOpen(false)} className="rounded-xl border border-slate-200 px-4 py-3 text-sm font-semibold text-slate-600">取消</button>
                          <button type="submit" className="rounded-xl bg-blue-600 px-4 py-3 text-sm font-semibold text-white">保存并重算</button>
                        </div>
                      </div>
                    </form>
                  </div>
                </div>
              )}

            </div>
          ) : (
            <div className="flex-1 flex items-center justify-center text-slate-400 flex-col gap-3 h-full">
              <Activity size={48} className="text-slate-200" />
              <p>请在左侧列表中选择一只股票以查看详情</p>
            </div>
          )}
        </div>
        {selectedData && showMobileBackToTop && (
          <button
            type="button"
            onClick={scrollMobileDetailToTop}
            className={`absolute bottom-[max(1rem,env(safe-area-inset-bottom))] right-4 z-30 inline-flex h-11 w-11 items-center justify-center rounded-full border shadow-xl backdrop-blur transition-all hover:-translate-y-0.5 active:scale-95 md:hidden ${isDarkTheme ? 'border-slate-700 bg-slate-800/90 text-slate-200' : 'border-slate-200 bg-white/90 text-slate-700 shadow-slate-200/60'}`}
            aria-label="返回顶部"
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="m18 15-6-6-6 6" />
              <path d="M12 9v12" />
              <path d="M5 3h14" />
            </svg>
          </button>
        )}
        <button
          type="button"
          onClick={openNewTradeEditor}
          className={`fixed bottom-[max(1.25rem,env(safe-area-inset-bottom))] right-5 z-30 inline-flex h-14 items-center gap-2 rounded-full px-5 text-sm font-semibold text-white shadow-xl shadow-blue-600/25 transition-all hover:-translate-y-0.5 hover:bg-blue-700 active:scale-95 ${isDarkTheme ? 'bg-blue-600' : 'bg-blue-600'}`}
          aria-label="添加股票买入卖出记录"
          title="添加股票买入卖出记录"
        >
          <Plus size={20} strokeWidth={2.5} />
          <span>添加交易</span>
        </button>
      </div>

      {/* 隐藏系统默认滚动条的辅助样式 */}
      <style dangerouslySetInnerHTML={{__html: `
        .customized-scrollbar::-webkit-scrollbar {
          width: 6px;
          height: 6px;
        }
        .customized-scrollbar::-webkit-scrollbar-track {
          background: transparent;
        }
        .customized-scrollbar::-webkit-scrollbar-thumb {
          background-color: #cbd5e1;
          border-radius: 20px;
        }
      `}} />
    </div>
  );

}
