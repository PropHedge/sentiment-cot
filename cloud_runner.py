#!/usr/bin/env python3
"""
cloud_runner.py
===============
Gira ogni ora su GitHub Actions (vedi .github/workflows/hourly.yml), anche
a PC spenti. Fa quello che fa l'app quando è aperta:

  1. scarica prezzi, sentiment (FXSSI), COT (CFTC) e macro (BIS/CNBC/FF)
     in data/sentiment_data.json;
  2. ricalcola le conferme di ogni coppia (2Y, COT, retail contrarian)
     con le STESSE regole della dashboard;
  3. aggiorna lo storico (data/state.json): segnali, operazioni simulate
     (3/3 -> entra, sotto 3/3 -> esce) ed eventi;
  4. per ogni passaggio 2/3 <-> 3/3 manda un messaggio su Discord
     (webhook nel secret DISCORD_WEBHOOK).

L'app, se le imposti il repository, legge questi due file invece di
calcolare per conto suo: così tu e il tuo amico vedete gli stessi dati.

Uso locale (prova):  py cloud_runner.py --no-discord
"""

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import requests

import cot_fetcher
import fxssi_client
import macro_fetcher
import price_fetcher
import costs
import strategy_dani

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
DATA_PATH = os.path.join(DATA_DIR, "sentiment_data.json")
STATE_PATH = os.path.join(DATA_DIR, "state.json")

MAJORS = ["EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "JPY"]
KEYS = ["y2", "cot", "retail"]
KEY_NAME = {"y2": "Rendimenti 2Y", "cot": "COT", "retail": "Sentiment retail"}


def all_pairs():
    return [a + b for i, a in enumerate(MAJORS) for b in MAJORS[i + 1:]]


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, allow_nan=False)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Analisi della coppia (copia fedele di analyzePair in dashboard.html)
# ---------------------------------------------------------------------------

def sign(v):
    return (v > 0) - (v < 0)


def auto_macro(data, c):
    return (data.get("macro") or {}).get("currencies", {}).get(c)


def cur_score(data, c):
    a = (auto_macro(data, c) or {}).get("auto")
    if not a:
        return None
    parts = [a.get(k) for k in ("tone", "surprise", "repricing")]
    if all(p is None for p in parts):
        return None
    return sum(p or 0 for p in parts)


def y2_change(data, c):
    y = (auto_macro(data, c) or {}).get("y2")
    if not y:
        return None
    bp = y.get("chg_4w_bp") if y.get("chg_4w_bp") is not None else y.get("chg_1w_bp")
    return None if bp is None else bp / 100


def analyze(data, pair):
    A, B = pair[:3], pair[3:]
    sa, sb = cur_score(data, A), cur_score(data, B)
    macro = None if sa is None or sb is None else sa - sb
    d = 0 if not macro else sign(macro)

    series = ((data.get("cot") or {}).get("by_pair") or {}).get(pair) or []
    cot = series[-1]["bias"] if series else None
    cot_dir = 0 if cot is None else 1 if cot > 55 else -1 if cot < 45 else 0

    sent = ((data.get("sentiment") or {}).get("pairs") or {}).get(pair)
    retail = sent.get("long") if sent else None
    retail_dir = 0 if retail is None else 1 if retail <= 40 else -1 if retail >= 60 else 0

    ca, cb = y2_change(data, A), y2_change(data, B)
    diff = None if ca is None or cb is None else ca - cb
    y_dir = 0 if diff is None else 1 if diff > 0.02 else -1 if diff < -0.02 else 0

    ya = ((auto_macro(data, A) or {}).get("y2") or {}).get("date")
    yb = ((auto_macro(data, B) or {}).get("y2") or {}).get("date")
    stamps = {
        # come in JS ([ya,yb].sort().pop()): se manca una delle due date, niente timbro
        "y2": None if diff is None or not ya or not yb else max(ya, yb),
        "cot": series[-1]["date"] if series else None,
        "retail": None if retail is None else (data.get("sentiment") or {}).get("generated_at"),
    }
    return {"pair": pair, "dir": d, "dirs": {"y2": y_dir, "cot": cot_dir, "retail": retail_dir}, "stamps": stamps}


def cot_published(date):
    d = datetime.strptime(date[:10], "%Y-%m-%d") + timedelta(days=3)
    return d.strftime("%Y-%m-%d")


def seen_at(k, stamp):
    return cot_published(stamp) if k == "cot" and stamp else stamp


# ---------------------------------------------------------------------------
# Operazioni simulate
# ---------------------------------------------------------------------------

def cost_table(data):
    return costs.table((data.get("macro") or {}).get("currencies") or {}, (data.get("prices") or {}).get("pairs") or {})


