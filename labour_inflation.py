#!/usr/bin/env python3
"""
labour_inflation.py
===================
Dati sotto il titolo (bootcamp giorni 5 e 6), da fonti ufficiali gratuite senza chiave:

  - inflazione core e dei servizi: annuale, e com'è cambiata in 3 e 6 mesi
    ("confronta mensile, annuale e ultimi 3-6 mesi": l'annuale può scendere per effetto base)
  - disoccupazione e partecipazione al lavoro: la disoccupazione che sale perché più persone
    cercano lavoro non è come un aumento per licenziamenti

Fonti: BLS (USD), Eurostat (EUR), ONS (GBP), StatCan (CAD), ABS (AUD), BNS (CHF, solo core).
Quello che manca qui (NZD, JPY, core e servizi AUD, lavoro CHF) arriva dall'OCSE: vedi growth.py.

Ogni fonte si riscarica solo nella finestra (UTC, lunedì-venerdì) subito dopo l'orario in cui pubblica,
a ogni giro; fuori finestra una volta al giorno, per sicurezza. La BLS senza chiave concede 25 richieste
al giorno: la sua finestra ha circa 10 giri.
"""
import csv
import io
from datetime import datetime, timezone

import requests

H = {"User-Agent": "Mozilla/5.0"}
# finestre UTC dopo l'uscita dei dati (coprono ora legale e solare)
WINDOWS = {
    "USD": ((12, 35), (15, 0)),     # BLS 8:30 New York
    "CAD": ((12, 35), (15, 0)),     # StatCan 8:30 Ottawa
    "EUR": ((9, 5), (11, 0)),       # Eurostat 11:00 Lussemburgo
    "GBP": ((6, 5), (8, 0)),        # ONS 7:00 Londra
    "CHF": ((6, 35), (8, 30)),      # BNS/UST 8:30 Zurigo
    "AUD": ((0, 35), (2, 0)),       # ABS 11:30 Canberra
}
FALLBACK_H = 24
T = 40


def _monthly(points):
    """[(YYYY-MM, valore)] ordinati, senza vuoti."""
    out = []
    for p, v in points:
        try:
            out.append((p, float(v)))
        except (TypeError, ValueError):     # mese non pubblicato ("-", "NA", vuoto)
            continue
    return sorted(out)


def _yoy_from_index(pts):
    by = dict(pts)
    out = []
    for p, v in pts:
        y, m = p.split("-")
        old = by.get(f"{int(y) - 1}-{m}")
        if old:
            out.append((p, round((v / old - 1) * 100, 2)))
    return out


def _back(p, n):
    if "Q" in p:                    # trimestrale: 3 mesi = un trimestre
        k = int(p[:4]) * 4 + int(p[6]) - 1 - n // 3
        return f"{k // 4}-Q{k % 4 + 1}"
    y, m = map(int, p.split("-"))
    k = y * 12 + m - 1 - n
    return f"{k // 12}-{k % 12 + 1:02d}"


def summarize(yoy):
    """Annuale ora, e variazione rispetto a 3 e 6 mesi prima (punti percentuali); None se quel mese manca."""
    if not yoy:
        return None
    by = dict(yoy)
    p, v = yoy[-1]
    d = lambda n: round(v - by[_back(p, n)], 2) if _back(p, n) in by else None  # noqa: E731
    return {"date": p, "yoy": v, "d3": d(3), "d6": d(6)}


def mom(pts):
    """{mese: variazione % sul mese prima}, ultimi 6: serve a togliere l'inflazione dai consumi nominali."""
    by = dict(pts)
    return {p: round((v / by[_back(p, 1)] - 1) * 100, 2) for p, v in pts[-6:] if _back(p, 1) in by}


def level(pts):
    if not pts:
        return None
    p, v = pts[-1]
    return {"date": p, "v": v, "prev": pts[-2][1] if len(pts) >= 2 else None}


# --------------------------------------------------------------------------- fonti
def bls():
    ids = {"CUSR0000SASLE": "services", "CUSR0000SA0L1E": "core", "LNS11300000": "part", "LNS14000000": "unemp", "CUSR0000SA0": "cpi"}
    r = requests.post("https://api.bls.gov/publicAPI/v1/timeseries/data/", json={"seriesid": list(ids)}, headers=H, timeout=T).json()
    if r.get("status") != "REQUEST_SUCCEEDED":
        raise RuntimeError("BLS: " + " ".join(r.get("message") or [])[:120])
    s = {ids[x["seriesID"]]: _monthly((f"{d['year']}-{d['period'][1:]}", d["value"]) for d in x["data"] if d["period"].startswith("M") and d["period"] != "M13")
         for x in r["Results"]["series"]}
    return {"core": summarize(_yoy_from_index(s["core"])), "services": summarize(_yoy_from_index(s["services"])),
            "part": level(s["part"]), "unemp": level(s["unemp"]), "cpi_mm": mom(s["cpi"])}


def _eurostat(ds, **q):
    r = requests.get(f"https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/{ds}", params=q, headers=H, timeout=T).json()
    t = list(r["dimension"]["time"]["category"]["index"])
    return _monthly((t[int(k)], v) for k, v in r.get("value", {}).items())


