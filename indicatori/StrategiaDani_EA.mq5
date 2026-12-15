//+------------------------------------------------------------------+
//| Strategia Dani EA — MetaTrader 5                                  |
//| Legge da solo dal sito le coppie e la direzione (macro + retail   |
//| contrario). ATR, VWAP, RSI, prezzi e spread: dai dati di MT5.   |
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
#property version   "2.12"
#include <Trade\Trade.mqh>
#define PFX "DaniEA_"                       // prefisso degli oggetti del pannello

enum ENUM_BIAS { BIAS_OFF = 0, BIAS_LONG = 1, BIAS_SHORT = -1 };
enum ENUM_SIZE
{
   SIZE_MONEY = 2,  // Rischio in denaro
   SIZE_RISK  = 1,  // Rischio in % del saldo
   SIZE_LOTS  = 0   // Lotti fissi
};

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
input ENUM_SIZE InpSizeMode = SIZE_MONEY;  // Come calcolare la dimensione
input double    InpRiskMoney = 50;         // Rischio per operazione (valuta del conto, es. $)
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
string   WHY[28];                          // perché una coppia attiva non ha ancora i dati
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
      SYM[i] = PAIRS[i] + Suffix; WHY[i] = ""; lastBar[i] = 0; BIAS[i] = 0;
      if(InpSource == SRC_MANUAL) SetBias(i, b[i]);
   }
   nextSync = 0; dataTime = 0;
   ObjectsDeleteAll(0, PFX);
   PanelBack(140);                                           // creato per primo: resta dietro ai testi
   ChartSetInteger(0, CHART_FOREGROUND, false);              // candele dietro al pannello
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(30);
   EventSetTimer(20);
   PrintSummary();
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer(); ObjectsDeleteAll(0, PFX);
}

// imposta la direzione di una coppia; ATR, RSI e VWAP li calcola Evaluate()
void SetBias(int i, int dir)
{
   if(BIAS[i] != dir)
   {
      lastBar[i] = 0; WHY[i] = "";
      Print("Bias ", SYM[i], ": ", dir > 0 ? "LONG" : dir < 0 ? "SHORT" : "disattivato");
   }
   BIAS[i] = dir;
}

void SetWhy(int i, string w) { if(WHY[i] != w && w != "") Print(SYM[i], ": ", w); WHY[i] = w; }

// ATR di Wilder (come TradingView) sui giorni chiusi, dal più vecchio al più recente; 0 se non bastano
double AtrWilder(const double &h[], const double &l[], const double &c[], int n, int len)
{
   if(len < 1 || n < len + 1) return 0;
   double a = 0;
   for(int k = 1; k < n; k++)
   {
      double tr = MathMax(h[k], c[k - 1]) - MathMin(l[k], c[k - 1]);
      if(k <= len) a += tr / len; else a = (a * (len - 1) + tr) / len;
   }
   return a;
}

// ATR giornaliero dalle candele D1 del broker; se mancano, dai giorni ricostruiti con le H1
double DailyAtr(string s)
{
   double h[], l[], c[]; int n = 0;
   MqlRates d[]; ArraySetAsSeries(d, false);
   int got = CopyRates(s, PERIOD_D1, 1, 250, d);
   if(got >= InpAtrLen + 1)
   {
      ArrayResize(h, got); ArrayResize(l, got); ArrayResize(c, got);
      for(int k = 0; k < got; k++) { h[k] = d[k].high; l[k] = d[k].low; c[k] = d[k].close; }
      return AtrWilder(h, l, c, got, InpAtrLen);
   }
   got = CopyRates(s, PERIOD_H1, 0, 24 * 250, d);
   if(got <= 0) return 0;
   ArrayResize(h, got); ArrayResize(l, got); ArrayResize(c, got);
   long today = (long)d[got - 1].time / 86400, last = -1;
   for(int k = 0; k < got; k++)
   {
      long day = (long)d[k].time / 86400;
      if(day == today) break;                                // il giorno in corso non conta
      if(day != last) { last = day; h[n] = d[k].high; l[n] = d[k].low; n++; }
      h[n - 1] = MathMax(h[n - 1], d[k].high); l[n - 1] = MathMin(l[n - 1], d[k].low); c[n - 1] = d[k].close;
   }
   return AtrWilder(h, l, c, n, InpAtrLen);
}

