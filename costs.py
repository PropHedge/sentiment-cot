#!/usr/bin/env python3
"""
costs.py
========
Costi delle operazioni simulate, in pips: spread e swap (nessuna commissione).

Spread: [normale, ora del rollover (17-18 di New York)]. Metà si paga in entrata, metà in uscita.
  Le coppie MEASURED sono la mediana di un anno di barre M1 del broker; le altre sono stime.
Swap: stima = (tasso valuta comprata - tasso valuta venduta - ricarico del broker) / 365 per notte,
  addebitato alle 17:00 di New York da lunedì a venerdì, triplo il mercoledì (giovedì per USDCAD).

La stessa formula è in web/dashboard.html (tradeCosts): se cambi una, cambia anche l'altra.
"""
from datetime import datetime, timedelta

MEASURED = {"EURUSD": [1.8, 4.5], "GBPUSD": [2.0, 8.1], "AUDUSD": [2.0, 5.2], "NZDUSD": [1.8, 6.3], "USDJPY": [2.3, 8.4],
            "EURJPY": [1.7, 11.0], "GBPJPY": [2.5, 21.5], "AUDJPY": [1.9, 12.1], "NZDJPY": [1.8, 13.3], "CADJPY": [1.8, 11.1],
            "CHFJPY": [2.6, 33.6], "EURGBP": [1.5, 6.3]}
ESTIMATED = {"USDCAD": 2.0, "USDCHF": 2.0, "EURAUD": 2.8, "EURNZD": 3.5, "EURCAD": 2.6, "EURCHF": 2.2, "GBPAUD": 3.3, "GBPNZD": 4.2,
             "GBPCAD": 3.2, "GBPCHF": 2.8, "AUDNZD": 2.6, "AUDCAD": 2.4, "AUDCHF": 2.2, "NZDCAD": 2.6, "NZDCHF": 2.4, "CADCHF": 2.2}
SPREAD = {**MEASURED, **{p: [v, round(v * 5, 1)] for p, v in ESTIMATED.items()}}
MARKUP = 1.0              # ricarico del broker sullo swap, % annuo (stima)


def pip(pair):
    return 0.01 if "JPY" in pair else 0.0001


def table(currencies, prices):
    """Tabella usata anche dalla pagina: spread e swap per notte [long, short], in pips."""
    swap = {}
    for p in SPREAD:
        a, b = ((currencies.get(c) or {}).get("policy") or {} for c in (p[:3], p[3:]))
        if prices.get(p) and a.get("rate") is not None and b.get("rate") is not None:
            unit, diff = prices[p] / pip(p) / 365 / 100, a["rate"] - b["rate"]
            swap[p] = [round((diff - MARKUP) * unit, 3), round((-diff - MARKUP) * unit, 3)]
    return {"spread": SPREAD, "swap": swap, "measured": sorted(MEASURED), "markup": MARKUP}


def _ny(iso):
    from zoneinfo import ZoneInfo
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))


def nights(pair, start, end):
    """Notti di swap tra due istanti (il mercoledì vale 3)."""
    a, b = _ny(start).replace(tzinfo=None), _ny(end).replace(tzinfo=None)
    t, n = a.replace(hour=17, minute=0, second=0, microsecond=0), 0
    if t <= a:
        t += timedelta(days=1)
    while t <= b:
        if t.weekday() < 5:
            n += 3 if t.weekday() == (3 if pair == "USDCAD" else 2) else 1
        t += timedelta(days=1)
    return n


def net(trade, exit_px, exit_at, tab):
    """Pips lordi, spread, swap e netti. 'pips' è sempre il netto."""
    p = trade["pair"]
    gross = round((exit_px - trade["entry"]) * trade["dir"] / pip(p), 1)
    s = (tab.get("spread") or SPREAD)[p]
    spread = round(sum(s[1 if _ny(t).hour == 17 else 0] for t in (trade["entryAt"], exit_at)) / 2, 1)
    n = nights(p, trade["entryAt"], exit_at)
    swap = round(n * (tab.get("swap", {}).get(p) or [0, 0])[0 if trade["dir"] > 0 else 1], 1)
    return {"gross": gross, "spread": spread, "swap": swap, "nights": n, "pips": round(gross - spread + swap, 1)}


def migrate(state, tab):
    """Operazioni chiuse prima dell'introduzione dei costi: ricalcolate una volta sola."""
    for box in ("trades", "dani"):
        for t in (state.get(box) or {}).get("closed", []):
            if "gross" not in t:
                t.update(net(t, t["exit"], t["exitAt"], tab))
                for e in state.get("events") or []:
                    c = e.get("closed")
                    if box == "trades" and c and e["pair"] == t["pair"] and c["entry"] == t["entry"] and c["exit"] == t["exit"]:
                        c["pips"] = t["pips"]
