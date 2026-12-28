#!/usr/bin/env python3
"""
calendar_actuals.py
===================
Valori effettivi dei dati macro e
indice delle sorprese: effettivo - consenso sugli ultimi 45 giorni.

Due fonti pubbliche senza chiave: il feed RSS di Myfxbook per la giornata in corso
(date affidabili, distingue m/m e a/a) e il calendario Nasdaq per lo storico.

Nasdaq indica l'orario in UTC-5 fisso, ma la data non è affidabile: chiedendo il
giorno P restituisce a volte P e a volte P-1. Il giorno vero si ricava dai dati
che escono sempre nello stesso giorno della settimana (aste USA, scorte di
petrolio, richieste di sussidi...). Ogni tanto risponde anche "nessun dato" per
giorni che ne hanno: quelli restano da riscaricare, poche richieste per volta.
"""
import html
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

import requests

URL = "https://api.nasdaq.com/api/calendar/economicevents"
HEADERS = {"User-Agent": "Mozilla/5.0"}
EST = timezone(timedelta(hours=-5))
COUNTRY = {"United States": "USD", "Euro Zone": "EUR", "Germany": "EUR", "France": "EUR", "United Kingdom": "GBP",
           "Japan": "JPY", "Canada": "CAD", "Australia": "AUD", "New Zealand": "NZD", "Switzerland": "CHF",
           "China": "CNY"}        # la Cina serve solo per AUD e NZD (bootcamp giorno 12)
WINDOW_DAYS = 45
MIN_RELEASES = 3          # meno di 3 pubblicazioni: indice non calcolato
THRESHOLD = 0.2

# famiglia, espressione sul nome Nasdaq, peso, verso (+1: più alto = valuta più forte)
FAMILIES = [
    ("lavoro", r"^(german )?unemployment rate$", 2, -1),
    ("lavoro", r"^(nonfarm payrolls|employment change)$", 2, 1),
    # inflazione come una matriosca (bootcamp giorno 5): l'headline con energia e alimentari è il
    # "cartellino giallo", il core è persistente, i salari sono la pressione domestica che muove la banca
    ("salari", r"average hourly earnings|average earnings|wage price index|labou?r cost index", 3, 1),
    ("core", r"^(german |national |tokyo )?(core |trimmed mean |trimmed |median )(cpi|hicp)$|^core pce price index$", 2.5, 1),
    ("inflazione", r"^(german |national |tokyo |monthly )?(cpi|hicp)( indicator)?$", 1.5, 1),
    # ore lavorate in calo anticipano meno domanda (bootcamp giorno 6)
    ("ore", r"^average weekly hours$", 1, 1),
    ("pil", r"^(german )?gdp$", 1, 1),
    ("consumi", r"^(german |core )?retail sales$", 1, 1),
    ("pmi", r"(manufacturing|services|composite|non-manufacturing) pmi$", 1.5, 1),
    # peso 0: non entrano nell'indice, dicono se l'ISM sale per gli ordini o per i prezzi (bootcamp giorno 7)
    ("pmi_det", r"^ism (non-)?manufacturing (new orders( index)?|prices|employment)$", 0, 1),
]


ASIA = re.compile(r"^(Chinese |Caixin |NBS |RatingDog )?(GDP|Industrial Production|Retail Sales|(Non-)?Manufacturing PMI|Exports)$|^Global ?Dairy ?Trade Price Index$", re.I)
ASIA_SEED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "asia_seed.json")


def asia_rows(rows, old, first):
    """Ultime uscite cinesi e aste del latte, senza doppioni."""
    out = {(x["t"], x["name"], x["a"]): x for x in old}
    for r in rows:
        if num(r["a"]) is not None and ASIA.search(r["name"]) and (r["name"] != "Exports" or "%" in r["a"]) and (r["cur"] == "CNY" or "airy" in r["name"]):
            out[(r["t"], r["name"], r["a"])] = {k: r.get(k, "") for k in ("t", "cur", "name", "a", "f", "p", "k")}
    return sorted((x for x in out.values() if x["t"][:10] >= first.isoformat()), key=lambda x: x["t"])


def num(s):
    m = re.search(r"-?\d[\d,]*\.?\d*", (s or "").replace("\u2212", "-"))
    if not m:
        return None
    v = float(m.group().replace(",", ""))
    return v * {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}.get((s.strip()[-1:] or "").upper(), 1)


