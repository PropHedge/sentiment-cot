//+------------------------------------------------------------------+
//| Strategia Dani — indicatore per MetaTrader 5                      |
//| Usalo su un grafico H1.  Il bias lo scegli tu dalla               |
//| dashboard Sentiment & COT.                                        |
//|                                                                    |
//| SHORT (il LONG è specchiato):                                      |
//|  1. bias macro SHORT + retail almeno 75% long                      |
//|  2. anomalia: dal minimo della settimana il prezzo sale di         |
//|     1 ATR(50) giornaliero                                          |
//|  3. una candela chiude SOPRA il VWAP della settimana precedente   |
//|  4. RSI(9) >= 75                                                   |
//|  -> entrata; stop = 1 ATR + spread; target = 1:1,5                 |
//| Una sola entrata per direzione per settimana.                      |
//| Studio/simulazione: non è un consiglio finanziario.                |
//+------------------------------------------------------------------+
#property copyright "Sentiment & COT"
// i pannelli RSI e ATR sono inclusi dentro questo file (non servono altri file)
#resource "\\Indicators\\StrategiaDani\\StrategiaDani_RSI.ex5"
#resource "\\Indicators\\StrategiaDani\\StrategiaDani_ATR.ex5"
#property version   "1.00"
#property indicator_chart_window
#property indicator_buffers 5
#property indicator_plots   5

#property indicator_label1  "VWAP settimana precedente"
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrDodgerBlue
#property indicator_width1  2
#property indicator_label2  "Anomalia SHORT (min + ATR)"
#property indicator_type2   DRAW_LINE
#property indicator_color2  clrIndianRed
#property indicator_style2  STYLE_DOT
#property indicator_label3  "Anomalia LONG (max - ATR)"
#property indicator_type3   DRAW_LINE
#property indicator_color3  clrMediumSeaGreen
#property indicator_style3  STYLE_DOT
#property indicator_label4  "Entrata SHORT"
#property indicator_type4   DRAW_ARROW
#property indicator_color4  clrRed
#property indicator_width4  1
#property indicator_label5  "Entrata LONG"
#property indicator_type5   DRAW_ARROW
#property indicator_color5  clrLime
#property indicator_width5  1

enum ENUM_BIAS { BIAS_LONG = 1, BIAS_SHORT = -1, BIAS_BOTH = 0 };

input ENUM_BIAS InpBias     = BIAS_SHORT; // Bias (macro + retail contrario)
input int       InpAtrLen   = 50;         // ATR giornaliero: periodi
input int       InpRsiLen   = 9;          // RSI: periodi (4, 9 o 14)
input double    InpRsiShort = 75;         // RSI per SHORT (>=)
input double    InpRsiLong  = 25;         // RSI per LONG (<=)
input double    InpRR       = 1.5;        // Rapporto rischio/rendimento
input double    InpSpread   = 1.5;        // Spread (pips)
input bool      InpAlert    = true;       // Avviso (popup + notifica telefono MT5)
input bool      InpRound    = true;       // Numeri tondi
input bool      InpPanels   = true;       // Apri i pannelli RSI e ATR sotto il grafico

double BufVwap[], BufAnS[], BufAnL[], BufSigS[], BufSigL[];
int hAtr = INVALID_HANDLE, hRsi = INVALID_HANDLE, hPanRsi = INVALID_HANDLE, hPanAtr = INVALID_HANDLE;
datetime lastAlert = 0;

long WeekId(datetime t) { return (long)((t + 4 * 86400) / 604800); }   // settimane da lunedì 00:00 (ora del broker)
double Pip() { return (_Digits == 3 || _Digits == 5) ? _Point * 10 : _Point; }

int OnInit()
{
   SetIndexBuffer(0, BufVwap, INDICATOR_DATA);
   SetIndexBuffer(1, BufAnS, INDICATOR_DATA);
   SetIndexBuffer(2, BufAnL, INDICATOR_DATA);
   SetIndexBuffer(3, BufSigS, INDICATOR_DATA);
   SetIndexBuffer(4, BufSigL, INDICATOR_DATA);
   PlotIndexSetInteger(3, PLOT_ARROW, 234);
   PlotIndexSetInteger(4, PLOT_ARROW, 233);
   for(int p = 0; p < 5; p++) PlotIndexSetDouble(p, PLOT_EMPTY_VALUE, EMPTY_VALUE);
   hAtr = iATR(_Symbol, PERIOD_D1, InpAtrLen);
   hRsi = iRSI(_Symbol, _Period, InpRsiLen, PRICE_CLOSE);
   if(hAtr == INVALID_HANDLE || hRsi == INVALID_HANDLE) return INIT_FAILED;
   IndicatorSetString(INDICATOR_SHORTNAME, "Strategia Dani");
   if(InpPanels)
   {
      int sub = (int)ChartGetInteger(0, CHART_WINDOWS_TOTAL);
      hPanRsi = iCustom(_Symbol, _Period, "::Indicators\\StrategiaDani\\StrategiaDani_RSI.ex5", InpRsiLen, 14);
      if(hPanRsi != INVALID_HANDLE && ChartIndicatorAdd(0, sub, hPanRsi)) sub++;
      hPanAtr = iCustom(_Symbol, _Period, "::Indicators\\StrategiaDani\\StrategiaDani_ATR.ex5", InpAtrLen);
      if(hPanAtr != INVALID_HANDLE) ChartIndicatorAdd(0, sub, hPanAtr);
   }
   return INIT_SUCCEEDED;
}