# decisioni sui tassi: si esce prima e si aspetta il dato (bootcamp giorno 2)
try:
    from zoneinfo import ZoneInfo
    ROME = ZoneInfo("Europe/Rome")
except Exception:  # noqa: BLE001  (Windows senza tzdata)
    ROME = timezone(timedelta(hours=1))
RATE_RX = re.compile(r"official bank rate|main refinancing rate|federal funds rate|policy rate|cash rate|overnight rate|rate decision", re.I)
BEFORE_MIN, AFTER_MIN = 60, 30
MIN_GAP = strategy_dani.MACRO_GAP      # "vado di una valuta forte contro una debole" (giorno 15): stessa soglia della Strategia Dani
FX_MIN = 0.3            # % sotto cui un cambio è fermo, come nella pagina
NEWS_MSGS = []          # (titolo, testo, tag) da mandare a fine giro


def rate_blackout(data, pair, now=None):
    """La decisione sui tassi di una delle due valute, se cade tra 60 minuti prima e 30 dopo; altrimenti None."""
    now = now or datetime.now(timezone.utc)
    for e in (data.get("macro") or {}).get("calendar") or []:
        if e.get("country") in (pair[:3], pair[3:]) and RATE_RX.search(e.get("title") or ""):
            try:
                t = datetime.fromisoformat(e["date"])
            except (KeyError, ValueError):
                continue
            mins = (t - now).total_seconds() / 60
            if -AFTER_MIN <= mins <= BEFORE_MIN:
                return {"cur": e["country"], "title": e["title"], "at": t.astimezone(timezone.utc).isoformat()}
    return None


def adverse_outcome(data, pair, d, held=None):
    """La valuta comprata ha appena avuto un esito dovish (rialzo dovish, pausa dovish, taglio): si esce e si
    resta fuori fino alla sua decisione successiva (bootcamp giorno 9). held = blocco già attivo sulla coppia:
    resta valido finché non arriva una decisione nuova, anche se il dato manca o oscilla attorno alla soglia."""
    if not d:
        return None
    c = pair[:3] if d > 0 else pair[3:]
    o = (auto_macro(data, c) or {}).get("outcome") or {}
    if held and held.get("kind") == "esito" and held["cur"] == c and (o.get("date") or "") <= held["at"]:
        return held
    return {"kind": "esito", "cur": c, "at": o["date"], "move": o["move"]} if o.get("read") == -1 else None


def bias_points(data, pair, d, dirs=None):
    """Punti a favore e contro la direzione d (copia di thesisPoints in dashboard.html, senza scelte manuali):
    (n a favore, n contro, testi contro). Bootcamp giorno 13: "se i punti a sfavore non battono i punti a
    favore, allora la posso operare". Un dato mancante non conta né a favore né contro."""
    A, B = pair[:3], pair[3:]
    a, b = auto_macro(data, A) or {}, auto_macro(data, B) or {}
    fx = ((data.get("macro") or {}).get("pricing") or {}).get("fx") or {}
    cut = lambda v, k: 0 if abs(v) < k else sign(v)  # noqa: E731
    pts = []
    for k, name in (("tone", "banca centrale"), ("surprise", "dati contro attese")):
        x, y = (a.get("auto") or {}).get(k), (b.get("auto") or {}).get(k)
        if x is not None and y is not None:
            pts.append((sign(x - y), name))
    x, y = (a.get("pricing") or {}).get("bp"), (b.get("pricing") or {}).get("bp")
    if x is not None and y is not None:
        pts.append((cut(x - y, 5), "prossima riunione"))
    dirs = dirs or analyze(data, pair)["dirs"]
    pts += [(dirs["y2"], "rendimenti a 2 anni"), (dirs["cot"], "COT"), (dirs["retail"], "retail")]
    wk = {c: 0 if c == "USD" else (fx.get(c) or {}).get("usd") for c in macro_fetcher.CURRENCIES}
    if fx and all(v is not None for v in wk.values()):
        def side(c):
            up = sum(wk[c] - v >= FX_MIN for o, v in wk.items() if o != c)
            down = sum(v - wk[c] >= FX_MIN for o, v in wk.items() if o != c)
            return 1 if up >= 4 else -1 if down >= 4 else 0
        pts.append((sign(side(A) - side(B)), "reazione dei cross"))

    def context(c, row):
        e = row.get("env") or {}
        return sign(((e.get("risk") or {}).get("expect") or 0) + sum(-g["dir"] if c == "EUR" else g["dir"] for g in e.get("goods") or []))
    pts.append((sign(context(A, a) - context(B, b)), "rischio e materie prime"))
    x, y = (fx.get(A) or {}).get("m20"), (fx.get(B) or {}).get("m20")
    if x is not None and y is not None:
        pts.append((cut(x - y, FX_MIN), "struttura di prezzo"))
    for c, row, k in ((A, a, 1), (B, b, -1)):
        pts += [(s["dir"] * k, f"{c}: {s['title'].lower()}") for s in (row.get("env") or {}).get("situations") or []]
    con = [t for v, t in pts if v == -d]
    return sum(v == d for v, _ in pts), len(con), con


