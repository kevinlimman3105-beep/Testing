#!/usr/bin/env python3
"""Bot Telegram UJI COBA sinyal forex EURUSD (Exness Cent), terpisah dari sinyal-bot crypto.

Dua strategi (dari backtest 14 Des 2026, data EURUSDT Binance 2020-2026, biaya 1 pip):
  MR  mean reversion: candle 1H close di luar Bollinger(20,2), RSI(14) <30 / >70, ADX(14) <20.
      Entry market, SL 1,5 ATR, TP garis tengah BB, ditutup paksa setelah 24 jam.
  LB  London breakout: range sesi Asia 00-07 UTC (07-14 WIB). Pending Buy Stop di high & Sell Stop di low,
      SL di sisi lain range, TP 2,5x risiko, batal bila tidak terisi sampai 12 UTC (19 WIB),
      ditutup paksa 20 UTC (03 WIB).
Hasil backtest tipis dan rugi bila spread 2 pip, jadi risiko kecil (0,25%) dan dievaluasi akhir Jan 2027.
Bot tidak pernah membuka order. Data: data-api.binance.vision (EURUSDT, proxy EURUSD).

python3 forex/forex_bot.py            # jalan normal (tiap jam lewat GitHub Actions)
python3 forex/forex_bot.py --dry-run  # cetak pesan, tidak kirim, state tidak disimpan
python3 forex/forex_bot.py --test     # kirim pesan tes
"""
import argparse, csv, json, math, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, "config.json")
STATE = os.path.join(HERE, "state.json")
HASIL = os.path.join(HERE, "hasil.csv")
WIB = 7 * 3600
URL = "https://data-api.binance.vision/api/v3/klines?symbol=EURUSDT&interval=1h&limit=500"
COST = 0.0001          # spread+slip pulang-pergi (pecahan harga) ~ 1 pip, sama dengan backtest
MR_ADX, MR_RSI, MR_KSL, MR_HOLD = 20, 30, 1.5, 24
LB_TP = 2.5
HEAD = "🧪 <b>UJI COBA FOREX</b> (risiko kecil, dievaluasi akhir Jan)\n\n"


def load(p, d):
    try:
        with open(p) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return d


def send(text, dry):
    if dry:
        print("---- TELEGRAM ----\n" + text + "\n------------------")
        return
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        sys.exit("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID belum di-set di Secrets repo")
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML"}).encode()
    with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data, timeout=15) as r:
        r.read()


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc)


def wib(t, fmt="%d %b %H:%M"):
    return time.strftime(fmt, time.gmtime(t + WIB)) + " WIB"


def forex_open(t):
    d = utc(t)
    return not ((d.weekday() == 4 and d.hour >= 21) or d.weekday() == 5 or (d.weekday() == 6 and d.hour < 22))


def jam_aktif(t, cfg):
    """Sinyal baru hanya dikirim mulai config jam_mulai_wib (default 0 = 24 jam) sampai 24:00 WIB."""
    return time.gmtime(t + WIB).tm_hour >= int(cfg.get("jam_mulai_wib", 0))