void RemovePanel(string prefix)
{
   for(int w = (int)ChartGetInteger(0, CHART_WINDOWS_TOTAL) - 1; w > 0; w--)
      for(int k = ChartIndicatorsTotal(0, w) - 1; k >= 0; k--)
      {
         string n = ChartIndicatorName(0, w, k);
         if(StringFind(n, prefix) == 0) ChartIndicatorDelete(0, w, n);
      }
}
void OnDeinit(const int reason)
{
   ObjectsDeleteAll(0, "SDANI_");
   RemovePanel("Strategia Dani · RSI");
   RemovePanel("Strategia Dani · ATR");
}

// ATR dell'ultimo giorno CHIUSO prima della candela t
double AtrAt(datetime t)
{
   int sh = iBarShift(_Symbol, PERIOD_D1, t, false);
   if(sh < 0) return 0;
   double v[1];
   if(CopyBuffer(hAtr, 0, sh + 1, 1, v) != 1) return 0;
   return v[0];
}

void DrawTrade(int i, const datetime &time[], double entry, double sl, double tp, bool isShort)
{
   string id = "SDANI_" + IntegerToString((long)time[i]) + (isShort ? "S" : "L");
   datetime t2 = time[i] + PeriodSeconds() * 30;
   ObjectCreate(0, id + "_sl", OBJ_TREND, 0, time[i], sl, t2, sl);
   ObjectSetInteger(0, id + "_sl", OBJPROP_COLOR, clrRed);
   ObjectSetInteger(0, id + "_sl", OBJPROP_STYLE, STYLE_DASH);
   ObjectCreate(0, id + "_tp", OBJ_TREND, 0, time[i], tp, t2, tp);
   ObjectSetInteger(0, id + "_tp", OBJPROP_COLOR, clrLime);
   ObjectSetInteger(0, id + "_tp", OBJPROP_STYLE, STYLE_DASH);
   string tip = (isShort ? "SHORT " : "LONG ") + DoubleToString(entry, _Digits) + "  SL " + DoubleToString(sl, _Digits) + "  TP " + DoubleToString(tp, _Digits);
   ObjectSetString(0, id + "_sl", OBJPROP_TOOLTIP, tip);
   ObjectSetString(0, id + "_tp", OBJPROP_TOOLTIP, tip);
}

