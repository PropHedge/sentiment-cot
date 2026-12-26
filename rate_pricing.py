#!/usr/bin/env python3
"""
rate_pricing.py
===============
Pricing dei tassi (bootcamp giorno 11): quanti punti base sconta il mercato alla PROSSIMA riunione,
e come cambia da un giorno all'altro. Solo fonti ufficiali o di borsa, gratis e senza chiave:

  USD  futures 30 giorni Fed Funds (CME, via Yahoo)     CAD  futures 1 mese CORRA (Borsa di Montreal)
  GBP  curva OIS della Bank of England                  AUD  futures 30 giorni cash rate (ASX)
  JPY  futures TONA tra una riunione e l'altra (TFX)    EUR  futures 3 mesi €STR (CME, via Yahoo), stima
  NZD, CHF: nessuna fonte gratuita trovata.

Una probabilità implicita non è una certezza: contiene premi e ipotesi.

Controllo incrociato: tasso atteso, 2 anni, cambio e indice della valuta contro le altre sette.
Se non concordano bisogna indagare; non cambia il punteggio, perché Dani non dà una regola di entrata.
"""
import csv
import io
import re
import zipfile
from calendar import monthrange
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import requests

H = {"User-Agent": "Mozilla/5.0"}
T = 20
REFRESH_MIN = 55
MAX_AGE = 5                              # giorni: oltre, il tasso atteso si mostra ma non entra nel controllo
RATE_BP, Y2_BP, FX_PCT = 3, 5, 0.3       # sotto queste variazioni in una settimana il segnale è "fermo" (soglie nostre)
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
CODES = "FGHJKMNQUVXZ"


def _ym(y, m, k=0):
    i = y * 12 + m - 1 + k
    return i // 12, i % 12 + 1


def _yahoo(sym, rng="1mo"):
    """{giorno: chiusura}"""
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}", params={"interval": "1d", "range": rng}, headers=H, timeout=T)
    r.raise_for_status()
    q = r.json()["chart"]["result"][0]
    out = {datetime.fromtimestamp(t, timezone.utc).date().isoformat(): c
           for t, c in zip(q.get("timestamp") or [], q["indicators"]["quote"][0].get("close") or []) if c}
    m = q["meta"]
    if m.get("regularMarketPrice") and m.get("regularMarketTime"):
        out[datetime.fromtimestamp(m["regularMarketTime"], timezone.utc).date().isoformat()] = m["regularMarketPrice"]
    return out


# ---------------------------------------------------------------- dai contratti alla mossa attesa
def monthly(rates, meet, later):
    """rates = {(anno, mese): tasso medio del mese}. -> (tasso prima, tasso dopo la riunione) o None."""
    ym = (meet.year, meet.month)
    prev, nxt = _ym(*ym, -1), _ym(*ym, 1)
    busy = {(d.year, d.month) for d in later}
    n = monthrange(*ym)[1]
    after = (n - meet.day) / n                                # il tasso nuovo vale dal giorno dopo
    if nxt in rates and nxt not in busy and ym in rates and 1 - after >= .3:
        return (rates[ym] - after * rates[nxt]) / (1 - after), rates[nxt]
    if prev in rates and ym in rates and after >= .3:
        return rates[prev], (rates[ym] - (1 - after) * rates[prev]) / after
    if prev in rates and nxt in rates and nxt not in busy:
        return rates[prev], rates[nxt]
    return None


def usd(meets):
    m = meets[0]
    want = [_ym(m.year, m.month, k) for k in (-1, 0, 1)]
    with ThreadPoolExecutor(3) as p:
        got = list(p.map(lambda x: _try(_yahoo, f"ZQ{CODES[x[1] - 1]}{x[0] % 100:02d}.CBT"), want))
    days = sorted(set().union(*[set(g) for g in got if g]))
    return {d: monthly({w: 100 - g[d] for w, g in zip(want, got) if g and d in g}, m, meets[1:]) for d in days}


def cad(meets):
    t = requests.get("https://www.m-x.ca/en/trading/data/quotes", params={"symbol": "COA*"}, headers=H, timeout=T).text
    rates = {}
    for row in re.findall(r"<tr.*?</tr>", t, re.S):
        c = [re.sub(r"<[^>]+>|\s+", " ", x).strip() for x in re.findall(r"<td.*?</td>", row, re.S)]
        k = re.search(r"([A-Za-z]+) (20\d\d)", c[0]) if len(c) >= 4 else None
        if k and k[1].lower() in MONTHS and re.fullmatch(r"\d+\.\d+", c[3]):
            rates[(int(k[2]), MONTHS.index(k[1].lower()) + 1)] = 100 - float(c[3])
    return {_today(): monthly(rates, meets[0], meets[1:])}


