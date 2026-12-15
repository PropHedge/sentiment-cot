#!/usr/bin/env python3
"""
bank_reports.py
===============
Legge i comunicati di politica monetaria dai siti ufficiali e ne estrae, con
regole sul testo (nessuna IA), i 4 punti del metodo: decisione e voto, diagnosi,
previsioni (prima -> ora), condizioni future. Stima anche il tono hawkish/dovish
confrontandolo con il comunicato precedente.

RBA e RBNZ non permettono la lettura automatica: per loro resta solo il link.
"""
import html
import io
import re
from datetime import datetime, timedelta, timezone

import requests

HEADERS = {"User-Agent": "Mozilla/5.0"}
RECHECK_MIN = 55
VERSION = 1
LINKS = {
    "USD": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
    "EUR": "https://www.ecb.europa.eu/press/govcdec/mopo/html/index.en.html",
    "GBP": "https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/monetary-policy-summary-and-minutes",
    "JPY": "https://www.boj.or.jp/en/mopo/mpmdeci/index.htm",
    "CAD": "https://www.bankofcanada.ca/core-functions/monetary-policy/key-interest-rate/",
    "AUD": "https://www.rba.gov.au/monetary-policy/int-rate-decisions/",
    "NZD": "https://www.rbnz.govt.nz/monetary-policy/monetary-policy-decisions",
    "CHF": "https://www.snb.ch/en/the-snb/mandates-goals/monetary-policy/decisions",
}


def _get(u):
    r = requests.get(u, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r


def _html(u):
    return _get(u).content.decode("utf-8", "replace")


def to_text(t):
    t = re.sub(r"<(script|style)\b.*?</\1>", " ", t, flags=re.S | re.I)
    t = re.sub(r"</(p|li|h\d|div|tr)>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\xa0\r]+", " ", t))


def cut(t, start, end):
    """Solo il corpo del comunicato. Se la pagina cambia formato: errore, non testo a caso."""
    m = re.search(start, t)
    if not m:
        raise ValueError("formato del comunicato non riconosciuto")
    t = t[m.start():]
    e = re.search(end, t)
    return t[:e.start()] if e else t[:6000]


def feed(u):
    out = []
    for x in re.findall(r"<item\b.*?</item>", _html(u), re.S):
        g = lambda k: html.unescape((re.findall(rf"<{k}[^>]*>(.*?)</{k}>", x, re.S) or [""])[0].replace("<![CDATA[", "").replace("]]>", "")).strip()  # noqa: B023,E731
        out.append({"title": g("title"), "url": g("link"), "desc": to_text(g("description"))})
    return out


# ---------------------------------------------------------------- documenti: [(data, url), (data, url)] e testo
def docs_usd():
    it = [x for x in feed("https://www.federalreserve.gov/feeds/press_monetary.xml") if "FOMC statement" in x["title"]]
    return [(datetime.strptime(re.search(r"(\d{8})", x["url"]).group(1), "%Y%m%d").date().isoformat(), x["url"]) for x in it[:2]]


def docs_eur():
    y, links = datetime.now().year, []
    for yy in (y, y - 1):
        try:
            links += re.findall(r"/press/pr/date/\d+/html/ecb\.mp\d{6}~\w+\.en\.html", _html(f"https://www.ecb.europa.eu/press/govcdec/mopo/{yy}/html/index_include.en.html"))
        except requests.HTTPError:
            pass
    return [(datetime.strptime(re.search(r"mp(\d{6})", u).group(1), "%y%m%d").date().isoformat(), "https://www.ecb.europa.eu" + u)
            for u in list(dict.fromkeys(links))[:6]]


def docs_gbp():
    it = [x for x in feed("https://www.bankofengland.co.uk/rss/news") if "Monetary Policy Summary" in x["title"]]
    return [(None, x["url"]) for x in it[:2]]


