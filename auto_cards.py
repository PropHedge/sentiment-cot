#!/usr/bin/env python3
"""
auto_cards.py
=============
Compila da sole le Schede Valute a partire dai dati già scaricati:
decisioni (calendario), report delle banche, dati usciti, 2Y e CPI (BIS).
Dove il dato non c'è lo scrive chiaramente, senza inventarlo.
"""
import re
from datetime import datetime, timedelta, timezone

import requests

from calendar_actuals import num

# obiettivo di inflazione: minimo, massimo, testo
TARGET = {"USD": (2, 2, "2%"), "EUR": (2, 2, "2%"), "GBP": (2, 2, "2%"), "JPY": (2, 2, "2%"), "CAD": (2, 2, "2%"),
          "AUD": (2, 3, "2-3%"), "NZD": (1, 3, "1-3%"), "CHF": (0, 2, "0-2%")}
DEL = {"NZD": "dell'", "CHF": "dello "}
# ore da UTC per la data locale della decisione (basta l'approssimazione: le decisioni escono di giorno)
TZ = {"USD": -5, "CAD": -5, "EUR": 1, "CHF": 1, "GBP": 0, "JPY": 9, "AUD": 10, "NZD": 12}
MESI = "gen feb mar apr mag giu lug ago set ott nov dic".split()
NO = "non disponibile"
RATE_EVENT = re.compile(r"^(?!.*Votes).*(?:Main Refinancing Rate|Official Bank Rate|Policy Rate|Overnight Rate|Cash Rate|Federal Funds Rate)", re.I)


def day(iso):
    y, m, d = iso[:10].split("-")
    return f"{int(d)} {MESI[int(m) - 1]} {y}"


def pct(v):
    return f"{v:.2f}".rstrip("0").rstrip(".") + "%"


def local_date(t, cur):
    return datetime.fromisoformat(t).astimezone(timezone(timedelta(hours=TZ[cur]))).date().isoformat()


# ---------------------------------------------------------------- tasso e decisione
def apply_decision(cur, policy, dec):
    """La BIS arriva con giorni di ritardo: se c'è una decisione più recente, si usa quella."""
    if not policy or not dec:
        return policy
    shift = -0.125 if cur == "USD" else 0.0                  # la BIS usa il centro della fascia della Fed
    when, new = local_date(dec["t"], cur), round(dec["rate"] + shift, 3)
    prev = None if dec.get("previous") is None else round(dec["previous"] + shift, 3)
    if when < policy["date"] or abs(new - policy["rate"]) < 1e-9:
        return policy
    if prev is None or abs(prev - policy["rate"]) > 0.011:   # i due dati non combaciano: meglio non toccare
        return policy
    diff = round(new - policy["rate"], 3)
    out = dict(policy, rate=new, date=when, last_move={"date": when, "delta": diff}, source="decisione")
    if policy.get("change_12m") is not None:
        out["change_12m"] = round(policy["change_12m"] + diff, 3)
    return out


OUTCOME_MIN_BP = 5                 # sotto questa mossa del 2Y l'esito resta "in linea"


def outcome(cur, dec, y2):
    """Rialzo, pausa o taglio: hawkish o dovish? Lo dice il percorso atteso, non la mossa (bootcamp giorno 9).
    Misura: 2Y dalla chiusura prima della decisione a quella del giorno dopo. Conta solo se supera la mossa
    abituale di quella valuta (80 volte su 100 il 2Y si muove meno in due giorni): soglia scelta da noi."""
    if not dec or dec.get("previous") is None:
        return None
    d, when = round(dec["rate"] - dec["previous"], 3), local_date(dec["t"], cur)
    out = {"date": when, "move": "rialzo" if d > 0 else "taglio" if d < 0 else "pausa", "bp": None, "usual": None, "read": None,
           "vs": None if dec.get("consensus") is None else round((dec["rate"] - dec["consensus"]) * 100)}
    h = [x for x in (y2 or {}).get("history") or [] if datetime.strptime(x["date"], "%Y-%m-%d").weekday() < 5]
    w = datetime.strptime(when, "%Y-%m-%d").date()
    nxt = w + timedelta(days={4: 3, 5: 2}.get(w.weekday(), 1))
    before = [x for x in h if x["date"] < when]
    if len(before) < 20 or (w - datetime.strptime(before[-1]["date"], "%Y-%m-%d").date()).days > 5:
        out["wait"] = "storico del 2 anni troppo corto"
        return out
    after = [x for x in h if when <= x["date"] <= nxt.isoformat()]   # se manca il giorno dopo vale la chiusura del giorno stesso
    if datetime.now(timezone.utc).date() <= nxt or not after:
        out["wait"] = "si misura alla chiusura del giorno dopo"
        return out
    moves = sorted(abs(b["value"] - a["value"]) * 100 for a, b in zip(h, h[2:]))
    out["bp"] = round((after[-1]["value"] - before[-1]["value"]) * 100, 1)
    out["usual"] = round(max(OUTCOME_MIN_BP, moves[int(len(moves) * .8)]), 1)
    out["read"] = 0 if abs(out["bp"]) < out["usual"] else 1 if out["bp"] > 0 else -1
    return out


