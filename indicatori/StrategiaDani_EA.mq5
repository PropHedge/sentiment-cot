//+------------------------------------------------------------------+
//| Strategia Dani EA — MetaTrader 5                                  |
//| Legge da solo dal sito le coppie e la direzione (macro + retail   |
//| contrario). ATR, VWAP, RSI, prezzi e spread sono quelli di MT5.   |
//| In modalità manuale il bias lo scegli tu coppia per coppia.       |
//| Se il sito non risponde o i dati sono vecchi non apre niente;     |
//| le operazioni già aperte restano protette da SL e TP.             |
//| Serve: Strumenti > Opzioni > Expert Advisor > Consenti WebRequest |
//|   https://prophedge.github.io                                     |
//|   https://raw.githubusercontent.com                               |
//| Su ogni candela H1 chiusa controlla le regole della Strategia Dani|
//| e, se ci sono tutte, apre a mercato con SL e TP.                  |
//|                                                                    |
//| SHORT (LONG specchiato):                                           |
//|  - anomalia: dal minimo della settimana il prezzo sale >= 1 ATR    |
//|    (ATR 50, giornaliero, ultimo giorno chiuso)                     |
//|  - la candela H1 chiude SOPRA il VWAP ancorato alla settimana      |
//|    precedente (volume tick)                                        |
//|  - RSI(9) H1 >= 75                                                 |
//|  - SL = 1 ATR + spread, TP = 1,5 x SL                              |
//| Una sola operazione aperta per coppia e una sola entrata per       |
//| coppia a settimana.                                                |
//| Provalo prima su DEMO. Non è un consiglio finanziario.             |
//+------------------------------------------------------------------+
#property copyright "Sentiment & COT"
#property version   "2.00"
#include <Trade\Trade.mqh>

enum ENUM_BIAS { BIAS_OFF = 0, BIAS_LONG = 1, BIAS_SHORT = -1 };
enum ENUM_SIZE { SIZE_LOTS = 0, SIZE_RISK = 1 };

enum ENUM_SOURCE { SRC_SITE = 0, SRC_MANUAL = 1 };

input group "Collegamento al sito"
input ENUM_SOURCE InpSource = SRC_SITE;    // Bias: automatico dal sito o manuale
input string InpUrl1 = "https://prophedge.github.io/sentiment-cot/data/ea_signals.txt"; // Indirizzo dei segnali
input string InpUrl2 = "https://raw.githubusercontent.com/PropHedge/sentiment-cot/main/data/ea_signals.txt"; // Indirizzo di riserva
input int    InpMaxAge = 60;               // Età massima dei dati (minuti)

input group "Sicurezza"
input bool   InpOnlyDemo = true;           // Opera solo su conto demo
input int    InpMaxOpen  = 0;              // Max operazioni aperte insieme (0 = nessun limite)

input group "Bias per coppia (solo in modalità manuale)"
input ENUM_BIAS P_EURUSD = BIAS_OFF; // EUR/USD
input ENUM_BIAS P_GBPUSD = BIAS_OFF; // GBP/USD
input ENUM_BIAS P_AUDUSD = BIAS_OFF; // AUD/USD
input ENUM_BIAS P_NZDUSD = BIAS_OFF; // NZD/USD
input ENUM_BIAS P_USDJPY = BIAS_OFF; // USD/JPY
input ENUM_BIAS P_USDCHF = BIAS_OFF; // USD/CHF
input ENUM_BIAS P_USDCAD = BIAS_OFF; // USD/CAD
input ENUM_BIAS P_EURGBP = BIAS_OFF; // EUR/GBP
input ENUM_BIAS P_EURJPY = BIAS_OFF; // EUR/JPY
input ENUM_BIAS P_EURCHF = BIAS_OFF; // EUR/CHF
input ENUM_BIAS P_EURAUD = BIAS_OFF; // EUR/AUD
input ENUM_BIAS P_EURCAD = BIAS_OFF; // EUR/CAD
input ENUM_BIAS P_EURNZD = BIAS_OFF; // EUR/NZD
input ENUM_BIAS P_GBPJPY = BIAS_OFF; // GBP/JPY
input ENUM_BIAS P_GBPCHF = BIAS_OFF; // GBP/CHF
input ENUM_BIAS P_GBPAUD = BIAS_OFF; // GBP/AUD
input ENUM_BIAS P_GBPCAD = BIAS_OFF; // GBP/CAD
input ENUM_BIAS P_GBPNZD = BIAS_OFF; // GBP/NZD
input ENUM_BIAS P_AUDJPY = BIAS_OFF; // AUD/JPY
input ENUM_BIAS P_AUDCHF = BIAS_OFF; // AUD/CHF
input ENUM_BIAS P_AUDCAD = BIAS_OFF; // AUD/CAD
input ENUM_BIAS P_AUDNZD = BIAS_OFF; // AUD/NZD
input ENUM_BIAS P_NZDJPY = BIAS_OFF; // NZD/JPY
input ENUM_BIAS P_NZDCHF = BIAS_OFF; // NZD/CHF
input ENUM_BIAS P_NZDCAD = BIAS_OFF; // NZD/CAD
input ENUM_BIAS P_CADJPY = BIAS_OFF; // CAD/JPY
input ENUM_BIAS P_CADCHF = BIAS_OFF; // CAD/CHF
input ENUM_BIAS P_CHFJPY = BIAS_OFF; // CHF/JPY

