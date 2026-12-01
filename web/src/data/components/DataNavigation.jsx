import React from 'react';
import { BriefcaseBusiness, Star } from 'lucide-react';

export default function DataNavigation({ activeTab, onChange, isDarkTheme }) {
  const items = [
    { key: 'portfolio', label: '持仓', icon: BriefcaseBusiness },
    { key: 'watchlist', label: '自选', icon: Star },
  ];

  return (
    <nav className={`data-top-nav fixed left-1/2 top-[68px] z-[80] flex -translate-x-1/2 items-center gap-1 rounded-2xl border p-1 shadow-xl backdrop-blur-xl ${isDarkTheme ? 'border-white/10 bg-black/90 text-zinc-300 shadow-black/40' : 'border-violet-100 bg-white/90 text-slate-500 shadow-violet-200/50'}`} aria-label="数据模式导航">
      {items.map(({ key, label, icon: Icon }) => {
        const selected = activeTab === key;
        return (
          <button key={key} type="button" onClick={() => onChange(key)} aria-current={selected ? 'page' : undefined} className={`inline-flex h-9 items-center gap-2 rounded-xl px-4 text-sm font-semibold transition ${selected ? (isDarkTheme ? 'bg-white text-black shadow-sm' : 'bg-violet-600 text-white shadow-sm shadow-violet-300') : (isDarkTheme ? 'hover:bg-white/10 hover:text-white' : 'hover:bg-violet-50 hover:text-violet-700')}`}>
            <Icon size={16} strokeWidth={selected ? 2.4 : 2} />
            {label}
          </button>
        );
      })}
    </nav>
  );
}
