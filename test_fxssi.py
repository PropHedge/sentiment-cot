#!/usr/bin/env python3
"""
test_fxssi.py
=============
Script diagnostico: scarica e stampa il sentiment da FXSSI (prima myfxbook,
poi la media aggregata per le coppie mancanti), per verificare che il
parsing funzioni prima di usarlo dentro l'app. Nessun login richiesto.

Uso:
    py test_fxssi.py
"""

import json

import fxssi_client

print(f"Scarico {fxssi_client.FXSSI_URL_MYFXBOOK} ...")
try:
    html_mfx = fxssi_client.fetch_html(fxssi_client.FXSSI_URL_MYFXBOOK)
    pairs_mfx = fxssi_client.parse_pairs(html_mfx)
    print(f"  -> {len(pairs_mfx)} pair trovati (myfxbook)")
except Exception as e:
    pairs_mfx = {}
    print(f"  -> ERRORE: {e}")

print(f"\nScarico {fxssi_client.FXSSI_URL_ALL} ...")
html_all = fxssi_client.fetch_html(fxssi_client.FXSSI_URL_ALL)
pairs_all = fxssi_client.parse_pairs(html_all)
print(f"  -> {len(pairs_all)} pair trovati (media aggregata)")

result = fxssi_client.fetch_sentiment()
pairs = result["pairs"]

print(f"\nTotale pair combinati: {len(pairs)}")
n_mfx = sum(1 for v in pairs.values() if v.get("source") == "myfxbook")
n_agg = sum(1 for v in pairs.values() if v.get("source") == "aggregate")
print(f"  di cui da myfxbook: {n_mfx}  |  da media aggregata (fallback): {n_agg}\n")

for k, v in pairs.items():
    print(f"  {k}: long={v['long']}%  short={v['short']}%  [{v['source']}]")

if not pairs:
    print("\nNESSUN PAIR TROVATO. La struttura della pagina FXSSI potrebbe")
    print("essere cambiata: serve rivedere parse_pairs() in fxssi_client.py.")
    with open("fxssi_debug_myfxbook.html", "w", encoding="utf-8") as f:
        f.write(html_mfx if 'html_mfx' in dir() else "")
    with open("fxssi_debug_all.html", "w", encoding="utf-8") as f:
        f.write(html_all)
    print("Salvate le pagine grezze in fxssi_debug_myfxbook.html e fxssi_debug_all.html")
    raise SystemExit(1)

print(f"\nSentiment per valuta:")
for k, v in result["currencies"].items():
    print(f"  {k}: long={v['long']}%  short={v['short']}%  (da {v['n_pairs']} pair)")

with open("fxssi_test_output.json", "w", encoding="utf-8") as f:
    json.dump(result, f, ensure_ascii=False, indent=2)
print("\nScritto anche in fxssi_test_output.json")
