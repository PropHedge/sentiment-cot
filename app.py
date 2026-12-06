#!/usr/bin/env python3
"""
app.py
======
App desktop per la Sentiment & COT Dashboard.

Cosa fa all'avvio:
  1. Copia dashboard.html (sempre la versione più recente inclusa nel
     pacchetto) e, se non esiste già, sentiment_data.json, in una cartella
     dati persistente accanto ai dati utente di Windows.
  2. Avvia un piccolo server HTTP locale su quella cartella (serve per far
     funzionare fetch('sentiment_data.json') dentro la pagina).
  3. Apre una finestra nativa (pywebview) puntata su quel server.

Fonti dati (nessuna richiede login):
  - Sentiment: FXSSI (fxssi_client.py), pagina pubblica multi-broker.
  - COT: CFTC (cot_fetcher.py), API pubblica.

I due pulsanti "⟳ Aggiorna dati Sentiment" / "⟳ Aggiorna dati COT" nella
dashboard chiamano rispettivamente Api.refresh_sentiment() e
Api.refresh_cot(), che scrivono nello stesso sentiment_data.json senza
sovrascriversi a vicenda.
"""

import http.server
import json
import os
import shutil
import socketserver
import sys
import threading
import time

import requests
import webview

import cot_fetcher
import fxssi_client
import macro_fetcher
import price_fetcher

APP_NAME = "SentimentCOTDashboard"
PORT = 8743
# i tre fetcher scrivono lo stesso sentiment_data.json: uno alla volta
WRITE_LOCK = threading.Lock()
REFRESH_EVERY = 60 * 60  # secondi tra un controllo automatico e l'altro


def resource_path(relative_path):
    """Percorso di una risorsa inclusa nel pacchetto: funziona sia in
    esecuzione normale (python app.py) sia da eseguibile PyInstaller."""
    base_path = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


