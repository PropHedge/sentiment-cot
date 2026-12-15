"""
Backtest della Strategia Dani sulle barre M1 esportate da MT5 (cartella Desktop/CSV).

Regole (identiche all'indicatore e alla simulazione su GitHub), esempio SHORT:
  - anomalia: nella settimana il prezzo sale di >= 1 ATR(50, D1) dal minimo della settimana
  - una candela H1 chiude SOPRA il VWAP ancorato alla settimana precedente (volume tick)
  - RSI(9) H1 >= 75           (LONG: <= 25, sotto il VWAP, anomalia dal massimo)
  - entrata all'apertura della candela M1 successiva
  - stop = 1 ATR + 1,5 pips, target = 1,5 x stop; gestione minuto per minuto (se nello
    stesso minuto tocca stop e target, conta lo stop)
  - una sola entrata per settimana (senza filtri: una per direzione), una sola operazione aperta per coppia
  - costi: spread reale del broker (colonna SPREAD, metà in entrata e metà in uscita) e swap
    stimato con i tassi ufficiali dell'epoca meno il ricarico di costs.py

Filtri confrontati (i dati sono usati solo da quando erano pubblici):
  A. nessun filtro (solo tecnica, entrambe le direzioni)
  M. direzione macro (tono della banca + repricing 2Y)
  D. macro forte contro debole (almeno 2 punti): il filtro di Dani, senza il retail
  R. come D, con almeno il 75% di retail STIMATI dalla parte opposta: la versione più vicina al video
  S. solo retail stimati, senza macro
     Stima: % long = RETAIL_A + RETAIL_K * (prezzo - EMA50) / ATR50, tarata sui retail veri di
     14 coppie dal 6 al 15 dicembre 2026 (errore medio su coppia esclusa: circa 10 punti).
Uscite (variabile EXIT): rr = target 1:1,5; tondo = primo numero tondo oltre 1R, con break even
  a 1R o alla rottura di un numero tondo; settimana = minimo/massimo della settimana precedente.
  C. macro + COT
  B. macro + COT + 2Y: il 3/3 ricostruito
Differenze dal 3/3 dal vivo: il retail (FXSSI) e le sorprese sui dati non hanno uno storico gratuito.
Uso:  py backtest_dani.py
"""
import gzip, io, json, os, sys, time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import costs
import macro_fetcher as mf

CSV_DIR = Path.home() / "Desktop" / "CSV"
OUT = Path(__file__).parent / "risultati"
CACHE = Path(__file__).parent / "cache"
PAIRS = ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDJPY", "EURJPY", "GBPJPY", "AUDJPY",
         "NZDJPY", "CADJPY", "CHFJPY", "EURGBP"]
ATR_LEN, RSI_LEN, RSI_S, RSI_L, RR, SPREAD_PIPS = 50, 9, 75, 25, 1.5, 1.5
START = np.datetime64(os.environ.get("START", "2022-01-01"))
EXIT = os.environ.get("EXIT", "rr")
RETAIL_A, RETAIL_K, RETAIL_MIN = 55.8, -5.3, 75
TF_MIN = int(os.environ.get("TF_MIN", 60))      # timeframe di entrata: H1 (come nel video)

pip_of = lambda p: 0.01 if "JPY" in p else 0.0001
point_of = lambda p: 0.001 if "JPY" in p else 0.00001


# ------------------------------------------------------------------ dati M1
def load_m1(pair):
    f = next(CSV_DIR.glob(f"{pair}.s_M1*.csv"))
    raw = f.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    df = pd.read_csv(io.BytesIO(raw), sep="\t")
    df.columns = [c.strip("<>").lower() for c in df.columns]
    df["t"] = pd.to_datetime(df["date"] + " " + df["time"], format="%Y.%m.%d %H:%M:%S")
    return df[["t", "open", "high", "low", "close", "tickvol", "spread"]].set_index("t")


