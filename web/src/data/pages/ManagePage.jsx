import React from 'react';

/**
 * 交易录入管理页。
 * @param {{ctx: object, isModal?: boolean}} props ctx 由 App.jsx 注入，包含券商/证券/交易表单状态和提交、编辑、删除处理函数。
 */
export default function ManagePage({ ctx, isModal = false }) {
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
    closeManageModal,
    ComposedChart,
    computeBackendPortfolioMetrics,
    computePortfolioMetrics,
    computeTsellMetrics,
    copyManageSamplePreview,
    costLineSegments,
    costTooltipVisible,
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
    handleRepairLedger,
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
    LogOut,
    manageActiveTab,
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

    return (
      <div
        className={isModal ? 'fixed inset-0 z-[100] flex items-start justify-center overflow-y-auto bg-black/60 p-3 backdrop-blur-sm md:p-6' : ''}
        onMouseDown={isModal ? (event) => { if (event.target === event.currentTarget) closeManageModal?.(); } : undefined}
      >
      <div className={isModal ? 'w-full max-w-[1500px] overflow-hidden rounded-3xl shadow-2xl' : ''}>
      <div className={`portfolio-app ${isDarkTheme ? 'portfolio-theme-dark' : 'portfolio-theme-light'} min-h-[100dvh] ${isDarkTheme ? 'bg-slate-950 text-slate-100' : 'bg-slate-50 text-slate-900'}`}>
        <button
          type="button"
          onClick={() => setTheme(isDarkTheme ? 'light' : 'dark')}
          className={`fixed right-4 top-4 z-30 inline-flex items-center justify-center rounded-full border w-9 h-9 shadow-lg backdrop-blur ${isDarkTheme ? 'border-slate-700 bg-slate-800 text-slate-300' : 'border-slate-200 bg-white/90 text-slate-900'}`}
        >
          {isDarkTheme ? <SunMedium size={16} /> : <Moon size={16} />}
        </button>

        <div className="mx-auto max-w-7xl px-2 py-3 sm:px-4 md:px-6 lg:px-8">
          <div className={`mb-4 md:mb-6 rounded-2xl md:rounded-3xl border p-3 sm:p-4 md:p-6 shadow-sm ${isDarkTheme ? 'border-slate-800 bg-slate-900' : 'border-slate-200 bg-white'}`}>
            <div className="flex flex-wrap items-start justify-between gap-2 sm:gap-3">
              <div className="min-w-0 flex-1">
                <p className="text-[10px] sm:text-xs font-semibold uppercase tracking-[0.2em] text-blue-500">Trade Management</p>
                <h1 className="mt-1 text-lg sm:text-xl md:text-2xl font-bold">{isModal ? '录入投资数据' : '交易录入管理页'}</h1>
                <p className={`mt-1 sm:mt-2 text-xs sm:text-sm hidden sm:block ${isDarkTheme ? 'text-slate-400' : 'text-slate-500'}`}>
                  管理券商、证券和交易。
                </p>
              </div>
              <div className="flex flex-nowrap items-center gap-1.5 sm:gap-2 shrink-0">
                {isModal ? (
                  <button type="button" onClick={closeManageModal} className={`rounded-full border px-2.5 py-1.5 sm:px-4 sm:py-2 text-xs sm:text-sm font-semibold whitespace-nowrap ${isDarkTheme ? 'border-slate-700 bg-slate-900 text-slate-200' : 'border-slate-200 bg-white text-slate-700'}`}>关闭</button>
                ) : (
                  <a href="/" className={`rounded-full border px-2.5 py-1.5 sm:px-4 sm:py-2 text-xs sm:text-sm font-semibold whitespace-nowrap ${isDarkTheme ? 'border-slate-700 bg-slate-900 text-slate-200' : 'border-slate-200 bg-white text-slate-700'}`}>返回</a>
                )}
              </div>
            </div>
            <div className={`mt-3 sm:mt-4 border-y py-2 text-xs ${isDarkTheme ? 'border-slate-800 text-slate-400' : 'border-slate-200 text-slate-500'}`}>
              <div className="flex items-center gap-6">
                <span>券商数 <strong className={isDarkTheme ? 'text-slate-100' : 'text-slate-900'}>{brokerList.length}</strong></span>
                <span>交易数 <strong className={isDarkTheme ? 'text-slate-100' : 'text-slate-900'}>{manageTrades.length}</strong></span>
              </div>
              <div className={`mt-1 truncate ${backendDataError ? 'text-amber-500' : 'text-emerald-500'}`}>
                后端状态：{backendDataError || '已连接'}
              </div>
            </div>
            {/* Sub-nav */}
            <div className={`mt-3 sm:mt-4 inline-flex flex-wrap rounded-full border p-0.5 sm:p-1 shadow-sm ${isDarkTheme ? 'border-slate-700 bg-slate-800' : 'border-slate-200 bg-white'}`}>
              {[
                { key: 'brokers', label: '券商管理' },
                { key: 'securities', label: '证券管理' },
                { key: 'trades', label: '交易流水' },
              ].map((tab) => (
                <button key={tab.key} type="button" onClick={() => setManageActiveTab(tab.key)}
                  className={`rounded-full px-2.5 py-1 sm:px-3 sm:py-1.5 md:px-4 md:py-2 text-xs md:text-sm font-semibold transition whitespace-nowrap ${manageActiveTab === tab.key ? 'bg-blue-600 text-white' : isDarkTheme ? 'text-slate-400 hover:text-slate-200' : 'text-slate-500 hover:text-slate-900'}`}
                >{tab.label}</button>
              ))}
            </div>
            <div className="mt-3 sm:mt-4 flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={handleRepairLedger}
                className="rounded-lg bg-cyan-600 px-3 py-2 text-xs font-semibold text-white hover:bg-cyan-700"
              >
                一键重算成本
              </button>
              <span className={`text-xs ${isDarkTheme ? 'text-slate-400' : 'text-slate-500'}`}>
                保存后自动重算成本与持仓。
              </span>
            </div>
            {manageSubmitState.message && (
              <div className={`mt-3 sm:mt-4 rounded-2xl border px-3 py-2 sm:px-4 sm:py-3 text-xs sm:text-sm font-medium ${manageSubmitState.type === 'error' ? 'border-rose-300 bg-rose-50 text-rose-700' : 'border-emerald-300 bg-emerald-50 text-emerald-700'}`}>
                {manageSubmitState.message}
              </div>
            )}
            {brokerSubmitState.message && (
              <div className={`mt-3 sm:mt-4 rounded-2xl border px-3 py-2 sm:px-4 sm:py-3 text-xs sm:text-sm font-medium ${brokerSubmitState.type === 'error' ? 'border-rose-300 bg-rose-50 text-rose-700' : 'border-emerald-300 bg-emerald-50 text-emerald-700'}`}>
                {brokerSubmitState.message}
              </div>
            )}
          </div>

          {/* --- Content Area --- */}
          {manageActiveTab === 'brokers' && (
            <div className="grid gap-3 sm:gap-4 md:gap-6 lg:grid-cols-[1fr_2fr]">
              <form onSubmit={handleBrokerSubmit} className={`rounded-2xl sm:rounded-3xl border p-3 sm:p-5 shadow-sm ${isDarkTheme ? 'border-slate-800 bg-slate-900' : 'border-slate-200 bg-white'}`}>
                <h2 className="text-base sm:text-lg font-semibold">{brokerEditId ? '编辑券商' : '新增券商'}</h2>
                <div className="mt-3 sm:mt-4 space-y-2.5 sm:space-y-3">
                  <p className={`rounded-xl border px-3 py-2 text-xs leading-5 ${isDarkTheme ? 'border-slate-700 bg-slate-950 text-slate-400' : 'border-slate-200 bg-slate-50 text-slate-500'}`}>
                    同一券商可添加多个账户。
                  </p>
                  <label className="block">
                    <span className="mb-1 block text-xs font-medium text-slate-400">市场</span>
                    <select value={brokerForm.market || marketKey} onChange={(e) => setBrokerForm((c) => ({ ...c, market: e.target.value }))} className={`w-full rounded-xl border px-3 py-2 text-sm ${isDarkTheme ? 'border-slate-700 bg-slate-950 text-slate-100' : 'border-slate-200 bg-white text-slate-900'}`}>
                      {Object.values(marketConfigs).map((market) => <option key={market.key} value={market.key}>{market.label}</option>)}
                    </select>
                  </label>
                  {[
                    ['brokerName', '券商名称'],
                    ['accountName', '账户名称'],
                  ].map(([key, label]) => (
                    <label key={key} className="block">
                      <span className="mb-1 block text-xs font-medium text-slate-400">{label}</span>
                      <input
                        value={brokerForm[key]}
                        onChange={(e) => setBrokerForm((c) => ({ ...c, [key]: e.target.value }))}
                        className={`w-full rounded-xl border px-3 py-2 text-sm ${isDarkTheme ? 'border-slate-700 bg-slate-950 text-slate-100' : 'border-slate-200 bg-white text-slate-900'}`}
                      />
                    </label>
                  ))}
                </div>
                <div className="mt-4 flex gap-2">
                  <button type="submit" className="flex-1 rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white">{brokerEditId ? '更新' : '创建'}</button>
                  {brokerEditId && <button type="button" onClick={resetBrokerForm} className="flex-1 rounded-xl border px-4 py-2.5 text-sm font-semibold border-slate-200 text-slate-600">取消</button>}
                </div>
              </form>
              <div className={`rounded-2xl sm:rounded-3xl border p-3 sm:p-5 shadow-sm ${isDarkTheme ? 'border-slate-800 bg-slate-900' : 'border-slate-200 bg-white'}`}>
                <h2 className="mb-3 sm:mb-4 text-base sm:text-lg font-semibold">券商列表 ({brokerList.length})</h2>
                <div className="space-y-2 max-h-[400px] sm:max-h-[500px] overflow-y-auto">
                  {brokerList.map((b) => (
                    <div key={b.id} className={`flex items-center justify-between rounded-xl border p-3 ${isDarkTheme ? 'border-slate-800 bg-slate-950' : 'border-slate-200 bg-slate-50'}`}>
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-sm">{b.brokerName}</span>
                          <span className="text-xs text-slate-400">{b.accountName || '未命名账户'}</span>
                        </div>
                        <div className="text-xs text-slate-400 mt-1">内部编号：{b.internalId || b.id} · {b.currency || '—'}</div>
                      </div>
                      <div className="flex gap-2">
                        <button type="button" onClick={() => handleBrokerEdit(b)} className="text-xs text-blue-500 hover:underline">编辑</button>
                        <button type="button" onClick={() => handleBrokerDelete(b.id)} className="text-xs text-rose-500 hover:underline">删除</button>
                      </div>
                    </div>
                  ))}
                  {brokerList.length === 0 && <p className="text-sm text-slate-400 py-8 text-center">暂无券商，请新增</p>}
                </div>
              </div>
            </div>
          )}

          {manageActiveTab === 'securities' && (
            <form onSubmit={handleManageSecuritySubmit} className={`w-full max-w-3xl rounded-2xl sm:rounded-3xl border p-3 sm:p-5 shadow-sm ${isDarkTheme ? 'border-slate-800 bg-slate-900' : 'border-slate-200 bg-white'}`}>
              <h2 className="text-base sm:text-lg font-semibold">证券信息</h2>
              <div className="mt-3 grid gap-2.5 sm:mt-4 sm:grid-cols-2 sm:gap-3">
                <label className="block">
                  <span className="mb-1 block text-xs font-medium text-slate-400">市场</span>
                  <select value={manageSecurityForm.market || marketKey} onChange={(e) => setManageSecurityForm((c) => ({ ...c, market: e.target.value }))} className={`w-full rounded-xl border px-3 py-2 text-sm ${isDarkTheme ? 'border-slate-700 bg-slate-950 text-slate-100' : 'border-slate-200 bg-white text-slate-900'}`}>
                    {Object.values(marketConfigs).map((market) => <option key={market.key} value={market.key}>{market.label}</option>)}
                  </select>
                </label>
                {[['symbol', '代码'],['apiSymbol', '行情代码'],['shortName', '简称'],['englishName', '英文名'],['name', '全称'],['currency', '币种']].map(([key, label]) => (
                  <label key={key} className="block">
                    <span className="mb-1 block text-xs font-medium text-slate-400">{label}</span>
                    <input value={manageSecurityForm[key]} onChange={(e) => setManageSecurityForm((c) => ({ ...c, [key]: e.target.value }))} className={`w-full rounded-xl border px-3 py-2 text-sm ${isDarkTheme ? 'border-slate-700 bg-slate-950 text-slate-100' : 'border-slate-200 bg-white text-slate-900'}`} />
                  </label>
                ))}
              </div>
              <button type="submit" className="mt-4 w-full rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white">保存证券</button>
            </form>
          )}

          {manageActiveTab === 'trades' && (
            <div className="grid min-w-0 items-start gap-3 sm:gap-4 md:gap-6 lg:grid-cols-[minmax(0,0.92fr)_minmax(0,1.08fr)]">
              <div className="min-w-0 space-y-4 sm:space-y-6">
              <form onSubmit={handleManageTradeSubmit} className={`min-w-0 overflow-hidden rounded-2xl sm:rounded-3xl border p-3 sm:p-5 shadow-sm ${isDarkTheme ? 'border-slate-800 bg-slate-900' : 'border-slate-200 bg-white'}`}>
                <div className="flex items-center justify-between gap-2 sm:gap-3">
                  <h2 className="text-base sm:text-lg font-semibold">交易流水</h2>
                  <button type="button" onClick={resetManageTradeForm} className={`rounded-full border px-2.5 py-1 sm:px-3 sm:py-1 text-xs font-semibold whitespace-nowrap ${isDarkTheme ? 'border-slate-700 text-slate-300' : 'border-slate-200 text-slate-600'}`}>新建一笔</button>
                </div>
                <label className="mt-4 block">
                  <span className="mb-1 block text-xs font-medium text-slate-400">股票代码</span>
                  <div className="relative">
                    <input
                      type="text"
                      value={manageTradeForm.symbol}
                      onChange={(event) => setManageTradeForm((current) => ({ ...current, symbol: event.target.value }))}
                      onFocus={() => setIsManageTradeSymbolMenuOpen(true)}
                      onBlur={() => setTimeout(() => setIsManageTradeSymbolMenuOpen(false), 150)}
                      placeholder="输入代码或名称搜索..."
                      className={`w-full rounded-xl border px-3 py-2 text-sm ${isDarkTheme ? 'border-slate-700 bg-slate-950 text-slate-100' : 'border-slate-200 bg-white text-slate-900'}`}
                    />
                    {isManageTradeSymbolMenuOpen && manageTradeSymbolSuggestions.length > 0 && (
                      <div className={`absolute z-20 mt-2 max-h-64 w-full overflow-auto rounded-2xl border shadow-xl ${isDarkTheme ? 'border-slate-700 bg-slate-950' : 'border-slate-200 bg-white'}`}>
                        {manageTradeSymbolSuggestions.map((security) => {
                          const displayLabel = marketKey === 'cn'
                            ? `${security.symbol}（${security.shortName || security.name || security.symbol}）`
                            : security.symbol;
                          return (
                            <button
                              key={`${marketKey}-${security.symbol}`}
                              type="button"
                              onMouseDown={(event) => {
                                event.preventDefault();
                                setManageTradeForm((current) => ({ ...current, symbol: String(security.symbol || '') }));
                                setIsManageTradeSymbolMenuOpen(false);
                              }}
                              className={`flex w-full items-center justify-between px-3 py-2 text-left text-sm transition ${isDarkTheme ? 'text-slate-100 hover:bg-slate-900' : 'text-slate-900 hover:bg-slate-50'}`}
                            >
                              <span className="truncate">{displayLabel}</span>
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                  {manageTradeForm.symbol && (() => {
                    const matched = manageTradeSymbolSuggestions.find(s => s.symbol === manageTradeForm.symbol.toUpperCase());
                    return matched ? (
                      <div className={`mt-1 text-xs ${isDarkTheme ? 'text-slate-400' : 'text-slate-500'}`}>
                        {matched.shortName || matched.name}
                        {matched.currency ? ` · ${matched.currency}` : ''}
                      </div>
                    ) : null;
                  })()}
                </label>
                <div className="mt-3 sm:mt-4 grid gap-2 sm:gap-3 grid-cols-1 sm:grid-cols-2">
                  {[
                    ['market', '市场'],
                    ['tradeDate', '交易日期'],
                    ['tradeTime', '交易时间'],
                    ['brokerId', '券商'],
                    ['type', '类型'],
                    ['orderType', '方向'],
                    ['quantity', '数量'],
                    ['price', '价格'],
                    ['priceCurrency', '价格币种'],
                    ['convertedPrice', '折算均价'],
                    ['convertedPriceCurrency', '折算均价币种'],
                    ['amount', '成交金额'],
                    ['amountCurrency', '成交额币种'],
                    ['commission', '手续费'],
                    ['commissionCurrency', '手续费币种'],
                    ['note', '备注'],
                  ].map(([key, label]) => (
                    <label key={key} className={`block ${(key === 'tradeDate' || key === 'tradeTime') ? 'col-span-2' : ''}`}>
                      <span className="mb-1 block text-xs font-medium text-slate-400">{label}</span>
                      {key === 'market' ? (
                        <select value={manageTradeForm[key]} onChange={(event) => setManageTradeForm((current) => ({ ...current, market: event.target.value }))} className={`w-full rounded-xl border px-3 py-2 text-sm ${isDarkTheme ? 'border-slate-700 bg-slate-950 text-slate-100' : 'border-slate-200 bg-white text-slate-900'}`}>
                          {Object.values(marketConfigs).map((market) => <option key={market.key} value={market.key}>{market.label}</option>)}
                        </select>
                      ) : key === 'brokerId' ? (
                        <select
                          value={manageTradeForm[key]}
                          onChange={(event) => setManageTradeForm((current) => ({ ...current, [key]: event.target.value }))}
                          className={`w-full rounded-xl border px-3 py-2 text-sm ${isDarkTheme ? 'border-slate-700 bg-slate-950 text-slate-100' : 'border-slate-200 bg-white text-slate-900'}`}
                        >
                          <option value="">选择券商</option>
                          {brokerList.map((broker) => (
                            <option key={broker.id} value={broker.id}>{broker.brokerName}</option>
                          ))}
                        </select>
                      ) : key === 'type' ? (
                        <select
                          value={manageTradeForm[key]}
                          onChange={(event) => setManageTradeForm((current) => ({ ...current, [key]: event.target.value }))}
                          className={`w-full rounded-xl border px-3 py-2 text-sm ${isDarkTheme ? 'border-slate-700 bg-slate-950 text-slate-100' : 'border-slate-200 bg-white text-slate-900'}`}
                        >
                          {ensureOptionValue(manageTradeForm[key], TRADE_TYPE_OPTIONS).map((option) => (
                            <option key={option} value={option}>{option}</option>
                          ))}
                        </select>
                      ) : key === 'orderType' ? (
                        <select
                          value={manageTradeForm[key]}
                          onChange={(event) => setManageTradeForm((current) => ({ ...current, [key]: event.target.value }))}
                          className={`w-full rounded-xl border px-3 py-2 text-sm ${isDarkTheme ? 'border-slate-700 bg-slate-950 text-slate-100' : 'border-slate-200 bg-white text-slate-900'}`}
                        >
                          {ensureOptionValue(manageTradeForm[key], TRADE_DIRECTION_OPTIONS).map((option) => (
                            <option key={option} value={option}>{option}</option>
                          ))}
                        </select>
                      ) : (
                        <input
                          type={key === 'tradeDate' ? 'date' : key === 'tradeTime' ? 'time' : ['quantity', 'price', 'amount', 'commission'].includes(key) ? 'number' : 'text'}
                          step={key === 'tradeTime' ? '1' : ['quantity', 'price', 'amount', 'commission'].includes(key) ? '0.0001' : undefined}
                          value={manageTradeForm[key]}
                          onChange={(event) => setManageTradeForm((current) => ({ ...current, [key]: event.target.value }))}
                          className={`w-full rounded-xl border px-3 py-2 text-sm ${isDarkTheme ? 'border-slate-700 bg-slate-950 text-slate-100' : 'border-slate-200 bg-white text-slate-900'}`}
                        />
                      )}
                    </label>
                  ))}
                </div>
                <p className={`mt-3 text-xs ${isDarkTheme ? 'text-slate-400' : 'text-slate-500'}`}>
                  当成交额/手续费币种与价格币种不同，系统会保存券商原始金额，并通过汇率接口换算手续费后计算证券币种成本。
                </p>
                <button type="submit" className="mt-4 w-full rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white">保存交易并重算</button>
              </form>
            </div>

            <div className="min-w-0 space-y-6">
              <div className={`min-w-0 overflow-hidden rounded-3xl border p-4 sm:p-5 shadow-sm ${isDarkTheme ? 'border-slate-800 bg-slate-900' : 'border-slate-200 bg-white'}`}>
                <div className="flex items-center justify-between gap-3">
                  <h2 className="text-lg font-semibold">JSON 批量导入</h2>
                  <span className="min-w-0 text-right text-xs text-slate-400">粘贴或上传 JSON</span>
                </div>
                <div className={`mt-4 rounded-2xl border px-4 py-3 text-xs leading-6 break-words ${isDarkTheme ? 'border-slate-800 bg-slate-950 text-slate-400' : 'border-slate-200 bg-slate-50 text-slate-500'}`}>
                  <p>支持完整数据或交易数组。</p>
                  <p>1. `portfolio + securities + trades` 完整结构</p>
                  <p>2. 仅 `trades` 数组，用来追加新的历史交易</p>
                  <p>记录标识由系统生成。</p>
                </div>
                <textarea
                  value={manageImportText}
                  onChange={(event) => setManageImportText(event.target.value)}
                  placeholder="粘贴 JSON..."
                  className={`mt-4 h-72 min-w-0 w-full rounded-2xl border px-4 py-3 text-sm font-mono ${isDarkTheme ? 'border-slate-700 bg-slate-950 text-slate-100' : 'border-slate-200 bg-slate-50 text-slate-900'}`}
                />
                <div className="mt-4 flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    onClick={() => handleManageJsonPreview(manageImportText)}
                    disabled={isManageImporting}
                    className="rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    解析并预览
                  </button>
                  <label className={`inline-flex cursor-pointer items-center gap-2 rounded-xl border px-4 py-2.5 text-sm font-semibold ${isDarkTheme ? 'border-slate-700 text-slate-200' : 'border-slate-200 text-slate-700'}`}>
                    导入 JSON 文件
                    <input type="file" accept=".json,application/json" className="hidden" onChange={handleManageJsonFileChange} />
                  </label>
                  <button
                    type="button"
                    onClick={() => downloadManageExampleJson('full')}
                    className={`rounded-xl border px-4 py-2.5 text-sm font-semibold ${isDarkTheme ? 'border-slate-700 text-slate-200' : 'border-slate-200 text-slate-700'}`}
                  >
                    下载完整示例 JSON
                  </button>
                  <button
                    type="button"
                    onClick={() => downloadManageExampleJson('trades')}
                    className={`rounded-xl border px-4 py-2.5 text-sm font-semibold ${isDarkTheme ? 'border-slate-700 text-slate-200' : 'border-slate-200 text-slate-700'}`}
                  >
                    下载交易数组示例
                  </button>
                </div>
                {manageImportPreview && (
                  <div className={`mt-4 rounded-2xl border px-4 py-3 ${isDarkTheme ? 'border-blue-900/60 bg-blue-950/30' : 'border-blue-200 bg-blue-50'}`}>
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="text-sm font-semibold">待导入摘要</div>
                      <div className="text-xs text-slate-500">
                        证券 {manageImportPreview.securitiesCount} 条 · 交易 {manageImportPreview.tradesCount} 条 · 券商 {manageImportPreview.brokerCount} 个
                      </div>
                    </div>
                    <p className={`mt-2 text-xs ${isDarkTheme ? 'text-slate-400' : 'text-slate-600'}`}>当前仅完成本地结构校验，点击确认后才会写入数据。</p>
                    <div className="mt-3 flex flex-wrap gap-3">
                      <button
                        type="button"
                        onClick={() => handleManageJsonImport(manageImportPreview.payload)}
                        disabled={isManageImporting}
                        className="rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {isManageImporting ? '正在导入…' : '确认导入'}
                      </button>
                      <button
                        type="button"
                        onClick={() => setManageImportPreview(null)}
                        disabled={isManageImporting}
                        className={`rounded-xl border px-4 py-2.5 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-50 ${isDarkTheme ? 'border-slate-700 text-slate-200' : 'border-slate-200 text-slate-700'}`}
                      >
                        取消
                      </button>
                    </div>
                  </div>
                )}
                <div className={`mt-4 min-w-0 overflow-hidden rounded-2xl border ${isDarkTheme ? 'border-slate-800 bg-slate-950' : 'border-slate-200 bg-slate-50'}`}>
                  <div className={`flex items-center justify-between gap-3 border-b px-4 py-3 text-xs font-semibold ${isDarkTheme ? 'border-slate-800 text-slate-300' : 'border-slate-200 text-slate-600'}`}>
                    <span>示例 JSON 预览</span>
                    <button
                      type="button"
                      onClick={copyManageSamplePreview}
                      className={`rounded-lg border px-2.5 py-1 text-[11px] font-semibold transition ${isDarkTheme ? 'border-slate-700 text-slate-200 hover:bg-slate-900' : 'border-slate-200 text-slate-700 hover:bg-white'}`}
                    >
                      复制
                    </button>
                  </div>
                  <pre className={`max-h-72 min-w-0 overflow-auto whitespace-pre-wrap break-all px-4 py-3 text-xs leading-6 ${isDarkTheme ? 'text-slate-300' : 'text-slate-700'}`}>
                    {manageSamplePreview}
                  </pre>
                </div>
              </div>

              <div className={`min-w-0 overflow-hidden rounded-3xl border p-4 sm:p-5 shadow-sm ${isDarkTheme ? 'border-slate-800 bg-slate-900' : 'border-slate-200 bg-white'}`}>
                <h2 className="text-lg font-semibold">当前市场概况</h2>
                <div className="mt-4 grid gap-3 md:grid-cols-2">
                  <div className={`rounded-2xl border p-4 ${isDarkTheme ? 'border-slate-800 bg-slate-950' : 'border-slate-200 bg-slate-50'}`}>
                    <p className="text-xs text-slate-400">证券数量</p>
                    <p className="mt-2 text-2xl font-bold">{manageSecurities.length}</p>
                  </div>
                  <div className={`rounded-2xl border p-4 ${isDarkTheme ? 'border-slate-800 bg-slate-950' : 'border-slate-200 bg-slate-50'}`}>
                    <p className="text-xs text-slate-400">交易数量</p>
                    <p className="mt-2 text-2xl font-bold">{manageTrades.length}</p>
                  </div>
                </div>
                <p className={`mt-4 text-sm leading-6 ${isDarkTheme ? 'text-slate-400' : 'text-slate-500'}`}>
                  普通界面的交易流水现在会支持 `编辑 / 删除`，因此这个录入页主要负责新增证券、单笔交易，以及大批量 JSON 导入，不再额外展示已有列表。
                </p>
              </div>
            </div>
            </div>
          )}
          </div>
        </div>
      </div>
      </div>
    );

}