input group "Dimensione"
input ENUM_SIZE InpSizeMode = SIZE_LOTS;   // Lotti fissi o % di rischio
input double    InpLots     = 0.01;        // Lotti fissi
input double    InpRiskPct  = 0.5;         // Rischio per operazione (% del saldo)

input group "Regole"
input int       InpAtrLen   = 50;          // ATR giornaliero: periodi
input int       InpRsiLen   = 9;           // RSI H1: periodi
input double    InpRsiShort = 75;          // RSI per SHORT (>=)
input double    InpRsiLong  = 25;          // RSI per LONG (<=)
input double    InpRR       = 1.5;         // Take profit (multiplo dello stop)
input double    InpSpread   = 1.5;         // Pips aggiunti all'ATR nello stop

input group "Broker"
input string    InpSuffix   = "";          // Suffisso dei simboli (es. ".s", "m")
input long      InpMagic    = 30303;       // Magic number
input bool      InpNotify   = true;        // Avviso + notifica telefono MT5

string   PAIRS[] = { "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDJPY", "USDCHF", "USDCAD", "EURGBP", "EURJPY", "EURCHF", "EURAUD", "EURCAD", "EURNZD", "GBPJPY", "GBPCHF", "GBPAUD", "GBPCAD", "GBPNZD", "AUDJPY", "AUDCHF", "AUDCAD", "AUDNZD", "NZDJPY", "NZDCHF", "NZDCAD", "CADJPY", "CADCHF", "CHFJPY" };
int      BIAS[28];
int      hAtr[28], hRsi[28];
datetime lastBar[28];
string   SYM[28];
CTrade   trade;
string   Suffix = "", SyncMsg = "in attesa del primo collegamento";
datetime nextSync = 0, dataTime = 0;       // dataTime: ora UTC dei dati del sito

long   WeekId(datetime t) { return (long)((t + 4 * 86400) / 604800); }
double PipOf(string s) { int d = (int)SymbolInfoInteger(s, SYMBOL_DIGITS); double p = SymbolInfoDouble(s, SYMBOL_POINT); return (d == 3 || d == 5) ? p * 10 : p; }