def atr_wilder(d, n):
    pc = d["close"].shift()
    tr = pd.concat([d["high"] - d["low"], (d["high"] - pc).abs(), (d["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def rsi_wilder(c, n):
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn)


# ------------------------------------------------------------------ COT e 2Y storici
CFTC = {"EUR": "099741", "GBP": "096742", "JPY": "097741", "CHF": "092741", "CAD": "090741",
        "AUD": "232741", "NZD": "112741", "USD": "098662"}
# NZ: CNBC non ha lo storico del 2Y, si usa l'1Y come sostituto
Y2 = {"USD": "US2Y", "EUR": "DE2Y-DE", "GBP": "UK2Y-GB", "JPY": "JP2Y-JP", "CAD": "CA2Y-CA",
      "AUD": "AU2Y-AU", "NZD": "NZ1Y-NZ", "CHF": "CH2Y-CH"}


def cached(name, fn):
    CACHE.mkdir(exist_ok=True)
    p = CACHE / name
    if p.exists():
        return json.loads(p.read_text())
    v = fn(); p.write_text(json.dumps(v)); return v


def cot_index_series(cur):
    def fetch():
        r = requests.get("https://publicreporting.cftc.gov/resource/6dca-aqww.json", params={
            "$select": "report_date_as_yyyy_mm_dd,noncomm_positions_long_all,noncomm_positions_short_all",
            "$where": f"cftc_contract_market_code='{CFTC[cur]}' AND report_date_as_yyyy_mm_dd >= '2017-01-01'",
            "$order": "report_date_as_yyyy_mm_dd", "$limit": 5000}, timeout=60)
        r.raise_for_status()
        return [[x["report_date_as_yyyy_mm_dd"][:10], float(x["noncomm_positions_long_all"]) - float(x["noncomm_positions_short_all"])] for x in r.json()]
    rows = cached(f"cot_{cur}.json", fetch)
    s = pd.Series([n for _, n in rows], index=pd.to_datetime([d for d, _ in rows]))
    lo, hi = s.rolling(156, min_periods=52).min(), s.rolling(156, min_periods=52).max()
    idx = (s - lo) / (hi - lo).replace(0, np.nan) * 100
    idx.index = idx.index + pd.Timedelta(days=3)     # pubblicato il venerdì
    return idx


def y2_change_series(cur):
    def fetch():
        r = requests.get(f"https://ts-api.cnbc.com/harmony/app/charts/5Y.json?symbol={Y2[cur]}", timeout=30, headers={"User-Agent": "Mozilla/5.0"})
        return [[b["tradeTime"][:8], float(b["close"])] for b in r.json()["barData"]["priceBars"]]
    rows = cached(f"y2_{cur}.json", fetch)
    s = pd.Series([v for _, v in rows], index=pd.to_datetime([d for d, _ in rows]))
    chg = s - s.shift(4)
    chg.index = chg.index + pd.Timedelta(days=7)     # la candela settimanale è nota a fine settimana
    return chg


def policy_series(cur):
    """Tasso ufficiale giornaliero (BIS), noto dal giorno dopo."""
    def fetch():
        url = f"https://stats.bis.org/api/v1/data/WS_CBPOL/D.{mf.BIS_AREA[cur]}?startPeriod=2019-06-01&format=csv&detail=dataonly"
        import csv
        rows = csv.DictReader(io.StringIO(mf._get(url).text))
        return sorted([r["TIME_PERIOD"], float(r["OBS_VALUE"])] for r in rows if r["OBS_VALUE"] not in ("", "NaN"))
    rows = cached(f"policy_{cur}.json", fetch)
    s = pd.Series([v for _, v in rows], index=pd.to_datetime([d for d, _ in rows]) + pd.Timedelta(days=1))
    days = pd.date_range(s.index[0], "2026-12-31")
    return s.reindex(days, method="ffill")


def macro_score(cur):
    """Tono (-2..+2) + repricing (-1..+1), stesse soglie di macro_fetcher.score_currency."""
    rate = policy_series(cur)
    move = rate.diff().where(lambda x: x.abs() > 1e-9)
    last, when = move.ffill(), pd.Series(move.index.where(move.notna()), index=move.index).ffill()
    recent = (rate.index.to_series() - when).dt.days <= mf.RECENT_MOVE_DAYS
    tone = np.sign(last).where(recent, 0).fillna(0)
    rows = cached(f"y2_{cur}.json", lambda: None)
    y = pd.Series([v for _, v in rows], index=pd.to_datetime([d for d, _ in rows]) + pd.Timedelta(days=7)).reindex(rate.index, method="ffill")
    gap, chg = y - rate, y2_change_series(cur).reindex(rate.index, method="ffill") * 100
    sign = lambda x, t: (x > t).astype(int) - (x < -t).astype(int)
    return (tone + sign(gap, mf.PRICING_THRESHOLD) + sign(chg, mf.REPRICING_BP)).where(y.notna() & chg.notna())


def swap_pips(pair, d, e, t0, t1):
    """Orario del server = New York + 7 ore: lo swap si addebita a mezzanotte."""
    a, b = policy_series_c(pair[:3]), policy_series_c(pair[3:])
    tot = 0.0
    for day in pd.date_range(pd.Timestamp(t0).normalize(), pd.Timestamp(t1).normalize() - pd.Timedelta(days=1)):
        if day.weekday() < 5:
            tot += (3 if day.weekday() == 2 else 1) * ((a[day] - b[day]) * d - costs.MARKUP)
    return tot * e / pip_of(pair) / 365 / 100


_P = {}
def policy_series_c(c):
    if c not in _P: _P[c] = policy_series(c)
    return _P[c]


def pair_filters(pair, index):
    A, B = pair[:3], pair[3:]
    m = np.sign(macro_score(A) - macro_score(B)).reindex(index, method="ffill").fillna(0).astype(int).values
    cot = (cot_index_series(A) - cot_index_series(B).reindex(cot_index_series(A).index, method="ffill") + 100) / 2
    cot_dir = np.sign((cot > 55).astype(int) - (cot < 45).astype(int))
    ya, yb = y2_change_series(A), y2_change_series(B)
    yd = (ya - yb.reindex(ya.index, method="ffill"))
    y_dir = np.sign((yd > 0.02).astype(int) - (yd < -0.02).astype(int))
    c = cot_dir.reindex(index, method="ffill").fillna(0).astype(int).values
    y = y_dir.reindex(index, method="ffill").fillna(0).astype(int).values
    g = (macro_score(A) - macro_score(B)).reindex(index, method="ffill").fillna(0).abs().values >= 2
    return m, c, y, g


VARIANTS = {"A": "Solo tecnica", "M": "Tecnica + macro", "D": "Tecnica + macro forte/debole",
            "R": "Tecnica + macro forte/debole + retail stimati (Dani)", "S": "Tecnica + retail stimati", "C": "Tecnica + macro + COT", "B": "Tecnica + macro + COT + 2Y (3/3 ricostruito)"}


def simulate(mode, d, e, dist, pip, atr_p, wk, hi, lo):
    """Indice M1 e prezzo di uscita, oppure None se ancora aperta o senza target valido."""
    sl, be = e - d * dist, None
    step = (100 if atr_p > 50 else 50 if atr_p >= 25 else 25) * pip
    rnd = lambda x: (np.floor(x / step + 1e-9) + 1) * step if d > 0 else (np.ceil(x / step - 1e-9) - 1) * step
    if mode == "rr":
        tp = e + d * dist * RR
    elif mode == "tondo":
        tp, be = rnd(e + d * dist), min(dist, abs(rnd(e) - e))
    else:
        tp = wk
        if (tp - e) * d <= 0:
            return None
    first = lambda m: int(np.argmax(m)) if m.any() else 10**12
    ks = first(hi >= sl if d < 0 else lo <= sl)
    kt = first(lo <= tp if d < 0 else hi >= tp)
    if be is not None:
        kb = first(lo <= e - be if d < 0 else hi >= e + be)
        if kb < min(ks, kt):
            k2 = first(hi[kb + 1:] >= e if d < 0 else lo[kb + 1:] <= e)
            k2 = k2 + kb + 1 if k2 < 10**12 else k2
            if min(k2, kt) == 10**12: return None
            return (k2, e, False) if k2 <= kt else (kt, tp, True)
    if min(ks, kt) == 10**12: return None
    return (ks, sl, False) if ks <= kt else (kt, tp, True)


# ------------------------------------------------------------------ backtest di una coppia
def backtest(pair, m1):
    pip, pt = pip_of(pair), point_of(pair)
    d1 = m1.resample("1D").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    atr_prev = atr_wilder(d1, ATR_LEN).shift(1)                 # ATR dell'ultimo giorno CHIUSO
    m15 = m1.resample(f"{TF_MIN}min", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "tickvol": "sum"}).dropna()
    m15["rsi"] = rsi_wilder(m15["close"], RSI_LEN)
    m15["atr"] = atr_prev.reindex(m15.index.normalize()).values
    m15["week"] = (m15.index - pd.to_timedelta(m15.index.weekday, unit="D")).normalize()
    macro_dir, cot_dir, y_dir, strong = pair_filters(pair, m15.index)

    ema = d1["close"].ewm(span=50).mean().shift(1).reindex(m15.index.normalize()).values
    retail = RETAIL_A + RETAIL_K * (m15["close"].values - ema) / m15["atr"].values
    wkx = m15.groupby("week").agg({"high": "max", "low": "min"}).shift(1).reindex(m15["week"].values)
    prevH, prevL = wkx["high"].values, wkx["low"].values

    H, L, C, V = (m15[k].values for k in ("high", "low", "close", "tickvol"))
    R, A, W = m15["rsi"].values, m15["atr"].values, m15["week"].values
    tp3v = (H + L + C) / 3 * np.maximum(V, 1)
    vv = np.maximum(V, 1).astype(float)

    m1_t = m1.index.values
    m1h, m1l, m1o, m1s = m1["high"].values, m1["low"].values, m1["open"].values, m1["spread"].values
    end_t = m15.index.values + np.timedelta64(TF_MIN, "m")
    entry_idx = np.searchsorted(m1_t, end_t)                   # prima M1 dopo la chiusura della M15

    signals = []
    pPV = pV = cPV = cV = 0.0
    wl = wh = None; anS = anL = False
    for i in range(len(m15)):
        if i == 0 or W[i] != W[i - 1]:
            pPV, pV, cPV, cV = cPV, cV, 0.0, 0.0
            wl, wh, anS, anL = L[i], H[i], False, False
        cPV += tp3v[i]; cV += vv[i]
        wl, wh = min(wl, L[i]), max(wh, H[i])
        a = A[i]
        if not a == a or pV == 0 or not R[i] == R[i]:
            continue
        if H[i] - wl >= a: anS = True
        if wh - L[i] >= a: anL = True
        vwap = (pPV + cPV) / (pV + cV)
        if anS and C[i] > vwap and R[i] >= RSI_S:
            signals.append((i, -1, a))
        if anL and C[i] < vwap and R[i] <= RSI_L:
            signals.append((i, 1, a))

    trades = {k: [] for k in VARIANTS}
    for variant in trades:
        busy_until = np.datetime64("1970-01-01")
        done = set()
        for i, d, a in signals:
            if variant not in "AS" and macro_dir[i] != d: continue
            if variant in "DR" and not strong[i]: continue
            if variant in "RS" and not (100 - retail[i] if d > 0 else retail[i]) >= RETAIL_MIN: continue
            if variant in "CB" and cot_dir[i] != d: continue
            if variant == "B" and y_dir[i] != d: continue
            key = (W[i], d if variant in "AS" else 0)
            if key in done: continue
            j = entry_idx[i]
            if j >= len(m1_t) or m1_t[j] < busy_until or m1_t[j] < START: continue
            done.add(key)
            e = m1o[j]; dist = a + SPREAD_PIPS * pip
            res = simulate(EXIT, d, e, dist, pip, a / pip, prevL[i] if d < 0 else prevH[i], m1h[j:], m1l[j:])
            if res is None: continue                                   # ancora aperta a fine dati
            k, exit_px, win = res
            sl, tp = e - d * dist, e + d * dist * RR
            cost = (m1s[j] + m1s[j + k]) / 2 * pt / pip
            swap = swap_pips(pair, d, e, m1_t[j], m1_t[j + k])
            pips = (exit_px - e) * d / pip - cost + swap
            busy_until = m1_t[j + k]
            trades[variant].append({"pair": pair, "dir": d, "entry_time": str(m1_t[j])[:16], "exit_time": str(m1_t[j + k])[:16],
                                    "entry": round(e, 5), "sl": round(sl, 5), "tp": round(tp, 5), "exit": round(exit_px, 5),
                                    "risk_pips": round(dist / pip, 1), "gross_pips": round((exit_px - e) * d / pip, 1), "spread_pips": round(cost, 2), "swap_pips": round(swap, 2), "pips": round(pips, 1),
                                    "retail": round(retail[i]), "r": round(pips / (dist / pip), 3), "win": bool(win)})
    return trades


def stats(df):
    if df.empty: return {}
    df = df.sort_values("exit_time")
    eq = df["r"].cumsum(); dd = (eq - eq.cummax()).min()
    gw, gl = df.loc[df.r > 0, "r"].sum(), -df.loc[df.r < 0, "r"].sum()
    return {"operazioni": len(df), "vincenti %": round(df["win"].mean() * 100, 1), "pips netti": round(df["pips"].sum()),
            "pips lordi": round(df["gross_pips"].sum()), "spread": round(-df["spread_pips"].sum()), "swap": round(df["swap_pips"].sum()),
            "R totale": round(df["r"].sum(), 1), "R medio": round(df["r"].mean(), 3),
            "profit factor": round(gw / gl, 2) if gl else None, "max drawdown R": round(dd, 1),
            "durata media (giorni)": round((pd.to_datetime(df.exit_time) - pd.to_datetime(df.entry_time)).dt.total_seconds().mean() / 86400, 1)}


def main():
    OUT.mkdir(exist_ok=True)
    allt = {k: [] for k in VARIANTS}
    for p in PAIRS:
        t0 = time.time()
        m1 = load_m1(p)
        tr = backtest(p, m1)
        for k in allt: allt[k] += tr[k]
        print(f"{p}: {m1.index[0].date()} → {m1.index[-1].date()} · { {k: len(v) for k, v in tr.items()} } · {time.time()-t0:.0f}s", flush=True)
    names = VARIANTS
    summary = {}
    for k, rows in allt.items():
        df = pd.DataFrame(rows)
        df.to_csv(OUT / f"operazioni_{k}.csv", index=False)
        summary[names[k]] = stats(df)
        if not df.empty:
            summary[names[k]]["per coppia (R)"] = df.groupby("pair")["r"].sum().round(1).sort_values(ascending=False).to_dict()
            summary[names[k]]["per anno (R)"] = df.groupby(df.exit_time.str[:4])["r"].sum().round(1).to_dict()
    (OUT / "riepilogo.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
