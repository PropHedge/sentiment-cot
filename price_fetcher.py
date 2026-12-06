#!/usr/bin/env python3
"""
price_fetcher.py
================
Prezzo attuale delle 28 coppie (CNBC, nessun login). Scrive il blocco
"prices" in sentiment_data.json: la dashboard lo usa per aprire e
chiudere le operazioni simulate (3/3 -> entra, sotto 3/3 -> esce).
"""

import json
import os
from datetime import datetime, timezone

import requests

CURRENCIES = ["EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "JPY"]
URL = ("https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?symbols="
       "{}&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json&events=1")


def _symbol(a, b):
    if b == "USD":
        return f"{a}="          # EUR= = EUR/USD
    if a == "USD":
        return f"{b}="          # JPY= = USD/JPY
    return f"{a}{b}="


def fetch_prices():
    pairs = [a + b for i, a in enumerate(CURRENCIES) for b in CURRENCIES[i + 1:]]
    sym_to_pair = {_symbol(p[:3], p[3:]): p for p in pairs}
    r = requests.get(URL.format("%7C".join(sym_to_pair)), headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    out = {}
    for q in r.json()["FormattedQuoteResult"]["FormattedQuote"]:
        pair = sym_to_pair.get(q.get("symbol"))
        try:
            out[pair] = float(str(q["last"]).replace(",", ""))
        except (KeyError, ValueError, TypeError):
            continue
    out.pop(None, None)
    return out


def run(output_path):
    prices = fetch_prices()
    if not prices:
        raise RuntimeError("nessun prezzo ricevuto")
    data = {}
    if os.path.exists(output_path):
        with open(output_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    data["prices"] = {"generated_at": datetime.now(timezone.utc).isoformat(), "pairs": prices}
    tmp = output_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
    os.replace(tmp, output_path)
    return prices


if __name__ == "__main__":
    print(fetch_prices())
