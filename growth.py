#!/usr/bin/env python3
"""
growth.py
=========
Crescita, consumi e immobili (bootcamp giorno 7), da OCSE ed Eurostat, gratis e senza chiave:

  - PIL per componenti: stessa crescita, qualità diversa. Trainato dai consumi = solido,
    trainato dalle scorte = "gonfiato"
  - vendite al dettaglio in volume, cioè senza l'effetto dell'inflazione
  - prezzi reali delle case (tassi alti: effetto forte sulle famiglie di CAD, AUD e NZD)
  - core, servizi, disoccupazione e partecipazione dove labour_inflation.py non ha una fonte

Sono dati trimestrali o mensili pubblicati in ritardo: si riscaricano una volta al giorno.
"""
import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import requests

from labour_inflation import H, T, level, summarize

AREA = {"USA": "USD", "GBR": "GBP", "JPN": "JPY", "CHE": "CHF", "CAN": "CAD", "AUS": "AUD", "NZL": "NZD"}
REFRESH_H, RETRY_H = 24, 3


def _oecd(flow, start):
    r = requests.get(f"https://sdmx.oecd.org/public/rest/data/{flow}", headers=H, timeout=T + 20,
                     params={"startPeriod": start, "format": "csvfile", "dimensionAtObservation": "AllDimensions"})
    r.raise_for_status()
    out = []
    for x in csv.DictReader(io.StringIO(r.text)):
        try:
            x["v"] = float(x["OBS_VALUE"])
        except (TypeError, ValueError):
            continue
        out.append(x)
    return out


def _start(years):
    return f"{datetime.now(timezone.utc).year - years}-01"


def _qstart():
    return f"{datetime.now(timezone.utc).year - 1}-Q1"


def quality(g):
    """solido / gonfiato / None. Gonfiato: cresce, ma più della metà viene dalle scorte e più che dai consumi."""
    if g["growth"] <= 0 or g.get("stocks") is None or g.get("consumption") is None:
        return None
    if g["stocks"] > g["growth"] / 2 and g["stocks"] > g["consumption"]:
        return "gonfiato"
    rest = [g[k] for k in ("stocks", "invest", "net") if g.get(k) is not None]
    return "solido" if g["consumption"] > 0 and g["consumption"] >= max(rest) else None


def _gdp(date, growth, c, inv, st, net):
    r = lambda v: None if v is None else round(v, 2)  # noqa: E731
    g = {"date": date, "growth": r(growth), "consumption": r(c), "invest": r(inv), "stocks": r(st), "net": r(net)}
    return {**g, "quality": quality(g)}


def gdp_contrib():
    """USD, GBP, JPY, CAD: contributi già calcolati dall'OCSE."""
    by = {}
    for x in _oecd("OECD.SDD.NAD,DSD_NAMAIN1@DF_QNA_EXPENDITURE_CONTRIB,/all", _qstart()):
        key = {("P3", "S1M", "PD"): "c", ("P51G", "S1", "PD"): "i", ("P5M", "S1", "PD"): "s", ("B11", "S1", "PD"): "n",
               ("B1GQ", "S1", "PC"): "g"}.get((x["TRANSACTION"], x["SECTOR"], x["UNIT_MEASURE"]))
        if key and x["REF_AREA"] in AREA:
            by.setdefault((AREA[x["REF_AREA"]], x["TIME_PERIOD"]), {})[key] = x["v"]
    out = {}
    for (c, p), d in sorted(by.items()):
        if "g" in d:
            out[c] = {"gdp": _gdp(p, d["g"], d.get("c"), d.get("i"), d.get("s"), d.get("n"))}
    return out


def gdp_levels():
    """AUD, NZD, CHF: contributo = variazione della voce / PIL del trimestre prima (volumi destagionalizzati)."""
    by = {}
    for x in _oecd("OECD.SDD.NAD,DSD_NAMAIN1@DF_QNA_EXPENDITURE_NATIO_CURR,/all", _qstart()):
        if x["REF_AREA"] in ("AUS", "NZL", "CHE") and x["PRICE_BASE"] == "L" and x["ADJUSTMENT"] == "Y":
            by.setdefault(AREA[x["REF_AREA"]], {}).setdefault(x["TIME_PERIOD"], {})[(x["TRANSACTION"], x["SECTOR"])] = x["v"]
    out = {}
    for c, per in by.items():
        ps = [p for p in sorted(per) if ("B1GQ", "S1") in per[p]]
        if len(ps) < 2:
            continue
        a, b = per[ps[-2]], per[ps[-1]]
        base = a[("B1GQ", "S1")]

        def k(t, s="S1"):
            return (b[(t, s)] - a[(t, s)]) / base * 100 if (t, s) in a and (t, s) in b else None
        exp, imp = k("P6"), k("P7")
        # la Svizzera non pubblica le scorte in volume (P5 include oro e preziosi): lì restano vuote
        out[c] = {"gdp": _gdp(ps[-1], k("B1GQ"), k("P3", "S1M"), k("P51G"), k("P5M") if c != "CHF" else None,
                              exp - imp if None not in (exp, imp) else None)}
    return out


def gdp_euro():
    r = requests.get("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/namq_10_gdp", headers=H, timeout=T,
                     params={"geo": "EA21", "unit": "CON_PPCH_PRE", "s_adj": "SCA", "sinceTimePeriod": _qstart()}).json()
    items = {v: k for k, v in r["dimension"]["na_item"]["category"]["index"].items()}
    times = {v: k for k, v in r["dimension"]["time"]["category"]["index"].items()}
    by = {}
    for k, v in r["value"].items():               # le ultime due dimensioni sono geo (1) e tempo
        i, t = divmod(int(k), len(times))
        by.setdefault(times[t], {})[items[i % len(items)]] = v
    p = max(p for p in by if "B1GQ" in by[p])
    d = by[p]
    net = d["P6"] - -d["P7"] if "P6" in d and "P7" in d else None      # Eurostat: contributo dell'import già negativo
    return {"EUR": {"gdp": _gdp(p, d["B1GQ"], d.get("P31_S14_S15"), d.get("P51G"), d.get("P52_P53"), net)}}


