#!/usr/bin/env python3
"""
cot_fetcher.py
==============
Scarica il COT Report (CFTC) - posizionamento netto dei non-commercial
(speculatori) per le valute major - via l'API pubblica Socrata di
publicreporting.cftc.gov, e scrive il risultato in formato JSON.

Il sentiment retail NON viene gestito qui: dashboard.html lo legge
direttamente dal widget myfxbook embeddato nella pagina (lato browser,
nessuna credenziale, nessuna chiamata di rete aggiuntiva).

Uso standalone:
    pip install requests
    python cot_fetcher.py [percorso_output.json]
"""

import json
import time
from datetime import datetime, timezone
from itertools import combinations

import requests

MAJOR_CURRENCIES = ["EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "JPY"]

# Codici contratto CFTC (Legacy report, futures only) per le valute major.
CFTC_CODES = {
    "EUR": "099741",  # Euro FX
    "GBP": "096742",  # British Pound
    "JPY": "097741",  # Japanese Yen
    "CHF": "092741",  # Swiss Franc
    "CAD": "090741",  # Canadian Dollar
    "AUD": "232741",  # Australian Dollar
    "NZD": "112741",  # New Zealand Dollar
    "USD": "098662",  # USD Index (ICE)
}

# Strumenti extra (non valute): stesso identico calcolo del COT Index, ma
# come singolo strumento invece che come differenza base/quote fra due
# valute (non ha senso "quotarli" contro qualcos'altro).
EXTRA_INSTRUMENT_CODES = {
    "XAUUSD": "088691",  # Gold - Commodity Exchange Inc.
    "SP500": "13874+",   # S&P 500 Consolidated - CME
    "NASDAQ": "20974+",  # Nasdaq-100 Consolidated - CME
}

CFTC_SOCRATA_URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
COT_LOOKBACK_WEEKS = 156  # ~3 anni, per calcolare il COT Index (min/max range)


def fetch_cot_history(cftc_code, weeks=COT_LOOKBACK_WEEKS):
    params = {
        "$where": f"cftc_contract_market_code='{cftc_code}'",
        "$select": "report_date_as_yyyy_mm_dd,noncomm_positions_long_all,noncomm_positions_short_all",
        "$order": "report_date_as_yyyy_mm_dd DESC",
        "$limit": str(weeks),
    }
    r = requests.get(CFTC_SOCRATA_URL, params=params, timeout=30)
    r.raise_for_status()
    rows = r.json()
    rows.reverse()
    history = []
    for row in rows:
        try:
            long_pos = float(row["noncomm_positions_long_all"])
            short_pos = float(row["noncomm_positions_short_all"])
            history.append({
                "date": row["report_date_as_yyyy_mm_dd"][:10],
                "net": long_pos - short_pos,
            })
        except (KeyError, ValueError):
            continue
    return history


def compute_cot_index(history):
    if not history:
        return []
    nets = [h["net"] for h in history]
    lo, hi = min(nets), max(nets)
    span = (hi - lo) or 1
    out = []
    for h in history:
        idx = (h["net"] - lo) / span * 100
        out.append({"date": h["date"], "net": h["net"], "index": round(idx, 1)})
    return out


def fetch_cot_block():
    cot = {}
    for currency, code in CFTC_CODES.items():
        try:
            history = fetch_cot_history(code)
            cot[currency] = compute_cot_index(history)
        except requests.RequestException:
            cot[currency] = []
        time.sleep(0.3)
    return cot


def fetch_instrument_block():
    """Come fetch_cot_block(), ma per strumenti singoli (oro, indici):
    ogni serie è già un COT Index 0-100 pronto per il grafico (stesso
    formato {date, bias} usato per i pair valutari, per riusare lo stesso
    codice di rendering nella dashboard)."""
    instruments = {}
    for name, code in EXTRA_INSTRUMENT_CODES.items():
        try:
            history = fetch_cot_history(code)
            idx_series = compute_cot_index(history)
            instruments[name] = [{"date": h["date"], "bias": h["index"]} for h in idx_series]
        except requests.RequestException:
            instruments[name] = []
        time.sleep(0.3)
    return instruments


def build_pair_cot(cot_by_currency):
    pair_cot = {}
    for base, quote in combinations(MAJOR_CURRENCIES, 2):
        hist_base = cot_by_currency.get(base, [])
        hist_quote = cot_by_currency.get(quote, [])
        if not hist_base or not hist_quote:
            continue
        by_date_quote = {h["date"]: h["index"] for h in hist_quote}
        series = []
        for hb in hist_base:
            if hb["date"] in by_date_quote:
                diff = hb["index"] - by_date_quote[hb["date"]]
                bias = round((diff + 100) / 2, 1)
                series.append({"date": hb["date"], "bias": bias})
        pair_cot[f"{base}{quote}"] = series
    return pair_cot


def run(output_path):
    """Scarica i dati COT dalla CFTC e aggiorna output_path in formato JSON,
    preservando l'eventuale blocco "sentiment" già presente nel file
    (scritto da myfxbook_client.py). Ritorna il blocco COT scritto."""
    import json
    import os

    data = {}
    if os.path.exists(output_path):
        try:
            with open(output_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            data = {}
    old = data.get("cot") or {}

    # CFTC che non risponde: resta l'ultimo COT buono (è settimanale), mai una serie vuota
    keep = lambda new, k: {c: v or (old.get(k) or {}).get(c) or [] for c, v in new.items()}  # noqa: E731
    cot_by_currency = keep(fetch_cot_block(), "by_currency")
    pair_cot = build_pair_cot(cot_by_currency)
    instrument_cot = keep(fetch_instrument_block(), "by_instrument")

    cot_block = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "by_currency": cot_by_currency,
        "by_pair": pair_cot,
        "by_instrument": instrument_cot,
    }

    data["cot"] = cot_block

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    return cot_block


if __name__ == "__main__":
    import sys
    out_path = sys.argv[1] if len(sys.argv) > 1 else "web/sentiment_data.json"
    print(f"Scarico il COT report CFTC e scrivo {out_path} ...")
    run(out_path)
    print("Fatto.")
