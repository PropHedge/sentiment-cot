#!/usr/bin/env python3
"""
calendar_actuals.py
===================
Valori effettivi dei dati macro (calendario pubblico Nasdaq, senza chiave) e
indice delle sorprese: effettivo - consenso sugli ultimi 45 giorni.

Nasdaq indica l'orario in UTC-5 fisso e la data del giorno SUCCESSIVO:
la pubblicazione reale è (data - 1 giorno) all'ora indicata.
"""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests

URL = "https://api.nasdaq.com/api/calendar/economicevents"
HEADERS = {"User-Agent": "Mozilla/5.0"}
EST = timezone(timedelta(hours=-5))
COUNTRY = {"United States": "USD", "Euro Zone": "EUR", "Germany": "EUR", "France": "EUR", "United Kingdom": "GBP",
           "Japan": "JPY", "Canada": "CAD", "Australia": "AUD", "New Zealand": "NZD", "Switzerland": "CHF"}
WINDOW_DAYS = 45
MIN_RELEASES = 3          # meno di 3 pubblicazioni: indice non calcolato
THRESHOLD = 0.2

# famiglia, espressione sul nome Nasdaq, peso, verso (+1: più alto = valuta più forte)
FAMILIES = [
    ("lavoro", r"^(german )?unemployment rate$", 2, -1),
    ("lavoro", r"^(nonfarm payrolls|employment change)$", 2, 1),
    ("salari", r"average hourly earnings|average earnings|wage price index|labou?r cost index", 2, 1),
    ("inflazione", r"^(german |national |tokyo )?(core |trimmed mean |trimmed |median |monthly )?(cpi|hicp)( indicator)?$|^core pce price index$", 2, 1),
    ("pil", r"^(german )?gdp$", 2, 1),
    ("consumi", r"^(german |core )?retail sales$", 1, 1),
    ("pmi", r"(manufacturing|services|composite|non-manufacturing) pmi$", 1, 1),
]


def num(s):
    m = re.search(r"-?\d[\d,]*\.?\d*", (s or "").replace("\u2212", "-"))
    if not m:
        return None
    v = float(m.group().replace(",", ""))
    return v * {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}.get((s.strip()[-1:] or "").upper(), 1)


def _clean(s):
    return (s or "").replace("&nbsp;", "").strip()


def fetch_day(day):
    """day = data reale (UTC-5) di pubblicazione."""
    r = requests.get(URL, params={"date": (day + timedelta(days=1)).isoformat()}, headers=HEADERS, timeout=25)
    r.raise_for_status()
    out, rows = [], (r.json().get("data") or {}).get("rows") or []
    if not rows and day.weekday() < 5:
        # ogni tanto la fonte risponde "nessun dato" per giorni che ne hanno: si riprova al giro dopo
        raise ValueError(f"nessun dato per {day}")
    for x in rows:
        cur = COUNTRY.get(x.get("country"))
        if not cur or not re.match(r"\d\d:\d\d$", x.get("gmt") or ""):
            continue
        h, m = map(int, x["gmt"].split(":"))
        t = datetime(day.year, day.month, day.day, h, m, tzinfo=EST)
        out.append({"t": t.astimezone(timezone.utc).isoformat(), "cur": cur, "country": x["country"],
                    "name": _clean(x.get("eventName")), "a": _clean(x.get("actual")),
                    "f": _clean(x.get("consensus")), "p": _clean(x.get("previous"))})
    return out


# ---------------------------------------------------------------- abbinamento con ForexFactory
SYN = [(r"official bank rate|main refinancing rate|overnight rate|cash rate|federal funds rate|snb policy rate|boj policy rate", "interest rate decision"),
       (r"non-farm employment change", "nonfarm payrolls"), (r"philly", "philadelphia"), (r"\buom\b", "michigan"),
       (r"ism services", "ism non-manufacturing"), (r"unemployment claims", "initial jobless claims"),
       (r"average earnings index.*", "average earnings"), (r"trimmed mean", "trimmed"), (r"empire state", "ny empire state")]
DROP = {"flash", "prelim", "final", "revised", "advance", "m/m", "y/y", "q/q", "3m/y", "s&p", "global", "hcob", "u.s.", "index",
        "eurozone", "german", "germany", "french", "france", "boe", "ecb", "fed", "rba", "rbnz", "boc", "boj", "snb", "of", "+bonus", "change"}


def _tokens(s):
    s = s.lower()
    for a, b in SYN:
        s = re.sub(a, b, s)
    return {w for w in re.split(r"[\s,()]+", s) if w and w not in DROP}


