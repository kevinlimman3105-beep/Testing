"""Backtest strategi breakout v5 (sama persis dengan emas) untuk pair forex mayor.
Data: Binance spot EURUSDT (proxy EURUSD, 2020-2026) dan GBPUSDT (proxy GBPUSD, 2020-awal 2024, lalu dihapus Binance).
USDJPY tidak ada datanya di sumber yang bisa diakses. Candle akhir pekan dibuang (jam buka forex).
Biaya = spread + slippage Exness, pecahan harga pulang-pergi: 0.0001 ~ 1 pip EURUSD, 0.0002 ~ 2 pip.
"""
import os, sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backtest_gold as G

T = lambda y, m: datetime(y, m, 1, tzinfo=timezone.utc).timestamp()

if __name__ == "__main__":
    G.DATA = "data_bt/forex"
    sets = [("EURUSDT", "EURUSD", (2020, 1, 2026, 11), T(2020, 6), T(2026, 12), T(2023, 7)),
            ("GBPUSDT", "GBPUSD", (2020, 1, 2024, 3), T(2020, 6), T(2024, 2), T(2022, 7))]
    for sym, name, rng, S, E, split in sets:
        c = G.prep(G.load(sym, "spot", *rng))
        print(f"\n### {name} (proxy {sym}) {len(c)} candle, {c[0]['c']:.4f} -> {c[-1]['c']:.4f}")
        for cost in (0.0, 0.0001, 0.0002):
            print(f"-- biaya {cost*100:.2f}% --")
            tr = G.run(c, "v5 standar", S, E, split, cost)
            if cost == 0.0001:
                print("   per tahun (n, total R):", G.per_year(tr))
                for lk in (12, 48):
                    G.run(c, f"lookback {lk} jam", S, E, split, cost, look=lk)
                for ks in (2.0, 3.5):
                    G.run(c, f"SL {ks} ATR", S, E, split, cost, ks=ks)