// RSI di Wilder sulle chiusure, dalla più vecchia alla più recente; -1 se non bastano
double RsiWilder(const MqlRates &r[], int n, int len)
{
   if(len < 1 || n < len + 1) return -1;
   double up = 0, dn = 0;
   for(int k = 1; k < n; k++)
   {
      double d = r[k].close - r[k - 1].close, u = MathMax(d, 0), w = MathMax(-d, 0);
      if(k <= len) { up += u / len; dn += w / len; }
      else { up = (up * (len - 1) + u) / len; dn = (dn * (len - 1) + w) / len; }
   }
   return dn == 0 ? (up == 0 ? 50 : 100) : 100 - 100 / (1 + up / dn);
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
   if(upd < (long)dataTime) return true;                     // copia meno recente di quella già letta: tengo la mia
   string lst = "";
   for(int i = 0; i < 28; i++) if(nb[i] != 0) lst += " " + PAIRS[i] + (nb[i] > 0 ? " long" : " short");
   if((datetime)upd != dataTime) Print("Dal sito:", lst == "" ? " nessuna coppia" : lst);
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

// ------------------------------------------------------------------ pannello
int Px(int v) { return (int)MathRound(v * TerminalInfoInteger(TERMINAL_SCREEN_DPI) / 96.0); }

void Cell(string id, int x, int y, string txt, color col, int size = 9)
{
   string n = PFX + id;
   if(ObjectFind(0, n) < 0)
   {
      ObjectCreate(0, n, OBJ_LABEL, 0, 0, 0);
      ObjectSetInteger(0, n, OBJPROP_CORNER, CORNER_LEFT_UPPER);
      ObjectSetInteger(0, n, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, n, OBJPROP_HIDDEN, true);
      ObjectSetString(0, n, OBJPROP_FONT, "Segoe UI");
   }
   ObjectSetInteger(0, n, OBJPROP_XDISTANCE, Px(x));
   ObjectSetInteger(0, n, OBJPROP_YDISTANCE, Px(y));
   ObjectSetInteger(0, n, OBJPROP_FONTSIZE, size);
   ObjectSetInteger(0, n, OBJPROP_COLOR, col);
   ObjectSetString(0, n, OBJPROP_TEXT, txt == "" ? " " : txt);
}

void PanelBack(int h)
{
   string n = PFX + "bg";
   if(ObjectFind(0, n) < 0)
   {
      ObjectCreate(0, n, OBJ_RECTANGLE_LABEL, 0, 0, 0);
      ObjectSetInteger(0, n, OBJPROP_CORNER, CORNER_LEFT_UPPER);
      ObjectSetInteger(0, n, OBJPROP_XDISTANCE, Px(10));
      ObjectSetInteger(0, n, OBJPROP_YDISTANCE, Px(24));
      ObjectSetInteger(0, n, OBJPROP_XSIZE, Px(560));
      ObjectSetInteger(0, n, OBJPROP_BGCOLOR, C'20,24,33');
      ObjectSetInteger(0, n, OBJPROP_BORDER_TYPE, BORDER_FLAT);
      ObjectSetInteger(0, n, OBJPROP_COLOR, C'58,66,84');
      ObjectSetInteger(0, n, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, n, OBJPROP_HIDDEN, true);
   }
   ObjectSetInteger(0, n, OBJPROP_YSIZE, Px(h));
}

// operazione dell'EA aperta sul simbolo: direzione e profitto
bool OpenInfo(string s, int &dir, double &profit)
{
   for(int k = PositionsTotal() - 1; k >= 0; k--)
      if(PositionGetSymbol(k) == s && PositionGetInteger(POSITION_MAGIC) == InpMagic)
      {
         dir = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? 1 : -1;
         profit = PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP);
         return true;
      }
   return false;
}

