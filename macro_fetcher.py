#!/usr/bin/env python3
"""
macro_fetcher.py
================
Scarica in automatico i dati macro che servono al metodo del libro
(tassi delle banche centrali, rendimenti a 2 anni, inflazione, calendario
con consenso) e calcola per ogni valuta i tre punteggi usati dal tab
"Bias Macro". Nessuna fonte richiede login o API key.

Fonti:
  - Tassi ufficiali:   BIS (stats.bis.org, WS_CBPOL), giornaliero
  - Inflazione (CPI):  BIS (WS_LONG_CPI, variazione annua), mensile
  - Rendimenti 2Y:     CNBC (storico giornaliero + quotazione corrente)
  - Calendario:        ForexFactory (settimana corrente: consenso e precedente)
  - Valori effettivi:  Nasdaq (calendar_actuals.py), con indice delle sorprese
  - Report:            siti ufficiali delle banche centrali (bank_reports.py)

Scrive il blocco "macro" dentro sentiment_data.json, senza toccare
"cot" e "sentiment".

Uso standalone:
    python macro_fetcher.py [percorso_output.json]
"""

import csv
import io
import json
import math
import os
from datetime import datetime, timedelta, timezone

import requests

import auto_cards
import bank_reports
import costs
import calendar_actuals
import growth
import labour_inflation
import market_env
import rate_pricing

HEADERS = {"User-Agent": "Mozilla/5.0"}
TIMEOUT = 30

CURRENCIES = ["EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "JPY"]
BIS_AREA = {"USD": "US", "EUR": "XM", "GBP": "GB", "JPY": "JP",
            "CAD": "CA", "AUD": "AU", "NZD": "NZ", "CHF": "CH"}
AREA_BIS = {v: k for k, v in BIS_AREA.items()}
# Per l'euro il libro usa la Germania come riferimento del 2Y
Y2_SYMBOL = {"USD": "US2Y", "EUR": "DE2Y-DE", "GBP": "UK2Y-GB", "JPY": "JP2Y-JP",
             "CAD": "CA2Y-CA", "AUD": "AU2Y-AU", "NZD": "NZ2Y-NZ", "CHF": "CH2Y-CH"}

# soglie dei punteggi automatici
PRICING_THRESHOLD = 0.25   # 2Y - tasso ufficiale, in punti percentuali
REPRICING_BP = 10          # variazione del 2Y in 4 settimane, in bp
RECENT_MOVE_DAYS = 183     # un movimento dei tassi negli ultimi 6 mesi "conta"


def _get(url, **kw):
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT, **kw)
    r.raise_for_status()
    return r


# ---------------------------------------------------------------------------
# BIS: tassi ufficiali e CPI
# ---------------------------------------------------------------------------

def fetch_policy_rates():
    start = (datetime.now() - timedelta(days=800)).strftime("%Y-%m-%d")
    url = ("https://stats.bis.org/api/v1/data/WS_CBPOL/D." + "+".join(BIS_AREA.values())
           + f"?startPeriod={start}&format=csv&detail=dataonly")
    rows = csv.DictReader(io.StringIO(_get(url).text))
    series = {c: [] for c in CURRENCIES}
    for row in rows:
        cur = AREA_BIS.get(row.get("REF_AREA"))
        try:
            v = float(row["OBS_VALUE"])
            if not math.isnan(v):
                series[cur].append((row["TIME_PERIOD"], v))
        except (KeyError, ValueError, TypeError):
            continue
    out = {}
    for cur, pts in series.items():
        if not pts:
            continue
        pts.sort()
        current_date, current = pts[-1]
        last_move = None
        for i in range(len(pts) - 1, 0, -1):
            if abs(pts[i][1] - pts[i - 1][1]) > 1e-9:
                last_move = {"date": pts[i][0], "delta": round(pts[i][1] - pts[i - 1][1], 3)}
                break
        year_ago = (datetime.strptime(current_date, "%Y-%m-%d") - timedelta(days=365)).strftime("%Y-%m-%d")
        old = [v for d, v in pts if d <= year_ago]
        out[cur] = {
            "rate": current,
            "date": current_date,
            "last_move": last_move,
            "change_12m": round(current - old[-1], 3) if old else None,
        }
    return out


