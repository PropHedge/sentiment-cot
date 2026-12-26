#!/usr/bin/env python3
"""
market_env.py
=============
Risk-on / risk-off, materie prime e le 8 situazioni "al contrario" (bootcamp giorno 12).

  AUD  metalli e dati cinesi        NZD  latte (asta GlobalDairyTrade) e dati cinesi
  CAD  petrolio                     EUR  energia importata: più cara = più inflazione ma meno reddito reale
  risk-on: AUD, NZD · risk-off: USD, CHF, spesso JPY. "Non è una legge: conta il tipo di crisi."

È solo lettura: Dani non dà una regola di entrata, quindi niente qui tocca punteggi o operazioni.
Le soglie sono nostre.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import calendar_actuals as ca
import rate_pricing

REFRESH_MIN = 55
GOODS = {"wti": ("CL=F", "Petrolio WTI", 5), "brent": ("BZ=F", "Petrolio Brent", 5), "gas": ("TTF=F", "Gas europeo", 10),
         "copper": ("HG=F", "Rame", 5), "iron": ("TIO=F", "Minerale di ferro", 5)}      # simbolo, nome, soglia % in 20 sedute
LINK = {"CAD": ["wti"], "AUD": ["copper", "iron"], "EUR": ["brent", "gas"]}
ASIA = {"AUD": ["china"], "NZD": ["dairy", "china"]}
ROLE = {"AUD": "ciclica", "NZD": "ciclica", "USD": "rifugio", "CHF": "rifugio", "JPY": "rifugio a volte"}
MOVE = 0.3                 # % in 5 sedute: sotto, la valuta è ferma


def goods(previous):
    prev = previous or {}
    now = datetime.now(timezone.utc)
    if prev.get("at") and (now - datetime.fromisoformat(prev["at"])).total_seconds() < REFRESH_MIN * 60:
        return prev
    data, errors = dict(prev.get("data") or {}), {}

    def one(k):
        try:
            h = sorted(rate_pricing._yahoo(GOODS[k][0], "3mo").items())
            v = [x for _, x in h]
            c20 = (v[-1] / v[-21] - 1) * 100
            return k, {"name": GOODS[k][1], "date": h[-1][0], "last": round(v[-1], 2), "d5": round((v[-1] / v[-6] - 1) * 100, 1),
                       "d20": round(c20, 1), "dir": 0 if abs(c20) < GOODS[k][2] else 1 if c20 > 0 else -1}, None
        except Exception as e:  # noqa: BLE001
            return k, None, repr(e)[:160]
    with ThreadPoolExecutor(5) as p:
        for k, v, e in p.map(one, GOODS):
            if v:
                data[k] = v
            else:
                errors[k] = e
    return {"data": data, "errors": errors, "at": now.isoformat()}


def oil_cause(g, risk):
    """Il petrolio sale per la domanda o per l'offerta? Indizio: si muove insieme a rame e borsa oppure contro."""
    o, c, s = (g.get("wti") or {}).get("dir"), (g.get("copper") or {}).get("d20"), (risk or {}).get("spx5")
    if not o or c is None or s is None:
        return None
    same = (o * c > 0) + (o * s > 0)
    return "domanda" if same == 2 else "offerta" if same == 0 else "incerta"


def risk_view(cur, risk, fx):
    """Il regime dovrebbe aiutare o pesare sulla valuta? E sta succedendo davvero?"""
    role, st = ROLE.get(cur), (risk or {}).get("state")
    if not role or st not in ("Risk-on", "Risk-off"):
        return {"role": role, "expect": 0, "agrees": None}
    want = 1 if (role == "ciclica") == (st == "Risk-on") else -1
    ix = (fx or {}).get("index")
    return {"role": role, "expect": want, "index": ix, "agrees": None if ix is None or abs(ix) < MOVE else (ix > 0) == (want > 0)}