def track_trade(state, data, pair, d, n, ag):
    T = state.setdefault("trades", {"open": {}, "closed": []})
    px = ((data.get("prices") or {}).get("pairs") or {}).get(pair)
    if px is None:
        return None
    at = (data.get("prices") or {}).get("generated_at") or now_iso()
    full = bool(d) and n == 3 and ag == 0
    o = T["open"].get(pair)
    paused = state.setdefault("paused", {})
    P = f"{pair[:3]}/{pair[3:]}"
    block = rate_blackout(data, pair)
    if block:
        if o:
            closed = {**o, "exit": px, "exitAt": at, "why": "decisione tassi " + block["cur"], **costs.net(o, px, at, cost_table(data))}
            T["closed"].append(closed)
            del T["open"][pair]
            paused[pair] = block
            hhmm = datetime.fromisoformat(block["at"]).astimezone(ROME).strftime("%H:%M")
            NEWS_MSGS.append((f"⏸️ {P} chiusa prima dei tassi {block['cur']}",
                              f"Decisione alle {hhmm}: uscita {dir_word(o['dir'])} {fmt_pips(closed['pips'])} pips. Se resta 3/3 rientra {AFTER_MIN} min dopo.", pair))
            return closed
        return None
    held = paused.get(pair)
    bad = adverse_outcome(data, pair, o["dir"] if o else d if full else 0, held)
    if bad and o:
        closed = {**o, "exit": px, "exitAt": at, "why": f"{bad['move']} dovish {bad['cur']}", **costs.net(o, px, at, cost_table(data))}
        T["closed"].append(closed)
        del T["open"][pair]
        paused[pair] = bad
        NEWS_MSGS.append((f"🛑 {P} chiusa: {bad['move']} dovish {bad['cur']}",
                          f"Uscita {dir_word(o['dir'])} {fmt_pips(closed['pips'])} pips. Non si compra {bad['cur']} fino alla prossima decisione della sua banca.", pair))
        return closed
    if bad:
        if held != bad:
            paused[pair] = bad
            NEWS_MSGS.append((f"🛑 {P} {dir_word(d)}: 3/3 ma non si entra",
                              f"Ultima decisione {bad['cur']}: {bad['move']} dovish. Si aspetta la prossima decisione della sua banca.", pair))
        return None
    if held and held.get("kind") == "esito" and not o and not full:
        return None                             # non è più 3/3: il blocco resta in memoria, senza messaggi
    # solo entrate nuove: valuta forte contro debole (giorno 15) e punti contro che non battono quelli a favore (giorno 13)
    weak = None
    if full and not (o and o["dir"] == d):
        pro, con, why = bias_points(data, pair, d, dict.fromkeys(KEYS, d))
        sa, sb = cur_score(data, pair[:3]), cur_score(data, pair[3:])
        gap = MIN_GAP if sa is None or sb is None else abs(sa - sb)
        no = []
        if gap < MIN_GAP:
            no.append(f"Forza troppo simile: {pair[:3]} {sa:+d}, {pair[3:]} {sb:+d}. Servono almeno {MIN_GAP} punti di differenza.")
        if con > pro:
            no.append(f"Punti contro {con}, a favore {pro}: {', '.join(why)}.")
        weak = {"kind": "punti", "cur": pair, "dir": d} if no else None
    if weak and not o:
        if held != weak:
            paused[pair] = weak
            NEWS_MSGS.append((f"✋ {P} {dir_word(d)}: 3/3 ma non si entra",
                              " ".join(no) + " Se cambia ed è ancora 3/3, si entra.", pair))
        return None
    if pair in paused and not o:
        b = paused.pop(pair)
        if full:
            T["open"][pair] = {"id": f"{pair}@{at}", "pair": pair, "dir": d, "entry": px, "entryAt": at}
            NEWS_MSGS.append((f"▶️ {P} {dir_word(d)} · rientro 3/3", ("Ora è forte contro debole e i punti contro non battono quelli a favore" if b.get("kind") == "punti" else f"{'Non vale più il blocco' if b.get('kind') else 'Passata la decisione'} {b['cur']}") + f": 3/3, entrata a {px}", pair))
        return None
    paused.pop(pair, None)
    closed = None
    if o and (not full or d != o["dir"]):
        closed = {**o, "exit": px, "exitAt": at, **costs.net(o, px, at, cost_table(data))}
        T["closed"].append(closed)
        del T["open"][pair]
        if weak:
            paused[pair] = weak
            NEWS_MSGS.append((f"✋ {P} {dir_word(d)}: 3/3 ma non si entra", " ".join(no), pair))
        elif full:   # girato: rientra al contrario
            T["open"][pair] = {"id": f"{pair}@{at}", "pair": pair, "dir": d, "entry": px, "entryAt": at}
    elif not o and full:
        T["open"][pair] = {"id": f"{pair}@{at}", "pair": pair, "dir": d, "entry": px, "entryAt": at}
    return closed