void PrintSummary()
{
   color cTxt = C'226,232,240', cDim = C'139,149,168', cOk = C'52,211,153', cBad = C'248,113,113', cWarn = C'251,191,36';
   string cur = AccountInfoString(ACCOUNT_CURRENCY), stop = "";
   if(!AccountOk()) stop = "FERMO: il conto non è demo";
   else if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) || !MQLInfoInteger(MQL_TRADE_ALLOWED)) stop = "FERMO: attiva Algo Trading";
   else if(!DataFresh()) stop = "FERMO: nessun dato recente dal sito";

   Cell("title", 22, 32, "Strategia Dani 2.12", cTxt, 12);
   Cell("state", 330, 35, stop == "" ? "ATTIVO" : stop, stop == "" ? cOk : cBad);
   string src = "Direzioni scelte a mano";
   bool siteBad = false;
   if(InpSource == SRC_SITE)
   {
      siteBad = StringFind(SyncMsg, "ERRORE") == 0;
      src = "Sito: " + SyncMsg;
      if(!siteBad && dataTime > 0) src += " · dati di " + IntegerToString(((long)TimeGMT() - (long)dataTime) / 60) + " min fa";
   }
   if(siteBad)                                               // etichette: massimo 63 caratteri, il testo intero è nella scheda Esperti
      src = StringFind(SyncMsg, "non autorizzato") >= 0 ? "Sito: autorizza i 2 indirizzi in Opzioni > Expert Advisor" : "Sito: NON collegato, dettagli nella scheda Esperti";
   Cell("src", 22, 56, src, siteBad ? cBad : cDim, 8);
   string rk = InpSizeMode == SIZE_MONEY ? DoubleToString(InpRiskMoney, 2) + " " + cur : InpSizeMode == SIZE_RISK ? DoubleToString(InpRiskPct, 2) + "% del saldo" : DoubleToString(InpLots, 2) + " lotti fissi";
   long left = 3600 - (long)TimeTradeServer() % 3600;
   Cell("risk", 22, 73, (InpSizeMode == SIZE_LOTS ? "Dimensione: " : "Rischio per operazione: ") + rk, cDim, 8);
   Cell("bar", 330, 73, "Chiusura candela H1 tra " + IntegerToString((left + 59) / 60) + " min", cDim, 8);

   int X[] = { 22, 100, 160, 260, 335, 415 };
   string H[] = { "Coppia", "Direz.", "Anomalia", "VWAP", "RSI", "Stato" };
   for(int c = 0; c < 6; c++) Cell("h" + IntegerToString(c), X[c], 98, H[c], cDim, 8);

   // raccoglie le righe: coppie attive e operazioni aperte, le più vicine all'entrata in alto
   int idx[28]; double rank[28]; int n = 0;
   Stato st[28]; bool ok[28], pos[28], done[28]; double prof[28]; int pd[28];
   for(int i = 0; i < 28; i++)
   {
      prof[i] = 0; pd[i] = 0; ok[i] = false; done[i] = false;
      pos[i] = OpenInfo(SYM[i], pd[i], prof[i]);
      if(BIAS[i] == 0 && !pos[i]) continue;
      if(BIAS[i] != 0) ok[i] = Evaluate(i, 0, st[i]);
      if(ok[i] && !pos[i]) done[i] = EnteredThisWeek(SYM[i], st[i].weekStart);
      double v = pos[i] ? 100 : -1;
      if(!pos[i] && ok[i])
         v = done[i] ? 0 : 1 + (st[i].anom ? 10 : 0) + (st[i].vwOk ? 10 : 0) + (st[i].rsOk ? 10 : 0) + MathMin(st[i].move, 1.0);
      int k = n++;
      while(k > 0 && rank[k - 1] < v) { rank[k] = rank[k - 1]; idx[k] = idx[k - 1]; k--; }
      rank[k] = v; idx[k] = i;
   }

   int shown = MathMin(n, 14);
   for(int q = 0; q < 14; q++)
   {
      string id = "r" + IntegerToString(q) + "_";
      if(q >= shown) { for(int c = 0; c < 6; c++) ObjectDelete(0, PFX + id + IntegerToString(c)); continue; }
      int i = idx[q], y = 116 + q * 20, d = pos[i] ? pd[i] : BIAS[i];
      Cell(id + "0", X[0], y, PAIRS[i], cTxt);
      Cell(id + "1", X[1], y, d > 0 ? "LONG" : "SHORT", d > 0 ? cOk : cBad);
      Cell(id + "2", X[2], y, ok[i] ? (st[i].anom ? "sì (" : "") + DoubleToString(st[i].move * 100, 0) + "%" + (st[i].anom ? ")" : "") : "–", ok[i] && st[i].anom ? cOk : cDim);
      Cell(id + "3", X[3], y, ok[i] ? (st[i].vwOk ? "sì" : "no") : "–", ok[i] && st[i].vwOk ? cOk : cDim);
      Cell(id + "4", X[4], y, ok[i] ? DoubleToString(st[i].rsi, 1) : "–", ok[i] && st[i].rsOk ? cOk : cDim);
      string t = WHY[i] == "" ? "carico i dati" : WHY[i]; color tc = cDim;
      if(pos[i]) { t = "APERTA " + (prof[i] >= 0 ? "+" : "") + DoubleToString(prof[i], 2) + " " + cur; tc = prof[i] >= 0 ? cOk : cBad; }
      else if(done[i]) t = "già entrata";
      else if(ok[i])
      {
         int m = (st[i].anom ? 1 : 0) + (st[i].vwOk ? 1 : 0) + (st[i].rsOk ? 1 : 0);
         t = m == 3 ? "PRONTA a fine ora" : m == 2 ? "quasi (2 su 3)" : "in attesa (" + IntegerToString(m) + " su 3)";
         tc = m == 3 ? cOk : m == 2 ? cWarn : cDim;
      }
      Cell(id + "5", X[5], y, t, tc);
   }
   int yEnd = 116 + MathMax(shown, 1) * 20;
   if(n == 0) Cell("none", 22, 116, "Nessuna coppia passa il filtro adesso", cDim); else ObjectDelete(0, PFX + "none");
   Cell("foot", 22, yEnd + 4, "Candela in corso: l'entrata si decide solo alla chiusura H1.", cDim, 8);
   PanelBack(yEnd + 4);
   ChartRedraw(0);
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

