//+------------------------------------------------------------------+
//| Strategia Dani · RSI — pannello sotto il grafico (MT5)            |
//+------------------------------------------------------------------+
#property indicator_separate_window
#property indicator_minimum 0
#property indicator_maximum 100
#property indicator_level1 75
#property indicator_level2 25
#property indicator_level3 50
#property indicator_levelcolor clrSilver
#property indicator_levelstyle STYLE_DOT
#property indicator_buffers 2
#property indicator_plots   2
#property indicator_label1 "RSI"
#property indicator_type1  DRAW_LINE
#property indicator_color1 clrMediumPurple
#property indicator_label2 "Media"
#property indicator_type2  DRAW_LINE
#property indicator_color2 clrGold
input int InpLen = 9;    // Periodi (4, 9 o 14)
input int InpMa  = 14;   // Media dell'RSI
double R[], M[]; int h;
int OnInit(){ SetIndexBuffer(0,R); SetIndexBuffer(1,M); h=iRSI(_Symbol,_Period,InpLen,PRICE_CLOSE);
  IndicatorSetString(INDICATOR_SHORTNAME,"Strategia Dani · RSI("+IntegerToString(InpLen)+")"); return h==INVALID_HANDLE?INIT_FAILED:INIT_SUCCEEDED; }
int OnCalculate(const int n,const int prev,const int begin,const double &price[])
{
  if(BarsCalculated(h)<n) return prev;
  if(CopyBuffer(h,0,0,n,R)!=n) return prev;
  for(int i=MathMax(prev-1,0);i<n;i++){ double s=0; int c=0; for(int k=0;k<InpMa && i-k>=0;k++){ s+=R[i-k]; c++; } M[i]=c?s/c:EMPTY_VALUE; }
  return n;
}