def docs_chf():
    it = [x for x in feed("https://www.snb.ch/public/en/rss/mopo") if re.search(r"assessment of \d", x["title"])]
    return [(x["title"][:10], x["url"]) for x in it[:2]]


def docs_jpy():
    y, out = datetime.now().year, []
    for yy in (y, y - 1):
        try:
            t = _html(f"https://www.boj.or.jp/en/mopo/mpmdeci/mpr_{yy}/index.htm")
        except requests.HTTPError:
            continue
        for u, a in re.findall(r'<a[^>]+href="([^"]+/k(?:\d{6})\w\.(?:pdf|htm))"[^>]*>(.*?)</a>', t, re.S):
            if re.search(r"Statement on Monetary Policy|Change in the Guideline", to_text(a)):
                out.append((datetime.strptime(re.search(r"k(\d{6})", u).group(1), "%y%m%d").date().isoformat(), "https://www.boj.or.jp" + u))
    first = {}
    for d, u in out:                                 # 'a' è il comunicato, 'b'/'c' sono allegati
        if d not in first or u < first[d]:
            first[d] = u
    return sorted(first.items(), reverse=True)[:2]


DOCS = {"USD": docs_usd, "EUR": docs_eur, "GBP": docs_gbp, "CHF": docs_chf, "JPY": docs_jpy}
BODY = {
    "USD": (r"The Federal Open Market Committee approved|Recent indicators|The Committee decided", r"For media inquiries|Implementation Note"),
    "EUR": (r"The Governing Council (?:today )?decided|At today\S+ meeting|The Governing Council(?=[^\n]{60})", r"Related topics|The President of the ECB will comment"),
    "GBP": (r"At its meeting ending on", r"\n ?Minutes of the Monetary Policy Committee"),
    "CHF": (r"The Swiss National Bank (?:is|has|\()|The SNB is", r"\n ?(?:Downloads|Contact|Related|Press relations)|Third-party|[Cc]ookies"),
}


def load(cur, url):
    r = _get(url)
    if url.endswith(".pdf"):
        import pypdf
        t = "\n".join(p.extract_text() or "" for p in pypdf.PdfReader(io.BytesIO(r.content)).pages)
        return re.sub(r"\s+", " ", t)
    t = to_text(r.content.decode("utf-8", "replace"))
    return re.sub(r"\s+", " ", t) if cur == "JPY" else cut(t, *BODY[cur])


def sentences(t):
    t = re.sub(r"\s*\n\s*", "\n", t)
    out = []
    for line in t.split("\n"):
        out += [s.strip() for s in re.split(r"(?<=[a-z%)\]][.!?])\s+(?=[A-Z])|(?<=20\d\d\.)\s+(?=[A-Z])", line)]
    return [s for s in out if 25 < len(s) < 700]


# ---------------------------------------------------------------- 1. decisione e voto
def policy_rate(t):
    m = re.search(r"remain at (?:around )?(\d+(?:\.\d+)?) ?percent", t)
    return float(m.group(1)) if m else None


def decision(t, prev_text=None):
    if "uncollateralized overnight call rate" in t:              # BoJ: si confronta il livello dei due comunicati
        a, b = policy_rate(t), policy_rate(prev_text or "")
        if "Change in the Guideline" not in t[:200]:
            return "pausa"
        return None if a is None or b is None or a == b else "rialzo" if a > b else "taglio"
    s = next((x for x in sentences(t) if re.search(r"decided to|voted|leaving|raising|lowering|(?:raise|lower|cut|increase)s? the", x)), "")[:400]
    if re.search(r"\bunchanged\b|\bmaintain", s, re.I):
        return "pausa"
    m = re.search(r"\b(rais|increas|lower|reduc|cut)", s, re.I)
    return None if not m else "rialzo" if m.group(1).lower() in ("rais", "increas") else "taglio"