// lotti per la dimensione scelta; 0 = non si può rispettare il rischio
double LotsFor(string s, int dir, double price, double sl)
{
   double step = SymbolInfoDouble(s, SYMBOL_VOLUME_STEP), mn = SymbolInfoDouble(s, SYMBOL_VOLUME_MIN), mx = SymbolInfoDouble(s, SYMBOL_VOLUME_MAX);
   double lots = InpLots;
   if(step <= 0) return 0;
   if(InpSizeMode != SIZE_LOTS)
   {
      double risk = InpSizeMode == SIZE_MONEY ? InpRiskMoney : AccountInfoDouble(ACCOUNT_BALANCE) * InpRiskPct / 100.0, loss = 0;
      if(!OrderCalcProfit(dir > 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, s, 1.0, price, sl, loss) || loss >= 0) return 0;
      lots = risk / -loss;                                   // perdita di 1 lotto allo stop, già nella valuta del conto
   }
   lots = NormalizeDouble(MathFloor(lots / step + 1e-9) * step, 8);
   if(InpSizeMode != SIZE_LOTS && lots < mn) return 0;       // il lotto minimo supererebbe il rischio scelto
   return MathMax(mn, MathMin(mx, lots));
}

struct Stato
{
   double   atr, rsi, vwap, close, move;   // move: movimento contro la macro, in ATR
   bool     anom, vwOk, rsOk;
   datetime weekStart;
};

