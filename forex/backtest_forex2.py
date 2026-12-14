"""Strategi forex alternatif (bukan breakout tren v5), diuji di EURUSD/GBPUSD (proxy Binance spot, 1H).
A. Mean reversion: close di luar Bollinger(20,2) + RSI(14) ekstrem + ADX(14) rendah (pasar range).
   Entry open candle berikutnya, TP = garis tengah BB saat sinyal, SL = k x ATR, time stop 24 jam.
B. London breakout: range Asia 00-07 UTC, tembus range 07-12 UTC -> masuk di batas range (stop order),
   SL di sisi lain range (atau tengah), TP = m x risiko, tutup paksa 20:00 UTC. Maks 1 trade/hari.
Candle yang menyentuh SL dan TP sekaligus dihitung kena SL (konservatif). Biaya pecahan harga pulang-pergi.
"""
import os, sys, statistics as st
from datetime import datetime, timezone
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backtest_gold as G

T = lambda y, m: datetime(y, m, 1, tzinfo=timezone.utc).timestamp()


def ind(c):
    o = np.array([k["o"] for k in c]); h = np.array([k["h"] for k in c])
    l = np.array([k["l"] for k in c]); cl = np.array([k["c"] for k in c])
    n = len(c)
    tr = np.maximum(h - l, np.maximum(abs(h - np.r_[cl[0], cl[:-1]]), abs(l - np.r_[cl[0], cl[:-1]])))
    def wilder(x, p):
        y = np.full(n, np.nan); y[p] = x[1:p + 1].mean()
        for i in range(p + 1, n):
            y[i] = y[i - 1] + (x[i] - y[i - 1]) / p
        return y
    atr = wilder(tr, 14)
    d = np.diff(cl, prepend=cl[0])
    ag, al = wilder(np.maximum(d, 0), 14), wilder(np.maximum(-d, 0), 14)
    rsi = 100 - 100 / (1 + ag / np.where(al == 0, 1e-12, al))
    up, dn = h - np.r_[h[0], h[:-1]], np.r_[l[0], l[:-1]] - l
    pdm = np.where((up > dn) & (up > 0), up, 0); mdm = np.where((dn > up) & (dn > 0), dn, 0)
    pdi = 100 * wilder(pdm, 14) / atr; mdi = 100 * wilder(mdm, 14) / atr
    dx = 100 * abs(pdi - mdi) / np.where(pdi + mdi == 0, 1e-12, pdi + mdi)
    adx = np.full(n, np.nan)
    s = 28; adx[s] = np.nanmean(dx[15:s + 1])
    for i in range(s + 1, n):
        adx[i] = adx[i - 1] + (dx[i] - adx[i - 1]) / 14
    mid = np.convolve(cl, np.ones(20) / 20, "full")[:n]; mid[:19] = np.nan
    sd = np.array([cl[max(0, i - 19):i + 1].std() if i >= 19 else np.nan for i in range(n)])
    return o, h, l, cl, atr, rsi, adx, mid, sd


def mean_rev(c, cost, adx_max=25, rsi_lo=30, ksl=1.5, hold=24):
    o, h, l, cl, atr, rsi, adx, mid, sd = ind(c)
    tr, i, n = [], 30, len(c)
    while i < n - 1:
        side = 0
        if adx[i] < adx_max and cl[i] < mid[i] - 2 * sd[i] and rsi[i] < rsi_lo: side = 1
        if adx[i] < adx_max and cl[i] > mid[i] + 2 * sd[i] and rsi[i] > 100 - rsi_lo: side = -1
        if not side or c[i + 1]["t"] - c[i]["t"] > 3 * 3600:      # jangan masuk melewati akhir pekan
            i += 1; continue
        e = o[i + 1]; risk = ksl * atr[i]; sl = e - side * risk; tp = mid[i]
        if side * (tp - e) <= 0.2 * risk:
            i += 1; continue
        j, R = i + 1, None
        while j < n and j <= i + hold:
            if side * (l[j] if side == 1 else h[j]) <= side * sl: R = -1.0; break
            if side * (h[j] if side == 1 else l[j]) >= side * tp: R = side * (tp - e) / risk; break
            j += 1
        j = min(j, n - 1)
        if R is None: R = side * (cl[j] - e) / risk
        R -= cost * e / risk
        tr.append(dict(t=c[i + 1]["t"], R=R)); i = j + 1
    return tr


