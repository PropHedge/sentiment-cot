#!/usr/bin/env python3
"""
fxssi_client.py
================
Scarica il sentiment retail dalla pagina pubblica "Current Ratio" di FXSSI:
https://fxssi.com/tools/current-ratio

Usa PRIMA il filtro myfxbook (?filter=myfxbook, cioè i dati grezzi di
myfxbook letti da FXSSI, senza bisogno di alcun login) e, per le coppie che
myfxbook non copre, va a ripescare il valore dalla media aggregata di tutti
i broker (pagina senza filtro).

Nessun login richiesto in nessuno dei due casi: sono entrambe pagine
pubbliche, basta una richiesta HTTP normale.

Il parsing lavora sul TESTO della pagina (non su classi CSS, che possono
cambiare nel tempo): cerca uno schema "SIMBOLO" seguito a breve distanza da
due percentuali (buy% e sell%). Se FXSSI cambia radicalmente la struttura
della pagina, questo script smette di trovare dati e solleva un errore
chiaro invece di restituire numeri sbagliati.
"""

import re
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup

FXSSI_URL_MYFXBOOK = "https://fxssi.com/tools/current-ratio?filter=myfxbook"
FXSSI_URL_ALL = "https://fxssi.com/tools/current-ratio"

MAJOR_CURRENCIES = ["EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "JPY"]
EXTRA_SYMBOLS = {"XAUUSD", "XAGUSD"}  # oro/argento: utili ma esclusi dalla media per valuta

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
}

SYMBOL_RE = re.compile(r"^[A-Z]{6}$")
PCT_RE = re.compile(r"^(\d{1,3}(?:\.\d+)?)\s*%$")


class FxssiError(Exception):
    """Errore nel recupero o nel parsing dei dati FXSSI."""


def fetch_html(url):
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return r.text


def parse_pairs(html):
    """Estrae {SIMBOLO: {"long": buy%, "short": sell%}} dal testo della
    pagina, cercando "SIMBOLO" seguito entro poche righe da due percentuali."""
    soup = BeautifulSoup(html, "html.parser")
    lines = [ln.strip() for ln in soup.get_text("\n").split("\n") if ln.strip()]

    pairs = {}
    i = 0
    while i < len(lines):
        sym = lines[i]
        is_fx_pair = SYMBOL_RE.match(sym) and sym[:3] in MAJOR_CURRENCIES and sym[3:] in MAJOR_CURRENCIES
        if is_fx_pair or sym in EXTRA_SYMBOLS:
            pct_values = []
            j = i + 1
            while j < len(lines) and j < i + 6 and len(pct_values) < 2:
                m = PCT_RE.match(lines[j])
                if m:
                    pct_values.append(float(m.group(1)))
                j += 1
            if len(pct_values) == 2 and sym not in pairs:
                buy, sell = pct_values
                pairs[sym] = {"long": buy, "short": sell}
                i = j
                continue
        i += 1
    return pairs


def build_currency_sentiment(pair_sentiment):
    scores = {c: [] for c in MAJOR_CURRENCIES}
    for pair, vals in pair_sentiment.items():
        if len(pair) != 6 or pair in EXTRA_SYMBOLS:
            continue
        base, quote = pair[:3], pair[3:]
        if base not in MAJOR_CURRENCIES or quote not in MAJOR_CURRENCIES:
            continue
        scores[base].append(vals["long"])
        scores[quote].append(vals["short"])

    currency_sentiment = {}
    for c, vals in scores.items():
        if vals:
            avg_long = sum(vals) / len(vals)
            currency_sentiment[c] = {
                "long": round(avg_long, 1),
                "short": round(100 - avg_long, 1),
                "n_pairs": len(vals),
            }
    return currency_sentiment


def fetch_sentiment():
    """Prova prima myfxbook (filtro dedicato su FXSSI); per le coppie che
    myfxbook non copre, usa il valore della media di tutti i broker.
    Ogni pair porta con sé "source": "myfxbook" o "source": "aggregate" per
    sapere da dove viene il numero."""
    try:
        html_myfxbook = fetch_html(FXSSI_URL_MYFXBOOK)
        pairs_myfxbook = parse_pairs(html_myfxbook)
    except requests.RequestException:
        pairs_myfxbook = {}

    html_all = fetch_html(FXSSI_URL_ALL)
    pairs_all = parse_pairs(html_all)

    if not pairs_myfxbook and not pairs_all:
        raise FxssiError(
            "Nessun dato trovato nella pagina FXSSI: la struttura della "
            "pagina potrebbe essere cambiata (serve aggiornare fxssi_client.py)."
        )

    pairs = {}
    for sym, vals in pairs_myfxbook.items():
        pairs[sym] = {**vals, "source": "myfxbook"}
    for sym, vals in pairs_all.items():
        if sym not in pairs:
            pairs[sym] = {**vals, "source": "aggregate"}

    currencies = build_currency_sentiment(pairs)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "pairs": pairs,
        "currencies": currencies,
    }


def write_sentiment(output_path):
    """Scarica il sentiment e lo scrive in output_path, preservando
    l'eventuale blocco "cot" già presente (scritto da cot_fetcher.py)."""
    import json
    import os

    sentiment_block = fetch_sentiment()

    data = {}
    if os.path.exists(output_path):
        try:
            with open(output_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            data = {}

    data["sentiment"] = sentiment_block

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    return sentiment_block


if __name__ == "__main__":
    import json
    import sys

    result = fetch_sentiment()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    out = sys.argv[1] if len(sys.argv) > 1 else None
    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"\nScritto anche in {out}")