def eurostat():
    hicp = lambda c: _eurostat("prc_hicp_minr", geo="EA", unit="RCH_A", coicop18=c, sinceTimePeriod="2025-01")  # noqa: E731
    return {"core": summarize(hicp("TOT_X_NRG_FOOD")), "services": summarize(hicp("SERV")),
            # partecipazione solo a trimestre (forze di lavoro 15-64 anni)
            "part": level(_eurostat("lfsi_emp_q", geo="EA21", indic_em="ACT", sex="T", age="Y15-64", unit="PC_POP", s_adj="SA", sinceTimePeriod="2025-Q1")),
            "unemp": level(_eurostat("une_rt_m", geo="EA21", sex="T", age="TOTAL", unit="PC_ACT", s_adj="SA", sinceTimePeriod="2025-06"))}


MONTHS = {m: i for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1)}


def _ons(path, cdid, ds):
    r = requests.get(f"https://www.ons.gov.uk/generator?format=csv&uri=/{path}/timeseries/{cdid}/{ds}", headers=H, timeout=T)
    r.raise_for_status()
    out = []
    for row in csv.reader(io.StringIO(r.text)):
        if len(row) == 2 and len(row[0]) == 8 and row[0][5:] in MONTHS:
            out.append((f"{row[0][:4]}-{MONTHS[row[0][5:]]:02d}", row[1]))
    return _monthly(out)


def ons():
    infl, lab = "economy/inflationandpriceindices", "employmentandlabourmarket"
    return {"core": summarize(_ons(infl, "dko8", "mm23")), "services": summarize(_ons(infl, "d7nn", "mm23")),
            "part": level(_ons(lab + "/peopleinwork/employmentandemployeetypes", "lf22", "lms")),
            "unemp": level(_ons(lab + "/peoplenotinwork/unemployment", "mgsx", "lms"))}


def _statcan(v, n=20):
    r = requests.post("https://www150.statcan.gc.ca/t1/wds/rest/getDataFromVectorsAndLatestNPeriods",
                      json=[{"vectorId": v, "latestN": n}], headers=H, timeout=T).json()
    return _monthly((p["refPer"][:7], p["value"]) for p in r[0]["object"]["vectorDataPoint"])


def statcan():
    return {"core": summarize(_statcan(108785715)),                     # CPI-trim, già annuale
            "services": summarize(_yoy_from_index(_statcan(41691230))),
            "part": level(_statcan(2062816, 3)), "unemp": level(_statcan(2062815, 3)),
            "cpi_mm": mom(_statcan(41690914))}          # CPI totale destagionalizzato


def _abs(measure):
    r = requests.get(f"https://data.api.abs.gov.au/rest/data/ABS,LF,1.0.0/{measure}.3.1599.20.AUS.M",
                     params={"lastNObservations": 3, "format": "csvfile"}, headers={**H, "Accept": "text/csv"}, timeout=T)
    r.raise_for_status()
    return _monthly((x["TIME_PERIOD"], x["OBS_VALUE"]) for x in csv.DictReader(io.StringIO(r.text)))


def abs_au():
    return {"core": None, "services": None, "part": level(_abs("M12")), "unemp": level(_abs("M13"))}


def snb():
    r = requests.get("https://data.snb.ch/api/cube/plkoprinfla/data/csv/en", params={"fromDate": "2025-01"}, headers=H, timeout=T)
    r.raise_for_status()
    rows = [l.replace('"', "").split(";") for l in r.text.splitlines()]
    return {"core": summarize(_monthly((x[0], x[2]) for x in rows if len(x) == 3 and x[1] == "K1")),
            "services": None, "part": None, "unemp": None}


SOURCES = {"USD": bls, "EUR": eurostat, "GBP": ons, "CAD": statcan, "AUD": abs_au, "CHF": snb}


def due(cur, last, now):
    """Va riscaricata adesso? Sempre nella finestra di pubblicazione, altrimenti una volta al giorno."""
    if not last:
        return True
    (h1, m1), (h2, m2) = WINDOWS[cur]
    in_window = now.weekday() < 5 and (h1, m1) <= (now.hour, now.minute) <= (h2, m2)
    return in_window or (now - datetime.fromisoformat(last)).total_seconds() >= FALLBACK_H * 3600


def update(previous):
    """{data: {cur: {core, services, part, unemp}}, at: {cur: ultimo scarico}, errors}."""
    previous = previous or {}
    now = datetime.now(timezone.utc)
    data, at = dict(previous.get("data") or {}), dict(previous.get("at") or {})
    errors = {k: v for k, v in (previous.get("errors") or {}).items() if k in SOURCES}
    for cur, fn in SOURCES.items():
        if not due(cur, at.get(cur), now):
            continue
        try:
            data[cur] = fn()
            errors.pop(cur, None)
        except Exception as e:  # noqa: BLE001
            errors[cur] = str(e)[:200]          # fonte giù: restano gli ultimi dati buoni
        at[cur] = now.isoformat()
    return {"fetched_at": max(at.values()) if at else None, "at": at, "data": data, "errors": errors}


if __name__ == "__main__":
    import json
    print(json.dumps(update({}), indent=1, ensure_ascii=False))