def _clean(s):
    return (s or "").replace("&nbsp;", "").strip()


WEEKDAY = [(0, r"^(3|6)-Month Bill Auction"), (1, r"^Redbook$|^API Weekly Crude"), (2, r"^MBA |^Crude Oil Inventories|^Cushing"),
           (3, r"Initial Jobless Claims|Natural Gas Storage|^(4|8)-Week Bill Auction|^Fed's Balance Sheet"), (4, r"Baker Hughes|^CFTC ")]


def real_day(param, rows):
    """Giorno vero (UTC-5) di una pagina chiesta con date=param: param-1 oppure param."""
    score = {param - timedelta(days=1): 0.0, param: 0.0}
    for x in rows:
        for wd, rx in WEEKDAY:
            if re.search(rx, _clean(x.get("eventName"))):
                for d in score:
                    score[d] += d.weekday() == wd
    for d in score:
        if d.weekday() == 5 or (d.weekday() == 6 and len(rows) > 35):      # di sabato non esce niente
            score[d] -= 5
    a, b = param - timedelta(days=1), param
    return b if score[b] > score[a] else a


def fetch_param(param):
    """-> (giorno vero, righe). Solleva ValueError se la fonte risponde a vuoto."""
    r = requests.get(URL, params={"date": param.isoformat()}, headers=HEADERS, timeout=10)
    r.raise_for_status()
    rows = (r.json().get("data") or {}).get("rows") or []
    if not rows:
        raise ValueError(f"nessun dato per {param}")
    day, out = real_day(param, rows), []
    for x in rows:
        cur = COUNTRY.get(x.get("country"))
        if not cur or not re.match(r"\d\d:\d\d$", x.get("gmt") or ""):
            continue
        h, m = map(int, x["gmt"].split(":"))
        t = datetime(day.year, day.month, day.day, h, m, tzinfo=EST)
        out.append({"t": t.astimezone(timezone.utc).isoformat(), "cur": cur, "country": x["country"],
                    "name": _clean(x.get("eventName")), "a": _clean(x.get("actual")),
                    "f": _clean(x.get("consensus")), "p": _clean(x.get("previous"))})
    return day, out


# ---------------------------------------------------------------- Myfxbook: giornata in corso
RSS = "https://www.myfxbook.com/rss/forex-economic-calendar-events"
RSS_COUNTRY = dict({k: k for k in COUNTRY if k != "Euro Zone"}, **{"Euro Area": "Euro Zone"})
FREQ = [(r"\(?3Mo/Yr\)?|3M/YoY", "3m/y"), (r"\bMoM\b", "m/m"), (r"\bYoY\b", "y/y"), (r"\bQoQ\b", "q/q")]
RENAME = [(r"\bInflation Rate\b", "CPI"), (r"^Non Farm Payrolls$", "Nonfarm Payrolls"), (r"^Average Earnings incl\. Bonus$", "Average Earnings Index +Bonus"),
          (r"^Average Earnings excl\. Bonus$", "Average Earnings ex Bonus"), (r"^GDP Growth Rate( Annualized)?$", "GDP"), (r"\s+(Flash|Prel|Final|Adv|2nd Est|3rd Est)\b", "")]