// condizioni calcolate sui dati di MT5. start = 1: solo candele chiuse (decisioni); 0: anche quella in corso (pannello)
bool Evaluate(int i, int start, Stato &o)
{
   string s = SYM[i]; int dir = BIAS[i];
   ResetLastError();
   if(!SymbolSelect(s, true)) { SetWhy(i, "simbolo non trovato (errore " + IntegerToString(GetLastError()) + ")"); return false; }
   MqlRates r[];
   ArraySetAsSeries(r, false);
   int n = CopyRates(s, PERIOD_H1, start, 24 * 21, r);
   if(n < 50) { SetWhy(i, "carico lo storico H1 (" + IntegerToString(n) + ")"); return false; }
   double atr = DailyAtr(s), rsi = RsiWilder(r, n, InpRsiLen);
   if(atr <= 0 || rsi < 0) { SetWhy(i, "manca lo storico per l'ATR"); return false; }
   long wNow = WeekId(r[n - 1].time);
   double pv = 0, vol = 0, prevVol = 0, lo = 0, hi = 0;
   o.move = 0; o.weekStart = 0;
   for(int k = 0; k < n; k++)
   {
      long w = WeekId(r[k].time);
      if(w < wNow - 1) continue;
      double v = (double)MathMax(r[k].tick_volume, 1);
      pv += (r[k].high + r[k].low + r[k].close) / 3.0 * v; vol += v;
      if(w == wNow - 1) { prevVol += v; continue; }
      if(o.weekStart == 0) { o.weekStart = r[k].time; lo = r[k].low; hi = r[k].high; }
      lo = MathMin(lo, r[k].low); hi = MathMax(hi, r[k].high);
      o.move = MathMax(o.move, (dir < 0 ? r[k].high - lo : hi - r[k].low) / atr);
   }
   if(prevVol == 0 || o.weekStart == 0) { SetWhy(i, "manca lo storico della settimana scorsa"); return false; }
   SetWhy(i, "");
   o.atr = atr; o.rsi = rsi; o.vwap = pv / vol; o.close = r[n - 1].close;
   o.anom = o.move >= 1.0;
   o.vwOk = dir < 0 ? o.close > o.vwap : o.close < o.vwap;
   o.rsOk = dir < 0 ? o.rsi >= InpRsiShort : o.rsi <= InpRsiLong;
   return true;
}

void Check(int i)
{
   string s = SYM[i]; int dir = BIAS[i];
   datetime cur = iTime(s, PERIOD_H1, 0);
   if(cur == 0 || cur == lastBar[i]) return;                 // aspetta una nuova candela H1
   Stato c;
   if(!Evaluate(i, 1, c)) return;
   lastBar[i] = cur;
   PrintFormat("%s %s · ATR %.1f pips · anomalia %s · VWAP %s · RSI %.1f %s", s, dir > 0 ? "LONG" : "SHORT", c.atr / PipOf(s),
               c.anom ? "sì" : "no", c.vwOk ? "sì" : "no", c.rsi, c.rsOk ? "sì" : "no");
   if(!(c.anom && c.vwOk && c.rsOk)) return;
   if(HasPosition(s) || EnteredThisWeek(s, c.weekStart)) return;
   if(InpMaxOpen > 0 && OpenCount() >= InpMaxOpen) { Print(s, ": segnale saltato, limite di operazioni aperte raggiunto"); return; }

   double pip = PipOf(s);
   double ask = SymbolInfoDouble(s, SYMBOL_ASK), bid = SymbolInfoDouble(s, SYMBOL_BID);
   int dg = (int)SymbolInfoInteger(s, SYMBOL_DIGITS);
   double dist = c.atr + InpSpread * pip;
   double price = dir > 0 ? ask : bid;
   double sl = NormalizeDouble(price - dir * dist, dg), tp = NormalizeDouble(price + dir * dist * InpRR, dg);
   double lots = LotsFor(s, dir, price, sl);
   if(lots <= 0) { Print(s, ": segnale saltato, non posso rispettare il rischio scelto (lotto minimo troppo grande o prezzo non disponibile)"); return; }
   trade.SetTypeFillingBySymbol(s);
   bool ok = dir > 0 ? trade.Buy(lots, s, 0, sl, tp, "Strategia Dani") : trade.Sell(lots, s, 0, sl, tp, "Strategia Dani");
   ok = ok && (trade.ResultRetcode() == TRADE_RETCODE_DONE || trade.ResultRetcode() == TRADE_RETCODE_PLACED);
   string msg = StringFormat("Strategia Dani: %s %s %.2f lotti a %s · SL %s · TP %s%s", dir > 0 ? "LONG" : "SHORT", s, lots,
                             DoubleToString(price, dg), DoubleToString(sl, dg), DoubleToString(tp, dg), ok ? "" : " · ERRORE " + trade.ResultRetcodeDescription());
   Print(msg);
   if(InpNotify) { Alert(msg); SendNotification(msg); }
}