def app_data_dir():
    """Cartella scrivibile e persistente tra un avvio e l'altro (sopravvive
    anche se l'eseguibile viene rigenerato/aggiornato)."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


class Api:
    """Esposta al Javascript della pagina come window.pywebview.api"""

    def __init__(self, json_path):
        self.json_path = json_path
        # attributi con "_" non vengono esposti al Javascript da pywebview
        self._window = None
        self._maximized = False

    # --- controlli finestra (la barra di Windows è nascosta: frameless) ---
    def win_minimize(self):
        if self._window:
            self._window.minimize()

    def win_toggle_maximize(self):
        if not self._window:
            return False
        if self._maximized:
            self._window.restore()
        else:
            self._window.maximize()
        self._maximized = not self._maximized
        return self._maximized

    def win_close(self):
        if self._window:
            self._window.destroy()

    def notify_discord(self, url, payload):
        """Messaggio su un canale Discord tramite webhook (solo URL discord.com)."""
        try:
            if not str(url).startswith(("https://discord.com/api/webhooks/",
                                        "https://discordapp.com/api/webhooks/")):
                return {"ok": False, "error": "URL webhook Discord non valido"}
            payload = dict(payload or {})
            payload.setdefault("username", "Sentiment & COT")
            r = requests.post(url, json=payload, timeout=15)
            if r.status_code >= 300:
                return {"ok": False, "error": f"Discord ha risposto {r.status_code}"}
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def refresh_macro(self):
        try:
            with WRITE_LOCK:
                macro_fetcher.run(self.json_path)
                _prices(self.json_path)
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def refresh_cot(self):
        try:
            with WRITE_LOCK:
                cot_fetcher.run(self.json_path)
                _prices(self.json_path)
            return {"ok": True}
        except Exception as e:  # noqa: BLE001 - vogliamo mostrare l'errore in UI
            return {"ok": False, "error": str(e)}

    # --- Schede valute + tesi (metodo del libro): salvate su file perché
    # il localStorage di pywebview non sopravvive alla chiusura dell'app ---
    def _macro_path(self):
        return os.path.join(os.path.dirname(self.json_path), "macro_journal.json")

    def load_macro(self):
        try:
            with open(self._macro_path(), "r", encoding="utf-8") as f:
                return {"ok": True, "data": json.load(f)}
        except FileNotFoundError:
            return {"ok": True, "data": {}}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def save_macro(self, data):
        try:
            tmp = self._macro_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._macro_path())
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def refresh_sentiment(self):
        try:
            with WRITE_LOCK:
                fxssi_client.write_sentiment(self.json_path)
                _prices(self.json_path)
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):  # silenzia il log su console
        pass


class ReusableTCPServer(socketserver.TCPServer):
    # evita il "solo un utilizzo consentito per ogni indirizzo di socket"
    # quando una precedente istanza dell'app ha lasciato la porta in stato
    # TIME_WAIT (capita spesso in sviluppo, chiudendo/riaprendo l'app)
    allow_reuse_address = True


def start_local_server(directory, preferred_port):
    """Prova la porta preferita, poi alcune successive; se sono tutte
    occupate lascia scegliere una porta libera al sistema operativo.
    Ritorna (httpd, porta_effettiva)."""

    def handler(*args, **kwargs):
        QuietHandler(*args, directory=directory, **kwargs)

    httpd = None
    for port in [preferred_port, *range(preferred_port + 1, preferred_port + 21)]:
        try:
            httpd = ReusableTCPServer(("127.0.0.1", port), handler)
            break
        except OSError:
            continue

    if httpd is None:
        # tutte le porte del range erano occupate: 0 = "scegline una libera tu"
        httpd = ReusableTCPServer(("127.0.0.1", 0), handler)

    actual_port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, actual_port


def auto_refresh_cot_on_start(window, json_path):
    # thread "daemon": chiudendo la finestra l'app esce anche se sta aspettando l'ora
    threading.Thread(target=_refresh_loop, args=(window, json_path), daemon=True).start()


def _refresh_loop(window, json_path):
    """Ad ogni apertura aggiorna tutto in background (sentiment, COT,
    macro) senza bloccare la finestra, che si apre subito con i dati in
    cache; dopo ogni fonte dice alla pagina di ricaricare. Lo storico delle
    conferme in dashboard cambia solo se i dati scaricati sono davvero
    nuovi, non per il semplice fatto di aver aggiornato."""
    steps = (("prezzi", price_fetcher.run),
             ("sentiment", fxssi_client.write_sentiment),
             ("COT", cot_fetcher.run),
             ("macro", macro_fetcher.run))
    while True:
        for name, fetch in steps:
            _js(window, f"window.setBootStatus && setBootStatus('Aggiornamento {name}…')")
            try:
                with WRITE_LOCK:
                    fetch(json_path)
            except Exception:
                pass  # niente internet o fonte irraggiungibile: l'app resta usabile coi dati che aveva
            _js(window, "if (window.loadDashboardData) { loadDashboardData(); }")
        _js(window, "window.setBootStatus && setBootStatus(null)")
        _js(window, f"window.setNextRefresh && setNextRefresh({REFRESH_EVERY})")
        # poi ricontrolla tutto ogni ora: le conferme cambiano solo se i dati sono nuovi
        time.sleep(REFRESH_EVERY)


def _prices(json_path):
    """Prezzi aggiornati insieme a ogni fonte: le operazioni simulate
    entrano/escono al prezzo del momento in cui cambia la conferma."""
    try:
        price_fetcher.run(json_path)
    except Exception:  # noqa: BLE001
        pass


def _js(window, code):
    try:
        window.evaluate_js(code)
    except Exception:
        pass


def main():
    data_dir = app_data_dir()

    # dashboard.html si aggiorna sempre alla versione impacchettata nell'exe
    shutil.copy(
        resource_path(os.path.join("web", "dashboard.html")),
        os.path.join(data_dir, "dashboard.html"),
    )

    json_path = os.path.join(data_dir, "sentiment_data.json")
    if not os.path.exists(json_path):
        bundled_json = resource_path(os.path.join("web", "sentiment_data.json"))
        if os.path.exists(bundled_json):
            shutil.copy(bundled_json, json_path)

    _httpd, actual_port = start_local_server(data_dir, PORT)

    api = Api(json_path)
    window = webview.create_window(
        "Sentiment & COT Dashboard",
        f"http://127.0.0.1:{actual_port}/dashboard.html",
        js_api=api,
        width=1280,
        height=860,
        min_size=(900, 600),
        background_color="#0a0e1c",
        frameless=True,     # niente barra di Windows: la disegna la pagina
        easy_drag=False,    # si trascina solo dalla barra in alto (.pywebview-drag-region)
    )
    api._window = window
    webview.start(auto_refresh_cot_on_start, (window, json_path))


if __name__ == "__main__":
    main()