def fetch_cpi():
    url = ("https://stats.bis.org/api/v1/data/WS_LONG_CPI/M." + "+".join(BIS_AREA.values())
           + ".771?lastNObservations=7&format=csv&detail=dataonly")
    rows = csv.DictReader(io.StringIO(_get(url).text))
    series = {c: [] for c in CURRENCIES}
    for row in rows:
        cur = AREA_BIS.get(row.get("REF_AREA"))
        try:
            v = float(row["OBS_VALUE"])
            if math.isnan(v):
                continue  # mese non ancora pubblicato
            series[cur].append((row["TIME_PERIOD"], round(v, 2)))
        except (KeyError, ValueError, TypeError):
            continue
    out = {}
    for cur, pts in series.items():
        pts.sort()
        # l'Australia pubblica il CPI trimestrale: la BIS ripete lo stesso
        # valore per 3 mesi, quindi teniamo solo i valori distinti consecutivi
        dedup = []
        for d, v in pts:
            if not dedup or dedup[-1][1] != v:
                dedup.append((d, v))
        if not pts:
            continue
        out[cur] = {"history": [{"date": d, "yoy": v} for d, v in pts],
                    "latest": pts[-1][1], "latest_date": pts[-1][0],
                    "prev": dedup[-2][1] if len(dedup) >= 2 else None,
                    "three_back": pts[-4][1] if len(pts) >= 4 else (pts[0][1] if pts else None)}
    return out


# ---------------------------------------------------------------------------
# CNBC: rendimenti a 2 anni
# ---------------------------------------------------------------------------

def fetch_y2_history(symbol):
    url = f"https://ts-api.cnbc.com/harmony/app/charts/3M.json?symbol={symbol}"
    bars = _get(url).json().get("barData", {}).get("priceBars", []) or []
    out = []
    for b in bars:
        try:
            out.append((b["tradeTime"][:8], float(b["close"])))
        except (KeyError, ValueError, TypeError):
            continue
    cutoff = (datetime.now() - timedelta(days=120)).strftime("%Y%m%d")
    return [(f"{d[:4]}-{d[4:6]}-{d[6:]}", v) for d, v in out if d >= cutoff]


def fetch_y2_quotes():
    syms = "%7C".join(Y2_SYMBOL.values())
    url = ("https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?symbols="
           + syms + "&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json&events=1")
    quotes = _get(url).json()["FormattedQuoteResult"]["FormattedQuote"]
    by_sym = {}
    for q in quotes:
        try:
            by_sym[q["symbol"]] = float(str(q["last"]).replace("%", ""))
        except (KeyError, ValueError):
            continue
    return by_sym


def _value_at_or_before(pts, date_str):
    vals = [v for d, v in pts if d <= date_str]
    return vals[-1] if vals else None


def fetch_y2(previous_macro):
    """Rendimenti 2Y: storico CNBC quando c'è; altrimenti quotazione
    corrente + storico che accumuliamo noi ad ogni aggiornamento."""
    try:
        quotes = fetch_y2_quotes()
    except Exception:  # noqa: BLE001
        quotes = {}
    today = datetime.now().strftime("%Y-%m-%d")
    out = {}
    for cur, sym in Y2_SYMBOL.items():
        try:
            pts = fetch_y2_history(sym)
        except Exception:  # noqa: BLE001
            pts = []
        if len(pts) < 10:
            # storico locale accumulato nei run precedenti
            old = (previous_macro.get("currencies", {}).get(cur, {}).get("y2", {}) or {}).get("history", [])
            pts = [(h["date"], h["value"]) for h in old]
        if sym in quotes:
            pts = [p for p in pts if p[0] != today] + [(today, quotes[sym])]
        pts.sort()
        pts = pts[-90:]
        if not pts:
            continue
        last_date, last = pts[-1]
        ref = datetime.strptime(last_date, "%Y-%m-%d")
        w1 = _value_at_or_before(pts[:-1], (ref - timedelta(days=7)).strftime("%Y-%m-%d"))
        w4 = _value_at_or_before(pts[:-1], (ref - timedelta(days=28)).strftime("%Y-%m-%d"))
        out[cur] = {
            "symbol": sym,
            "value": round(last, 3),
            "date": last_date,
            "chg_1w_bp": round((last - w1) * 100, 1) if w1 is not None else None,
            "chg_4w_bp": round((last - w4) * 100, 1) if w4 is not None else None,
            "history": [{"date": d, "value": round(v, 3)} for d, v in pts],
        }
    return out


