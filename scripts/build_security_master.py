"""Build the bundled cross-market stock/ETF directory.

Sources are public exchange/vendor directories; the generated CSV is an app
asset and can be refreshed with this script when the source snapshots change.
"""
from __future__ import annotations

import csv, json, re, time
from datetime import date
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "lumavest" / "data" / "security_master.csv"
TMP = Path("/tmp")

def fetch(url: str) -> bytes:
    for attempt in range(4):
        try:
            request = Request(url, headers={"User-Agent": "LumaVest security-directory-builder/1.0"})
            with urlopen(request, timeout=60) as r: return r.read()
        except Exception:
            if attempt == 3: raise
            time.sleep(1.5 * (attempt + 1))

def add(rows, market, symbol, name, kind, api, currency, source):
    symbol, name = str(symbol).strip(), str(name).strip()
    if symbol and name and symbol.lower() not in {"nan", "stock code", "act symbol"}:
        rows.append(dict(market=market, symbol=symbol, name=name, name_zh=name if market == 'cn' else '',
                         name_en=name if market in {'us', 'hk'} else '', name_source='official', asset_type=kind,
                         api_symbol=api, currency=currency, source=source,
                         fetched_at=str(date.today())))

def main():
    rows = []
    nasdaq = fetch("https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt").decode("utf-8-sig")
    other = fetch("https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt").decode("utf-8-sig")
    for text, source in ((nasdaq, "nasdaqtrader:nasdaqlisted"), (other, "nasdaqtrader:otherlisted")):
        lines = list(csv.DictReader(text.splitlines(), delimiter="|"))
        for x in lines:
            if x.get("Test Issue") == "Y" or x.get("NextShares") == "Y": continue
            sym = x.get("Symbol") or x.get("ACT Symbol")
            name = x.get("Security Name")
            if not sym or not name or sym == "File Creation Time": continue
            market = "us"
            exchange = x.get("Exchange", "")
            kind = "ETF" if x.get("ETF") == "Y" else "EQUITY"
            add(rows, market, sym, name, kind, sym, "USD", source)

    for page in range(1, 100):
        url = ("https://push2.eastmoney.com/api/qt/clist/get?pn=%d&pz=100&po=1&np=1&fltt=2&invt=2&fid=f3&"
               "fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23&fields=f12,f14,f13") % page
        payload = json.loads(fetch(url))
        diff = (payload.get("data") or {}).get("diff") or []
        for x in diff:
            code, name, market = str(x.get("f12", "")), str(x.get("f14", "")), str(x.get("f13", ""))
            if not code or not name: continue
            prefix = "sh" if market == "1" else "sz"
            kind = "ETF" if any(k in name.upper() for k in ("ETF", "LOF", "基金")) else "EQUITY"
            add(rows, "cn", code, name, kind, prefix + code, "CNY", "eastmoney:qt/clist")
        if len(diff) < 100: break

    import pandas as pd
    hk_path = TMP / "lumavest-hk.xlsx"
    hk_path.write_bytes(fetch("https://www.hkex.com.hk/eng/services/trading/securities/securitieslists/ListOfSecurities.xlsx"))
    frame = pd.read_excel(hk_path, header=2)
    for _, x in frame.iterrows():
        if str(x.get("Category", "")).strip() not in {"Equity", "ETF"}: continue
        code = str(x.get("Stock Code", "")).split(".")[0].zfill(5)
        name = str(x.get("Name of Securities", ""))
        kind = "ETF" if str(x.get("Category")) == "ETF" or re.search(r"ETF|TRACKER", name, re.I) else "EQUITY"
        add(rows, "hk", code, name, kind, code + ".HK", "HKD", "hkex:ListOfSecurities")

    unique = {(r["market"], r["symbol"]): r for r in rows}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8-sig") as f:
        fields = ["market", "symbol", "name", "name_zh", "name_en", "name_source", "asset_type", "api_symbol", "currency", "source", "fetched_at"]
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(sorted(unique.values(), key=lambda r: (r["market"], r["symbol"])))
    print(f"wrote {len(unique)} rows to {OUT}")

if __name__ == "__main__": main()