def vote(cur, t, act):
    if cur not in ("USD", "GBP", "JPY"):
        return {"text": None, "note": "questa banca non pubblica il voto"}
    m = re.search(r"(?:majority of|by an?|\(an?) (\d+)\s*[-\u2013\u2011]\s*(\d+)", t)
    una = re.search(r"unanim", t[:900])
    if m:
        a, b = int(m.group(1)), int(m.group(2))
    elif una:
        return {"text": "unanime", "note": None, "against": 0}
    else:
        return {"text": None, "note": "voto non trovato nel testo"}
    out = {"text": f"{a}-{b}", "for": a, "against": b, "note": None, "dissent": None}
    if b:
        d = re.search(r"((?:One|Two|Three|Four|\w+) members? (?:voted|preferred)[^.]*(?:\.\d[^.]*)*\.|Voting against.{20,900})", t, re.S)
        seg = d.group(1) if d else ""
        up = re.search(r"prefer\w* to (?:raise|increase)|voted to (?:raise|increase)", seg, re.I)
        dn = re.search(r"prefer\w* to (?:lower|reduce|cut)|voted to (?:lower|reduce|cut)", seg, re.I)
        rate = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*(?:%|percent)", seg)]
        base = re.search(r"(?:to|at)(?: around)? (\d+(?:\.\d+)?)\s*(?:%|percent)", t[:1500])
        if rate and base and rate[-1] != float(base.group(1)):
            out["dissent"] = "tassi più alti" if rate[-1] > float(base.group(1)) else "tassi più bassi"
        elif up and not dn:
            out["dissent"] = "tassi più alti"
        elif dn and not up:
            out["dissent"] = "tassi più bassi"
    return out


# ---------------------------------------------------------------- 2. diagnosi
THEMES = [
    ("Inflazione persistente", r"persisten|second-round|underlying inflation|inflation (?:remains|is|stays) (?:\w+ )?(?:elevated|high|above)|broader inflation"),
    ("Salari", r"\bwages?\b|\bpay\b|labou?r costs?"), ("Servizi", r"\bservices (?:inflation|prices|sector)|\bservices\b"),
    ("Domanda", r"\bdemand\b|\bspending\b|\bconsumption\b"), ("Credito", r"\bcredit\b|financing conditions|financial conditions|\blending\b"),
    ("Immobiliare", r"\bhousing\b|\bmortgage|real estate|property market"),
    ("Disoccupazione", r"unemployment|labou?r market|job gains|\bslack\b|\bemployment\b"), ("Energia", r"\benergy\b|\boil\b|\bgas prices"),
]
NOISE = re.compile(r"ETF|J-REIT|exchange-traded|book value|portfolio|sight deposit|complementary|Transmission Protection|will comment|instruments within|Funds-Supplying|loan rate|foreign exchange market", re.I)


def short(s, n=240):
    s = re.sub(r"\s+", " ", s)
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + "…"


def diagnosis(ss):
    out = []
    for name, rx in THEMES:
        hit = [s for s in ss if re.search(rx, s, re.I)]
        if hit:
            out.append({"theme": name, "n": len(hit), "quote": short(hit[0])})
    return sorted(out, key=lambda x: -x["n"])


# ---------------------------------------------------------------- 3. previsioni
def forecasts_fed(date):
    t = _html(f"https://www.federalreserve.gov/monetarypolicy/fomcprojtabl{date.replace('-', '')}.htm")
    rows = [[re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip() for c in re.findall(r"<t[hd]\b.*?</t[hd]>", tr, re.S)]
            for tr in re.findall(r"<tr\b.*?</tr>", t, re.S)]
    years = next(([c for c in r if re.fullmatch(r"20\d\d", c)] for r in rows if sum(bool(re.fullmatch(r"20\d\d", c)) for c in r) >= 3), [])
    years = list(dict.fromkeys(years))
    names = {"Change in real GDP": "PIL", "Unemployment rate": "Disoccupazione", "PCE inflation": "Inflazione",
             "Core PCE inflation": "Inflazione core", "Federal funds rate": "Tassi"}
    out = []
    for i, r in enumerate(rows[:-1]):
        n = next((v for k, v in names.items() if r and re.fullmatch(re.escape(k) + r"(?: \d)?", r[0])), None)
        nx = rows[i + 1]
        if n and nx and "projection" in nx[0]:
            for j, y in enumerate(years[:2]):
                out.append({"name": n, "year": y, "prev": nx[j + 1], "now": r[j + 1]})
        if len(out) >= 10:
            break
    return out


