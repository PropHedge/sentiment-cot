//+------------------------------------------------------------------+
//| Strategia 3/3 EA — MetaTrader 5                                   |
//| Copia le operazioni 3/3 del sito:                                 |
//|  - una coppia arriva a 3/3 -> apre nella direzione del bias       |
//|  - scende sotto 3/3 o cambia direzione -> chiude                  |
//| Lotti fissi, SENZA stop loss e SENZA take profit.                 |
//| Se il sito non risponde o i dati sono vecchi non apre e non       |
//| chiude niente: le posizioni restano aperte senza protezione.      |
//| Serve: Strumenti > Opzioni > Expert Advisor > Consenti WebRequest |
//|   https://prophedge.github.io                                     |
//|   https://raw.githubusercontent.com                               |
//| Provalo su DEMO. Non è un consiglio finanziario.                  |
//+------------------------------------------------------------------+
#property copyright "Sentiment & COT"
#property version   "1.00"
#include <Trade\Trade.mqh>
#define PFX "S33EA_"

input group "Operazioni"
input double InpLots     = 0.01;           // Lotti per operazione
input int    InpMaxDelay = 120;            // Apre solo segnali nati da meno di (minuti)
input bool   InpJoinOld  = false;          // Apri anche i 3/3 già in corso (entrata in ritardo)

input group "Collegamento al sito"
input string InpUrl1 = "https://prophedge.github.io/sentiment-cot/data/ea_signals_33.txt"; // Indirizzo dei segnali
input string InpUrl2 = "https://raw.githubusercontent.com/PropHedge/sentiment-cot/main/data/ea_signals_33.txt"; // Indirizzo di riserva
input int    InpMaxAge = 60;               // Età massima dei dati (minuti)

input group "Sicurezza e broker"
input bool   InpOnlyDemo = true;           // Opera solo su conto demo
input string InpSuffix   = "";             // Suffisso dei simboli (vuoto = dal grafico)
input long   InpMagic    = 33333;          // Magic number
input bool   InpNotify   = true;           // Avviso + notifica telefono MT5

string   PAIRS[] = { "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDJPY", "USDCHF", "USDCAD", "EURGBP", "EURJPY", "EURCHF", "EURAUD", "EURCAD", "EURNZD", "GBPJPY", "GBPCHF", "GBPAUD", "GBPCAD", "GBPNZD", "AUDJPY", "AUDCHF", "AUDCAD", "AUDNZD", "NZDJPY", "NZDCHF", "NZDCAD", "CADJPY", "CADCHF", "CHFJPY" };
string   SYM[28];
int      DIR[28];                          // direzione 3/3 sul sito (0 = nessuna)
long     SINCE[28];                        // ora UTC in cui il sito è entrato
datetime retryAt[28];
CTrade   trade;
string   SyncMsg = "in attesa del primo collegamento";
datetime nextSync = 0, dataTime = 0;

int OnInit()
{
   string suf = InpSuffix;
   if(suf == "" && StringLen(_Symbol) > 6)
      for(int i = 0; i < 28; i++) if(StringSubstr(_Symbol, 0, 6) == PAIRS[i]) suf = StringSubstr(_Symbol, 6);
   for(int i = 0; i < 28; i++) { SYM[i] = PAIRS[i] + suf; DIR[i] = 0; SINCE[i] = 0; retryAt[i] = 0; }
   nextSync = 0; dataTime = 0;
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(30);
   ObjectsDeleteAll(0, PFX);
   PanelBack(140);
   ChartSetInteger(0, CHART_FOREGROUND, false);
   EventSetTimer(20);
   Panel();
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason) { EventKillTimer(); ObjectsDeleteAll(0, PFX); }
void OnTick() {}

void OnTimer()
{
   if(TimeLocal() >= nextSync) Sync();
   if(DataFresh() && AccountOk() && TradeOn())
      for(int i = 0; i < 28; i++) Manage(i);
   Panel();
}