# ---------------------------------------------------------------------------
# ForexFactory: calendario della settimana
# ---------------------------------------------------------------------------

def fetch_calendar():
    events = _get("https://nfs.faireconomy.media/ff_calendar_thisweek.json").json()
    out = []
    for e in events:
        if e.get("country") not in CURRENCIES or e.get("impact") not in ("High", "Medium"):
            continue
        out.append({k: e.get(k, "") for k in ("title", "country", "date", "impact", "forecast", "previous", "actual")})
    out.sort(key=lambda e: e["date"])
    return out


# ---------------------------------------------------------------------------
# Punteggi automatici (stessa scala della scheda manuale)
# ---------------------------------------------------------------------------

def _sign_threshold(x, thr):
    if x is None:
        return 0
    return 1 if x > thr else -1 if x < -thr else 0


def score_currency(policy, y2, cpi, surprises=None, outcome=None):
    reasons = []
    # 1) Ciclo/tono della banca (-2..+2): ultima mossa recente + cosa prezza il 2Y
    tone = 0
    if policy and policy.get("last_move"):
        lm = policy["last_move"]
        days = (datetime.now() - datetime.strptime(lm["date"], "%Y-%m-%d")).days
        if days <= RECENT_MOVE_DAYS:
            side = 1 if lm["delta"] > 0 else -1
            against = (outcome or {}).get("read") == -side   # rialzo dovish, taglio hawkish, pausa che smentisce il ciclo
            tone += 0 if against else side
            reasons.append(f"ultima mossa {'rialzo' if lm['delta'] > 0 else 'taglio'} di {abs(lm['delta'])*100:.0f}bp il {lm['date']}")
        else:
            reasons.append(f"tassi fermi da {lm['date']}")
            against = False
        if against:
            reasons.append(f"ma {outcome['move']} {'dovish' if side > 0 else 'hawkish'} il {outcome['date']}: 2Y {outcome['bp']:+.0f}bp, la mossa vale 0")
    spread = None
    if policy and y2:
        spread = y2["value"] - policy["rate"]
        p = _sign_threshold(spread, PRICING_THRESHOLD)
        tone += p
        reasons.append(f"2Y {y2['value']:.2f}% vs tasso {policy['rate']:.2f}% → il mercato prezza "
                       + ("rialzi" if p > 0 else "tagli" if p < 0 else "tassi stabili"))
    # 2) Dati: distanza dalle attese, non livello del dato (libro cap. 9, slide "Dati")
    surprise = (surprises or {}).get("score") or 0
    if surprises:
        if surprises["index"] is None:
            reasons.append(f"sorprese: solo {surprises['n']} pubblicazioni, dati neutri")
        else:
            reasons.append(f"sorprese {surprises['index']:+.2f} su {surprises['n']} pubblicazioni")
    if cpi and cpi.get("latest") is not None and cpi.get("three_back") is not None:
        d = cpi["latest"] - cpi["three_back"]
        reasons.append(f"CPI {cpi['latest']:.1f}% a/a ({d:+.1f} pt in 3 mesi)")
    # 3) Repricing: il 2Y nelle ultime 4 settimane
    repricing = 0
    if y2 and y2.get("chg_4w_bp") is not None:
        repricing = _sign_threshold(y2["chg_4w_bp"], REPRICING_BP)
        reasons.append(f"2Y {y2['chg_4w_bp']:+.0f}bp in 4 settimane")
    return {"tone": tone, "surprise": surprise, "repricing": repricing,
            "pricing_spread": round(spread, 3) if spread is not None else None,
            "reasons": reasons}