def forecasts_text(t):
    out, years = {}, r"(-?\d+(?:\.\d+)?)%\s+(?:in|for)\s+(20\d\d)"
    for s in sentences(t):
        if not re.search(r"projection|forecast|foresee|averag|baseline|expects", s, re.I) or re.search(r"assumption", s) and not re.search(years, s):
            continue
        n = "Inflazione core" if re.search(r"excluding energy|core inflation", s) else "PIL" if re.search(r"growth|GDP", s) else "Inflazione" if "inflation" in s else None
        if n:
            for v, y in re.findall(years, s):
                out.setdefault((n, y), v)
    return out


def forecasts_pair(texts):
    """texts: dal più recente. Usa i primi due comunicati che contengono previsioni."""
    found = [(d, f) for d, f in ((d, forecasts_text(t)) for d, t in texts) if f][:2]
    if not found:
        return [], None
    now, prev = found[0][1], found[1][1] if len(found) > 1 else {}
    return [{"name": k[0], "year": k[1], "prev": prev.get(k), "now": v} for k, v in now.items()], found[0][0]


# ---------------------------------------------------------------- 4. condizioni e tono
COND = re.compile(r"data-dependent|meeting-by-meeting|pre-set path|pre-committing|will (?:continue to )?(?:closely )?(?:monitor|assess|adjust|raise|deliver|conduct)|closely monitoring|will not hesitate|will depend|continue to raise|if (?:the )?(?:outlook|inflation|demand|wages|economic)|as necessary|if necessary", re.I)
HAWK = re.compile(r"upside risks?|risks? to the upside|to the upside|second-round|persisten|(?:inflation|prices?|pressures?)[^.;,]{0,60}\b(?:elevated|risen|rise|rising|increased?|above|well above|higher|upward)|\b(?:raise|tighter|tighten\w*|restrictive|further increases?)\b|\b(?:strong|robust|resilien\w+|solid|stronger)\b|will not hesitate|revised up|upward revision", re.I)
DOVE = re.compile(r"downside risks?|to the downside|(?:inflation|prices?|pressures?)[^.;,]{0,60}\b(?:eased?|easing|fall|fallen|decline[sd]?|declining|moderat\w+|lower|subdued|stable)|\b(?:weak\w*|slow\w*|subdued|soften\w*|sluggish)\b|unemployment[^.;,]{0,40}(?:risen|rise|increased)|lower growth|limited evidence|do not show|accommodative|weigh on|revised down|downward revision|\b(?:rate cuts?|lower(?:ing)? (?:interest|policy) rates?)\b", re.I)
DECIS = re.compile(r"\bvoted?\b|today decided|Committee decided|approved the following|leaving the SNB policy rate|following guideline|interest rates on the deposit", re.I)


def tone(ss):
    h = d = 0
    hs, ds = [], []
    for s in ss:
        if DECIS.search(s) and not HAWK.search(re.sub(r"rais\w*|increas\w*", "", s)):
            continue
        a, b = len(set(x.lower() for x in HAWK.findall(s))), len(set(x.lower() for x in DOVE.findall(s)))
        h, d = h + a, d + b
        if a > b: hs.append((a - b, s))
        if b > a: ds.append((b - a, s))
    top = lambda L: short(max(L, key=lambda x: x[0])[1], 200) if L else None  # noqa: E731
    return {"v": round((h - d) / (h + d + 2), 2) if h + d >= 2 else None, "h": h, "d": d, "hawk": top(hs), "dove": top(ds)}