def situations(cur, row, bank, releases, target_hi, risk, fx, now=None):
    """Le 8 situazioni di Dani, riconosciute dai dati. dir: +1 forte, -1 debole, 0 va letta."""
    now = now or datetime.now(timezone.utc)
    recent = lambda t, d: datetime.fromisoformat(t) >= now - timedelta(days=d)  # noqa: E731
    out, add = [], lambda n, title, d, why: out.append({"n": n, "title": title, "dir": d, "why": why})  # noqa: E731
    s, cpi = row.get("surprises") or {}, (row.get("card") or {}).get("cpiNow")
    u = s.get("under") or {}
    d = u.get("data") or {}
    core, g, rt = (d.get("core") or {}).get("yoy"), d.get("gdp") or {}, d.get("retail") or {}
    own = [r for r in releases if r["cur"] == cur and r["s"] is not None and not r["name"].startswith("German")]
    last = lambda fam, no="": next((r for r in reversed(own) if r["fam"] == fam and not (no and no in r["name"].lower())), None)  # noqa: E731
    weak = [t for ok, t in ((g.get("quality") == "gonfiato", "PIL gonfiato dalle scorte"), ((g.get("consumption") or 9) < 0, "consumi in calo"),
                            ((rt.get("mm") or 0) < 0, "vendite al dettaglio in calo")) if ok]
    if None not in (cpi, core) and cpi > target_hi + .2 and cpi - core >= 1 and not u.get("accel") and weak:
        add(1, "Inflazione alta, ma da energia e con domanda debole", -1, f"inflazione {cpi:.1f}% ma core {core:.1f}%; {weak[0]}")
    x = last("inflazione")
    if x and cpi is not None and cpi <= target_hi and x["s"] > 0 and recent(x["t"], 45) and core is not None and (u.get("accel") or core > target_hi):
        add(2, "Inflazione bassa, ma sopra le attese e con core persistente", 1, f"{x['a']} contro {x['f']} atteso; core {core:.1f}%")
    x = last("lavoro", "unemployment")
    rev = ca.revision(x, releases) if x else None
    if x and recent(x["t"], 45) and ca.num(x["a"]) > 0 and x["s"] < 0 and rev is not None and rev < 0:
        add(3, "Occupati in aumento, ma sotto le attese e con revisioni negative", -1, f"{x['a']} contro {x['f']} atteso; mese prima rivisto a {x['p']}")
    un, pa = d.get("unemp") or {}, d.get("part") or {}
    if u.get("unemp_neutral") and un.get("v", 0) > un.get("prev", 0):
        add(4, "Disoccupazione in aumento per più partecipazione", 0, f"disoccupazione {un['prev']}% → {un['v']}%, partecipazione {pa.get('prev')}% → {pa.get('v')}%: segnale meno negativo")
    o, tone = row.get("outcome") or {}, ((bank or {}).get("tone") or {}).get("v")
    if o.get("date") and o["date"] >= (now - timedelta(days=45)).date().isoformat():
        if o.get("move") == "rialzo" and o.get("vs") == 0 and (o.get("read") == -1 or (tone is not None and tone < -.2)):
            add(5, "Rialzo già prezzato e messaggio dovish", -1, f"il 2 anni ha fatto {o['bp']:+.0f} bp" if o.get("read") == -1 else "il comunicato è dovish")
        if o.get("move") == "pausa" and tone is not None and tone > .2:
            bp = o.get("bp")
            add(6, "Tassi fermi, ma linguaggio hawkish", o.get("read") or 0, "reazione mista: decide il 2 anni" + (f", {bp:+.0f} bp" if bp is not None else ", non ancora misurabile"))
    muted = {(m["t"], m["name"]) for m in s.get("muted") or []}
    wk = [r for r in own if recent(r["t"], 7) and (r["t"], r["name"]) not in muted and r["w"]]
    tot, ix = sum(r["s"] * r["w"] for r in wk), (fx or {}).get("index")
    if ix is not None and abs(ix) >= MOVE and tot:
        names = ", ".join(dict.fromkeys(r["name"] for r in wk if r["s"] * tot > 0))
        if tot > 0 > ix:
            add(7, "Dati forti, ma la valuta scende", 0, f"{names}; {cur} {ix:+.1f}% in 5 sedute. Long affollati o notizia già prezzata")
        elif tot < 0 < ix:
            refuge = (risk or {}).get("state") == "Risk-off" and "rifugio" in ROLE.get(cur, "")
            add(8, "Dati deboli, ma la valuta sale", 0, f"{names}; {cur} {ix:+.1f}% in 5 sedute. " + ("Prevale il risk-off: la comprano come rifugio" if refuge else "Il mercato si aspettava di peggio, o short affollati"))
    return out


def view(cur, row, bank, releases, target_hi, risk, fx, g, asia):
    """Blocco 'env' di una valuta."""
    data = (g or {}).get("data") or {}
    show = []
    for k in ASIA.get(cur, []):
        r = [x for x in asia or [] if (x["cur"] == "CNY") == (k == "china")]
        show += r[-1:] if k == "dairy" else r[-4:][::-1]
    return {"risk": risk_view(cur, risk, fx), "goods": [data[k] for k in LINK.get(cur, []) if k in data],
            "cause": oil_cause(data, risk) if cur == "CAD" else None, "asia": show,
            "situations": situations(cur, row, bank, releases, target_hi, risk, fx)}