def _quals(s):
    """Varianti che rendono diverso un dato: core, ex..., median..."""
    return set(re.findall(r"\b(core|ex|excluding|median|trimmed|common|non-manufacturing)\b", re.sub(r"ism services", "ism non-manufacturing", s.lower())))


def _side(s):
    s = s.lower()
    return "de" if "german" in s else "fr" if "french" in s or "france" in s else ""


def match_actual(ev, rows):
    """Effettivo dell'evento ForexFactory, oppure '' se l'abbinamento non è sicuro."""
    t = datetime.fromisoformat(ev["date"])
    f, p, want = num(ev.get("forecast")), num(ev.get("previous")), _tokens(ev["title"])
    if f is None and p is None:
        return ""
    cand = []
    for r in rows:
        if r["cur"] != ev["country"] or num(r["a"]) is None:
            continue
        if abs((datetime.fromisoformat(r["t"]) - t).total_seconds()) > 1200:
            continue
        side = {"Germany": "de", "France": "fr"}.get(r["country"], "")
        if side != _side(ev["title"]):
            continue
        if _quals(r["name"]) != _quals(ev["title"]):
            continue
        have = _tokens(r["name"])
        sim = len(want & have) / max(1, len(want | have))
        if sim < 0.5:
            continue
        eq = (f is not None and num(r["f"]) == f) + (p is not None and num(r["p"]) == p)
        cand.append((eq, sim, r["a"]))
    if not cand:
        return ""
    cand.sort(reverse=True)
    best = [c for c in cand if c[:2] == cand[0][:2]]
    if cand[0][0] == 0 or len({c[2] for c in best}) > 1:      # nessun valore coincide o m/m e y/y indistinguibili
        return ""
    return cand[0][2]


# ---------------------------------------------------------------- indice delle sorprese
def to_release(r):
    if r["country"] == "France":
        return None
    a, f = num(r["a"]), num(r["f"])
    if a is None or f is None:
        return None
    for fam, rx, w, sense in FAMILIES:
        if re.search(rx, r["name"].lower()):
            d = round(a - f, 6)
            return {"t": r["t"], "cur": r["cur"], "name": r["name"], "fam": fam, "w": w, "a": r["a"], "f": r["f"],
                    "p": r["p"], "s": sense * ((d > 0) - (d < 0))}
    return None


def surprise_index(releases, cur):
    groups = {}
    for x in releases:
        if x["cur"] == cur:
            groups.setdefault((x["t"], x["fam"]), []).append(x)
    if len(groups) < MIN_RELEASES:
        return {"index": None, "n": len(groups), "score": None}
    tot = sum(v[0]["w"] * sum(x["s"] for x in v) / len(v) for v in groups.values())
    idx = tot / sum(v[0]["w"] for v in groups.values())
    return {"index": round(idx, 2), "n": len(groups), "score": 1 if idx > THRESHOLD else -1 if idx < -THRESHOLD else 0}


def update(calendar, previous_macro):
    """Riempie 'actual' nel calendario e restituisce (releases, giorni_scaricati)."""
    now = datetime.now(timezone.utc)
    today = now.astimezone(EST).date()
    first = today - timedelta(days=WINDOW_DAYS)
    done = {d for d in previous_macro.get("release_days", []) if d >= first.isoformat()}
    fresh = {today - timedelta(days=1), today}
    missing = [first + timedelta(days=i) for i in range(WINDOW_DAYS + 1)]
    days = sorted(d for d in missing if d in fresh or d.isoformat() not in done)

    def one(d):
        try:
            return d, fetch_day(d)
        except Exception as e:  # noqa: BLE001
            return d, e
    with ThreadPoolExecutor(4) as ex:
        got = dict(ex.map(one, days))
    ok = {d: v for d, v in got.items() if not isinstance(v, Exception)}
    rows = [r for v in ok.values() for r in v]

    old = {(e["title"], e["country"], e["date"]): e.get("actual") for e in previous_macro.get("calendar") or []}
    for e in calendar:
        if not e.get("actual"):
            past = datetime.fromisoformat(e["date"]) <= now
            e["actual"] = (match_actual(e, rows) if past else "") or old.get((e["title"], e["country"], e["date"])) or ""

    okdays = {d.isoformat() for d in ok}
    day_of = lambda x: datetime.fromisoformat(x["t"]).astimezone(EST).date().isoformat()  # noqa: E731
    releases = [x for x in previous_macro.get("releases", []) if day_of(x) >= first.isoformat() and day_of(x) not in okdays]
    releases += [x for x in map(to_release, rows) if x]
    releases.sort(key=lambda x: x["t"])
    if days and not ok:
        raise RuntimeError(f"calendario Nasdaq non raggiungibile: {next(iter(got.values()))}")
    return releases, sorted(done | okdays)