def guidance(ss):
    return [short(s) for s in ss if COND.search(s) and not NOISE.search(s)][:3]


def changed(new, old):
    """Frasi guida presenti solo nel nuovo o solo nel vecchio comunicato."""
    words = lambda s: set(re.findall(r"[a-z]{4,}", s.lower()))  # noqa: E731
    far = lambda s, L: all(len(words(s) & words(o)) / max(1, len(words(s) | words(o))) < 0.6 for o in L)  # noqa: E731
    return {"new": [s for s in new if far(s, old)][:1], "old": [s for s in old if far(s, new)][:1]}


# ---------------------------------------------------------------- una banca
def build(cur, docs):
    texts = []
    for d, u in docs[:2]:
        t = load(cur, u)
        if d is None:
            m = re.search(r"meeting ending on (\d+ \w+ \d{4})", t)
            d = datetime.strptime(m.group(1), "%d %B %Y").date().isoformat()
        texts.append((d, t))
    (date, t), url = texts[0], docs[0][1]
    ss = [[s for s in sentences(x) if not NOISE.search(s)] for _, x in texts]
    act = decision(t, texts[1][1] if len(texts) > 1 else None)
    fc, fdate = [], None
    if cur == "USD":
        for d, _ in docs[:2]:                        # proiezioni solo ogni due riunioni
            try:
                fc, fdate = forecasts_fed(d), d
                break
            except requests.HTTPError:
                continue
    elif cur in ("EUR", "CHF"):
        more = [(d, load(cur, u)) for d, u in docs[2:5]] if cur == "EUR" else []
        fc, fdate = forecasts_pair(texts + more)
    g = [guidance(x) for x in ss]
    tn = [tone(x) for x in ss]
    return {"date": date, "url": url, "decision": act, "vote": vote(cur, t, act), "diagnosis": diagnosis(ss[0]),
            "forecasts": fc, "forecasts_date": fdate, "conditions": g[0], "tone": tn[0],
            "prev": {"date": texts[1][0], "url": docs[1][1], "decision": decision(texts[1][1]), "tone": tn[1]["v"]} if len(tn) > 1 else None,
            "changed": changed(g[0], g[1]) if len(g) > 1 else None}


def update(previous):
    """Ricontrolla i siti al massimo una volta l'ora; rilegge i testi solo se c'è un comunicato nuovo."""
    prev = previous or {}
    now = datetime.now(timezone.utc)
    last = prev.get("checked_at")
    if prev.get("v") == VERSION and last and now - datetime.fromisoformat(last) < timedelta(minutes=RECHECK_MIN):
        return prev
    out = {"v": VERSION, "checked_at": now.isoformat(), "banks": {}, "errors": {}}
    for c, link in LINKS.items():
        old = (prev.get("banks") or {}).get(c) or {}
        row = {"link": link, "status": "link"}
        try:
            if c in DOCS:
                docs = DOCS[c]()
                if not docs:
                    raise ValueError("nessun comunicato trovato")
                if prev.get("v") == VERSION and old.get("status") == "ok" and old.get("url") == docs[0][1]:
                    row = old
                else:
                    row = {"link": link, "status": "ok", **build(c, docs)}
            elif c == "CAD":                          # il sito blocca le pagine, il feed ufficiale dà solo la decisione
                x = next(x for x in feed("https://www.bankofcanada.ca/content_type/press-releases/feed/") if "policy rate" in x["title"])
                row = {"link": link, "status": "breve", "url": x["url"], "date": re.search(r"(\d{4}-\d\d-\d\d)", x["url"]).group(1),
                       "decision": "pausa" if re.search(r"maintains|holds", x["title"]) else "rialzo" if re.search(r"raises|increases", x["title"]) else "taglio"}
        except Exception as e:  # noqa: BLE001
            out["errors"][c] = str(e)[:200]
            if old:
                row = old
        out["banks"][c] = row
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(update(None), indent=1, ensure_ascii=False))