def decision_row(cur, dec):
    """Per le banche il cui sito non è leggibile: decisione, tasso e sorpresa dal calendario."""
    if not dec or dec.get("previous") is None:
        return {}
    d = dec["rate"] - dec["previous"]
    out = {"status": "breve", "date": local_date(dec["t"], cur), "decision": "rialzo" if d > 0 else "taglio" if d < 0 else "pausa",
           "rate": dec["rate"], "previous": dec["previous"], "consensus": dec.get("consensus")}
    if dec.get("consensus") is not None:
        s = round(dec["rate"] - dec["consensus"], 3)
        out["surprise"] = "in linea con le attese" if s == 0 else "tasso più alto delle attese (hawkish)" if s > 0 else "tasso più basso delle attese (dovish)"
    return out


# ---------------------------------------------------------------- dati usciti
def latest(releases, cur, rx):
    """Righe dell'ultima pubblicazione il cui nome corrisponde."""
    hit = [r for r in releases if r["cur"] == cur and re.search(rx, r["name"], re.I)
           and not (cur == "EUR" and r.get("country") != "Euro Zone")]
    if not hit:
        return []
    t = max(r["t"] for r in hit)
    seen, out = set(), []
    for r in hit:
        k = (r["name"], r["a"], r["f"], r["p"])
        if r["t"] == t and k not in seen:
            seen.add(k)
            out.append(r)
    return out


def triple(r):
    return f"prec {r['p'] or '—'} · att {r['f'] or '—'} · eff {r['a']}"


def cpi_yoy(releases, cur, bis):
    """L'annuale è la riga più vicina all'ultimo CPI annuo BIS (la fonte non distingue m/m e a/a)."""
    rows = latest(releases, cur, r"^(national |monthly )?cpi( indicator)?$")
    ref = (bis or {}).get("latest")
    if not rows or ref is None:
        return None
    tagged = [r for r in rows if r.get("k") == "y/y"]
    if tagged:
        return tagged[0]
    rows = [r for r in rows if not r.get("k")]
    if not rows:
        return None
    rows.sort(key=lambda r: abs(num(r["a"]) - ref))
    best = rows[0]
    if abs(num(best["a"]) - ref) > 1.3:
        return None
    if len(rows) > 1 and abs(num(rows[1]["a"]) - num(best["a"])) < 0.5:      # indistinguibili
        return None
    if len(rows) == 1 and num(best["p"]) is not None and abs(num(best["p"]) - ref) > 1.0:
        return None
    return best


def revisions(releases, cur):
    """Il 'precedente' di oggi confrontato con l'effettivo pubblicato la volta prima."""
    out, checked = [], 0
    names = {r["name"] for r in releases if r["cur"] == cur and r.get("country") not in ("Germany", "France")}
    for n in sorted(names):
        if not re.search(r"payrolls|employment change|retail sales$|^gdp$|unemployment rate|earnings", n, re.I):
            continue
        by = {}
        for r in releases:
            if r["cur"] == cur and r["name"] == n and r.get("country") not in ("Germany", "France"):
                by.setdefault(r["t"], {})[(r["a"], r["p"])] = r
        ts = sorted(by)
        if len(ts) < 2 or len(by[ts[-1]]) != 1 or len(by[ts[-2]]) != 1:
            continue
        gap = (datetime.fromisoformat(ts[-1]) - datetime.fromisoformat(ts[-2])).days
        if not 20 <= gap <= 40:                                              # solo due mesi consecutivi
            continue
        new, old = list(by[ts[-1]].values())[0], list(by[ts[-2]].values())[0]
        a, b = num(old["a"]), num(new["p"])
        if a is None or b is None:
            continue
        checked += 1
        if a != b:
            out.append(f"{n}: {old['a']} → {new['p']}")
    return "; ".join(out) if out else "nessuna nei dati controllati" if checked else NO


# ---------------------------------------------------------------- propensione al rischio
def risk_env():
    def closes(sym):
        r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range=1mo",
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        r.raise_for_status()
        return [x for x in r.json()["chart"]["result"][0]["indicators"]["quote"][0]["close"] if x]
    vix, spx = closes("%5EVIX"), closes("%5EGSPC")
    v, s5 = vix[-1], (spx[-1] / spx[-6] - 1) * 100
    state = "Risk-off" if v >= 25 or s5 <= -2.5 else "Risk-on" if v < 18 and s5 > -0.5 else "Neutro"
    return {"state": state, "vix": round(v, 1), "spx5": round(s5, 1)}