def under_view(cur, d):
    """Lettura dei dati sotto il titolo: inflazione profonda, accelerazione, disoccupazione e partecipazione."""
    d = d or {}
    def month(p):        # "2026-11" o "2026-Q3" (ultimo mese del trimestre)
        return datetime(int(p[:4]), int(p[6]) * 3 if p[5] == "Q" else int(p[5:7]), 1)
    fresh = lambda x: bool(x and x.get("date")) and (datetime.now() - month(x["date"])).days < (210 if "Q" in x["date"] else 130)  # noqa: E731
    deep = [d[k] for k in ("core", "services") if fresh(d.get(k))]
    accel = [k for k in ("core", "services") if fresh(d.get(k)) and (d[k].get("d3") or 0) > 0 and (d[k].get("d6") or 0) > 0]
    slow = [k for k in ("core", "services") if fresh(d.get(k)) and (d[k].get("d3") or 0) < 0 and (d[k].get("d6") or 0) < 0]
    un, pa = d.get("unemp"), d.get("part")
    neutral, why = False, None
    if fresh(un) and fresh(pa) and un.get("prev") is not None and pa.get("prev") is not None:
        du, dp = un["v"] - un["prev"], pa["v"] - pa["prev"]
        if du > 0 and dp > 0:
            neutral, why = True, "disoccupazione su perché più persone cercano lavoro"
        elif du < 0 and dp < 0:
            neutral, why = True, "disoccupazione giù perché meno persone cercano lavoro"
    return {"deep": max(x["yoy"] for x in deep) if deep else None, "accel": accel, "slow": slow,
            "unemp_neutral": neutral, "why": why, "credit": cur in ("CAD", "AUD", "NZD"), "data": d}


def headline_check(cur, d, neutral_unemp, releases):
    """Funzione che dice quando un titolo inganna (bootcamp giorni 6 e 7): restituisce il motivo o None."""
    gdp, cpi_mm = d.get("gdp") or {}, d.get("cpi_mm") or {}
    lag = {"USD": 1, "CAD": 2}.get(cur)      # mesi tra il mese di riferimento delle vendite e l'uscita

    def detail(x, what):
        base = x["name"].replace(" PMI", "")
        r = [y for y in releases if y["fam"] == "pmi_det" and y["t"][:10] == x["t"][:10] and y["name"].startswith(base + " " + what)]
        a, p = (calendar_actuals.num(r[-1]["a"]), calendar_actuals.num(r[-1]["p"])) if r else (None, None)
        return (a, p) if None not in (a, p) else None

    def mute(x, s):
        if x["fam"] == "lavoro" and "unemployment" in x["name"].lower():
            # la partecipazione è quella dell'ultimo mese: vale solo per l'ultima uscita, non per le precedenti
            last = max((y["t"] for y in releases if y["cur"] == cur and y["name"] == x["name"]), default=x["t"])
            return "si muove con la partecipazione" if neutral_unemp and x["t"] == last and not x["name"].startswith("German") else None
        if s <= 0:
            return None
        if x["fam"] == "pil" and gdp.get("quality") == "gonfiato" and not x["name"].startswith("German"):
            return "PIL gonfiato dalle scorte"
        if x["fam"] == "consumi" and lag:
            infl = cpi_mm.get(labour_inflation._back(x["t"][:7], lag))
            if infl is not None and calendar_actuals.num(x["a"]) - infl < 0:
                return "tolta l'inflazione i consumi calano"
        if x["fam"] == "pmi" and x["name"].startswith("ISM"):
            o, pr = detail(x, "New Orders"), detail(x, "Prices")
            if o and pr and pr[0] > pr[1] and (o[0] < o[1] or o[0] < 50):
                return "sale per i prezzi pagati, non per gli ordini"
        return None
    return mute