# ---------------------------------------------------------------------------
# Storico conferme (copia di updateSignals)
# ---------------------------------------------------------------------------

CONFIRM_MIN = 10   # minuti tra primo avvistamento e conferma: con un giro ogni 15 servono due giri di fila


def confirm_full(s, full, since, keys):
    """Entrare nel 3/3, uscirne o girare vale solo se confermato dal giro successivo.
    Restituisce None se bisogna ancora aspettare, altrimenti (since, keys) del cambio."""
    t, now = s["total"], now_iso()
    if full == (t["dir"] if is_full(t) else 0):
        s.pop("wait", None)                     # nessun passaggio, o già rientrato
        return since, keys
    w = s.get("wait")
    if not w or w["full"] != full:
        w = s["wait"] = {"full": full, "at": now, "since": since, "keys": []}
    for k in keys:
        old = next((x for x in w["keys"] if x["k"] == k["k"]), None)
        if old:
            old["to"] = k["to"]
        else:
            w["keys"].append(dict(k))
    if (datetime.fromisoformat(now) - datetime.fromisoformat(w["at"])).total_seconds() < CONFIRM_MIN * 60:
        return None
    del s["wait"]
    return w["since"], [k for k in w["keys"] if k["from"] != k["to"]]


def update_signals(state, data):
    signals = state.setdefault("signals", {})
    macro_stamp = (data.get("macro") or {}).get("generated_at") or now_iso()
    events = []
    for pair in all_pairs():
        r = analyze(data, pair)
        s = signals.setdefault(pair, {"conf": {}, "total": None})
        changed_now, changed_keys = [], []
        for k in KEYS:
            stamp, d = r["stamps"][k], r["dirs"][k]
            cur = s["conf"].get(k)
            if not stamp:                      # dato mancante: vale l'ultima conferma nota, non "conferma persa"
                if cur:
                    r["dirs"][k] = cur["d"]
                continue
            if not cur:
                s["conf"][k] = {"d": d, "stamp": stamp, "since": stamp}
                continue
            if cur["stamp"] == stamp:
                continue
            if cur["d"] != d:
                s["conf"][k] = {"d": d, "stamp": stamp, "since": stamp,
                                "prev": {"d": cur["d"], "since": cur["since"], "until": cur["stamp"]}}
                changed_now.append(seen_at(k, stamp))
                changed_keys.append({"k": k, "from": cur["d"], "to": d})
            else:
                cur["stamp"] = stamp
        D = r["dir"]
        n = sum(1 for k in KEYS if D and r["dirs"][k] == D)
        ag = sum(1 for k in KEYS if D and r["dirs"][k] == -D)
        key = f"{D}|{n}|{ag}"
        t = s.get("total")
        since = sorted(changed_now)[-1] if changed_now else macro_stamp
        if t:
            ok = confirm_full(s, D if is_full({"dir": D, "n": n, "ag": ag}) else 0, since, changed_keys)
            if ok is None:                      # in attesa: per operazioni e avvisi vale ancora la situazione di prima
                if pair in (state.get("trades") or {}).get("open", {}):
                    track_trade(state, data, pair, t["dir"], t["n"], t["ag"])
                continue
            since, changed_keys = ok
        if not t:
            conf = sorted(x for x in (seen_at(k, r["stamps"][k]) for k in KEYS if D and r["dirs"][k] == D) if x)
            s["total"] = {"key": key, "dir": D, "n": n, "ag": ag, "since": conf[-1] if conf else macro_stamp, "first": True}
        elif t["key"] != key:
            s["total"] = {"key": key, "dir": D, "n": n, "ag": ag, "since": since,
                          "prev": {"dir": t["dir"], "n": t["n"], "ag": t["ag"], "since": t["since"], "until": since}}
            px = ((data.get("prices") or {}).get("pairs") or {}).get(pair)
            events.append({"pair": pair, "at": since, "seenAt": now_iso(),
                           "from": {"dir": t["dir"], "n": t["n"], "ag": t["ag"]},
                           "to": {"dir": D, "n": n, "ag": ag}, "keys": changed_keys, "price": px})
        closed = track_trade(state, data, pair, D, n, ag)
        if closed and events and events[-1]["pair"] == pair:
            events[-1]["closed"] = {k: closed[k] for k in ("dir", "entry", "exit", "pips")}
        if events and events[-1]["pair"] == pair and is_full(events[-1]["to"]) and pair not in ((state.get("trades") or {}).get("open") or {}):
            events[-1]["blocked"] = True        # 3/3 ma il bot non entra: il motivo arriva nel messaggio a parte
    state["events"] = (state.get("events") or []) + events
    state["events"] = state["events"][-400:]
    return events


