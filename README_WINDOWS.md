# Sentiment & COT Dashboard — App Windows

App desktop (finestra nativa via `pywebview`) con due fonti dati, **nessuna
delle due richiede login**:

- **Sentiment retail** (per pair e per valuta): FXSSI (`fxssi.com/tools/current-ratio`),
  pagina pubblica che aggrega più broker/fonti (Oanda, Dukascopy, IG,
  FiboGroup, Instaforex, FXBlue, ForexFactory, myfxbook...).
- **COT Report**: CFTC, pubblico.

## Perché FXSSI e non myfxbook

Avevamo provato prima con l'API ufficiale di myfxbook (login email/password),
ma l'endpoint di login è protetto da Cloudflare Bot Management e si è
dimostrato troppo inaffidabile per un uso automatico (a volte funzionava,
a volte rifiutava le stesse credenziali corrette per ore). FXSSI mostra gli
stessi dati (anzi, aggregati da più fonti insieme, myfxbook incluso) senza
bisogno di autenticarsi, quindi è più semplice e più robusto.

## Come funziona

- Il pulsante **"⟳ Aggiorna dati Sentiment"** scarica la pagina pubblica di
  FXSSI e ne estrae la tabella "Quick Sentiment" (nessuna credenziale,
  nessuna sessione da gestire).
- Il pulsante **"⟳ Aggiorna dati COT"** scarica il COT report dalla CFTC,
  indipendente dal sentiment.
- Se in futuro FXSSI cambia la struttura della pagina, il parsing potrebbe
  smettere di funzionare: in quel caso, esegui `py test_fxssi.py` nella
  cartella del progetto per vedere l'errore ed eventualmente aggiornare la
  funzione `parse_pairs()` in `fxssi_client.py`.

## Struttura del progetto

```
sentiment-cot-app/
├── app.py                  <- punto d'ingresso dell'app desktop (pywebview)
├── fxssi_client.py          <- sentiment da FXSSI (pubblico, nessun login)
├── cot_fetcher.py           <- COT report dalla CFTC (pubblico, nessun login)
├── test_fxssi.py            <- script diagnostico per testare fxssi_client.py da solo
├── requirements.txt
├── build.bat                <- compila tutto in un .exe (con icona)
├── assets/icon.ico           <- icona dell'exe (logo Trading Engine)
├── README_WINDOWS.md
└── web/
    ├── dashboard.html        <- dashboard (3 tab, nessun login)
    └── sentiment_data.json   <- dati COT iniziali di esempio; il blocco "sentiment" si popola al primo "Aggiorna"
```

## 1. Provarla senza compilare (consigliato prima di fare l'exe)

Sul tuo PC Windows, con Python 3.10+ già installato:

```bat
cd sentiment-cot-app
py -m pip install -r requirements.txt
py app.py
```

Premi "⟳ Aggiorna dati Sentiment" per popolare i tab Sentiment, e "⟳
Aggiorna dati COT" per il grafico COT. Nessun login richiesto per nessuno
dei due.

Se vuoi verificare prima solo la parte sentiment, senza aprire l'app:

```bat
py test_fxssi.py
```

> **Nota Windows 10/11**: `pywebview` usa il motore Microsoft Edge
> WebView2, già preinstallato su quasi tutti i Windows aggiornati. Se la
> finestra risultasse vuota/bianca, installa il "WebView2 Runtime" (gratis,
> da microsoft.com) e riprova.

## 2. Compilare l'eseguibile .exe

Sempre sul tuo PC Windows (l'exe va generato su Windows, non si può creare
da qui):

```bat
cd sentiment-cot-app
py -m pip install -r requirements.txt
build.bat
```

Al termine trovi `dist\SentimentCOTDashboard.exe`, con l'icona Trading
Engine, avviabile con doppio click, nessuna installazione richiesta. Puoi
copiarlo su un altro PC Windows senza portarti dietro Python (basta che ci
sia WebView2, vedi sopra).

Il primo avvio dell'exe è un po' più lento (PyInstaller `--onefile` si
scompatta in una cartella temporanea ad ogni esecuzione); se preferisci un
avvio più veloce a costo di avere una cartella con più file invece di un
singolo .exe, modifica `build.bat` sostituendo `--onefile` con `--onedir`.

## 3. Dove vengono salvati i dati

Alla prima esecuzione l'app crea la cartella:

```
%LOCALAPPDATA%\SentimentCOTDashboard\
```

e ci tiene `sentiment_data.json` (dati COT + sentiment) e una copia di
`dashboard.html`, riscritta automaticamente ad ogni avvio con la versione
inclusa nell'exe (così un aggiornamento futuro dell'app si vede subito,
senza perdere i dati già scaricati).

## 4. Storico delle versioni

- **Grafico COT**: periodo selezionabile (*6 mesi* / *1 anno* / *Tutto il
  periodo*), con tooltip al passaggio del mouse che mostra la data esatta
  del report.
- **Icona dell'app**: logo Trading Engine su exe/taskbar.
- **Scrollbar** in stile scuro coerente con la dashboard.
- **Sentiment**: passato dal widget embeddato myfxbook (fragile, dipendeva
  dalla struttura HTML del widget) → API ufficiale myfxbook con login
  (abbandonata per i problemi di Cloudflare) → **FXSSI, pubblico, nessun
  login, multi-broker**.