def build_macro_block(previous_macro=None):
    previous_macro = previous_macro or {}
    errors = {}

    def safe(name, fn, *a):
        try:
            return fn(*a)
        except Exception as e:  # noqa: BLE001
            errors[name] = str(e)
            return {} if name != "calendar" else []

    policy = safe("policy", fetch_policy_rates)
    cpi = safe("cpi", fetch_cpi)
    y2 = safe("y2", fetch_y2, previous_macro)
    calendar = safe("calendar", fetch_calendar)

    # fonte irraggiungibile (o limite di richieste): teniamo gli ultimi dati buoni
    prev_cur = previous_macro.get("currencies", {}) or {}
    if not calendar and "calendar" in errors:
        calendar = previous_macro.get("calendar", []) or []
    actuals = previous_macro.get("actuals") or {}
    try:
        actuals = calendar_actuals.update(calendar, previous_macro)
        err = actuals.pop("error", None)
        if err and not actuals.get("releases"):       # un giro a vuoto è normale: si riprova al prossimo
            errors["actuals"] = err
        seen = max((actuals.get("ok_at") or {}).values(), default=None)
        if seen and (datetime.now(timezone.utc) - datetime.fromisoformat(seen)).total_seconds() > 12 * 3600:
            errors["actuals"] = f"dati usciti: nessuna fonte risponde dal {seen[:16]} UTC"
    except Exception as e:  # noqa: BLE001
        errors["actuals"] = str(e)
    releases, decisions = actuals.get("releases", []), actuals.get("decisions", {})
    reports = previous_macro.get("reports") or {}
    try:
        reports = bank_reports.update(reports)
    except Exception as e:  # noqa: BLE001
        errors["reports"] = str(e)
    banks = reports.get("banks") or {}
    for c in ("AUD", "NZD", "CAD"):                   # siti non leggibili: la decisione arriva dal calendario
        row = auto_cards.decision_row(c, decisions.get(c))
        if c in banks and row and row["date"] >= (banks[c].get("date") or ""):
            banks[c].update(row)
    under = previous_macro.get("under") or {}
    try:
        under = labour_inflation.update(under)
    except Exception as e:  # noqa: BLE001
        errors["under"] = str(e)
    grow = previous_macro.get("growth") or {}
    try:
        grow = growth.update(grow)
    except Exception as e:  # noqa: BLE001
        errors["growth"] = str(e)
    risk = previous_macro.get("risk") or {}
    try:
        risk = auto_cards.risk_env()
    except Exception as e:  # noqa: BLE001
        errors["risk"] = str(e)
    currencies = {}
    for c in CURRENCIES:
        old = prev_cur.get(c, {}) or {}
        p, y, i = policy.get(c) or old.get("policy"), y2.get(c) or old.get("y2"), cpi.get(c) or old.get("cpi")
        p = auto_cards.apply_decision(c, p, decisions.get(c))
        surprises = {"index": None, "n": 0, "score": None}
        try:
            yoy = auto_cards.cpi_yoy(releases, c, i)
            infl = calendar_actuals.num(yoy["a"]) if yoy else (i or {}).get("latest")
            hot = infl is not None and infl > auto_cards.TARGET[c][1] + 0.2
            own = {k: v for k, v in ((under.get("data") or {}).get(c) or {}).items() if v}
            u = under_view(c, {**((grow.get("data") or {}).get(c) or {}), **own})
            if u["deep"] is not None:      # core e servizi dicono di più dell'headline (bootcamp giorno 5)
                # anche più bassa, ma con core o servizi in accelerazione: possibile sorpresa hawkish
                hot = u["deep"] > auto_cards.TARGET[c][1] + 0.2 or (bool(u["accel"]) and u["deep"] >= auto_cards.TARGET[c][1])
            surprises = dict(calendar_actuals.surprise_index(releases, c, hot, headline_check(c, u["data"], u["unemp_neutral"], releases)), under=u)
        except Exception as e:  # noqa: BLE001
            errors["sorprese " + c] = str(e)
            surprises = old.get("surprises") or surprises
        out = auto_cards.outcome(c, decisions.get(c), y)
        currencies[c] = {
            "outcome": out,
            "policy": p,
            "y2": y,
            "cpi": i,
            "auto": score_currency(p, y, i, surprises, out),
            "surprises": surprises,
        }
    pricing = previous_macro.get("pricing") or {}
    try:
        pricing = rate_pricing.update(pricing, {c: (banks.get(c) or {}).get("meetings") for c in CURRENCIES},
                                      {c: (auto_cards.local_date(d["t"], c), d["previous"], d["rate"]) for c, d in decisions.items() if d.get("previous") is not None})
    except Exception as e:  # noqa: BLE001
        errors["pricing"] = str(e)
    goods = previous_macro.get("goods") or {}
    try:
        goods = market_env.goods(goods)
    except Exception as e:  # noqa: BLE001
        errors["goods"] = str(e)
    for c in CURRENCIES:
        currencies[c]["pricing"] = dict((pricing.get("data") or {}).get(c) or {}, check=rate_pricing.cross_check(c, pricing, currencies[c]["y2"]))
        try:
            currencies[c]["card"] = auto_cards.build(c, currencies[c], banks.get(c) or {}, decisions.get(c), releases, calendar, risk)
        except Exception as e:  # noqa: BLE001
            errors["scheda " + c] = str(e)
            currencies[c]["card"] = (prev_cur.get(c) or {}).get("card") or {}
        try:
            currencies[c]["env"] = market_env.view(c, currencies[c], banks.get(c), releases, auto_cards.TARGET[c][1], risk,
                                                   (pricing.get("fx") or {}).get(c), goods, actuals.get("asia"))
        except Exception as e:  # noqa: BLE001
            errors["contesto " + c] = str(e)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "under": under,
        "growth": grow,
        "pricing": pricing,
        "goods": goods,
        "currencies": currencies,
        "calendar": calendar,
        "actuals": actuals,
        "risk": risk,
        "reports": reports,
        "errors": errors,
    }