def aud(meets):
    r = requests.get("https://asx.api.markitdigital.com/asx-research/1.0/derivatives/interest-rate/IB/futures",
                     params={"days": 1, "height": 179, "width": 179}, headers=H, timeout=T)
    r.raise_for_status()
    rates, day = {}, _today()
    for x in r.json()["data"]["items"]:
        k = re.fullmatch(r"IB([A-Z])(20\d\d)", x["symbol"])
        if k and x.get("pricePreviousSettlement"):
            rates[(int(k[2]), CODES.index(k[1]) + 1)] = 100 - x["pricePreviousSettlement"]
            day = x.get("datePreviousSettlement") or day
    return {day: monthly(rates, meets[0], meets[1:])}


def jpy(meets):
    """Contratti BOJ Meeting TONA: il mese è quello della riunione che chiude il periodo."""
    page = requests.get("https://www.tfx.co.jp/historical/futures/", headers=H, timeout=T).text
    files = sorted(set(re.findall(r"/publication/document/daily_statis_\d{8}\.csv", page)))
    if not files:
        raise ValueError("elenco dei file TFX vuoto")

    def one(f):
        r = requests.get("https://www.tfx.co.jp" + f, headers=H, timeout=T)
        r.raise_for_status()
        c = []
        for x in csv.reader(io.StringIO(r.content.decode("cp932", "replace"))):
            if len(x) > 21 and x[8] == "BOJ Meeting TONA Futures" and re.fullmatch(r"\d\d\.\d\d", x[9].strip()) and re.fullmatch(r"-?\d+\.\d+", x[21].strip()):
                c.append((2000 + int(x[9][:2]), int(x[9][3:5]), float(x[21])))
        c.sort()
        i = next((i for i, k in enumerate(c) if k[:2] == (meets[0].year, meets[0].month)), None)
        d = re.search(r"(\d{4})(\d\d)(\d\d)\.csv", f)
        return f"{d[1]}-{d[2]}-{d[3]}", None if i is None or i + 1 >= len(c) else (c[i][2], c[i + 1][2])
    with ThreadPoolExecutor(3) as p:
        return {d: v for d, v in (x for x in p.map(lambda f: _try(one, f), files[-6:]) if x)}


def gbp(meets):
    """Curva OIS istantanea, tratto breve: colonne = mesi da oggi, righe = giorni del mese in corso."""
    r = requests.get("https://www.bankofengland.co.uk/-/media/boe/files/statistics/yield-curves/latest-yield-curve-data.zip", headers=H, timeout=T + 10)
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))
    w = zipfile.ZipFile(io.BytesIO(z.read(next(n for n in z.namelist() if n.startswith("OIS")))))
    cells = lambda row: {a: float(v) for a, v in re.findall(r'<c r="([A-Z]+)\d+"[^>]*?>(?:<f[^>]*/>|<f[^>]*>[^<]*</f>)?<v>(-?[\d.]+(?:E-?\d+)?)</v>', row)}  # noqa: E731
    rows = [cells(x) for x in re.findall(r"<row [^>]*>(.*?)</row>", w.read("xl/worksheets/sheet2.xml").decode(), re.S)]
    years = next(x for x in rows if abs(x.get("B", 0) - 1 / 12) < .001)
    out = {}
    for x in rows:
        if not 40000 < x.get("A", 0) < 60000:
            continue
        day = date(1899, 12, 30) + timedelta(days=int(x["A"]))
        pts = sorted((day + timedelta(days=round(y * 365.25)), x[k]) for k, y in years.items() if k != "A" and k in x and y < 1)
        # la curva è liscia: si guarda un po' dopo la riunione, ma prima di quella successiva
        b = [v for d, v in pts if meets[0] + timedelta(days=10) <= d and (len(meets) < 2 or d <= meets[1])]
        out[day.isoformat()] = (gbp.policy[2] + SONIA_GAP, b[0]) if b and gbp.policy and day >= gbp.policy[0] else None
    return out