def fetch_today():
    r = requests.get(RSS, headers=HEADERS, timeout=15)
    r.raise_for_status()
    out = []
    for x in re.findall(r"<item>(.*?)</item>", r.text, re.S):
        g = lambda k: html.unescape((re.findall(rf"<{k}>(.*?)</{k}>", x, re.S) or [""])[0]).strip()  # noqa: B023,E731
        title = g("title")
        place = next((c for c in RSS_COUNTRY if title.startswith(c + " ")), None)
        cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<td>(.*?)</td>", g("description"), re.S)]
        if not place or len(cells) != 5:
            continue
        name, k = title[len(place) + 1:], ""
        for rx, f in FREQ:
            if re.search(rx, name):
                name, k = re.sub(rx, "", name).strip(), f
                break
        for a, b in RENAME:
            name = re.sub(a, b, name).strip()
        t = datetime.strptime(g("pubDate"), "%a, %d %b %Y %H:%M GMT").replace(tzinfo=timezone.utc)
        country = RSS_COUNTRY[place]
        out.append({"t": t.isoformat(), "cur": COUNTRY[country], "country": country, "name": name, "k": k, "src": "rss",
                    "p": cells[2], "f": cells[3], "a": cells[4]})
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
        gap = abs((datetime.fromisoformat(r["t"]) - t).total_seconds())
        if min(gap, abs(gap - 86400)) > 1200:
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
        freq = next((q for q in ("3m/y", "m/m", "y/y", "q/q") if q in ev["title"]), "")
        if r.get("src") == "rss" and freq != r["k"] and (freq or r["k"]) and not (freq == "" and _quals(ev["title"]) & {"median", "trimmed"}):
            continue
        sure = r.get("src") == "rss" and sim > 0.99 and gap < 1200      # stesso nome, frequenza e ora
        eq = 2 * sure + (f is not None and num(r["f"]) == f) + (p is not None and num(r["p"]) == p)
        cand.append((eq, gap < 1200, sim, r["a"]))
    if not cand:
        return ""
    cand.sort(reverse=True)
    best = [c for c in cand if c[:3] == cand[0][:3]]
    if cand[0][0] == 0 or len({c[3] for c in best}) > 1:      # nessun valore coincide o m/m e y/y indistinguibili
        return ""
    return cand[0][3]


# ---------------------------------------------------------------- indice delle sorprese
def to_release(r):
    if r["country"] == "France":
        return None
    a, f = num(r["a"]), num(r["f"])
    if a is None:
        return None
    for fam, rx, w, sense in FAMILIES:
        if re.search(rx, r["name"].lower()):
            d = None if f is None or not w else round(a - f, 6)
            return {"t": r["t"], "cur": r["cur"], "country": r["country"], "name": r["name"], "fam": fam, "w": w, "a": r["a"], "f": r["f"],
                    "p": r["p"], "k": r.get("k", ""), "src": r.get("src", ""), "s": None if d is None else sense * ((d > 0) - (d < 0))}
    return None


# Quanto è grande una sorpresa (bootcamp giorno 15): "più è vicino al consenso, più la sorpresa è piccola".
# Metro: la sorpresa tipica (mediana di un anno) di quell'indicatore. 1 = tipica, tetto a 2.
try:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "surprise_scale.json"), encoding="utf-8") as _f:
        SCALE = json.load(_f)
except (OSError, ValueError):
    SCALE = {}


def size(x, d):
    """Peso 0-2 della distanza d dal consenso; 1 se per quell'indicatore non c'è una misura."""
    unit = "%" if "%" in (x["a"] or "") else "n"
    typ = SCALE.get(f"{x['cur']}|{x['name']}|{unit}") or SCALE.get(f"{x['cur']}|{x['fam']}|{unit}") or (SCALE.get(f"*|{x['fam']}|{unit}") if x["fam"] != "lavoro" or unit == "%" else None)
    return min(2.0, abs(d) / typ) if typ else 1.0


def retag(x):
    """Famiglia e peso dalla tabella attuale, anche per le pubblicazioni salvate prima di un cambio."""
    for fam, rx, w, _ in FAMILIES:
        if re.search(rx, x["name"].lower()):
            x["fam"], x["w"] = fam, w
            if x["s"]:
                x["m"] = round(size(x, num(x["a"]) - num(x["f"])), 2)
            break
    return x


def revision(x, releases):
    """Precedente rivisto meno quello annunciato un mese prima; None se non confrontabile con certezza."""
    # lavoro e salari hanno una sola serie: la frequenza, indicata solo da una delle due fonti, non serve
    keys = ("cur", "country", "name") + (() if x["fam"] in ("lavoro", "salari") else ("k",))
    same = [r for r in releases if all(r.get(k, "") == x.get(k, "") for k in keys)]
    t = datetime.fromisoformat(x["t"])
    old = {r["t"] for r in same if r["t"] < x["t"]}
    if not old or len({(r["a"], r["p"]) for r in same if r["t"] == x["t"]}) != 1:
        return None
    last = max(old)
    vals = {(r["a"], r["p"]) for r in same if r["t"] == last}
    if len(vals) != 1 or not 20 <= (t - datetime.fromisoformat(last)).days <= 40:
        return None
    a, p = num(next(iter(vals))[0]), num(x["p"])
    return None if a is None or p is None else round(p - a, 6)