# ---------------------------------------------------------------------------
# Discord
# ---------------------------------------------------------------------------

def is_full(x):
    return bool(x["dir"]) and x["n"] == 3 and not x["ag"]


def is23(e):
    """Avvisa quando una coppia entra nel 3/3 o ne esce (anche se scende
    direttamente a 1/3 o 0/3), o quando il 3/3 gira di direzione: sono i
    momenti in cui si apre o si chiude un'operazione."""
    f, t = e["from"], e["to"]
    return is_full(f) != is_full(t) or (is_full(f) and is_full(t) and f["dir"] != t["dir"])


def dir_word(d):
    return "LONG" if d > 0 else "SHORT" if d < 0 else "neutra"


def fmt_pips(v):
    return ("+" if v > 0 else "") + (f"{v:.1f}".rstrip("0").rstrip("."))


def fmt_stamp(s):
    try:
        if len(s) <= 10:
            return datetime.strptime(s, "%Y-%m-%d").strftime("%d/%m/%Y")
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.astimezone(timezone(timedelta(hours=1))).strftime("%d/%m/%Y %H:%M") + " (ora italiana)"
    except Exception:  # noqa: BLE001
        return s


def discord_embed(e):
    P = f"{e['pair'][:3]}/{e['pair'][3:]}"
    up = is_full(e["to"])
    flip = up and is_full(e["from"])
    d = e["to"]["dir"] if up else e["from"]["dir"]
    D, arrow = dir_word(d), "▲" if d > 0 else "▼"
    after = f"{e['to']['n']}/3" + (f" {dir_word(e['to']['dir'])}" if e["to"]["dir"] else " · bias neutro")
    if flip:
        title = f"🔄 {P} · GIRA: ora {arrow} {D} 3/3"
    elif up:
        title = f"🟢 {P} · {arrow} {D} · CONFERMA PIENA 3/3 (da {e['from']['n']}/3)"
    else:
        title = f"🔴 {P} · {arrow} {D} · ESCE DAL 3/3 (ora {after})"
    if flip:
        c = e.get("closed")
        action = (f"**⬅️ Chiusa la {dir_word(e['from']['dir'])}**" + (f" = **{fmt_pips(c['pips'])} pips netti**" if c else "")
                  + f"\n**➡️ Entrata {D}**" + (f" · prezzo {e['price']}" if e.get("price") is not None else ""))
    elif up:
        action = f"**➡️ Segnale di ENTRATA {D}**" + (f" · prezzo {e['price']}" if e.get("price") is not None else "")
    else:
        c = e.get("closed")
        action = "**⬅️ Segnale di USCITA**" + (f" · {c['entry']} → {c['exit']} = **{fmt_pips(c['pips'])} pips netti**" if c else "")
    if up and e.get("blocked"):
        action = action.replace("**➡️ Segnale di ENTRATA", "**✋ 3/3 ma NON si entra").replace("**➡️ Entrata", "**✋ NON si entra")
    why_lines = [f"• **{KEY_NAME[c['k']]}**: {dir_word(c['from'])} → {dir_word(c['to'])}" for c in e["keys"]]
    if e["from"]["dir"] and not e["to"]["dir"]:
        why_lines.append("• **Macro**: le due valute ora hanno la stessa forza → nessun bias")
    elif e["from"]["dir"] and e["to"]["dir"] and e["from"]["dir"] != e["to"]["dir"]:
        why_lines.append(f"• **Macro**: il bias è girato {dir_word(e['to']['dir'])}")
    why = "\n".join(why_lines) or "—"
    return {
        "title": title, "description": action, "color": 0x34D399 if up else 0xFB7185,
        "fields": [
            {"name": "Prima", "value": f"{e['from']['n']}/3 {dir_word(e['from']['dir'])}", "inline": True},
            {"name": "Ora", "value": after, "inline": True},
            {"name": "Cosa è cambiato", "value": why, "inline": False},
        ],
        "footer": {"text": f"Dato del {fmt_stamp(e['at'])} · simulazione, non è un consiglio finanziario"},
        "timestamp": now_iso(),
    }