def _imm(y, m):
    first = date(y, m, 1)
    return first + timedelta(days=(2 - first.weekday()) % 7 + 14)


SONIA_GAP = -0.03                                             # SONIA meno Bank Rate, scarto abituale
gbp.policy = None
ESTR_GAP = -0.055                                              # €STR meno tasso sui depositi (2,445% con tasso al 2,50%, 21 dic 2026)


def eur(meets):
    """Il contratto a 3 mesi è la media del periodo: tolti i giorni prima della riunione resta il tasso dopo. È una stima."""
    if not eur.policy:
        return {}
    decided, old, rate = eur.policy
    eff = lambda d: d + timedelta(days=6)                      # la BCE applica i tassi dal mercoledì dopo  # noqa: E731
    m, start = eff(meets[0]), None
    for k in range(0, -4, -1):
        y, mo = _ym(m.year, m.month, k)
        if mo % 3 == 0 and _imm(y, mo) <= m:
            start = _imm(y, mo)
            break
    end = _imm(*_ym(start.year, start.month, 3))
    if (end - m).days < 25 or any(eff(x) < end - timedelta(days=5) for x in meets[1:2]):
        return {}                                             # troppo pochi giorni dopo, o due riunioni nello stesso contratto
    px = _yahoo(f"ESR{CODES[start.month - 1]}{start.year % 100:02d}.CME", "5d")
    day, n, pre = max(px), (end - start).days, rate + ESTR_GAP
    before = max(0, min((eff(decided) - start).days, (m - start).days))
    tot = before * (old + ESTR_GAP) + ((m - start).days - before) * pre
    R = 100 - px[day]
    avg = R - R * R / 100 * (n / 360) / 2                      # da tasso composto a media semplice
    return {day: (pre, (avg * n - tot) / (end - m).days)}


eur.policy = None
SOURCES = {"USD": usd, "EUR": eur, "GBP": gbp, "CAD": cad, "AUD": aud, "JPY": jpy}


def _today():
    return datetime.now(timezone.utc).date().isoformat()


def _try(f, *a):
    try:
        return f(*a)
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- valuta e indice
FX = {"EUR": ("EURUSD=X", 1), "GBP": ("GBPUSD=X", 1), "AUD": ("AUDUSD=X", 1), "NZD": ("NZDUSD=X", 1),
      "CAD": ("CAD=X", -1), "CHF": ("CHF=X", -1), "JPY": ("JPY=X", -1)}


def fx_week():
    """{valuta: {usd: variazione % in 5 sedute contro dollaro, index: media contro le altre sette,
    m20: distanza % dalla media di 20 sedute contro dollaro}}"""
    def one(c):
        s, sign = FX[c]
        v = [x for d, x in sorted(_yahoo(s).items()) if date.fromisoformat(d).weekday() < 5]
        return c, ((v[-1] / v[-6]) ** sign - 1) * 100, ((v[-1] * 20 / sum(v[-20:])) ** sign - 1) * 100
    with ThreadPoolExecutor(4) as p:
        rows = list(p.map(one, FX))
    ch, m20 = {c: x for c, x, _ in rows}, {c: m for c, _, m in rows}
    ch["USD"] = m20["USD"] = 0.0
    tot = sum(ch.values())
    return {c: {"usd": None if c == "USD" else round(x, 2), "index": round((8 * x - tot) / 7, 2), "m20": round(m20[c], 2)} for c, x in ch.items()}


