//+------------------------------------------------------------------+
//| Strategia Dani · ATR — ATR(50) giornaliero in pips (MT5)          |
//+------------------------------------------------------------------+
#property indicator_separate_window
#property indicator_buffers 1
#property indicator_plots   1
#property indicator_label1 "ATR D1 (pips)"
#property indicator_type1  DRAW_LINE
#property indicator_color1 clrFireBrick
#property indicator_width1 2
input int InpLen = 50;   // Periodi (giornaliero)
double A[]; int h;
int OnInit(){ SetIndexBuffer(0,A); h=iATR(_Symbol,PERIOD_D1,InpLen); IndicatorSetInteger(INDICATOR_DIGITS,1);
  IndicatorSetString(INDICATOR_SHORTNAME,"Strategia Dani · ATR("+IntegerToString(InpLen)+") D1 pips"); return h==INVALID_HANDLE?INIT_FAILED:INIT_SUCCEEDED; }
int OnCalculate(const int n,const int prev,const datetime &time[],const double &o[],const double &hi[],const double &lo[],const double &c[],const long &tv[],const long &v[],const int &sp[])
{
  if(BarsCalculated(h)<=InpLen) return prev;
  double pip=(_Digits==3||_Digits==5)?_Point*10:_Point;
  for(int i=MathMax(prev-1,0);i<n;i++){ int sh=iBarShift(_Symbol,PERIOD_D1,time[i],false); double b[1];
    A[i]=(sh>=0 && CopyBuffer(h,0,sh,1,b)==1)?b[0]/pip:EMPTY_VALUE; }
  return n;
}