def london(c, cost, tpm=1.5, sl_mid=False, w_min=0.0, w_max=9.0):
    o, h, l, cl, atr, *_ = ind(c)
    days = {}
    for i, k in enumerate(c):
        days.setdefault(k["t"] // 86400, []).append(i)
    tr = []
    for dkey, idx in sorted(days.items()):
        asia = [i for i in idx if datetime.fromtimestamp(c[i]["t"], timezone.utc).hour < 7]
        sess = [i for i in idx if 7 <= datetime.fromtimestamp(c[i]["t"], timezone.utc).hour < 20]
        if len(asia) < 6 or not sess or np.isnan(atr[asia[-1]]): continue
        hi, lo = max(h[i] for i in asia), min(l[i] for i in asia)
        w = (hi - lo) / atr[asia[-1]]
        if not (w_min <= w <= w_max): continue
        side, e = 0, None
        for n_, j in enumerate(sess):
            hr = datetime.fromtimestamp(c[j]["t"], timezone.utc).hour
            if side == 0:
                if hr >= 12: break
                up, dn = h[j] > hi, l[j] < lo
                if up and dn: break
                if up or dn:
                    side = 1 if up else -1
                    e = max(o[j], hi) if up else min(o[j], lo)
                    stop = (hi + lo) / 2 if sl_mid else (lo if up else hi)
                    risk = abs(e - stop); tp = e + side * tpm * risk
                    if risk <= 0: break
                    # candle yang sama: cek SL dulu
                    if (l[j] <= stop if side == 1 else h[j] >= stop):
                        tr.append(dict(t=c[j]["t"], R=-1 - cost * e / risk)); break
                    continue
            else:
                if (l[j] <= stop if side == 1 else h[j] >= stop):
                    tr.append(dict(t=c[j]["t"], R=-1 - cost * e / risk)); side = 2; break
                if (h[j] >= tp if side == 1 else l[j] <= tp):
                    tr.append(dict(t=c[j]["t"], R=tpm - cost * e / risk)); side = 2; break
        if side in (1, -1):
            j = sess[-1]
            tr.append(dict(t=c[j]["t"], R=side * (cl[j] - e) / risk - cost * e / risk))
    return tr


def rep(name, tr, S, E, split):
    tr = [t for t in tr if S <= t["t"] < E]
    tn = [t["R"] for t in tr if t["t"] < split]; vl = [t["R"] for t in tr if t["t"] >= split]
    eq, pk, dd = 1.0, 1.0, 0.0
    for t in tr:
        eq *= 1 + 0.01 * t["R"]; pk = max(pk, eq); dd = min(dd, eq / pk - 1)
    m = lambda z: st.mean(z) if z else float("nan")
    yrs = (E - S) / (365 * 86400)
    win = sum(t["R"] > 0 for t in tr) / max(1, len(tr)) * 100
    print(f"  {name:34s} n={len(tr):4d} ({len(tr)/yrs/12:4.1f}/bln) R latih {m(tn):+.3f} R uji {m(vl):+.3f} "
          f"win {win:3.0f}%  risiko1% {(eq-1)*100:+5.0f}% DD {dd*100:4.0f}%")


if __name__ == "__main__":
    G.DATA = "data_bt/forex"
    sets = [("EURUSDT", "EURUSD", (2020, 1, 2026, 11), T(2020, 6), T(2026, 12), T(2023, 7)),
            ("GBPUSDT", "GBPUSD", (2020, 1, 2024, 3), T(2020, 6), T(2024, 2), T(2022, 7))]
    for sym, name, rng, S, E, split in sets:
        c = G.load(sym, "spot", *rng)
        print(f"\n### {name}")
        for cost in (0.0001, 0.0002):
            print(f" -- biaya {cost*100:.2f}% --")
            rep("A mean-rev ADX<25 SL1.5", mean_rev(c, cost), S, E, split)
            if cost == 0.0001:
                rep("A mean-rev ADX<20", mean_rev(c, cost, adx_max=20), S, E, split)
                rep("A mean-rev SL 2.5 ATR", mean_rev(c, cost, ksl=2.5), S, E, split)
                rep("A mean-rev RSI 25/75", mean_rev(c, cost, rsi_lo=25), S, E, split)
            rep("B London TP1.5R", london(c, cost), S, E, split)
            if cost == 0.0001:
                rep("B London TP1R", london(c, cost, tpm=1.0), S, E, split)
                rep("B London TP2.5R", london(c, cost, tpm=2.5), S, E, split)
                rep("B London SL tengah", london(c, cost, sl_mid=True), S, E, split)
                rep("B London range 0.5-2 ATR", london(c, cost, w_min=0.5, w_max=2.0), S, E, split)