def _clean_nan(obj):
    if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        return None
    if isinstance(obj, dict):
        return {k: _clean_nan(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean_nan(v) for v in obj]
    return obj


def run(output_path):
    data = {}
    if os.path.exists(output_path):
        try:
            with open(output_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            data = {}
    block = build_macro_block(data.get("macro"))
    if not any(block["currencies"][c]["policy"] or block["currencies"][c]["y2"] for c in CURRENCIES):
        raise RuntimeError("nessuna fonte macro raggiungibile: " + "; ".join(f"{k}: {v}" for k, v in block["errors"].items()))
    block["costs"] = costs.table(block["currencies"], (data.get("prices") or {}).get("pairs") or {})
    data["macro"] = _clean_nan(block)
    tmp = output_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        # allow_nan=False: un NaN renderebbe il file illeggibile dalla dashboard
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
    os.replace(tmp, output_path)
    return block


if __name__ == "__main__":
    import sys
    out_path = sys.argv[1] if len(sys.argv) > 1 else "web/sentiment_data.json"
    print(f"Scarico i dati macro e scrivo {out_path} ...")
    b = run(out_path)
    for c in CURRENCIES:
        a = b["currencies"][c]["auto"]
        print(f"{c}: tono {a['tone']:+d} dati {a['surprise']:+d} repricing {a['repricing']:+d} | " + "; ".join(a["reasons"]))
    print(f"Calendario: {len(b['calendar'])} eventi. Errori: {b['errors'] or 'nessuno'}")