def notify_discord(events):
    url = os.environ.get("DISCORD_WEBHOOK", "").strip()
    embeds = [discord_embed(e) for e in events if is23(e)]
    if not url or not embeds:
        return 0
    for i in range(0, len(embeds), 10):   # Discord: max 10 riquadri per messaggio
        r = requests.post(url, json={"username": "Sentiment & COT", "embeds": embeds[i:i + 10]}, timeout=20)
        r.raise_for_status()
    return len(embeds)


def push_text(e):
    """Titolo e testo brevi per la notifica sul telefono."""
    P = f"{e['pair'][:3]}/{e['pair'][3:]}"
    up, flip = is_full(e["to"]), is_full(e["to"]) and is_full(e["from"])
    d = e["to"]["dir"] if up else e["from"]["dir"]
    c = e.get("closed")
    pips = f" · {fmt_pips(c['pips'])} pips netti" if c else ""
    price = f" · prezzo {e['price']}" if e.get("price") is not None else ""
    if flip:
        return f"🔄 {P} gira {dir_word(d)} 3/3", f"Chiusa la {dir_word(e['from']['dir'])}{pips}. {'NON si entra' if e.get('blocked') else 'Entrata'} {dir_word(d)}{price}"
    if up:
        return f"🟢 {P} {dir_word(d)} · 3/3", f"Conferma piena (da {e['from']['n']}/3). {'NON si entra' if e.get('blocked') else 'Entrata'}{price}"
    return f"🔴 {P} esce dal 3/3", f"Ora {e['to']['n']}/3. Uscita {dir_word(d)}{pips}"


def notify_push(events, extra=None):
    """Manda le notifiche ai telefoni iscritti (elenco sul servizio Cloudflare)."""
    worker = os.environ.get("PUSH_WORKER", "").strip().rstrip("/")
    token = os.environ.get("PUSH_TOKEN", "").strip()
    key = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    msgs = [(*push_text(e), e["pair"]) for e in events if is23(e)] + list(extra or [])
    if not (worker and token and key and msgs):
        return 0
    from pywebpush import webpush, WebPushException
    subs = requests.get(f"{worker}/subs", headers={"Authorization": f"Bearer {token}"}, timeout=20).json()
    sent = 0
    for sub in subs:
        for title, body, tag in msgs:
            try:
                webpush(sub, json.dumps({"title": title, "body": body, "tag": tag}),
                        vapid_private_key=key, vapid_claims={"sub": "mailto:noreply@github.com"}, ttl=6 * 3600)
                sent += 1
            except WebPushException as ex:
                if ex.response is not None and ex.response.status_code in (404, 410):   # telefono disiscritto
                    requests.post(f"{worker}/unsubscribe", json={"endpoint": sub["endpoint"]},
                                  headers={"Authorization": f"Bearer {token}"}, timeout=20)
                    break
                print(f"ERR  push: {ex}")
    return sent


def dani_messages(evs):
    """Testi Discord + telefono per entrate/uscite della Strategia Dani."""
    embeds, pushes = [], []
    for ev in evs:
        t = ev["trade"]; P = f"{t['pair'][:3]}/{t['pair'][3:]}"; D = dir_word(t["dir"]); arrow = "▲" if t["dir"] > 0 else "▼"
        if ev["kind"] == "entry":
            title = f"🎯 Strategia Dani · {P} · {arrow} {D} · ENTRATA"
            desc = (f"**Entrata {D}** a **{t['entry']}**\n🛑 Stop **{t['sl']}** (−{t['risk_pips']} pips)\n"
                    f"✅ Target **{t['tp']}** (+{round(t['risk_pips'] * strategy_dani.RR, 1)} pips · 1:{strategy_dani.RR})")
            why = f"• Macro {D} (valuta forte contro debole) e retail dalla parte opposta\n• Anomalia di volatilità: 1 ATR(50 D1) = {t['atr_pips']} pips contro la macro\n• Chiusura H1 oltre il VWAP della settimana precedente\n• RSI(9) H1 = {t['rsi']}"
            embeds.append({"title": title, "description": desc, "color": 0x8B93FF, "fields": [{"name": "Perché", "value": why}],
                           "footer": {"text": "Strategia Dani · simulazione, non è un consiglio finanziario"}, "timestamp": now_iso()})
            pushes.append((f"🎯 Dani · {P} {D}", f"Entrata {t['entry']} · SL {t['sl']} · TP {t['tp']}", "dani-" + t["pair"]))
        else:
            win = t["pips"] >= 0
            title = f"{'✅' if win else '🛑'} Strategia Dani · {P} · {'TARGET' if t['why'] == 'target' else 'STOP'} · {fmt_pips(t['pips'])} pips"
            embeds.append({"title": title, "description": f"{D} da {t['entry']} a {t['exit']}\nNetti: lordo {fmt_pips(t['gross'])} · spread −{t['spread']} · swap {fmt_pips(t['swap'])}", "color": 0x34D399 if win else 0xFB7185,
                           "footer": {"text": "Strategia Dani · simulazione"}, "timestamp": now_iso()})
            pushes.append((f"{'✅' if win else '🛑'} Dani · {P} {fmt_pips(t['pips'])} pips", f"{'Target' if t['why'] == 'target' else 'Stop'} preso: {t['entry']} → {t['exit']}", "dani-" + t["pair"]))
    return embeds, pushes