# ---------------------------------------------------------------- blocco
def update(previous, meetings, moves=None):
    """meetings = {valuta: [date ISO]}; moves = {valuta: (data decisione, tasso prima, tasso dopo)}. Una volta l'ora."""
    prev = previous or {}
    now = datetime.now(timezone.utc)
    if prev.get("at") and "m20" in ((prev.get("fx") or {}).get("USD") or {}) and (now - datetime.fromisoformat(prev["at"])).total_seconds() < REFRESH_MIN * 60:
        return prev
    today = now.date()
    data, errors = {c: dict(v) for c, v in (prev.get("data") or {}).items()}, {}
    plan = {}
    for c in SOURCES:
        ds = sorted({date.fromisoformat(x) for x in meetings.get(c) or []})
        nxt = [d for d in ds if d >= today and not ((moves or {}).get(c) and d.isoformat() <= moves[c][0])]
        if nxt:
            past = [d for d in ds if d < nxt[0]] + ([date.fromisoformat(moves[c][0])] if (moves or {}).get(c) else [])
            plan[c] = (nxt, max(past, default=None))
    for f, c in ((eur, "EUR"), (gbp, "GBP")):
        e = (moves or {}).get(c)
        f.policy = (date.fromisoformat(e[0]), e[1], e[2]) if e else None

    def run(c):
        try:
            return c, SOURCES[c](plan[c][0]), None
        except Exception as ex:  # noqa: BLE001
            return c, None, repr(ex)[:200]
    with ThreadPoolExecutor(6) as p:
        for c, res, err in p.map(run, plan):
            meet, last = plan[c][0][0].isoformat(), plan[c][1]
            old = data.get(c) or {}
            hist = dict(old.get("hist") or {}) if old.get("meeting") == meet else {}
            new = {d: v for d, v in (res or {}).items() if v and abs(v[1] - v[0]) < 1.5 and (last is None or d > last.isoformat() or (c == "GBP" and d == last.isoformat()))}
            if err or not new:
                errors[c] = err or "non misurabile adesso"
                if old.get("meeting") != meet:
                    data.pop(c, None)
                continue
            hist.update({d: round((v[1] - v[0]) * 100, 1) for d, v in new.items()})
            hist = {d: hist[d] for d in sorted(hist)[-30:]}
            d = max(hist)
            back = (date.fromisoformat(d) - timedelta(days=7)).isoformat()
            ref = [x for x in hist if x <= back] or [x for x in hist if x < d][:1]
            days = sorted(hist)
            data[c] = {"meeting": meet, "bp": hist[d], "date": d, "hist": hist,
                       "chg": round(hist[d] - hist[ref[-1]], 1) if ref else None, "chg_from": ref[-1] if ref else None,
                       "chg_1d": round(hist[d] - hist[days[-2]], 1) if len(days) > 1 else None}
    fx = prev.get("fx") or {}
    try:
        fx = fx_week()
    except Exception as ex:  # noqa: BLE001
        errors["cambi"] = repr(ex)[:200]
    return {"data": data, "fx": fx, "at": now.isoformat(), "errors": errors}


def cross_check(cur, block, y2):
    """I quattro segnali di Dani nell'ultima settimana: +1 sale, -1 scende, 0 fermo, None manca."""
    p, f = (block.get("data") or {}).get(cur) or {}, (block.get("fx") or {}).get(cur) or {}
    old = p.get("date") and (datetime.now(timezone.utc).date() - date.fromisoformat(p["date"])).days > MAX_AGE
    if old:
        p = {}                                                # troppo vecchio per dire cosa è cambiato in settimana
    s = lambda v, k: None if v is None else 0 if abs(v) < k else 1 if v > 0 else -1  # noqa: E731
    sig = {"rate": [p.get("chg"), s(p.get("chg"), RATE_BP)], "y2": [(y2 or {}).get("chg_1w_bp"), s((y2 or {}).get("chg_1w_bp"), Y2_BP)],
           "usd": [f.get("usd"), s(f.get("usd"), FX_PCT)], "index": [f.get("index"), s(f.get("index"), FX_PCT)]}
    dirs = [d for _, d in sig.values() if d]
    n = sum(d is not None for _, d in sig.values())
    verdict = None if n < 3 else "indaga" if 1 in dirs and -1 in dirs else "concordi" if len(dirs) >= 3 else "fermi"
    return {"signals": sig, "verdict": verdict, "dir": dirs[0] if verdict == "concordi" else 0}


if __name__ == "__main__":
    import json
    import sys
    with open(sys.argv[1] if len(sys.argv) > 1 else "data/sentiment_data.json", encoding="utf-8") as fh:
        m = json.load(fh)["macro"]
    mv = {c: (d["t"][:10], d["previous"], d["rate"]) for c, d in m["actuals"]["decisions"].items() if d.get("previous") is not None}
    r = update({}, {c: b.get("meetings") for c, b in m["reports"]["banks"].items()}, mv)
    for c, v in r["data"].items():
        print(c, {k: x for k, x in v.items() if k != "hist"}, list(v["hist"].items())[-8:])
    print(r["fx"], r["errors"])
    for c in m["currencies"]:
        print(c, cross_check(c, r, m["currencies"][c]["y2"]))