# ---------------------------------------------------------------- scheda
def wants(cur, cpi, policy):
    if cpi is None:
        return NO
    lo, hi, txt = TARGET[cur]
    txt = DEL.get(cur, "del ") + txt
    move = ((policy or {}).get("last_move") or {}).get("delta") or 0
    if cpi > hi + 0.2:
        return f"l'inflazione ({cpi:.1f}%) scendere verso l'obiettivo {txt} prima di " + ("fermare i rialzi" if move > 0 else "tagliare ancora")
    if cpi < lo - 0.2:
        return f"l'inflazione ({cpi:.1f}%) risalire verso l'obiettivo {txt}"
    return f"l'inflazione ({cpi:.1f}%) restare in linea con l'obiettivo {txt}, con economia e lavoro stabili"


def build(cur, row, rep, dec, releases, calendar, risk):
    policy, y2, bis = row.get("policy"), row.get("y2"), row.get("cpi")
    now = datetime.now(timezone.utc)
    act = rep.get("decision")
    c = {}
    rate = policy and policy["rate"]
    if rate is not None:
        txt = f"{pct(rate - 0.125)}–{pct(rate + 0.125)}" if cur == "USD" else pct(rate)
        c["rate"] = txt + (f" · {act} del {day(rep['date'])}" if act and rep.get("date") else "")
    v = rep.get("vote") or {}
    c["vote"] = (v["text"] + (f" (i contrari volevano {v['dissent']})" if v.get("dissent") else "")) if v.get("text") else v.get("note") or ("la BoC decide per consenso, senza voto" if cur == "CAD" else NO)
    today = now.date().isoformat()
    last = rep.get("date") or ""
    c["nextMeeting"] = next((m for m in rep.get("meetings") or [] if m >= today and m > last), "")
    fc = rep.get("forecasts") or []
    line = lambda n: " · ".join(f"{f['year']}: {f['now']}%" + (f" (prima {f['prev']}%)" if f.get("prev") and f["prev"] != f["now"] else "")  # noqa: E731
                                for f in fc if f["name"] == n)
    c["inflProj"], c["growthProj"] = line("Inflazione") or NO, line("PIL") or NO
    yoy = cpi_yoy(releases, cur, bis)
    cpi = num(yoy["a"]) if yoy else (bis or {}).get("latest")
    c["wants"] = wants(cur, cpi, policy)
    c["cpiNow"] = cpi
    c["conditions"] = (rep.get("conditions") or [NO])[0]
    if yoy:
        c["cpi"] = f"{triple(yoy)} ({day(local_date(yoy['t'], cur))})"
    elif bis:
        h = bis.get("history") or []
        y, m = bis["latest_date"].split("-")[:2]
        c["cpi"] = (f"prec {h[-2]['yoy']:.1f}% · " if len(h) > 1 else "") + f"eff {bis['latest']:.1f}% ({MESI[int(m) - 1]} {y}, BIS)"
    un = latest(releases, cur, r"^unemployment rate$")
    jobs = latest(releases, cur, r"^(nonfarm payrolls|employment change)$")
    parts = [f"disoccupazione {triple(un[0])}"] if len(un) == 1 else []
    parts += [f"occupati {triple(jobs[0])}"] if len(jobs) == 1 else []
    c["labour"] = " | ".join(parts) or NO
    gdp = latest(releases, cur, r"^gdp$")
    pmi = [r for k in ("manufacturing", "services") for r in latest(releases, cur, rf"^(?!.*(&|non-manufacturing)).*{k} pmi$")[:1]]
    parts = ["PIL " + ", ".join((r["k"] + " " if r.get("k") else "") + f"{r['a']} (att {r['f'] or '—'})" for r in gdp)] if gdp else []
    parts += [f"{'PMI servizi' if 'ervices' in r['name'] else 'PMI manifattura'} {r['a']} (att {r['f'] or '—'})" for r in pmi]
    c["growth"] = " | ".join(parts) or NO
    c["revisions"] = revisions(releases, cur)
    ahead = [e for e in calendar if e["country"] == cur and "Votes" not in e["title"] and datetime.fromisoformat(e["date"]) > now]
    top = [e for e in ahead if e["impact"] == "High" and e.get("forecast")] or [e for e in ahead if e.get("forecast")]
    if top:
        e = top[0]
        c["keyData"] = f"{e['title']}, {day(local_date(e['date'], cur))}: atteso {e['forecast']}, precedente {e['previous'] or '—'}"
    else:
        c["keyData"] = "nessun dato importante nel resto della settimana"
    c["riskEnv"] = (risk or {}).get("state") or ""
    ev = next((e for e in ahead if RATE_EVENT.search(e["title"]) and num(e.get("forecast")) is not None and num(e.get("previous")) is not None), None)
    if ev:
        f, p = num(ev["forecast"]), num(ev["previous"])
        bp = round((f - p) * 100)
        c["priced"] = f"{day(local_date(ev['date'], cur))}: consenso {'rialzo' if bp > 0 else 'taglio' if bp < 0 else 'tassi fermi'}" + (f" di {abs(bp)}bp" if bp else "")
    elif y2 and rate is not None:
        bp = round((y2["value"] - rate) * 100)
        c["priced"] = f"2Y {bp:+d}bp rispetto al tasso: " + ("prezzati rialzi" if bp > 25 else "prezzati tagli" if bp < -25 else "prezzati tassi stabili")
    return c