def send_discord_embeds(embeds):
    url = os.environ.get("DISCORD_WEBHOOK", "").strip()
    if not url or not embeds:
        return 0
    for i in range(0, len(embeds), 10):
        requests.post(url, json={"username": "Sentiment & COT", "embeds": embeds[i:i + 10]}, timeout=20).raise_for_status()
    return len(embeds)


def mt5_trade(events):
    """Apre/chiude operazioni sul conto MT5 tramite MetaApi (solo se configurato).
    Secret: METAAPI_TOKEN, METAAPI_ACCOUNT. Variabili: MT5_LOT (0.01), MT5_SUFFIX (''), METAAPI_REGION (new-york)."""
    token = os.environ.get("METAAPI_TOKEN", "").strip()
    acc = os.environ.get("METAAPI_ACCOUNT", "").strip()
    todo = [e for e in events if is23(e)]
    if not (token and acc and todo):
        return 0
    region = os.environ.get("METAAPI_REGION", "").strip() or "new-york"
    lot = float(os.environ.get("MT5_LOT", "").strip() or 0.01)
    suffix = os.environ.get("MT5_SUFFIX", "").strip()
    url = f"https://mt-client-api-v1.{region}.agiliumtrade.ai/users/current/accounts/{acc}/trade"
    def send(body):
        r = requests.post(url, json=body, headers={"auth-token": token}, timeout=60)
        res = r.json() if r.content else {}
        ok = r.ok and res.get("stringCode") in ("TRADE_RETCODE_DONE", "TRADE_RETCODE_PLACED", "TRADE_RETCODE_NO_CHANGES", None)
        print(f"{'ok  ' if ok else 'ERR '} MT5 {body['actionType']} {body['symbol']}: {r.status_code} {res.get('stringCode') or res.get('message', '')}")
        return ok
    n = 0
    for e in todo:
        sym = e["pair"] + suffix
        if is_full(e["from"]):                                  # esce dal 3/3 (o gira): chiude
            n += send({"actionType": "POSITIONS_CLOSE_SYMBOL", "symbol": sym})
        if is_full(e["to"]) and not e.get("blocked"):           # entra nel 3/3: apre nella direzione
            n += send({"actionType": "ORDER_TYPE_BUY" if e["to"]["dir"] > 0 else "ORDER_TYPE_SELL",
                       "symbol": sym, "volume": lot, "comment": "Sentiment COT 3/3"})
    return n


# ---------------------------------------------------------------------------

def write_lines(name, rows):
    path = os.path.join(DATA_DIR, name)
    with open(path + ".tmp", "w", encoding="ascii", newline="\n") as f:
        f.write("\n".join(rows) + "\n")
    os.replace(path + ".tmp", path)


def save_ea_signals_33(data, state):
    """File per l'EA 3/3 di MT5: le operazioni simulate aperte, con direzione e ora di entrata (UTC)."""
    epoch = lambda s: int(datetime.fromisoformat(s).timestamp())
    rows = [f"{p}={t['dir']},{epoch(t['entryAt'])}" for p, t in sorted(((state.get("trades") or {}).get("open") or {}).items())]
    write_lines("ea_signals_33.txt", ["version=33-1", f"updated={epoch(data['sentiment']['generated_at'])}"] + rows + ["end=1"])