def surprise_index(releases, cur, hot=False, mute=None):
    """Media pesata delle sorprese (cap. 9 del libro): effettivo - consenso, più la revisione
    del precedente, in proporzione a quanto il dato si allontana dalle attese (giorno 15). hot = inflazione sopra l'obiettivo: core e salari pesano il doppio, l'headline no
    (se sale solo per l'energia la banca può attendere). mute(pubblicazione, sorpresa) restituisce il
    motivo per cui il titolo inganna e deve valere 0, altrimenti None."""
    muted = []
    groups, revised = {}, 0
    for x in releases:
        if x["cur"] != cur or x["s"] is None:
            continue
        rev = revision(x, releases)
        sense = -1 if "unemployment" in x["name"].lower() else 1
        d = round(num(x["a"]) - num(x["f"]) + (rev or 0), 6)
        why = mute(x, d) if mute and d else None
        if why:
            d = 0
            muted.append({"t": x["t"], "name": x["name"], "why": why})
        revised += bool(rev)
        groups.setdefault((x["t"], x["country"], x["fam"]), []).append((sense * ((d > 0) - (d < 0)) * size(x, d), x["w"]))
    out = {"index": None, "n": len(groups), "revised": revised, "hot": hot, "score": None, "muted": muted}
    if len(groups) < MIN_RELEASES:
        return out
    tot = den = 0
    for (_, _, fam), v in groups.items():
        w = dict((f[0], f[2]) for f in FAMILIES)[fam] * (2 if hot and fam in ("core", "salari") else 1)
        tot, den = tot + w * sum(x[0] for x in v) / len(v), den + w
    idx = tot / den
    # lavoro debole + inflazione alta: la banca ha le mani legate, nessuna direzione (bootcamp giorno 6)
    fam_avg = lambda fams: [sum(x[0] for x in v) / len(v) for (_, _, f), v in groups.items() if f in fams]  # noqa: E731
    lab, prices = fam_avg(("lavoro",)), fam_avg(("core", "salari", "inflazione"))
    dilemma = hot and bool(lab) and sum(lab) / len(lab) < -THRESHOLD and (not prices or sum(prices) / len(prices) >= 0)
    score = 0 if dilemma else 1 if idx > THRESHOLD else -1 if idx < -THRESHOLD else 0
    return dict(out, index=round(idx, 2), score=score, dilemma=dilemma)


VERSION = 2
DETAIL_V = 2              # si alza quando FAMILIES raccoglie nomi nuovi
SEED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "actuals_seed.json")
BUDGET = 14               # richieste massime per giro: lo storico si riempie un po' alla volta
MAX_TRIES = 60            # i vuoti possono durare ore; oltre (festivi) si smette
DECISION = re.compile(r"Interest Rate Decision$|^Deposit Facility Rate$")