bool DataFresh() { return dataTime > 0 && (long)TimeGMT() - (long)dataTime <= InpMaxAge * 60; }
bool AccountOk() { return !InpOnlyDemo || AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO; }
bool TradeOn()   { return TerminalInfoInteger(TERMINAL_CONNECTED) && TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) && MQLInfoInteger(MQL_TRADE_ALLOWED); }

// ------------------------------------------------------------------ sito
// righe: COPPIA=direzione,ora UTC di entrata. Il file vale solo se completo e recente.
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
   int nd[28]; long ns[28]; ArrayInitialize(nd, 0); ArrayInitialize(ns, 0);
   long upd = 0; bool v = false, end = false;
   for(int k = 0; k < n; k++)
   {
      string kv[], f[]; StringTrimRight(rows[k]);
      if(StringSplit(rows[k], '=', kv) != 2) continue;
      if(kv[0] == "version") v = kv[1] == "33-1";
      else if(kv[0] == "updated") upd = StringToInteger(kv[1]);
      else if(kv[0] == "end") end = true;
      else
      {
         if(StringSplit(kv[1], ',', f) != 2 || (f[0] != "1" && f[0] != "-1") || StringToInteger(f[1]) <= 0) { err = "riga non valida: " + rows[k]; return false; }
         for(int i = 0; i < 28; i++) if(PAIRS[i] == kv[0]) { nd[i] = (int)StringToInteger(f[0]); ns[i] = StringToInteger(f[1]); }
      }
   }
   if(!v || !end || upd <= 0) { err = "file segnali non valido"; return false; }
   long age = ((long)TimeGMT() - upd) / 60;
   if(age > InpMaxAge || age < -10) { err = "dati del sito vecchi di " + IntegerToString(age) + " minuti (o orologio del PC sbagliato)"; return false; }
   if(upd < (long)dataTime) return true;                     // copia meno recente di quella già letta: tengo la mia
   dataTime = (datetime)upd;
   for(int i = 0; i < 28; i++)
   {
      if(nd[i] != DIR[i]) Print("3/3 ", SYM[i], ": ", nd[i] > 0 ? "LONG" : nd[i] < 0 ? "SHORT" : "finito");
      DIR[i] = nd[i]; SINCE[i] = ns[i];
   }
   return true;
}

void Sync()
{
   string e1 = "", e2 = "";
   if(ReadSite(InpUrl1, e1) || ReadSite(InpUrl2, e2)) { SyncMsg = "collegato"; nextSync = TimeLocal() + 120; return; }
   nextSync = TimeLocal() + 60;
   string m = "ERRORE: " + e1 + (e2 != e1 ? " / riserva: " + e2 : "");
   if(m != SyncMsg) Print(m);
   SyncMsg = m;
}

// ------------------------------------------------------------------ operazioni
// minuti dalla nascita del segnale; se è nato a mercato chiuso si conta dalla riapertura
long SignalAge(int i)
{
   long t = SINCE[i];
   MqlDateTime d; TimeToStruct((datetime)t, d);
   long day = t - t % 86400;
   if(d.day_of_week == 5 && d.hour >= 21) t = day + 2 * 86400 + 22 * 3600;
   else if(d.day_of_week == 6)            t = day + 86400 + 22 * 3600;
   else if(d.day_of_week == 0 && d.hour < 22) t = day + 22 * 3600;
   return ((long)TimeGMT() - t) / 60;
}

// prezzo aggiornato negli ultimi 5 minuti = mercato aperto
bool MarketOpen(string s) { return (long)TimeTradeServer() - SymbolInfoInteger(s, SYMBOL_TIME) < 300 && SymbolInfoDouble(s, SYMBOL_BID) > 0; }

ulong FindPos(string s, int &dir, double &profit)
{
   for(int k = PositionsTotal() - 1; k >= 0; k--)
      if(PositionGetSymbol(k) == s && PositionGetInteger(POSITION_MAGIC) == InpMagic)
      {
         dir = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? 1 : -1;
         profit = PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP);
         return (ulong)PositionGetInteger(POSITION_TICKET);
      }
   return 0;
}