int OnInit()
{
   int b[] = { P_EURUSD, P_GBPUSD, P_AUDUSD, P_NZDUSD, P_USDJPY, P_USDCHF, P_USDCAD, P_EURGBP, P_EURJPY, P_EURCHF, P_EURAUD, P_EURCAD, P_EURNZD, P_GBPJPY, P_GBPCHF, P_GBPAUD, P_GBPCAD, P_GBPNZD, P_AUDJPY, P_AUDCHF, P_AUDCAD, P_AUDNZD, P_NZDJPY, P_NZDCHF, P_NZDCAD, P_CADJPY, P_CADCHF, P_CHFJPY };
   Suffix = InpSuffix;
   if(Suffix == "" && StringLen(_Symbol) > 6)                // suffisso ricavato dal grafico (es. EURUSD.s)
      for(int i = 0; i < 28; i++) if(StringSubstr(_Symbol, 0, 6) == PAIRS[i]) Suffix = StringSubstr(_Symbol, 6);
   for(int i = 0; i < 28; i++)
   {
      SYM[i] = PAIRS[i] + Suffix; hAtr[i] = hRsi[i] = INVALID_HANDLE; lastBar[i] = 0; BIAS[i] = 0;
      if(InpSource == SRC_MANUAL) SetBias(i, b[i]);
   }
   nextSync = 0; dataTime = 0;
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(30);
   EventSetTimer(20);
   PrintSummary();
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer(); Comment("");
   for(int i = 0; i < 28; i++)
   {
      if(hAtr[i] != INVALID_HANDLE) IndicatorRelease(hAtr[i]);
      if(hRsi[i] != INVALID_HANDLE) IndicatorRelease(hRsi[i]);
   }
}

// imposta la direzione di una coppia e prepara gli indicatori di MT5 la prima volta
void SetBias(int i, int dir)
{
   if(dir != 0 && hAtr[i] == INVALID_HANDLE)
   {
      if(!SymbolSelect(SYM[i], true)) { Print("Simbolo non trovato: ", SYM[i], " (controlla il suffisso)"); dir = 0; }
      else
      {
         hAtr[i] = iATR(SYM[i], PERIOD_D1, InpAtrLen);
         hRsi[i] = iRSI(SYM[i], PERIOD_H1, InpRsiLen, PRICE_CLOSE);
      }
   }
   if(dir != 0 && (hAtr[i] == INVALID_HANDLE || hRsi[i] == INVALID_HANDLE)) { Print("Indicatori non disponibili per ", SYM[i]); dir = 0; }
   if(BIAS[i] != dir)
   {
      lastBar[i] = 0;
      Print("Bias ", SYM[i], ": ", dir > 0 ? "LONG" : dir < 0 ? "SHORT" : "disattivato");
   }
   BIAS[i] = dir;
}

// legge un file segnali; vero solo se completo, valido e recente
bool ReadSite(string url, string &err)
{
   char post[], res[]; string hdr;
   ResetLastError();
   int code = WebRequest("GET", url + "?t=" + IntegerToString((long)TimeGMT()), "", 5000, post, res, hdr);
   if(code == -1)
   {
      int e = GetLastError();
      err = e == 4014 ? "indirizzo non autorizzato: Strumenti > Opzioni > Expert Advisor > Consenti WebRequest" : "sito non raggiungibile (errore " + IntegerToString(e) + ")";
      return false;
   }
   if(code != 200) { err = "il sito risponde " + IntegerToString(code); return false; }
   string rows[]; int n = StringSplit(CharArrayToString(res, 0, WHOLE_ARRAY, CP_UTF8), '\n', rows);
   int  nb[28]; ArrayInitialize(nb, 0);
   long upd = 0; bool v = false, end = false;
   for(int k = 0; k < n; k++)
   {
      string kv[]; StringTrimRight(rows[k]);
      if(StringSplit(rows[k], '=', kv) != 2) continue;
      if(kv[0] == "version") v = kv[1] == "1";
      else if(kv[0] == "updated") upd = StringToInteger(kv[1]);
      else if(kv[0] == "end") end = true;
      else for(int i = 0; i < 28; i++)
         if(PAIRS[i] == kv[0]) nb[i] = kv[1] == "1" ? 1 : kv[1] == "-1" ? -1 : 0;
   }
   if(!v || !end || upd <= 0) { err = "file segnali non valido"; return false; }
   long age = ((long)TimeGMT() - upd) / 60;
   if(age > InpMaxAge || age < -10) { err = "dati del sito vecchi di " + IntegerToString(age) + " minuti (o orologio del PC sbagliato)"; return false; }
   dataTime = (datetime)upd;
   for(int i = 0; i < 28; i++) SetBias(i, nb[i]);
   return true;
}

void Sync()
{
   string e1 = "", e2 = "";
   if(ReadSite(InpUrl1, e1) || ReadSite(InpUrl2, e2)) { SyncMsg = "collegato"; nextSync = TimeLocal() + 300; return; }
   nextSync = TimeLocal() + 60;
   string m = "ERRORE: " + e1 + (e2 != e1 ? " / riserva: " + e2 : "");
   if(m != SyncMsg) Print(m);
   SyncMsg = m;
}