def fetch(now):
    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        rows = json.loads(r.read().decode())
    c = [dict(t=k[0] // 1000, o=float(k[1]), h=float(k[2]), l=float(k[3]), c=float(k[4]))
         for k in rows if k[6] // 1000 < now]                       # hanya candle yang sudah close
    live = float(rows[-1][4])
    return [k for k in c if forex_open(k["t"])], live


# ------------------------------------------------------------------ indikator (sama dengan backtest_forex2.py)
def indicators(c):
    n = len(c)
    h = [k["h"] for k in c]; l = [k["l"] for k in c]; cl = [k["c"] for k in c]
    def wilder(x, p):
        y = [math.nan] * n; y[p] = sum(x[1:p + 1]) / p
        for i in range(p + 1, n):
            y[i] = y[i - 1] + (x[i] - y[i - 1]) / p
        return y
    pc = [cl[0]] + cl[:-1]
    tr = [max(h[i] - l[i], abs(h[i] - pc[i]), abs(l[i] - pc[i])) for i in range(n)]
    atr = wilder(tr, 14)
    d = [0.0] + [cl[i] - cl[i - 1] for i in range(1, n)]
    ag, al = wilder([max(x, 0) for x in d], 14), wilder([max(-x, 0) for x in d], 14)
    rsi = [100 - 100 / (1 + ag[i] / (al[i] or 1e-12)) for i in range(n)]
    pdm, mdm = [0.0] * n, [0.0] * n
    for i in range(1, n):
        up, dn = h[i] - h[i - 1], l[i - 1] - l[i]
        pdm[i] = up if up > dn and up > 0 else 0.0
        mdm[i] = dn if dn > up and dn > 0 else 0.0
    sp, sm = wilder(pdm, 14), wilder(mdm, 14)
    dx = [math.nan] * n
    for i in range(14, n):
        pdi, mdi = 100 * sp[i] / atr[i], 100 * sm[i] / atr[i]
        dx[i] = 100 * abs(pdi - mdi) / ((pdi + mdi) or 1e-12)
    adx = [math.nan] * n
    adx[28] = sum(dx[15:29]) / 14
    for i in range(29, n):
        adx[i] = adx[i - 1] + (dx[i] - adx[i - 1]) / 14
    mid, sd = [math.nan] * n, [math.nan] * n
    for i in range(19, n):
        w = cl[i - 19:i + 1]; m = sum(w) / 20
        mid[i], sd[i] = m, (sum((x - m) ** 2 for x in w) / 20) ** 0.5
    return dict(atr=atr, rsi=rsi, adx=adx, mid=mid, sd=sd)


# ------------------------------------------------------------------ ukuran lot Exness
def lot_size(e, sl, cfg):
    """Cent: 1 lot = 1.000 EUR (1/100 lot standar), saldo dalam USC. Standard: 1 lot = 100.000 EUR."""
    cent = cfg.get("account") == "cent"
    units = 1000 if cent else 100000
    risk = cfg["balance_usd"] * cfg["risk_pct"]
    d = abs(e - sl) + COST * e
    lot = max(0.01, math.floor(risk / (d * units) / 0.01 + 1e-9) * 0.01)
    loss = lot * units * d
    return round(lot, 2), loss


def pips(x):
    return f"{x * 10000:.1f} pip"


def money(usd, cfg):
    rp = f"{round(usd * cfg.get('fx', 16600)):,}".replace(",", ".")
    if cfg.get("account") == "cent":
        return f"{usd * 100:.0f} USC (≈${usd:.2f} / Rp{rp})"
    return f"${usd:.2f} (≈Rp{rp})"


# ------------------------------------------------------------------ hasil
def log_result(rec, R, why, now, cfg, dry):
    usd = R * cfg["balance_usd"] * cfg["risk_pct"]
    rows = []
    if os.path.exists(HASIL):
        with open(HASIL) as f:
            rows = list(csv.DictReader(f))
    rows.append(dict(strategi=rec["strat"], masuk_wib=wib(rec["t_in"], "%Y-%m-%d %H:%M"), arah=rec["dir"],
                     r=f"{R:+.2f}", alasan=why))
    if not dry:
        with open(HASIL, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
    tot = sum(float(r["r"]) for r in rows)
    icon = "✅" if R > 0 else "🛑"
    send(f"{icon} <b>EURUSD {rec['dir']}</b> ({rec['label']}) selesai: {why}\n"
         f"Hasil {R:+.2f}R ≈ {money(usd, cfg)}\n\n"
         f"📊 Uji coba forex: {len(rows)} trade, total {tot:+.2f}R", dry)


def track(rec, c, now, cfg, dry):
    """True bila posisi selesai (hasil dicatat)."""
    side = 1 if rec["dir"] == "LONG" else -1
    after = [k for k in c if k["t"] >= rec["t_from"]]
    if rec["strat"] == "LB" and not rec.get("filled"):
        for k in after:
            hr = utc(k["t"]).hour
            if hr >= 12 or utc(k["t"]).date() != utc(rec["t_from"]).date():
                send(f"⌛ <b>EURUSD</b> (London breakout): pending order tidak terisi sampai 19:00 WIB. "
                     f"Hapus kedua pending order.", dry)
                return True
            up, dn = k["h"] > rec["hi"], k["l"] < rec["lo"]
            if up and dn:
                send("⚪ <b>EURUSD</b> (London breakout): harga tembus atas & bawah dalam 1 jam, "
                     "setup batal. Tutup posisi yang terisi di harga impas/terdekat.", dry)
                return True
            if up or dn:
                rec.update(filled=True, dir="LONG" if up else "SHORT", t_in=k["t"],
                           e=max(k["o"], rec["hi"]) if up else min(k["o"], rec["lo"]))
                rec["sl"] = rec["lo"] if up else rec["hi"]
                rec["tp"] = rec["e"] + (1 if up else -1) * LB_TP * abs(rec["e"] - rec["sl"])
                rec["t_from"] = k["t"]
                return track(rec, c, now, cfg, dry)
        return False
    e, sl, tp = rec["e"], rec["sl"], rec["tp"]
    risk = abs(e - sl)
    for k in after:
        if (k["l"] <= sl) if side == 1 else (k["h"] >= sl):
            log_result(rec, -1 - COST * e / risk, "kena SL", now, cfg, dry); return True
        if (k["h"] >= tp) if side == 1 else (k["l"] <= tp):
            log_result(rec, side * (tp - e) / risk - COST * e / risk, "kena TP", now, cfg, dry); return True
        end = (rec["strat"] == "MR" and k["t"] >= rec["t_in"] + (MR_HOLD - 1) * 3600) or \
              (rec["strat"] == "LB" and (utc(k["t"]).hour >= 19 or utc(k["t"]).date() != utc(rec["t_from"]).date()))
        if end:
            R = side * (k["c"] - e) / risk - COST * e / risk
            log_result(rec, R, f"tutup waktu di {k['c']:.5f}", now, cfg, dry); return True
    return False


# ------------------------------------------------------------------ sinyal
def card_mr(side, e, sl, tp, cfg, t_sig):
    arah = "LONG" if side == 1 else "SHORT"
    lot, loss = lot_size(e, sl, cfg)
    rr = abs(tp - e) / abs(e - sl)
    return (HEAD + f"<b>#EURUSD - {arah.capitalize()}</b> {'🟢' if side == 1 else '🔴'}  (mean reversion)\n\n"
            f"Entry: market sekarang ≈ {e:.5f}\n"
            f"Stop Loss: {sl:.5f} ({pips(abs(e - sl))})\n"
            f"Take Profit: {tp:.5f} ({pips(abs(tp - e))})\n"
            f"R:R 1:{rr:.1f} · tutup manual bila belum kena setelah 24 jam ({wib(t_sig + 25 * 3600, '%H:%M')} besok)\n"
            f"Lot: <b>{lot:.2f}</b> ({cfg['account']}) · risiko {cfg['risk_pct'] * 100:.2f}% ≈ {money(loss, cfg)}\n\n"
            f"<i>Harga dari Binance EURUSDT, di Exness bisa beda 1-3 pip: pakai jarak pip SL/TP di atas "
            f"dari harga entry kamu.</i>")


def card_lb(hi, lo, cfg):
    risk = hi - lo
    lot, loss = lot_size(hi, lo, cfg)
    return (HEAD + "<b>#EURUSD - London breakout</b> 🇬🇧  (pasang 2 pending order)\n\n"
            f"🟢 Buy Stop {hi:.5f} · SL {lo:.5f} · TP {hi + LB_TP * risk:.5f}\n"
            f"🔴 Sell Stop {lo:.5f} · SL {hi:.5f} · TP {lo - LB_TP * risk:.5f}\n"
            f"Range Asia {pips(risk)} · R:R 1:{LB_TP:g}\n"
            f"Lot: <b>{lot:.2f}</b> ({cfg['account']}) · risiko {cfg['risk_pct'] * 100:.2f}% ≈ {money(loss, cfg)}\n\n"
            "• Satu terisi → hapus pending yang lain\n"
            "• Belum terisi sampai 19:00 WIB → hapus keduanya\n"
            "• Masih jalan setelah 03:00 WIB → tutup saat bangun\n\n"
            "<i>Harga dari Binance EURUSDT, cek selisih dengan harga Exness dan geser level dengan selisih itu.</i>")


def scan(dry):
    cfg = load(CFG, {})
    if not cfg.get("enabled", True):
        print("bot forex dimatikan (config.json enabled=false)"); return
    state = load(STATE, {"open": [], "sent": {}})
    now = int(time.time())
    c, live = fetch(now)
    changed = False
    # 1) lacak posisi berjalan
    keep = []
    for rec in state["open"]:
        if track(rec, c, now, cfg, dry):
            changed = True
        else:
            keep.append(rec)
    state["open"] = keep
    ind = indicators(c)
    i = len(c) - 1
    last = c[i]
    aktif = jam_aktif(now, cfg)
    if not aktif:
        print(f"di luar jam aktif (mulai {cfg.get('jam_mulai_wib', 0)}:00 WIB): sinyal baru tidak dikirim")
    fresh = now - (last["t"] + 3600) < 2 * 3600 and forex_open(now) and aktif
    # 2) mean reversion (maks 1 posisi MR)
    if fresh and not any(r["strat"] == "MR" for r in keep):
        side = 0
        if ind["adx"][i] < MR_ADX:
            if last["c"] < ind["mid"][i] - 2 * ind["sd"][i] and ind["rsi"][i] < MR_RSI: side = 1
            if last["c"] > ind["mid"][i] + 2 * ind["sd"][i] and ind["rsi"][i] > 100 - MR_RSI: side = -1
        key = f"MR-{last['t']}"
        print(f"MR: adx {ind['adx'][i]:.1f} rsi {ind['rsi'][i]:.1f} side {side}")
        if side and key not in state["sent"]:
            e = live; risk = MR_KSL * ind["atr"][i]; sl = e - side * risk; tp = ind["mid"][i]
            state["sent"][key] = now; changed = True
            if side * (tp - e) > 0.2 * risk:
                send(card_mr(side, e, sl, tp, cfg, last["t"]), dry)
                state["open"].append(dict(strat="MR", label="mean reversion", dir="LONG" if side == 1 else "SHORT",
                                          e=e, sl=sl, tp=tp, t_in=last["t"] + 3600, t_from=last["t"] + 3600))
    # 3) London breakout: dikirim sekali per hari kerja, setelah candle 06 UTC close
    d = utc(now)
    key = f"LB-{d.date()}"
    if d.weekday() < 5 and 7 <= d.hour < 12 and key not in state["sent"]:
        asia = [k for k in c if utc(k["t"]).date() == d.date() and utc(k["t"]).hour < 7]
        if len(asia) >= 6 and asia[-1]["t"] == int(datetime(d.year, d.month, d.day, 6, tzinfo=timezone.utc).timestamp()):
            hi, lo = max(k["h"] for k in asia), min(k["l"] for k in asia)
            day7 = int(datetime(d.year, d.month, d.day, 7, tzinfo=timezone.utc).timestamp())
            if not aktif:
                hi = None                                   # tunggu jam aktif, belum ditandai terkirim
            elif any(k["h"] > hi or k["l"] < lo for k in c if k["t"] >= day7):
                print("LB: range Asia sudah tembus sebelum jam aktif, sinyal dilewati")
                state["sent"][key] = now; changed = True; hi = None
        else:
            hi = None
        if hi is not None:
            state["sent"][key] = now; changed = True
            send(card_lb(hi, lo, cfg), dry)
            rec = dict(strat="LB", label="London breakout", dir="-", hi=hi, lo=lo, t_from=day7, t_in=day7)
            if not track(rec, c, now, cfg, dry):
                state["open"].append(rec)
    for k in [k for k, v in state["sent"].items() if v < now - 14 * 86400]:
        del state["sent"][k]; changed = True
    if changed and not dry:
        with open(STATE, "w") as f:
            json.dump(state, f, indent=1)
    print(f"selesai: {len(state['open'])} posisi/pending dipantau")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--test", action="store_true")
    a = p.parse_args()
    if a.test:
        send("✅ Bot uji coba forex EURUSD tersambung. Pesan hanya datang saat ada sinyal atau hasil trade.", a.dry_run)
        return
    scan(a.dry_run)


if __name__ == "__main__":
    main()
