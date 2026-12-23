"""
Strategia Dani — entrata meccanica sopra il filtro macro + retail (simulazione).

Regole (esempio SHORT; il LONG è specchiato):
  1. Filtro (video e libro p. 14 e 40): macro SHORT, cioè valuta debole contro valuta forte
     (almeno MACRO_GAP punti di differenza), e maggioranza dei retail dalla parte opposta.
     COT e variazione del 2Y non sono richiesti: nel video non ci sono.
  2. "Anomalia di volatilità": nella settimana in corso il prezzo è salito di almeno
     1 ATR(50, D1) dal minimo della settimana (movimento contro la macro).
  3. Conferma: l'ultima candela H1 chiusa è SOPRA il "VWAP" della settimana precedente
     (approssimato con il prezzo medio (H+L+C)/3 delle candele H1: sul forex non c'è volume reale).
  4. Ultima conferma: RSI(9) su H1 >= 75 (per il LONG <= 25).
  5. Entrata al prezzo attuale. Stop = 1 ATR + spread; Take profit = 1,5 volte lo stop.
  6. Uscita solo a stop o take profit (la perdita del filtro non chiude l'operazione).
  7. Niente entrate nuove da 60 minuti prima a 30 dopo una decisione sui tassi di una delle due valute
     (lo applica cloud_runner.py; le operazioni già aperte restano a stop e take profit).
  8. Niente entrate nuove che comprano una valuta con ultima decisione dovish (bootcamp giorno 9), come il 3/3.
Una sola operazione aperta per coppia; al massimo un'entrata per coppia per settimana.
"""
from datetime import datetime, timedelta, timezone

import requests

import costs

ATR_PERIOD = 50
RSI_PERIOD = 9
RSI_SHORT, RSI_LONG = 75, 25
RR = 1.5
MACRO_GAP = 2                    # differenza minima tra i punteggi macro delle due valute (scelta nostra)
RETAIL_MIN = 75                  # % minima di retail dalla parte opposta (video: 72-73% che sale a 77-78% con l'anomalia)
SPREAD_PIPS = 1.5
UA = {"User-Agent": "Mozilla/5.0"}
TF, TF_SEC = "1h", 3600          # timeframe di entrata: H1


def pip(pair):
    return 0.01 if "JPY" in pair else 0.0001


def candles(pair, interval, rng):
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{pair}=X?interval={interval}&range={rng}",
                     headers=UA, timeout=25)
    r.raise_for_status()
    j = r.json()["chart"]["result"][0]
    q = j["indicators"]["quote"][0]
    out = []
    for t, o, h, l, c in zip(j["timestamp"], q["open"], q["high"], q["low"], q["close"]):
        if None in (o, h, l, c):
            continue
        out.append({"t": t, "o": o, "h": h, "l": l, "c": c})
    return out, j["meta"].get("regularMarketPrice")


