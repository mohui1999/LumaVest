import React from 'react';

const getMonthLabel = (monthKey) => {
  const [, month] = String(monthKey || '').split('-');
  return `${Number(month || 0)}月`;
};

/**
 * 股息台账页。
 * @param {{ctx: object}} props ctx 由 App.jsx 注入，包含接口地址、认证 header 和格式化方法。
 */
export default function DividendPage({ ctx }) {
  const {
    ArrowRight,
    BACKEND_API_BASE_URL,
    formatCurrency,
    formatNumber,
    formatPercent,
    getAuthHeaders,
    isDarkTheme,
    marketConfigs,
    setMarketKey,
    setTheme,
    SunMedium,
    Moon,
  } = ctx;

  const [selectedYear, setSelectedYear] = React.useState('all');
  const [selectedMarket, setSelectedMarket] = React.useState('all');
  const [ledger, setLedger] = React.useState({
    records: [],
    years: [],
    totalsByCurrency: {},
    allTotalsByCurrency: {},
    stockCount: 0,
    recordCount: 0,
    yearGroups: [],
    yieldOverview: [],
  });
  const [isLedgerLoading, setIsLedgerLoading] = React.useState(true);
  const [ledgerError, setLedgerError] = React.useState('');

  React.useEffect(() => {
    const controller = new AbortController();
    const fetchDividendLedger = async () => {
      setIsLedgerLoading(true);
      setLedgerError('');
      try {
        const params = new URLSearchParams({
          market: selectedMarket,
          year: selectedYear,
        });
        const response = await fetch(`${BACKEND_API_BASE_URL}/dividends?${params.toString()}`, {
          signal: controller.signal,
          headers: { ...getAuthHeaders() },
        });
        if (!response.ok) {
          throw new Error(`Dividend ledger HTTP error: ${response.status}`);
        }
        const payload = await response.json();
        setLedger({
          records: Array.isArray(payload?.records) ? payload.records : [],
          years: Array.isArray(payload?.years) ? payload.years : [],
          totalsByCurrency: payload?.totalsByCurrency || {},
          allTotalsByCurrency: payload?.allTotalsByCurrency || {},
          stockCount: Number(payload?.stockCount || 0),
          recordCount: Number(payload?.recordCount || 0),
          yearGroups: Array.isArray(payload?.yearGroups) ? payload.yearGroups : [],
          yieldOverview: Array.isArray(payload?.yieldOverview) ? payload.yieldOverview : [],
        });
      } catch (error) {
        if (error.name === 'AbortError') {
          return;
        }
        console.error('获取股息台账失败:', error);
        setLedgerError('股息台账暂时不可用，请检查后端服务。');
      } finally {
        if (!controller.signal.aborted) {
          setIsLedgerLoading(false);
        }
      }
    };

    fetchDividendLedger();
    return () => controller.abort();
  }, [BACKEND_API_BASE_URL, getAuthHeaders, selectedMarket, selectedYear]);

  const formatMoney = (value, currency, locale) => formatCurrency(
    value,
    currency,
    currency === 'CNY' ? 'zh-CN' : currency === 'USD' ? 'en-US' : locale
  );
  const allTimeTotalText = Object.entries(ledger.allTotalsByCurrency || {})
    .map(([currency, value]) => formatMoney(value, currency))
    .join(' / ') || '--';
  const filteredTotalText = Object.entries(ledger.totalsByCurrency || {})
    .map(([currency, value]) => formatMoney(value, currency))
    .join(' / ') || '--';
  const topYieldOverview = ledger.yieldOverview.slice(0, 12);

  return (
    <div className={`portfolio-app ${isDarkTheme ? 'portfolio-theme-dark' : 'portfolio-theme-light'} min-h-[100dvh] overflow-y-auto bg-slate-50 text-slate-800 font-sans`}>
      <div className="mx-auto flex w-full max-w-7xl flex-col gap-5 px-4 py-5 sm:px-6 lg:px-8">
        <header className={`rounded-2xl border px-5 py-5 shadow-xl ${isDarkTheme ? 'border-slate-700 bg-slate-900/90' : 'border-slate-200 bg-white/90'}`}>
          <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
            <div>
              <a href="/" className={`mb-3 inline-flex items-center gap-2 text-sm font-medium ${isDarkTheme ? 'text-slate-400 hover:text-slate-200' : 'text-slate-500 hover:text-slate-800'}`}>
                <ArrowRight size={15} className="rotate-180" />
                返回组合
              </a>
              <h1 className={`text-2xl font-bold tracking-normal ${isDarkTheme ? 'text-slate-100' : 'text-slate-900'}`}>股息台账</h1>
              <p className={`mt-2 text-sm ${isDarkTheme ? 'text-slate-400' : 'text-slate-500'}`}>
                按年份和月份汇总所有市场的股息入账、扣税和券商来源。
              </p>
            </div>
            <button
              type="button"
              onClick={() => setTheme(isDarkTheme ? 'light' : 'dark')}
              className={`inline-flex h-10 w-10 items-center justify-center rounded-full border ${isDarkTheme ? 'border-slate-700 bg-slate-800 text-slate-300' : 'border-slate-200 bg-white text-slate-700'}`}
              aria-label={isDarkTheme ? '切换到浅色模式' : '切换到暗黑模式'}
            >
              {isDarkTheme ? <SunMedium size={17} /> : <Moon size={17} />}
            </button>
          </div>
        </header>

        <section className="grid gap-3 sm:grid-cols-3">
          <div className={`rounded-xl border p-4 ${isDarkTheme ? 'border-slate-700 bg-slate-900/80' : 'border-slate-200 bg-white/85'}`}>
            <p className={`text-xs font-medium ${isDarkTheme ? 'text-slate-500' : 'text-slate-500'}`}>筛选后净股息</p>
            <p className={`mt-2 text-xl font-bold ${isDarkTheme ? 'text-slate-100' : 'text-slate-900'}`}>{filteredTotalText}</p>
          </div>
          <div className={`rounded-xl border p-4 ${isDarkTheme ? 'border-slate-700 bg-slate-900/80' : 'border-slate-200 bg-white/85'}`}>
            <p className={`text-xs font-medium ${isDarkTheme ? 'text-slate-500' : 'text-slate-500'}`}>全周期净股息</p>
            <p className={`mt-2 text-xl font-bold ${isDarkTheme ? 'text-slate-100' : 'text-slate-900'}`}>{allTimeTotalText}</p>
          </div>
          <div className={`rounded-xl border p-4 ${isDarkTheme ? 'border-slate-700 bg-slate-900/80' : 'border-slate-200 bg-white/85'}`}>
            <p className={`text-xs font-medium ${isDarkTheme ? 'text-slate-500' : 'text-slate-500'}`}>涉及股票 / 记录</p>
            <p className={`mt-2 text-xl font-bold ${isDarkTheme ? 'text-slate-100' : 'text-slate-900'}`}>{formatNumber(ledger.stockCount)} 只 / {formatNumber(ledger.recordCount)} 笔</p>
          </div>
        </section>

        <section className={`flex flex-col gap-3 rounded-xl border p-4 sm:flex-row sm:items-center sm:justify-between ${isDarkTheme ? 'border-slate-700 bg-slate-900/80' : 'border-slate-200 bg-white/85'}`}>
          <div className="flex flex-wrap gap-2">
            <select
              value={selectedYear}
              onChange={(event) => setSelectedYear(event.target.value)}
              className="h-10 rounded-lg border px-3 text-sm"
              aria-label="选择年份"
            >
              <option value="all">全部年份</option>
              {ledger.years.map((year) => <option key={year} value={year}>{year}年</option>)}
            </select>
            <select
              value={selectedMarket}
              onChange={(event) => {
                setSelectedMarket(event.target.value);
                if (event.target.value !== 'all') {
                  setMarketKey(event.target.value);
                }
              }}
              className="h-10 rounded-lg border px-3 text-sm"
              aria-label="选择市场"
            >
              <option value="all">全部市场</option>
              {Object.values(marketConfigs).map((market) => <option key={market.key} value={market.key}>{market.label}</option>)}
            </select>
          </div>
          <p className={`text-sm ${isDarkTheme ? 'text-slate-400' : 'text-slate-500'}`}>
            月度净额 = 股息入账 - 股息税 / 扣税
          </p>
        </section>

        {ledgerError && (
          <section className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-600">
            {ledgerError}
          </section>
        )}

        <section className={`overflow-hidden rounded-2xl border ${isDarkTheme ? 'border-slate-700 bg-slate-900/80' : 'border-slate-200 bg-white/85'}`}>
          <div className={`flex flex-col gap-2 border-b px-4 py-3 sm:flex-row sm:items-end sm:justify-between ${isDarkTheme ? 'border-slate-700' : 'border-slate-100'}`}>
            <div>
              <h2 className={`text-base font-semibold ${isDarkTheme ? 'text-slate-100' : 'text-slate-900'}`}>股息年化利率总览</h2>
              <p className={`mt-1 text-xs ${isDarkTheme ? 'text-slate-500' : 'text-slate-500'}`}>
                净股息按买卖后的持仓成本时间加权，折算成可对标存款的年化利率。
              </p>
            </div>
            <p className={`text-xs ${isDarkTheme ? 'text-slate-500' : 'text-slate-500'}`}>
              显示前 {formatNumber(topYieldOverview.length)} 只
            </p>
          </div>
          {isLedgerLoading ? (
            <div className={`px-4 py-8 text-center text-sm ${isDarkTheme ? 'text-slate-400' : 'text-slate-500'}`}>总览加载中…</div>
          ) : topYieldOverview.length === 0 ? (
            <div className={`px-4 py-8 text-center text-sm ${isDarkTheme ? 'text-slate-400' : 'text-slate-500'}`}>暂无可计算年化利率的股息数据。</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full text-left text-sm">
                <thead className={isDarkTheme ? 'text-slate-400' : 'text-slate-500'}>
                  <tr>
                    <th className="whitespace-nowrap px-4 py-3 font-medium">股票</th>
                    <th className="whitespace-nowrap px-4 py-3 font-medium">市场</th>
                    <th className="whitespace-nowrap px-4 py-3 text-right font-medium">年化股息率</th>
                    <th className="whitespace-nowrap px-4 py-3 text-right font-medium">净股息</th>
                    <th className="whitespace-nowrap px-4 py-3 text-right font-medium">加权资金量</th>
                    <th className="whitespace-nowrap px-4 py-3 text-right font-medium">目前持有资金量</th>
                    <th className="whitespace-nowrap px-4 py-3 text-right font-medium">目前持有股数</th>
                    <th className="whitespace-nowrap px-4 py-3 text-right font-medium">成本单价</th>
                    <th className="whitespace-nowrap px-4 py-3 text-right font-medium">持有天数</th>
                    <th className="whitespace-nowrap px-4 py-3 font-medium">最近股息</th>
                  </tr>
                </thead>
                <tbody className={`divide-y ${isDarkTheme ? 'divide-slate-800 text-slate-300' : 'divide-slate-100 text-slate-700'}`}>
                  {topYieldOverview.map((item) => (
                    <tr key={`${item.marketKey}-${item.symbol}`} className={isDarkTheme ? 'hover:bg-slate-800/60' : 'hover:bg-slate-50/70'}>
                      <td className="px-4 py-3">
                        <div className={`font-medium ${isDarkTheme ? 'text-slate-100' : 'text-slate-900'}`}>{item.name}</div>
                        <div className={isDarkTheme ? 'text-xs text-slate-500' : 'text-xs text-slate-400'}>{item.symbol}</div>
                      </td>
                      <td className="whitespace-nowrap px-4 py-3">{item.marketLabel}</td>
                      <td className={`whitespace-nowrap px-4 py-3 text-right text-base font-semibold ${Number(item.annualizedDividendYieldPercent || 0) >= 0 ? 'text-emerald-600' : 'text-rose-600'}`}>
                        {formatPercent(Number(item.annualizedDividendYieldPercent || 0))}
                      </td>
                      <td className="whitespace-nowrap px-4 py-3 text-right">{formatMoney(item.netDividend, item.currency, item.locale)}</td>
                      <td className="whitespace-nowrap px-4 py-3 text-right">{formatMoney(item.averageCapital, item.currency, item.locale)}</td>
                      <td className="whitespace-nowrap px-4 py-3 text-right">{formatMoney(item.currentCapital, item.currency, item.locale)}</td>
                      <td className="whitespace-nowrap px-4 py-3 text-right">{formatNumber(item.currentShares)}</td>
                      <td className="whitespace-nowrap px-4 py-3 text-right">{formatMoney(item.currentUnitCost, item.currency, item.locale)}</td>
                      <td className="whitespace-nowrap px-4 py-3 text-right">{formatNumber(item.holdingDays)}</td>
                      <td className="whitespace-nowrap px-4 py-3">{item.lastDividendDate || '--'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {isLedgerLoading ? (
          <section className={`rounded-2xl border px-6 py-12 text-center ${isDarkTheme ? 'border-slate-700 bg-slate-900/80 text-slate-400' : 'border-slate-200 bg-white/85 text-slate-500'}`}>
            股息台账加载中…
          </section>
        ) : ledger.yearGroups.length === 0 ? (
          <section className={`rounded-2xl border px-6 py-12 text-center ${isDarkTheme ? 'border-slate-700 bg-slate-900/80 text-slate-400' : 'border-slate-200 bg-white/85 text-slate-500'}`}>
            暂时没有匹配的股息记录。
          </section>
        ) : ledger.yearGroups.map((yearGroup) => (
          <section key={yearGroup.year} className="space-y-3">
            <h2 className={`px-1 text-lg font-semibold ${isDarkTheme ? 'text-slate-100' : 'text-slate-900'}`}>{yearGroup.year}年</h2>
            <div className="space-y-3">
              {yearGroup.months.map((month) => (
                <article key={month.monthKey} className={`overflow-hidden rounded-2xl border ${isDarkTheme ? 'border-slate-700 bg-slate-900/80' : 'border-slate-200 bg-white/85'}`}>
                  <div className={`flex flex-col gap-2 border-b px-4 py-3 sm:flex-row sm:items-center sm:justify-between ${isDarkTheme ? 'border-slate-700' : 'border-slate-100'}`}>
                    <div>
                      <h3 className={`text-base font-semibold ${isDarkTheme ? 'text-slate-100' : 'text-slate-900'}`}>{getMonthLabel(month.monthKey)}</h3>
                      <p className={`text-xs ${isDarkTheme ? 'text-slate-500' : 'text-slate-500'}`}>{month.stockCount} 只股票，{month.recordCount} 笔记录</p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {Object.entries(month.totalsByCurrency).map(([currency, value]) => (
                        <span key={currency} className={`rounded-full px-3 py-1 text-sm font-semibold ${value >= 0 ? 'bg-emerald-500/10 text-emerald-600' : 'bg-rose-500/10 text-rose-600'}`}>
                          {formatMoney(value, currency)}
                        </span>
                      ))}
                    </div>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="min-w-full text-left text-sm">
                      <thead className={isDarkTheme ? 'text-slate-400' : 'text-slate-500'}>
                        <tr>
                          <th className="whitespace-nowrap px-4 py-3 font-medium">日期</th>
                          <th className="whitespace-nowrap px-4 py-3 font-medium">股票</th>
                          <th className="whitespace-nowrap px-4 py-3 font-medium">市场</th>
                          <th className="whitespace-nowrap px-4 py-3 font-medium">券商</th>
                          <th className="whitespace-nowrap px-4 py-3 text-right font-medium">股数</th>
                          <th className="whitespace-nowrap px-4 py-3 text-right font-medium">金额</th>
                          <th className="whitespace-nowrap px-4 py-3 font-medium">类型</th>
                        </tr>
                      </thead>
                      <tbody className={`divide-y ${isDarkTheme ? 'divide-slate-800 text-slate-300' : 'divide-slate-100 text-slate-700'}`}>
                        {month.records.map((record) => (
                          <tr key={record.id} className={isDarkTheme ? 'hover:bg-slate-800/60' : 'hover:bg-slate-50/70'}>
                            <td className="whitespace-nowrap px-4 py-3">{record.date}</td>
                            <td className="px-4 py-3">
                              <div className={`font-medium ${isDarkTheme ? 'text-slate-100' : 'text-slate-900'}`}>{record.name}</div>
                              <div className={isDarkTheme ? 'text-xs text-slate-500' : 'text-xs text-slate-400'}>{record.symbol}</div>
                            </td>
                            <td className="whitespace-nowrap px-4 py-3">{record.marketLabel}</td>
                            <td className="whitespace-nowrap px-4 py-3">{record.brokerName}</td>
                            <td className="whitespace-nowrap px-4 py-3 text-right">{record.quantity ? formatNumber(record.quantity) : '--'}</td>
                            <td className={`whitespace-nowrap px-4 py-3 text-right font-semibold ${record.amount >= 0 ? 'text-emerald-600' : 'text-rose-600'}`}>
                              {formatMoney(record.amount, record.currency, record.locale)}
                            </td>
                            <td className="whitespace-nowrap px-4 py-3">{record.type}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </article>
              ))}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}