bool DataFresh() { return InpSource == SRC_MANUAL || (dataTime > 0 && (long)TimeGMT() - (long)dataTime <= InpMaxAge * 60); }
bool AccountOk() { return !InpOnlyDemo || AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO; }

void PrintSummary()
{
   string s = "Strategia Dani EA 2.0 — " + (InpSource == SRC_SITE ? "automatico dal sito" : "manuale") + "\n";
   if(InpSource == SRC_SITE)
   {
      s += "Sito: " + SyncMsg + "\n";
      if(dataTime > 0) s += "Dati di " + IntegerToString(((long)TimeGMT() - (long)dataTime) / 60) + " minuti fa\n";
   }
   if(!AccountOk()) s += "FERMO: il conto non è demo (InpOnlyDemo)\n";
   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) || !MQLInfoInteger(MQL_TRADE_ALLOWED)) s += "FERMO: attiva Algo Trading\n";
   if(!DataFresh()) s += "FERMO: nessun dato recente, non apro operazioni\n";
   s += "Coppie attive:\n";
   int n = 0;
   for(int i = 0; i < 28; i++) if(BIAS[i] != 0) { s += "  " + SYM[i] + "  " + (BIAS[i] > 0 ? "LONG" : "SHORT") + "\n"; n++; }
   if(n == 0) s += "  nessuna\n";
   Comment(s);
}

void OnTimer()
{
   if(InpSource == SRC_SITE && TimeLocal() >= nextSync) Sync();
   PrintSummary();
   if(!DataFresh() || !AccountOk() || !TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) || !MQLInfoInteger(MQL_TRADE_ALLOWED)) return;
   for(int i = 0; i < 28; i++) if(BIAS[i] != 0) Check(i);
}
void OnTick()  {}

int OpenCount()
{
   int n = 0;
   for(int k = PositionsTotal() - 1; k >= 0; k--)
      if(PositionGetSymbol(k) != "" && PositionGetInteger(POSITION_MAGIC) == InpMagic) n++;
   return n;
}

bool HasPosition(string s)
{
   for(int k = PositionsTotal() - 1; k >= 0; k--)
      if(PositionGetSymbol(k) == s && PositionGetInteger(POSITION_MAGIC) == InpMagic) return true;
   return false;
}

// già entrata su questa coppia nella settimana?
bool EnteredThisWeek(string s, datetime weekStart)
{
   if(!HistorySelect(weekStart, TimeCurrent() + 60)) return true;   // nel dubbio non entra
   for(int k = HistoryDealsTotal() - 1; k >= 0; k--)
   {
      ulong t = HistoryDealGetTicket(k);
      if(HistoryDealGetString(t, DEAL_SYMBOL) != s || HistoryDealGetInteger(t, DEAL_MAGIC) != InpMagic) continue;
      if(HistoryDealGetInteger(t, DEAL_ENTRY) == DEAL_ENTRY_IN) return true;
   }
   return false;
}

double LotsFor(string s, double slDist)
{
   double lots = InpLots;
   if(InpSizeMode == SIZE_RISK)
   {
      double tv = SymbolInfoDouble(s, SYMBOL_TRADE_TICK_VALUE), ts = SymbolInfoDouble(s, SYMBOL_TRADE_TICK_SIZE);
      double lossPerLot = slDist / ts * tv;
      if(lossPerLot <= 0) return 0;
      lots = AccountInfoDouble(ACCOUNT_BALANCE) * InpRiskPct / 100.0 / lossPerLot;
   }
   double step = SymbolInfoDouble(s, SYMBOL_VOLUME_STEP), mn = SymbolInfoDouble(s, SYMBOL_VOLUME_MIN), mx = SymbolInfoDouble(s, SYMBOL_VOLUME_MAX);
   lots = MathFloor(lots / step) * step;
   if(InpSizeMode == SIZE_RISK && lots < mn) return 0;       // il lotto minimo supererebbe il rischio scelto
   return MathMax(mn, MathMin(mx, lots));
}

