//+------------------------------------------------------------------+
//| Strategia Dani EA — MetaTrader 5                                  |
//| Per ogni coppia scegli il bias del 3/3 dalla dashboard:           |
//|   Disattivo = non apre niente · Long · Short                      |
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
//| direzione a settimana.                                             |
//| Provalo prima su DEMO. Non è un consiglio finanziario.             |
//+------------------------------------------------------------------+
#property copyright "Sentiment & COT"
#property version   "1.00"
#include <Trade\Trade.mqh>

enum ENUM_BIAS { BIAS_OFF = 0, BIAS_LONG = 1, BIAS_SHORT = -1 };
enum ENUM_SIZE { SIZE_LOTS = 0, SIZE_RISK = 1 };

input group "Bias 3/3 per coppia (dalla dashboard)"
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
input double    InpMaxSpread= 4.0;         // Non entrare se lo spread supera (pips)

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

long   WeekId(datetime t) { return (long)((t + 4 * 86400) / 604800); }
double PipOf(string s) { int d = (int)SymbolInfoInteger(s, SYMBOL_DIGITS); double p = SymbolInfoDouble(s, SYMBOL_POINT); return (d == 3 || d == 5) ? p * 10 : p; }

int OnInit()
{
   int b[] = { P_EURUSD, P_GBPUSD, P_AUDUSD, P_NZDUSD, P_USDJPY, P_USDCHF, P_USDCAD, P_EURGBP, P_EURJPY, P_EURCHF, P_EURAUD, P_EURCAD, P_EURNZD, P_GBPJPY, P_GBPCHF, P_GBPAUD, P_GBPCAD, P_GBPNZD, P_AUDJPY, P_AUDCHF, P_AUDCAD, P_AUDNZD, P_NZDJPY, P_NZDCHF, P_NZDCAD, P_CADJPY, P_CADCHF, P_CHFJPY };
   for(int i = 0; i < 28; i++)
   {
      BIAS[i] = b[i]; SYM[i] = PAIRS[i] + InpSuffix; hAtr[i] = hRsi[i] = INVALID_HANDLE; lastBar[i] = 0;
      if(BIAS[i] == 0) continue;
      if(!SymbolSelect(SYM[i], true)) { Print("Simbolo non trovato: ", SYM[i], " (controlla il suffisso)"); BIAS[i] = 0; continue; }
      hAtr[i] = iATR(SYM[i], PERIOD_D1, InpAtrLen);
      hRsi[i] = iRSI(SYM[i], PERIOD_H1, InpRsiLen, PRICE_CLOSE);
      if(hAtr[i] == INVALID_HANDLE || hRsi[i] == INVALID_HANDLE) { Print("Indicatori non disponibili per ", SYM[i]); BIAS[i] = 0; }
   }
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(30);
   EventSetTimer(20);
   PrintSummary();
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason) { EventKillTimer(); Comment(""); }

void PrintSummary()
{
   string s = "Strategia Dani EA — coppie attive:\n";
   int n = 0;
   for(int i = 0; i < 28; i++) if(BIAS[i] != 0) { s += "  " + SYM[i] + "  " + (BIAS[i] > 0 ? "LONG" : "SHORT") + "\n"; n++; }
   if(n == 0) s += "  nessuna (imposta Long/Short nelle impostazioni)\n";
   Comment(s);
}

void OnTimer() { for(int i = 0; i < 28; i++) if(BIAS[i] != 0) Check(i); }
void OnTick()  {}

bool HasPosition(string s)
{
   for(int k = PositionsTotal() - 1; k >= 0; k--)
      if(PositionGetSymbol(k) == s && PositionGetInteger(POSITION_MAGIC) == InpMagic) return true;
   return false;
}

// già entrata in questa direzione nella settimana?
bool EnteredThisWeek(string s, int dir, datetime weekStart)
{
   if(!HistorySelect(weekStart, TimeCurrent() + 60)) return false;
   for(int k = HistoryDealsTotal() - 1; k >= 0; k--)
   {
      ulong t = HistoryDealGetTicket(k);
      if(HistoryDealGetString(t, DEAL_SYMBOL) != s || HistoryDealGetInteger(t, DEAL_MAGIC) != InpMagic) continue;
      if(HistoryDealGetInteger(t, DEAL_ENTRY) != DEAL_ENTRY_IN) continue;
      long type = HistoryDealGetInteger(t, DEAL_TYPE);
      if((dir > 0 && type == DEAL_TYPE_BUY) || (dir < 0 && type == DEAL_TYPE_SELL)) return true;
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
      if(lossPerLot > 0) lots = AccountInfoDouble(ACCOUNT_BALANCE) * InpRiskPct / 100.0 / lossPerLot;
   }
   double step = SymbolInfoDouble(s, SYMBOL_VOLUME_STEP), mn = SymbolInfoDouble(s, SYMBOL_VOLUME_MIN), mx = SymbolInfoDouble(s, SYMBOL_VOLUME_MAX);
   lots = MathFloor(lots / step) * step;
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
   if(HasPosition(s) || EnteredThisWeek(s, dir, weekStart)) return;

   double pip = PipOf(s);
   double ask = SymbolInfoDouble(s, SYMBOL_ASK), bid = SymbolInfoDouble(s, SYMBOL_BID);
   if((ask - bid) / pip > InpMaxSpread) { Print(s, ": spread troppo alto, salto"); return; }
   int dg = (int)SymbolInfoInteger(s, SYMBOL_DIGITS);
   double dist = atr[0] + InpSpread * pip;
   double price = dir > 0 ? ask : bid;
   double sl = NormalizeDouble(price - dir * dist, dg), tp = NormalizeDouble(price + dir * dist * InpRR, dg);
   double lots = LotsFor(s, dist);
   bool ok = dir > 0 ? trade.Buy(lots, s, 0, sl, tp, "Strategia Dani") : trade.Sell(lots, s, 0, sl, tp, "Strategia Dani");
   string msg = StringFormat("Strategia Dani: %s %s %.2f lotti a %s · SL %s · TP %s%s", dir > 0 ? "LONG" : "SHORT", s, lots,
                             DoubleToString(price, dg), DoubleToString(sl, dg), DoubleToString(tp, dg), ok ? "" : " · ERRORE " + trade.ResultRetcodeDescription());
   Print(msg);
   if(InpNotify) { Alert(msg); SendNotification(msg); }
}