def retail():
    by = {}
    for x in _oecd("OECD.SDD.STES,DSD_KEI@DF_KEI,/all", _start(1)):
        if x["MEASURE"] == "TOVM" and x["FREQ"] == "M" and x["ACTIVITY"] == "G47" and x["TRANSFORMATION"] in ("G1", "GY"):
            c = {"EA20": "EUR"}.get(x["REF_AREA"]) or AREA.get(x["REF_AREA"])
            if c:
                by.setdefault((c, x["TIME_PERIOD"]), {})[x["TRANSFORMATION"]] = round(x["v"], 2)
    return {c: {"retail": {"date": p, "mm": d["G1"], "yy": d.get("GY")}} for (c, p), d in sorted(by.items()) if "G1" in d}


def houses():
    by = {}
    for x in _oecd("OECD.ECO.MPD,DSD_AN_HOUSE_PRICES@DF_HOUSE_PRICES,/all", f"{datetime.now(timezone.utc).year - 2}-Q1"):
        c = "EUR" if x["REF_AREA"] == "EA" else AREA.get(x["REF_AREA"])
        if c and x["MEASURE"] == "RHP" and x["FREQ"] == "Q":
            by.setdefault(c, {})[x["TIME_PERIOD"]] = x["v"]
    now = datetime.now(timezone.utc)
    this_q = f"{now.year}-Q{(now.month - 1) // 3 + 1}"
    out = {}
    for c, d in by.items():
        ps = [p for p in sorted(d) if p < this_q]       # il trimestre in corso è una stima
        old = f"{int(ps[-1][:4]) - 1}{ps[-1][4:]}" if ps else None
        if old in d:
            out[c] = {"house": {"date": ps[-1], "yy": round((d[ps[-1]] / d[old] - 1) * 100, 1)}}
    return out


def prices():
    """AUD (mensile) e NZD (trimestrale): core e servizi, variazione annua."""
    by = {}
    key = "AUS+NZL..N.CPI.PA._TXCP01_NRG+SERV.N.GY"
    for x in _oecd(f"OECD.SDD.TPS,DSD_PRICES@DF_PRICES_ALL,1.0/{key}", _start(1)):
        if x["FREQ"] == ("M" if x["REF_AREA"] == "AUS" else "Q"):
            k = "services" if x["EXPENDITURE"] == "SERV" else "core"
            by.setdefault(AREA[x["REF_AREA"]], {}).setdefault(k, []).append((x["TIME_PERIOD"], round(x["v"], 2)))
    return {c: {k: summarize(sorted(v)) for k, v in d.items()} for c, d in by.items()}


def labour():
    """JPY (mensile), CHF e NZD (trimestrali): disoccupazione e partecipazione destagionalizzate, 15 anni e oltre."""
    out = {}
    for name, flow in (("unemp", "DF_IALFS_UNE_M"), ("part", "DF_IALFS_LF_WAP_Q")):
        by = {}
        for x in _oecd(f"OECD.SDD.TPS,DSD_LFS@{flow},/all", _start(1)):
            c = AREA.get(x["REF_AREA"])
            if c in ("JPY", "CHF", "NZD") and x["SEX"] == "_T" and x["AGE"] == "Y_GE15" and x["ADJUSTMENT"] == "Y" \
                    and x["FREQ"] == ("M" if c == "JPY" else "Q"):
                by.setdefault(c, []).append((x["TIME_PERIOD"], round(x["v"], 2)))
        for c, pts in by.items():
            out.setdefault(c, {})[name] = level(sorted(pts))
    return out


SOURCES = {"pil": gdp_contrib, "pil AUD/NZD/CHF": gdp_levels, "pil EUR": gdp_euro, "consumi": retail, "case": houses,
           "prezzi": prices, "lavoro": labour}


def update(previous):
    """{data: {cur: {gdp, retail, house, core, services, unemp, part}}, at, errors}; ogni fonte una volta al giorno."""
    previous = previous or {}
    now = datetime.now(timezone.utc)
    data = {c: dict(v) for c, v in (previous.get("data") or {}).items()}
    at, errors = dict(previous.get("at") or {}), dict(previous.get("errors") or {})

    def due(n):
        wait = RETRY_H if n in errors else REFRESH_H
        return n not in at or (now - datetime.fromisoformat(at[n])).total_seconds() >= wait * 3600

    def run(n):
        try:
            return n, SOURCES[n](), None
        except Exception as e:  # noqa: BLE001
            return n, {}, str(e)[:200]
    todo = [n for n in SOURCES if due(n)]
    with ThreadPoolExecutor(3) as pool:
        for n, res, err in pool.map(run, todo):
            at[n] = now.isoformat()
            if err or not res:
                errors[n] = err or "nessun dato"
                continue                          # restano gli ultimi dati buoni
            errors.pop(n, None)
            for c, d in res.items():
                data.setdefault(c, {}).update({k: v for k, v in d.items() if v})
    return {"data": data, "at": at, "errors": errors}


if __name__ == "__main__":
    import json
    r = update({})
    for cur, d in sorted(r["data"].items()):
        print(cur, json.dumps(d, ensure_ascii=False))
    print("errori:", r["errors"])