def atr(daily, n=ATR_PERIOD):
    trs = []
    for i in range(1, len(daily)):
        h, l, pc = daily[i]["h"], daily[i]["l"], daily[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if len(trs) < n:
        return None
    a = sum(trs[:n]) / n                      # media di Wilder, come TradingView
    for tr in trs[n:]:
        a = (a * (n - 1) + tr) / n
    return a


def rsi(closes, n=RSI_PERIOD):
    if len(closes) <= n:
        return None
    g = l = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        g += max(d, 0); l += max(-d, 0)
    g /= n; l /= n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        g = (g * (n - 1) + max(d, 0)) / n
        l = (l * (n - 1) + max(-d, 0)) / n
    return 100.0 if l == 0 else 100 - 100 / (1 + g / l)


def week_start(ts):
    """Inizio settimana forex: domenica 21:00 UTC (apertura di Sydney)."""
    d = datetime.fromtimestamp(ts, timezone.utc)
    s = (d - timedelta(days=(d.weekday() + 1) % 7)).replace(hour=21, minute=0, second=0, microsecond=0)
    if s > d:
        s -= timedelta(days=7)
    return s


def daily_from_hourly(hourly):
    """Candele giornaliere chiuse alle 17 di New York, come broker e TradingView.
    Le giornaliere di Yahoo hanno massimi e minimi più larghi e gonfiano l'ATR."""
    from zoneinfo import ZoneInfo
    ny, days = ZoneInfo("America/New_York"), {}
    for c in hourly:
        t = datetime.fromtimestamp(c["t"], ny).replace(tzinfo=None) + timedelta(hours=7)
        if t.weekday() > 4:
            continue
        d = days.setdefault(t.date(), {"h": c["h"], "l": c["l"]})
        d["h"], d["l"], d["c"] = max(d["h"], c["h"]), min(d["l"], c["l"]), c["c"]
    today = (datetime.now(ny).replace(tzinfo=None) + timedelta(hours=7)).date()
    return [days[k] for k in sorted(days) if k < today]


def filters(scores, retail):
    """{coppia: direzione} per le coppie con macro forte contro debole e retail dalla parte opposta."""
    out = {}
    for pair, s in retail.items():
        a, b, long = scores.get(pair[:3]), scores.get(pair[3:]), (s or {}).get("long")
        if a is None or b is None or long is None or abs(a - b) < MACRO_GAP:
            continue
        d = 1 if a > b else -1
        if (100 - long if d > 0 else long) >= RETAIL_MIN:
            out[pair] = d
    return out


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def analyse(pair, direction):
    """Restituisce lo stato della strategia per una coppia nella direzione del filtro."""
    hourly, live = candles(pair, TF, "1y")
    now = datetime.now(timezone.utc)
    hourly = [c for c in hourly if c["t"] + TF_SEC <= now.timestamp()]     # solo candele chiuse
    a = atr(daily_from_hourly(hourly))
    if not a or len(hourly) < 30:
        return None
    ws = week_start(now.timestamp())
    prev_ws = ws - timedelta(days=7)
    this_week = [c for c in hourly if c["t"] >= ws.timestamp()]
    prev_week = [c for c in hourly if prev_ws.timestamp() <= c["t"] < ws.timestamp()]
    if not prev_week:                                      # a inizio settimana (domenica sera) this_week può essere vuota
        return None
    anchored = prev_week + this_week                       # VWAP ancorato alla settimana precedente, che prosegue
    vwap = sum((c["h"] + c["l"] + c["c"]) / 3 for c in anchored) / len(anchored)
    # anomalia: movimento di 1 ATR contro la macro partendo dall'estremo della settimana
    anomaly, ext = False, None
    for c in this_week:
        if direction < 0:
            ext = c["l"] if ext is None else min(ext, c["l"])
            if c["h"] - ext >= a: anomaly = True
        else:
            ext = c["h"] if ext is None else max(ext, c["h"])
            if ext - c["l"] >= a: anomaly = True
    last = hourly[-1]
    r = rsi([c["c"] for c in hourly])
    vwap_ok = last["c"] > vwap if direction < 0 else last["c"] < vwap
    rsi_ok = r is not None and (r >= RSI_SHORT if direction < 0 else r <= RSI_LONG)
    return {"atr": a, "atr_pips": round(a / pip(pair), 1), "vwap": vwap, "rsi": None if r is None else round(r, 1),
            "anomaly": anomaly, "vwap_ok": vwap_ok, "rsi_ok": rsi_ok, "week": ws.date().isoformat(),
            "price": live or last["c"], "hourly": hourly}


def check_exits(pair, t, hourly):
    """Stop / take profit toccati dalle candele H1 dopo l'entrata. Se entrambi nella stessa candela: stop."""
    entry_ts = datetime.fromisoformat(t["entryAt"]).timestamp()
    for c in hourly:
        if c["t"] + TF_SEC <= entry_ts:
            continue
        hit_sl = c["h"] >= t["sl"] if t["dir"] < 0 else c["l"] <= t["sl"]
        hit_tp = c["l"] <= t["tp"] if t["dir"] < 0 else c["h"] >= t["tp"]
        if hit_sl or hit_tp:
            px = t["sl"] if hit_sl else t["tp"]
            return px, iso(c["t"] + TF_SEC), "stop" if hit_sl else "target"
    return None


def run(state, full, now_iso, tab):
    """Aggiorna state['dani'] e restituisce gli eventi (entrate/uscite) da notificare."""
    D = state.setdefault("dani", {"open": {}, "closed": [], "last_week": {}, "watch": {}})
    D.setdefault("watch", {})
    events, watch = [], {}
    for pair in sorted(set(full) | set(D["open"])):
        try:
            o = D["open"].get(pair)
            info = analyse(pair, o["dir"] if o else full[pair])
        except Exception as e:  # noqa: BLE001
            print(f"ERR  Strategia Dani {pair}: {e}")
            continue
        if not info:
            continue
        if o:                                                   # gestione operazione aperta
            ex = check_exits(pair, o, info["hourly"])
            if ex:
                px, at, why = ex
                c = {**o, "exit": px, "exitAt": at, "why": why, **costs.net(o, px, at, tab)}
                D["closed"].append(c); del D["open"][pair]
                events.append({"kind": "exit", "trade": c})
            continue
        d = full[pair]
        watch[pair] = {k: info[k] for k in ("atr_pips", "rsi", "anomaly", "vwap_ok", "rsi_ok")} | {"dir": d, "vwap": round(info["vwap"], 5)}
        if D["last_week"].get(pair) == info["week"]:
            continue                                            # già entrata questa settimana
        if info["anomaly"] and info["vwap_ok"] and info["rsi_ok"]:
            px = info["price"]
            dist = info["atr"] + SPREAD_PIPS * pip(pair)
            nd = 3 if "JPY" in pair else 5
            t = {"id": f"{pair}-{now_iso[:16]}", "pair": pair, "dir": d, "entry": round(px, nd), "entryAt": now_iso,
                 "sl": round(px - d * dist, nd), "tp": round(px + d * dist * RR, nd),
                 "risk_pips": round(dist / pip(pair), 1), "atr_pips": info["atr_pips"], "rsi": info["rsi"]}
            D["open"][pair] = t
            D["last_week"][pair] = info["week"]
            events.append({"kind": "entry", "trade": t})
    D["watch"] = watch
    D["updated_at"] = now_iso
    return events