void Check(int i)
{
   string s = SYM[i]; int dir = BIAS[i];
   datetime cur = iTime(s, PERIOD_H1, 0);
   if(cur == 0 || cur == lastBar[i]) return;                 // aspetta una nuova candela H1
   MqlRates r[];
   ArraySetAsSeries(r, false);
   int n = CopyRates(s, PERIOD_H1, 1, 24 * 21, r);           // ultime 3 settimane di candele H1 CHIUSE
   if(n < 50) return;
   double atr[1], rsi[1];
   if(CopyBuffer(hAtr[i], 0, 1, 1, atr) != 1 || CopyBuffer(hRsi[i], 0, 1, 1, rsi) != 1) return;
   lastBar[i] = cur;

   long wNow = WeekId(r[n - 1].time);
   double pPV = 0, pV = 0, cPV = 0, cV = 0, wLow = 0, wHigh = 0;
   bool anom = false; datetime weekStart = 0; bool started = false;
   for(int k = 0; k < n; k++)
   {
      long w = WeekId(r[k].time);
      double v = (double)MathMax(r[k].tick_volume, 1), tp = (r[k].high + r[k].low + r[k].close) / 3.0;
      if(w == wNow - 1) { pPV += tp * v; pV += v; }
      else if(w == wNow)
      {
         if(!started) { started = true; weekStart = r[k].time; wLow = r[k].low; wHigh = r[k].high; }
         cPV += tp * v; cV += v;
         wLow = MathMin(wLow, r[k].low); wHigh = MathMax(wHigh, r[k].high);
         if(dir < 0 && r[k].high - wLow >= atr[0]) anom = true;
         if(dir > 0 && wHigh - r[k].low >= atr[0]) anom = true;
      }
   }
   if(pV == 0 || !started) return;
   double vwap = (pPV + cPV) / (pV + cV), close = r[n - 1].close;
   bool vwOk = dir < 0 ? close > vwap : close < vwap;
   bool rsOk = dir < 0 ? rsi[0] >= InpRsiShort : rsi[0] <= InpRsiLong;
   PrintFormat("%s %s · ATR %.1f pips · anomalia %s · VWAP %s · RSI %.1f %s", s, dir > 0 ? "LONG" : "SHORT", atr[0] / PipOf(s),
               anom ? "sì" : "no", vwOk ? "sì" : "no", rsi[0], rsOk ? "sì" : "no");
   if(!(anom && vwOk && rsOk)) return;
   if(HasPosition(s) || EnteredThisWeek(s, weekStart)) return;
   if(InpMaxOpen > 0 && OpenCount() >= InpMaxOpen) { Print(s, ": segnale saltato, limite di operazioni aperte raggiunto"); return; }

   double pip = PipOf(s);
   double ask = SymbolInfoDouble(s, SYMBOL_ASK), bid = SymbolInfoDouble(s, SYMBOL_BID);
   int dg = (int)SymbolInfoInteger(s, SYMBOL_DIGITS);
   double dist = atr[0] + InpSpread * pip;
   double price = dir > 0 ? ask : bid;
   double sl = NormalizeDouble(price - dir * dist, dg), tp = NormalizeDouble(price + dir * dist * InpRR, dg);
   double lots = LotsFor(s, dist);
   if(lots <= 0) { Print(s, ": segnale saltato, il lotto minimo supera il rischio scelto"); return; }
   trade.SetTypeFillingBySymbol(s);
   bool ok = dir > 0 ? trade.Buy(lots, s, 0, sl, tp, "Strategia Dani") : trade.Sell(lots, s, 0, sl, tp, "Strategia Dani");
   ok = ok && (trade.ResultRetcode() == TRADE_RETCODE_DONE || trade.ResultRetcode() == TRADE_RETCODE_PLACED);
   string msg = StringFormat("Strategia Dani: %s %s %.2f lotti a %s · SL %s · TP %s%s", dir > 0 ? "LONG" : "SHORT", s, lots,
                             DoubleToString(price, dg), DoubleToString(sl, dg), DoubleToString(tp, dg), ok ? "" : " · ERRORE " + trade.ResultRetcodeDescription());
   Print(msg);
   if(InpNotify) { Alert(msg); SendNotification(msg); }
}