// questo segnale è già stato aperto? (anche se poi chiuso a mano: non lo riapre)
bool AlreadyTaken(int i)
{
   long off = (long)TimeTradeServer() - (long)TimeGMT();
   if(!HistorySelect((datetime)(SINCE[i] + off), TimeTradeServer() + 3600)) return true;
   for(int k = HistoryDealsTotal() - 1; k >= 0; k--)
   {
      ulong t = HistoryDealGetTicket(k);
      if(HistoryDealGetString(t, DEAL_SYMBOL) == SYM[i] && HistoryDealGetInteger(t, DEAL_MAGIC) == InpMagic
         && HistoryDealGetInteger(t, DEAL_ENTRY) == DEAL_ENTRY_IN
         && HistoryDealGetInteger(t, DEAL_TYPE) == (DIR[i] > 0 ? DEAL_TYPE_BUY : DEAL_TYPE_SELL)) return true;
   }
   return false;
}

void Tell(string msg) { Print(msg); if(InpNotify) { Alert(msg); SendNotification(msg); } }

void Manage(int i)
{
   if(TimeLocal() < retryAt[i]) return;
   string s = SYM[i]; int pd = 0; double pr = 0;
   ulong tk = FindPos(s, pd, pr);
   if(tk == 0 && DIR[i] == 0) return;
   if(tk != 0 && pd == DIR[i]) return;                       // già allineata al sito
   if(!SymbolSelect(s, true)) { Print("Simbolo non trovato: ", s, " (controlla il suffisso)"); retryAt[i] = TimeLocal() + 3600; return; }
   if(!MarketOpen(s)) return;
   trade.SetTypeFillingBySymbol(s);
   string cur = " " + AccountInfoString(ACCOUNT_CURRENCY);
   if(tk != 0)                                               // il 3/3 è finito o ha cambiato direzione
   {
      bool ok = trade.PositionClose(tk) && trade.ResultRetcode() == TRADE_RETCODE_DONE;
      if(!ok) { Print("Chiusura ", s, " non riuscita: ", trade.ResultRetcodeDescription()); retryAt[i] = TimeLocal() + 60; return; }
      Tell("Strategia 3/3: chiusa " + s + " " + (pd > 0 ? "LONG" : "SHORT") + " · " + DoubleToString(pr, 2) + cur);
      return;                                                // l'eventuale operazione opposta si apre al giro dopo
   }
   if((!InpJoinOld && SignalAge(i) > InpMaxDelay) || AlreadyTaken(i)) return;
   if(InpLots < SymbolInfoDouble(s, SYMBOL_VOLUME_MIN) - 1e-9) { Print(s, ": il lotto minimo del broker supera ", InpLots); retryAt[i] = TimeLocal() + 3600; return; }
   bool ok = DIR[i] > 0 ? trade.Buy(InpLots, s, 0, 0, 0, "Strategia 3/3") : trade.Sell(InpLots, s, 0, 0, 0, "Strategia 3/3");
   ok = ok && (trade.ResultRetcode() == TRADE_RETCODE_DONE || trade.ResultRetcode() == TRADE_RETCODE_PLACED);
   retryAt[i] = TimeLocal() + 60;
   if(ok) Tell("Strategia 3/3: aperta " + s + " " + (DIR[i] > 0 ? "LONG" : "SHORT") + " " + DoubleToString(InpLots, 2) + " lotti, senza SL e TP");
   else Print("Apertura ", s, " non riuscita: ", trade.ResultRetcodeDescription());
}

// ------------------------------------------------------------------ pannello (etichette: massimo 63 caratteri)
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
      ObjectSetInteger(0, n, OBJPROP_XSIZE, Px(480));
      ObjectSetInteger(0, n, OBJPROP_BGCOLOR, C'20,24,33');
      ObjectSetInteger(0, n, OBJPROP_BORDER_TYPE, BORDER_FLAT);
      ObjectSetInteger(0, n, OBJPROP_COLOR, C'58,66,84');
      ObjectSetInteger(0, n, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, n, OBJPROP_HIDDEN, true);
   }
   ObjectSetInteger(0, n, OBJPROP_YSIZE, Px(h));
}