def update(calendar, previous_macro):
    """Riempie 'actual' nel calendario. Restituisce lo stato {v, releases, days, tries, decisions}."""
    st = previous_macro.get("actuals") or {}
    if st.get("v") != VERSION:
        try:                                          # primo avvio: storico già scaricato
            with open(SEED, encoding="utf-8") as f:
                st = json.load(f)
        except (OSError, ValueError):
            st = {}
    now = datetime.now(timezone.utc)
    today = now.astimezone(EST).date()
    first = today - timedelta(days=WINDOW_DAYS)
    done, tries = {d for d in st.get("days", []) if d >= first.isoformat()}, dict(st.get("tries", {}))
    if st.get("dv") != DETAIL_V:                      # nomi nuovi in FAMILIES: lo storico completo è nel seme
        try:
            with open(SEED, encoding="utf-8") as f:
                seed = json.load(f)
            key = lambda x: (x["t"], x["cur"], x["country"], x["name"], x["a"])  # noqa: E731
            have = {key(x) for x in st.get("releases", [])}
            st = dict(st, releases=st.get("releases", []) + [x for x in seed["releases"] if key(x) not in have])
            done |= {d for d in seed["days"] if d >= first.isoformat()}
            tries = {}
        except (OSError, ValueError):
            pass
    fresh = [today, today - timedelta(days=1)]
    todo = [d for d in (today - timedelta(days=i) for i in range(2, WINDOW_DAYS + 1))
            if d.weekday() != 5 and d.isoformat() not in done
            and tries.get(d.isoformat(), 0) < (MAX_TRIES if d.weekday() < 5 else 4)]
    want = fresh + sorted(todo, key=lambda d: tries.get(d.isoformat(), 0))     # prima quelli provati meno
    pages, n, last_err, down = {}, 0, None, 0
    ok_at = dict(st.get("ok_at") or {})
    for d in want:
        for param in (d + timedelta(days=1), d):
            if d in pages or n >= BUDGET or down >= 2:
                break
            n += 1
            try:
                real, rows = fetch_param(param)
                pages[real] = rows
                down = 0
            except requests.RequestException as e:    # la fonte non risponde: due di fila e si lascia stare fino al prossimo giro
                last_err, down = e, down + 1
            except Exception as e:  # noqa: BLE001
                last_err, down = e, 0
            time.sleep(0.4)
        if d not in pages and n < BUDGET and down < 2:
            tries[d.isoformat()] = tries.get(d.isoformat(), 0) + 1
    rows = [r for v in pages.values() for r in v]
    try:
        live = fetch_today()
        ok_at["myfxbook"] = now.isoformat()
    except Exception as e:  # noqa: BLE001
        live, last_err = [], e
    rows = live + rows
    old_asia = st.get("asia")
    if old_asia is None:
        try:
            with open(ASIA_SEED, encoding="utf-8") as f:
                old_asia = json.load(f)
        except (OSError, ValueError):
            old_asia = []
    asia = asia_rows(rows, old_asia, first)
    rows = [r for r in rows if r["cur"] != "CNY"]
    if pages:
        ok_at["nasdaq"] = now.isoformat()

    old = {(e["title"], e["country"], e["date"]): e.get("actual") for e in previous_macro.get("calendar") or []}
    for e in calendar:
        if not e.get("actual"):
            past = datetime.fromisoformat(e["date"]) <= now
            e["actual"] = (match_actual(e, rows + st.get("releases", [])) if past else "") or (old.get((e["title"], e["country"], e["date"])) if past else "") or ""

    day_of = lambda x: datetime.fromisoformat(x["t"]).astimezone(EST).date()  # noqa: E731
    new = [x for x in map(to_release, rows) if x]
    same = lambda x: (x["t"], x["cur"], x["country"], x["name"], x.get("k", ""))  # noqa: E731
    got = {same(x) for x in new if x["src"] == "rss"}
    # le righe RSS già salvate restano; quelle Nasdaq si sostituiscono con la pagina appena letta
    rel = [x for x in st.get("releases", []) if day_of(x) >= first and
           (same(x) not in got if x.get("src") == "rss" else day_of(x) not in pages)] + new
    rel = [retag(x) for x in rel]
    # stessa ora e stesso indicatore da due fonti: vale la riga RSS (gli altri dati della famiglia restano)
    kind = lambda x: (x["t"], x["cur"], x["fam"], frozenset(re.findall(r"[a-z&+]+", x["name"].lower().replace("labour", "labor"))) - {"national", "index", "indicator"})  # noqa: E731
    better = {kind(x) for x in rel if x.get("src") == "rss"}
    rel = [x for x in rel if x.get("src") == "rss" or kind(x) not in better]
    rel.sort(key=lambda x: x["t"])

    dec = dict(st.get("decisions", {}))
    for r in rows:
        if DECISION.search(r["name"]) and num(r["a"]) is not None and (r["cur"] != "EUR" or r["name"].startswith("Deposit")):
            if r["cur"] not in dec or r["t"] >= dec[r["cur"]]["t"]:
                dec[r["cur"]] = {"t": r["t"], "rate": num(r["a"]), "consensus": num(r["f"]), "previous": num(r["p"])}
    done |= {d.isoformat() for d in pages if d < today - timedelta(days=1)}
    keep = {k: v for k, v in tries.items() if k >= first.isoformat() and k not in done}
    out = {"v": VERSION, "dv": DETAIL_V, "releases": rel, "days": sorted(done), "tries": keep, "decisions": dec, "asia": asia, "ok_at": ok_at,
           "last_error": str(last_err)[:200] if last_err else None}
    if n and not pages and not live:
        out["error"] = f"effettivi: nessuna fonte risponde ({last_err})"
    return out