def save_ea_signals(data, pairs):
    """File per l'EA di MT5: coppie e direzione della Strategia Dani (tutto il resto lo calcola MT5).
    "updated" è l'ora vera dei retail: se la fonte si ferma, l'EA vede dati vecchi e non apre."""
    ts = lambda k: datetime.fromisoformat(data[k]["generated_at"]).timestamp()
    if datetime.now(timezone.utc).timestamp() - ts("macro") > 86400:
        pairs = {}                                              # macro ferma da più di un giorno
    rows = ["version=1", f"updated={int(ts('sentiment'))}"] + [f"{p}={d}" for p, d in sorted(pairs.items())] + ["end=1"]
    write_lines("ea_signals.txt", rows)


def main():
    if "--test-push" in sys.argv:   # solo una notifica di prova ai telefoni
        fake = {"pair": "EURUSD", "from": {"dir": 1, "n": 2, "ag": 0}, "to": {"dir": 1, "n": 3, "ag": 0}, "keys": [], "at": None}
        globals()["push_text"] = lambda e: ("✅ Notifiche attive", "Prova riuscita: qui arriveranno gli ingressi e le uscite dal 3/3.")
        print(f"notifiche di prova: {notify_push([fake])}")
        return
    os.makedirs(DATA_DIR, exist_ok=True)
    errors = {}
    # stesso ordine dell'app; una fonte che fallisce non ferma le altre
    for name, fetch in (("prezzi", price_fetcher.run), ("sentiment", fxssi_client.write_sentiment),
                        ("COT", cot_fetcher.run), ("macro", macro_fetcher.run)):
        try:
            fetch(DATA_PATH)
            print(f"ok   {name}")
        except Exception as e:  # noqa: BLE001
            errors[name] = str(e)[:300]
            print(f"ERR  {name}: {e}")

    data = load_json(DATA_PATH, {})
    state = load_json(STATE_PATH, {})
    first_run = not state.get("signals")
    costs.migrate(state, cost_table(data))
    events = update_signals(state, data)
    state["updated_at"] = now_iso()
    state["source_errors"] = errors
    try:
        save_ea_signals_33(data, state)
    except Exception as e:  # noqa: BLE001
        print(f"ERR  segnali 3/3 per MT5: {e}")
    try:
        dani_filter = strategy_dani.filters({c: cur_score(data, c) for c in macro_fetcher.CURRENCIES}, (data.get("sentiment") or {}).get("pairs") or {})
        # vicino a una decisione sui tassi, o se la valuta da comprare ha avuto un esito dovish, niente entrate nuove (sito e bot MT5); le aperte restano a stop e target
        dani_filter = {p: d for p, d in dani_filter.items() if not rate_blackout(data, p) and not adverse_outcome(data, p, d)}
        # e niente entrate se i punti contro battono quelli a favore (bootcamp giorno 13)
        dani_filter = {p: d for p, d in dani_filter.items() if (lambda x: x[1] <= x[0])(bias_points(data, p, d))}
        save_ea_signals(data, dani_filter)
        dani_events = strategy_dani.run(state, dani_filter, now_iso(), cost_table(data))
        print(f"Strategia Dani: {len(dani_events)} eventi · aperte {list(state['dani']['open'])}")
    except Exception as e:  # noqa: BLE001
        dani_events = []
        print(f"ERR  Strategia Dani: {e}")
    save_json(STATE_PATH, state)
    print(f"eventi nuovi: {len(events)} (di cui 2/3<->3/3: {sum(1 for e in events if is23(e))})")

    if "--no-discord" not in sys.argv and not first_run:
        try:
            print(f"messaggi Discord: {notify_discord(events)}")
        except Exception as e:  # noqa: BLE001
            print(f"ERR  Discord: {e}")
        try:
            d_embeds, d_push = dani_messages(dani_events)
            try:
                print(f"messaggi Discord Strategia Dani: {send_discord_embeds(d_embeds)}")
            except Exception as e:  # noqa: BLE001
                print(f"ERR  Discord Dani: {e}")
            if NEWS_MSGS:
                try:
                    print(f"messaggi Discord tassi: {send_discord_embeds([{'title': t, 'description': b, 'color': 0xF5B942, 'timestamp': now_iso()} for t, b, _ in NEWS_MSGS])}")
                except Exception as e:  # noqa: BLE001
                    print(f"ERR  Discord tassi: {e}")
            print(f"notifiche telefono: {notify_push(events, list(d_push) + NEWS_MSGS)}")
        except Exception as e:  # noqa: BLE001
            print(f"ERR  notifiche telefono: {e}")
        try:
            print(f"ordini MT5: {mt5_trade(events)}")
        except Exception as e:  # noqa: BLE001
            print(f"ERR  MT5: {e}")


if __name__ == "__main__":
    main()