int OnCalculate(const int rates_total, const int prev_calculated, const datetime &time[],
                const double &open[], const double &high[], const double &low[], const double &close[],
                const long &tick_volume[], const long &volume[], const int &spread[])
{
   if(rates_total < 100) return 0;
   if(BarsCalculated(hRsi) < rates_total || BarsCalculated(hAtr) <= InpAtrLen) return prev_calculated;
   double rsi[];
   ArraySetAsSeries(rsi, false);
   if(CopyBuffer(hRsi, 0, 0, rates_total, rsi) != rates_total) return prev_calculated;

   // si ricalcola dall'inizio della settimana PRECEDENTE (serve il suo VWAP)
   // (al primo calcolo: ultime 6000 candele, circa 2 mesi in M15)
   static long lastWeek = -1;
   bool full = prev_calculated == 0 || WeekId(time[rates_total - 1]) != lastWeek;   // settimana nuova: ridisegno tutto
   lastWeek = WeekId(time[rates_total - 1]);
   int start = MathMax(0, rates_total - 6000), writeFrom = start;
   if(!full)
   {
      int i = rates_total - 1, changes = 0;
      while(i > 0 && changes < 2)
      {
         if(WeekId(time[i - 1]) != WeekId(time[i])) { changes++; if(changes == 1) writeFrom = i; }
         if(changes < 2) i--;
      }
      start = i;
   }
   else
   {
      ArrayInitialize(BufVwap, EMPTY_VALUE); ArrayInitialize(BufAnS, EMPTY_VALUE); ArrayInitialize(BufAnL, EMPTY_VALUE);
      ArrayInitialize(BufSigS, EMPTY_VALUE); ArrayInitialize(BufSigL, EMPTY_VALUE);
   }

   double sumPV = 0, sumV = 0, pPV = 0, pV = 0, prevVwap = EMPTY_VALUE, wLow = 0, wHigh = 0;
   int curWeek = rates_total - 1;
   while(curWeek > 0 && WeekId(time[curWeek - 1]) == WeekId(time[rates_total - 1])) curWeek--;
   int prevWeek = MathMax(curWeek - 1, 0);
   while(prevWeek > 0 && WeekId(time[prevWeek - 1]) == WeekId(time[MathMax(curWeek - 1, 0)])) prevWeek--;
   bool anomS = false, anomL = false, doneS = false, doneL = false;
   bool wantS = InpBias != BIAS_LONG, wantL = InpBias != BIAS_SHORT;
   double pip = Pip();

   for(int i = start; i < rates_total; i++)
   {
      bool newWeek = (i == start) || WeekId(time[i]) != WeekId(time[i - 1]);
      if(newWeek)
      {
         if(i != start) { pPV = sumPV; pV = sumV; }
         sumPV = 0; sumV = 0; wLow = low[i]; wHigh = high[i];
         anomS = anomL = doneS = doneL = false;
      }
      double v = (double)MathMax(tick_volume[i], 1);
      sumPV += (high[i] + low[i] + close[i]) / 3.0 * v;
      sumV += v;
      prevVwap = pV > 0 ? (pPV + sumPV) / (pV + sumV) : EMPTY_VALUE;   // VWAP ancorato alla settimana precedente, prosegue
      wLow = MathMin(wLow, low[i]);
      wHigh = MathMax(wHigh, high[i]);
      double a = AtrAt(time[i]);
      if(a > 0) { if(high[i] - wLow >= a) anomS = true; if(wHigh - low[i] >= a) anomL = true; }

      if(i < writeFrom) continue;      // settimana precedente: serve solo per il suo VWAP
      // una sola linea: dall'inizio della settimana precedente fino ad adesso
      BufVwap[i] = i >= curWeek ? prevVwap : (i >= prevWeek ? sumPV / sumV : EMPTY_VALUE);
      bool cur = i >= curWeek;        // livelli di anomalia solo per la settimana in corso
      BufAnS[i] = (cur && wantS && a > 0) ? wLow + a : EMPTY_VALUE;
      BufAnL[i] = (cur && wantL && a > 0) ? wHigh - a : EMPTY_VALUE;
      BufSigS[i] = EMPTY_VALUE;
      BufSigL[i] = EMPTY_VALUE;
      if(i == rates_total - 1 || prevVwap == EMPTY_VALUE || a <= 0) continue;   // solo candele chiuse

      double dist = a + InpSpread * pip;
      if(wantS && !doneS && anomS && close[i] > prevVwap && rsi[i] >= InpRsiShort)
      {
         doneS = true;
         BufSigS[i] = high[i] + 10 * _Point;
         DrawTrade(i, time, close[i], close[i] + dist, close[i] - dist * InpRR, true);
         if(InpAlert && i == rates_total - 2 && lastAlert != time[i])
         {
            lastAlert = time[i];
            string msg = "Strategia Dani: SHORT " + _Symbol + " a " + DoubleToString(close[i], _Digits);
            Alert(msg); SendNotification(msg);
         }
      }
      if(wantL && !doneL && anomL && close[i] < prevVwap && rsi[i] <= InpRsiLong)
      {
         doneL = true;
         BufSigL[i] = low[i] - 10 * _Point;
         DrawTrade(i, time, close[i], close[i] - dist, close[i] + dist * InpRR, false);
         if(InpAlert && i == rates_total - 2 && lastAlert != time[i])
         {
            lastAlert = time[i];
            string msg = "Strategia Dani: LONG " + _Symbol + " a " + DoubleToString(close[i], _Digits);
            Alert(msg); SendNotification(msg);
         }
      }
   }
   // numeri tondi: passo in base all'ATR (100 / 50 / 25 pips)
   if(InpRound)
   {
      double a = AtrAt(time[rates_total - 1]), c = close[rates_total - 1];
      if(a > 0)
      {
         double ap = a / pip, step = (ap >= 50 ? 100 : ap >= 25 ? 50 : 25) * pip;
         double up = MathCeil(c / step) * step, dn = MathFloor(c / step) * step;
         ObjectCreate(0, "SDANI_round_up", OBJ_HLINE, 0, 0, up); ObjectSetDouble(0, "SDANI_round_up", OBJPROP_PRICE, up);
         ObjectSetInteger(0, "SDANI_round_up", OBJPROP_COLOR, clrMediumOrchid);
         ObjectCreate(0, "SDANI_round_dn", OBJ_HLINE, 0, 0, dn); ObjectSetDouble(0, "SDANI_round_dn", OBJPROP_PRICE, dn);
         ObjectSetInteger(0, "SDANI_round_dn", OBJPROP_COLOR, clrAqua);
      }
   }
   return rates_total;
}