void Panel()
{
   color cTxt = C'226,232,240', cDim = C'139,149,168', cOk = C'52,211,153', cBad = C'248,113,113', cWarn = C'251,191,36';
   string cur = AccountInfoString(ACCOUNT_CURRENCY), stop = "";
   if(!AccountOk()) stop = "FERMO: il conto non è demo";
   else if(!TerminalInfoInteger(TERMINAL_CONNECTED)) stop = "FERMO: MT5 non è connesso";
   else if(!TradeOn()) stop = "FERMO: attiva Algo Trading";
   else if(!DataFresh()) stop = "FERMO: nessun dato recente";
   Cell("title", 22, 32, "Strategia 3/3", cTxt, 12);
   Cell("state", 280, 35, stop == "" ? "ATTIVO" : stop, stop == "" ? cOk : cBad);
   bool bad = StringFind(SyncMsg, "ERRORE") == 0;
   string src = "Sito: " + SyncMsg;
   if(bad) src = StringFind(SyncMsg, "non autorizzato") >= 0 ? "Sito: autorizza i 2 indirizzi in Opzioni > Expert Advisor" : "Sito: NON collegato, dettagli nella scheda Esperti";
   else if(dataTime > 0) src += " · dati di " + IntegerToString(((long)TimeGMT() - (long)dataTime) / 60) + " min fa";
   Cell("src", 22, 56, src, bad ? cBad : cDim, 8);
   Cell("size", 22, 73, DoubleToString(InpLots, 2) + " lotti · senza stop loss e senza take profit", cWarn, 8);
   string H[] = { "Coppia", "Direz.", "Stato" }; int X[] = { 22, 110, 190 };
   for(int c = 0; c < 3; c++) Cell("h" + IntegerToString(c), X[c], 98, H[c], cDim, 8);
   int q = 0; double tot = 0; int np = 0;
   for(int i = 0; i < 28; i++)
   {
      int pd = 0; double pr = 0;
      ulong tk = FindPos(SYM[i], pd, pr);
      if(tk != 0) { tot += pr; np++; }
      if((tk == 0 && DIR[i] == 0) || q >= 20) continue;
      string id = "r" + IntegerToString(q) + "_", t; color tc = cDim; int y = 116 + q * 20, d = tk != 0 ? pd : DIR[i];
      if(tk != 0)
      {
         t = "APERTA " + (pr >= 0 ? "+" : "") + DoubleToString(pr, 2) + " " + cur + (pd != DIR[i] && DataFresh() ? " · da chiudere" : "");
         tc = pr >= 0 ? cOk : cBad;
      }
      else if(AlreadyTaken(i)) t = "già fatta, chiusa a mano";
      else if(!InpJoinOld && SignalAge(i) > InpMaxDelay) t = "3/3 già in corso, aspetto il prossimo";
      else { t = "segnale nuovo, sto per aprire"; tc = cWarn; }
      Cell(id + "0", X[0], y, PAIRS[i], cTxt);
      Cell(id + "1", X[1], y, d > 0 ? "LONG" : "SHORT", d > 0 ? cOk : cBad);
      Cell(id + "2", X[2], y, t, tc);
      q++;
   }
   for(int k = q; k < 20; k++) for(int c = 0; c < 3; c++) ObjectDelete(0, PFX + "r" + IntegerToString(k) + "_" + IntegerToString(c));
   if(q == 0) Cell("none", 22, 116, "Nessuna coppia a 3/3 adesso", cDim); else ObjectDelete(0, PFX + "none");
   int yEnd = 116 + MathMax(q, 1) * 20;
   Cell("foot", 22, yEnd + 4, IntegerToString(np) + " aperte · totale in corso " + (tot >= 0 ? "+" : "") + DoubleToString(tot, 2) + " " + cur, cTxt);
   PanelBack(yEnd + 6);
   ChartRedraw(0);
}
