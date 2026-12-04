//+------------------------------------------------------------------+
//| TvwsSignalReceiver.mq5                                           |
//| Sample receiver for tradingview_ws "Signal out" (file bridge).   |
//|                                                                  |
//| The app writes one JSON file per signal into                     |
//|   <Terminal>\Common\Files\tvws\inbox\<ms>_<id>.json              |
//| This EA polls that folder, trades (or only logs, by default),    |
//| and moves each file to tvws\done\ so it is never read twice.     |
//| For every signal it writes a report to tvws\outbox\<id>.json     |
//| (quote at receipt, fill price/time, volume, P/L, reason) that the |
//| app reads back: Execution Mirror (slippage, spread, latency).     |
//| It also reports every exit of a position it opened (stop, target, |
//| manual close, opposite signal) to tvws\outbox\x_<deal>.json, so  |
//| the app can draw the real trade on the TradingView chart.         |
//|                                                                  |
//| Stops / targets: a signal may carry sl / tp levels computed on    |
//| the TradingView symbol (e.g. ES). They are moved by the basis:    |
//|   broker level = level + (broker mid at price_time - price)       |
//| using this broker's tick history at the moment the signal's price |
//| was true (bar close), so a US500 stop lands on the same market    |
//| structure as the ES stop even if the signal arrives late.         |
//|                                                                  |
//| SAFETY: InpDryRun = true by default - it only prints what it     |
//| would do. Test on a DEMO account. You alone are responsible for  |
//| trades this EA places. Not financial advice.                     |
//+------------------------------------------------------------------+
#property copyright "tradingview_ws"
#property version   "1.30"

#include <Trade\Trade.mqh>

//--- inputs
input bool   InpDryRun          = true;               // Dry run: log only, never trade
input string InpSymbolMap       = "";                 // Map signal root -> broker symbol, e.g. "ES=US500,NQ=US100,XAUUSD=GOLD"
input string InpAllowedRoots    = "";                 // Only these roots, e.g. "ES,XAUUSD" (empty = all)
input double InpLots            = 0.10;               // Fixed lots (used when risk % is 0)
enum ENUM_LEVEL_ANCHOR
  {
   ANCHOR_BASIS    = 0,                               // Same market level (+ basis at the signal's time)
   ANCHOR_DISTANCE = 1                                // Same distance from my fill
  };

input double InpRiskPercent     = 0.0;                // Risk % of equity per trade (needs a stop)
input bool   InpUseSignalLevels = true;               // Use the signal's sl / tp when it has them
input ENUM_LEVEL_ANCHOR InpLevelAnchor = ANCHOR_BASIS; // How to move the signal's levels to this symbol
input double InpMaxBasisPct     = 3.0;                // Skip if broker vs TradingView differ more than this % (wrong map?)
input int    InpStopPoints      = 0;                  // Stop loss in points when the signal has none (0 = none)
input int    InpTakePoints      = 0;                  // Take profit in points when the signal has none (0 = none)
input int    InpMaxSpreadPoints = 0;                  // Skip if spread is wider (0 = no check)
input bool   InpCloseOpposite   = true;               // buy closes shorts first, sell closes longs first
input bool   InpOnePosition     = true;               // Skip a buy/sell if a position in that direction is already open
input ulong  InpMagic           = 26120201;           // Magic number of this EA's positions
input int    InpSlippagePoints  = 20;                 // Max deviation in points
input int    InpPollMs          = 500;                // Poll interval (ms)
input int    InpMaxAgeSec       = 0;                  // Extra age limit from bar close (0 = only the signal's expires_at)

const string INBOX = "tvws\\inbox\\";
const string DONE  = "tvws\\done\\";
const string OUTBOX = "tvws\\outbox\\";
const string EA_VERSION = "1.30";

//--- execution report of the signal being handled (reset per signal)
string R_status, R_reason, R_sym, R_basisSrc;
double R_bid, R_ask, R_point, R_tickSize, R_tickValue, R_fill, R_vol, R_profit, R_sl, R_tp, R_basis;
long   R_quoteMs, R_fillMs, R_received;           // GMT ms
ulong  R_ticket;
uint   R_retcode;
int    R_closed;

CTrade trade;
string g_seen[];                                       // ids already handled (in case a file cannot be moved)
ulong  g_exitSent[];                                   // exit deals already reported (the app de-duplicates too)
ulong  g_lastSweep = 0;
const ulong EXIT_SWEEP_MS = 5000;
const int EXIT_LOOKBACK_DAYS = 30;                     // entries older than this are not matched

//+------------------------------------------------------------------+
int OnInit()
  {
   FolderCreate("tvws", FILE_COMMON);
   FolderCreate("tvws\\inbox", FILE_COMMON);
   FolderCreate("tvws\\done", FILE_COMMON);
   FolderCreate("tvws\\outbox", FILE_COMMON);
   CalibrateClock();
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(InpSlippagePoints);
   if(!EventSetMillisecondTimer(MathMax(100, InpPollMs)))
      return(INIT_FAILED);
   PrintFormat("tvws receiver started (%s). Watching Common\\Files\\%s", InpDryRun ? "DRY RUN" : "LIVE", INBOX);
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason) { EventKillTimer(); }

//+------------------------------------------------------------------+
void OnTimer()
  {
   if(GetTickCount64() - g_lastSweep >= EXIT_SWEEP_MS)
     {
      g_lastSweep = GetTickCount64();
      SweepExits();
     }
   string name;
   long h = FileFindFirst(INBOX + "*.json", name, FILE_COMMON);
   if(h == INVALID_HANDLE)
      return;
   string files[];
   do { int n = ArraySize(files); ArrayResize(files, n + 1); files[n] = name; }
   while(FileFindNext(h, name));
   FileFindClose(h);
   ArraySort(files);                                   // names start with the creation time in ms
   for(int i = 0; i < ArraySize(files); i++)
      HandleFile(files[i]);
  }

//+------------------------------------------------------------------+
void HandleFile(const string fname)
  {
   string js = ReadAll(INBOX + fname);
   if(js == "")
      return;                                          // being written / locked: try again next tick
   string id = JsonStr(js, "id");
   if(id == "" || Seen(id)) { Finish(fname, "dup_"); return; }
   Remember(id);
   ResetReport();

   string action = JsonStr(js, "action");
   string root   = JsonStr(js, "root");
   string tvsym  = JsonStr(js, "symbol");
   double expires = JsonNum(js, "expires_at");
   double barTime = JsonNum(js, "bar_time");
   bool   isTest  = JsonBool(js, "test");
   double now = (double)TimeGMT();

   string st;
   if(isTest)
     { PrintFormat("tvws test signal %s received - not traded", id); st = "test"; }
   else if(expires > 0 && now > expires)
     {
      R_reason = StringFormat("expired %.0fs ago", now - expires);
      PrintFormat("tvws %s %s %s %s - skipped", id, root, action, R_reason); st = "expired";
     }
   else if(InpMaxAgeSec > 0 && barTime > 0 && now - barTime > InpMaxAgeSec)
     { R_reason = StringFormat("older than %ds", InpMaxAgeSec); PrintFormat("tvws %s %s - skipped", id, R_reason); st = "expired"; }
   else if(!RootAllowed(root))
     { R_reason = "root " + root + " not allowed"; PrintFormat("tvws %s %s - skipped", id, R_reason); st = "skipped"; }
   else
     {
      R_sym = MapSymbol(root, tvsym);
      if(R_sym == "")
        {
         R_reason = StringFormat("no broker symbol for %s (%s) - add it to InpSymbolMap", root, tvsym);
         PrintFormat("tvws %s: %s", id, R_reason); st = "nosym";
        }
      else
         st = Execute(id, R_sym, action, js);
     }
   R_status = st;
   WriteReport(id);
   string prefix = "";
   if(st == "test") prefix = "test_";
   else if(st == "expired") prefix = "expired_";
   else if(st == "skipped") prefix = "skip_";
   else if(st == "nosym") prefix = "nosym_";
   else if(st == "failed" || st == "no_quote") prefix = "fail_";
   Finish(fname, prefix);
  }

//+------------------------------------------------------------------+
//| returns the report status: filled | closed | dry_run | skipped |   |
//| failed | no_quote                                                 |
//+------------------------------------------------------------------+
string Execute(const string id, const string sym, const string action, const string js)
  {
   string tag = "tvws:" + StringSubstr(id, 0, 8);
   MqlTick tk;
   if(!SymbolInfoTick(sym, tk) || tk.bid <= 0 || tk.ask <= 0)
     {
      R_reason = "no quote for " + sym + " - open it in Market Watch / check trading hours";
      PrintFormat("tvws %s: %s", id, R_reason);
      return "no_quote";
     }
   R_bid = tk.bid; R_ask = tk.ask;
   R_quoteMs = (long)tk.time_msc - ServerOffsetSec() * 1000;
   R_point = SymbolInfoDouble(sym, SYMBOL_POINT);
   R_tickSize = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_SIZE);
   R_tickValue = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_VALUE);

   if(action == "close_long" || action == "close_short" || action == "close_all")
     {
      bool ok = true;
      if(action != "close_short") ok = CloseSide(sym, POSITION_TYPE_BUY, tag) && ok;
      if(action != "close_long")  ok = CloseSide(sym, POSITION_TYPE_SELL, tag) && ok;   // both sides always run
      if(!ok) return "failed";
      if(R_closed == 0) { R_reason = "no open position"; return "skipped"; }
      return InpDryRun ? "dry_run" : "closed";
     }
   if(action != "buy" && action != "sell")
     { R_reason = "unknown action '" + action + "'"; PrintFormat("tvws %s: %s", id, R_reason); return "failed"; }

   bool isBuy = action == "buy";
   if(InpCloseOpposite)
      CloseSide(sym, isBuy ? POSITION_TYPE_SELL : POSITION_TYPE_BUY, tag);
   if(InpOnePosition && CountSide(sym, isBuy ? POSITION_TYPE_BUY : POSITION_TYPE_SELL) > 0)
     { R_reason = action + " position already open"; PrintFormat("tvws %s: %s on %s - skipped", id, R_reason, sym); return "skipped"; }

   if(InpMaxSpreadPoints > 0 && R_point > 0)
     {
      int spread = (int)MathRound((tk.ask - tk.bid) / R_point);
      if(spread > InpMaxSpreadPoints)
        { R_reason = StringFormat("spread %d > %d points", spread, InpMaxSpreadPoints); PrintFormat("tvws %s: %s on %s - skipped", id, R_reason, sym); return "skipped"; }
     }

   int    digits = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
   double price = isBuy ? tk.ask : tk.bid;
   double sl = 0, tp = 0;
   double sigSl = JsonNum(js, "sl"), sigTp = JsonNum(js, "tp"), sigPx = JsonNum(js, "price");
   if(InpUseSignalLevels && sigPx > 0 && (sigSl > 0 || sigTp > 0))
     {
      // basis = broker mid - TradingView price, both at the signal's price_time when the tick history has it
      double mid = (tk.bid + tk.ask) / 2.0, then = 0;
      R_basisSrc = "now";
      if(InpLevelAnchor == ANCHOR_BASIS && MidAt(sym, (long)JsonNum(js, "price_time"), then))
        { mid = then; R_basisSrc = "tick"; }
      R_basis = mid - sigPx;
      if(InpMaxBasisPct > 0 && MathAbs(R_basis) / sigPx * 100.0 > InpMaxBasisPct)
        {
         R_reason = StringFormat("%s %s vs signal %s differ %.2f%% > %.2f%% - check InpSymbolMap", sym,
                                 DoubleToString(mid, digits), DoubleToString(sigPx, digits), MathAbs(R_basis) / sigPx * 100.0, InpMaxBasisPct);
         PrintFormat("tvws %s: %s - skipped", id, R_reason);
         return "skipped";
        }
      if(InpLevelAnchor == ANCHOR_DISTANCE)
        {
         R_basisSrc = "distance";
         if(sigSl > 0) sl = price - (sigPx - sigSl);
         if(sigTp > 0) tp = price + (sigTp - sigPx);
        }
      else
        {
         if(sigSl > 0) sl = sigSl + R_basis;
         if(sigTp > 0) tp = sigTp + R_basis;
        }
     }
   else
     {
      if(InpStopPoints > 0) sl = isBuy ? price - InpStopPoints * R_point : price + InpStopPoints * R_point;
      if(InpTakePoints > 0) tp = isBuy ? price + InpTakePoints * R_point : price - InpTakePoints * R_point;
     }
   sl = RoundTick(sym, sl, digits);
   tp = RoundTick(sym, tp, digits);
   // the broker rejects stops on the wrong side or closer than its stops level
   double minGap = (double)SymbolInfoInteger(sym, SYMBOL_TRADE_STOPS_LEVEL) * R_point;
   if(sl > 0 && (isBuy ? sl >= tk.bid - minGap : sl <= tk.ask + minGap))
     {
      R_reason = StringFormat("price %s already at / past the stop %s", DoubleToString(isBuy ? tk.bid : tk.ask, digits), DoubleToString(sl, digits));
      PrintFormat("tvws %s: %s on %s - skipped", id, R_reason, sym);
      return "skipped";
     }
   if(tp > 0 && (isBuy ? tp <= tk.ask + minGap : tp >= tk.bid - minGap))
     {
      R_reason = StringFormat("price %s already at / past the target %s", DoubleToString(isBuy ? tk.ask : tk.bid, digits), DoubleToString(tp, digits));
      PrintFormat("tvws %s: %s on %s - skipped", id, R_reason, sym);
      return "skipped";
     }
   R_sl = sl; R_tp = tp;
   double lots = Lots(sym, sl > 0 ? MathAbs(price - sl) : 0);
   if(lots <= 0)
     { R_reason = "lot size is 0 - check InpLots / InpRiskPercent and the symbol's minimum lot"; PrintFormat("tvws %s: %s (%s)", id, R_reason, sym); return "failed"; }
   R_vol = lots;

   PrintFormat("tvws %s: %s %.2f %s @ %s sl=%s tp=%s basis=%s (%s)%s", id, action, lots, sym, DoubleToString(price, digits),
               DoubleToString(sl, digits), DoubleToString(tp, digits), DoubleToString(R_basis, digits), R_basisSrc,
               InpDryRun ? " (dry run)" : "");
   if(InpDryRun)
     { R_fill = price; return "dry_run"; }
   bool sent = isBuy ? trade.Buy(lots, sym, 0, sl, tp, tag) : trade.Sell(lots, sym, 0, sl, tp, tag);
   R_retcode = trade.ResultRetcode();
   if(!sent || (R_retcode != TRADE_RETCODE_DONE && R_retcode != TRADE_RETCODE_PLACED))
     {
      R_reason = StringFormat("order failed retcode=%u %s", R_retcode, trade.ResultRetcodeDescription());
      PrintFormat("tvws %s: %s", id, R_reason);
      return "failed";
     }
   R_ticket = trade.ResultOrder();
   R_fill = trade.ResultPrice();
   R_vol = trade.ResultVolume() > 0 ? trade.ResultVolume() : lots;
   R_fillMs = GmtMs();
   ReadDeal(trade.ResultDeal(), true);
   return "filled";
  }

//+------------------------------------------------------------------+
//| broker deal -> exact fill price / time (GMT ms) / costs           |
//+------------------------------------------------------------------+
void ReadDeal(const ulong deal, const bool isEntry)
  {
   if(deal == 0 || !HistoryDealSelect(deal))
      return;
   double cost = HistoryDealGetDouble(deal, DEAL_COMMISSION) + HistoryDealGetDouble(deal, DEAL_SWAP) +
                 HistoryDealGetDouble(deal, DEAL_FEE);
   if(isEntry)
     {
      double px = HistoryDealGetDouble(deal, DEAL_PRICE);
      if(px > 0) R_fill = px;
      R_fillMs = HistoryDealGetInteger(deal, DEAL_TIME_MSC) - ServerOffsetSec() * 1000;
      R_profit += cost;
     }
   else
      R_profit += HistoryDealGetDouble(deal, DEAL_PROFIT) + cost;
  }

//+------------------------------------------------------------------+
//| GMT in ms: TimeGMT() has 1 s resolution, so anchor it at a second |
//| boundary and add GetTickCount64() (re-anchored every 10 minutes)  |
//+------------------------------------------------------------------+
long g_gmtBase = 0;
ulong g_tickBase = 0;

void CalibrateClock()
  {
   datetime t0 = TimeGMT();
   ulong start = GetTickCount64();
   while(TimeGMT() == t0 && GetTickCount64() - start < 1100) { }   // wait for the next second (<= 1 s, once)
   g_gmtBase = (long)TimeGMT() * 1000;
   g_tickBase = GetTickCount64();
  }

long GmtMs()
  {
   if(g_tickBase == 0 || GetTickCount64() - g_tickBase > 600000)
      CalibrateClock();
   return g_gmtBase + (long)(GetTickCount64() - g_tickBase);
  }

// broker server time - GMT, rounded to 15 minutes (server clocks are whole-zone offsets)
long ServerOffsetSec()
  {
   long d = (long)(TimeTradeServer() - TimeGMT());
   return (long)MathRound(d / 900.0) * 900;
  }

//+------------------------------------------------------------------+
//| broker mid at a GMT unix time, from this terminal's tick history |
//| (last tick in the 2 minutes up to that time). false = not known. |
//+------------------------------------------------------------------+
bool MidAt(const string sym, const long gmtSec, double &mid)
  {
   if(gmtSec <= 0)
      return false;
   ulong to = (ulong)(gmtSec + ServerOffsetSec()) * 1000;
   MqlTick ticks[];
   int n = CopyTicksRange(sym, ticks, COPY_TICKS_INFO, to - 120000, to);
   for(int i = n - 1; i >= 0; i--)
      if(ticks[i].bid > 0 && ticks[i].ask > 0)
        { mid = (ticks[i].bid + ticks[i].ask) / 2.0; return true; }
   return false;
  }

double RoundTick(const string sym, const double px, const int digits)
  {
   if(px <= 0)
      return 0;
   double ts = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_SIZE);
   return NormalizeDouble(ts > 0 ? MathRound(px / ts) * ts : px, digits);
  }

//+------------------------------------------------------------------+
//| lots: fixed, or risk % of equity over the stop distance (price)  |
//+------------------------------------------------------------------+
double Lots(const string sym, const double stopDist)
  {
   double vmin = SymbolInfoDouble(sym, SYMBOL_VOLUME_MIN);
   double vmax = SymbolInfoDouble(sym, SYMBOL_VOLUME_MAX);
   double step = SymbolInfoDouble(sym, SYMBOL_VOLUME_STEP);
   double lots = InpLots;
   if(InpRiskPercent > 0 && stopDist > 0)
     {
      double tickValue = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_VALUE);
      double tickSize  = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_SIZE);
      if(tickValue <= 0 || tickSize <= 0)
         return 0;
      double lossPerLot = stopDist / tickSize * tickValue;
      lots = AccountInfoDouble(ACCOUNT_EQUITY) * InpRiskPercent / 100.0 / lossPerLot;
     }
   if(step > 0) lots = MathFloor(lots / step) * step;
   if(lots < vmin) return 0;                            // risk too small for the minimum lot: do not round up
   return MathMin(lots, vmax);
  }

int CountSide(const string sym, const ENUM_POSITION_TYPE side)
  {
   int n = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = PositionGetTicket(i);
      if(t == 0) continue;
      if(PositionGetString(POSITION_SYMBOL) == sym && (ulong)PositionGetInteger(POSITION_MAGIC) == InpMagic &&
         (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == side)
         n++;
     }
   return n;
  }

bool CloseSide(const string sym, const ENUM_POSITION_TYPE side, const string tag)
  {
   bool ok = true;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = PositionGetTicket(i);
      if(t == 0) continue;
      if(PositionGetString(POSITION_SYMBOL) != sym || (ulong)PositionGetInteger(POSITION_MAGIC) != InpMagic ||
         (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) != side)
         continue;
      PrintFormat("%s: close #%I64u %s %s%s", tag, t, sym, side == POSITION_TYPE_BUY ? "long" : "short", InpDryRun ? " (dry run)" : "");
      R_closed++;
      if(InpDryRun)
        { R_profit += PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP); continue; }   // estimate
      if(!trade.PositionClose(t))
        { ok = false; R_retcode = trade.ResultRetcode(); R_reason = StringFormat("close #%I64u failed retcode=%u", t, R_retcode); PrintFormat("%s: %s", tag, R_reason); }
      else
         ReadDeal(trade.ResultDeal(), false);
     }
   return ok;
  }

//+------------------------------------------------------------------+
string MapSymbol(const string root, const string tvsym)
  {
   string pairs[];
   int n = StringSplit(InpSymbolMap, ',', pairs);
   for(int i = 0; i < n; i++)
     {
      string kv[];
      if(StringSplit(pairs[i], '=', kv) != 2) continue;
      string k = kv[0], v = kv[1];
      StringTrimLeft(k); StringTrimRight(k); StringTrimLeft(v); StringTrimRight(v);
      if(k == root || k == tvsym)
         return SymbolSelect(v, true) ? v : "";
     }
   return SymbolSelect(root, true) ? root : "";         // same name at the broker (e.g. XAUUSD, BTCUSD)
  }

bool RootAllowed(const string root)
  {
   if(InpAllowedRoots == "") return true;
   string parts[];
   int n = StringSplit(InpAllowedRoots, ',', parts);
   for(int i = 0; i < n; i++)
     {
      string p = parts[i];
      StringTrimLeft(p); StringTrimRight(p);
      if(p == root) return true;
     }
   return false;
  }

//+------------------------------------------------------------------+
//| execution report -> tvws\outbox\<id>.json (read by the app)       |
//+------------------------------------------------------------------+
void ResetReport()
  {
   R_status = ""; R_reason = ""; R_sym = ""; R_basisSrc = ""; R_sl = 0; R_tp = 0; R_basis = 0;
   R_bid = 0; R_ask = 0; R_point = 0; R_tickSize = 0; R_tickValue = 0; R_fill = 0; R_vol = 0; R_profit = 0;
   R_quoteMs = 0; R_fillMs = 0; R_received = GmtMs();
   R_ticket = 0; R_retcode = 0; R_closed = 0;
  }

string JEsc(const string v)
  {
   string out = "";
   for(int i = 0; i < StringLen(v); i++)
     {
      ushort c = StringGetCharacter(v, i);
      if(c == '"' || c == '\\') out += "\\" + ShortToString(c);
      else if(c < 32 || c > 126) out += " ";          // keep the file plain ASCII
      else out += ShortToString(c);
     }
   return out;
  }

string JS(const string k, const string v) { return "\"" + k + "\":\"" + JEsc(v) + "\""; }
string JN(const string k, const double v, const int d) { return "\"" + k + "\":" + DoubleToString(v, d); }
string JL(const string k, const long v) { return "\"" + k + "\":" + IntegerToString(v); }

void WriteReport(const string id)
  {
   long mode = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   string account = mode == ACCOUNT_TRADE_MODE_DEMO ? "demo" : mode == ACCOUNT_TRADE_MODE_CONTEST ? "contest" : "real";
   string js = "{\"v\":1," + JS("id", id) + "," + JS("status", R_status) + "," + JS("reason", R_reason) + "," +
               JS("symbol", R_sym) + "," + JS("account", account) + "," + JS("ea", EA_VERSION) + "," +
               "\"dry_run\":" + (InpDryRun ? "true" : "false") + "," +
               JN("bid", R_bid, 10) + "," + JN("ask", R_ask, 10) + "," + JL("quote_ms", R_quoteMs) + "," +
               JN("received_at", R_received / 1000.0, 3) + "," + JN("fill_price", R_fill, 10) + "," + JL("fill_ms", R_fillMs) + "," +
               JN("volume", R_vol, 4) + "," + JN("profit", R_profit, 2) + "," + JL("ticket", (long)R_ticket) + "," +
               JL("retcode", (long)R_retcode) + "," + JN("point", R_point, 10) + "," + JN("tick_size", R_tickSize, 10) + "," +
               JN("tick_value", R_tickValue, 10) + "," + JL("closed", R_closed) + "," +
               JN("sl", R_sl, 10) + "," + JN("tp", R_tp, 10) + "," + JN("basis", R_basis, 10) + "," + JS("basis_src", R_basisSrc) + "}";
   string tmp = OUTBOX + id + ".tmp";
   int f = FileOpen(tmp, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON);
   if(f == INVALID_HANDLE)
     { PrintFormat("tvws %s: cannot write report (%d)", id, GetLastError()); return; }
   FileWriteString(f, js);
   FileClose(f);
   if(!FileMove(tmp, FILE_COMMON, OUTBOX + id + ".json", FILE_COMMON | FILE_REWRITE))
      PrintFormat("tvws %s: cannot publish report (%d)", id, GetLastError());
  }

//+------------------------------------------------------------------+
//| exits of this EA's positions -> tvws\outbox\x_<deal>.json        |
//| A position is ours when its entry deal has our magic and the      |
//| "tvws:<first 8 chars of the signal id>" comment set in Execute.   |
//| Scans history (not OnTradeTransaction) so exits that happened     |
//| while the EA was off are reported when it starts again.           |
//+------------------------------------------------------------------+
bool ExitSent(const ulong deal)
  {
   for(int i = ArraySize(g_exitSent) - 1; i >= 0; i--)
      if(g_exitSent[i] == deal) return true;
   return false;
  }

string ExitReason(const long r)
  {
   switch((int)r)
     {
      case DEAL_REASON_SL:     return "sl";
      case DEAL_REASON_TP:     return "tp";
      case DEAL_REASON_SO:     return "so";
      case DEAL_REASON_EXPERT: return "ea";
      case DEAL_REASON_CLIENT:
      case DEAL_REASON_MOBILE:
      case DEAL_REASON_WEB:    return "manual";
     }
   return "other";
  }

void SweepExits()
  {
   datetime now = TimeCurrent();
   if(!HistorySelect(now - EXIT_LOOKBACK_DAYS * 86400, now + 86400))
      return;
   int n = HistoryDealsTotal();
   long   posIds[];
   string refs[];
   long   sides[];
   for(int i = 0; i < n; i++)                          // pass 1: entries of our positions
     {
      ulong d = HistoryDealGetTicket(i);
      if(HistoryDealGetInteger(d, DEAL_ENTRY) != DEAL_ENTRY_IN || HistoryDealGetInteger(d, DEAL_MAGIC) != (long)InpMagic)
         continue;
      string c = HistoryDealGetString(d, DEAL_COMMENT);
      if(StringFind(c, "tvws:") != 0 || StringLen(c) < 13)
         continue;
      int k = ArraySize(posIds);
      ArrayResize(posIds, k + 1); ArrayResize(refs, k + 1); ArrayResize(sides, k + 1);
      posIds[k] = HistoryDealGetInteger(d, DEAL_POSITION_ID);
      refs[k] = StringSubstr(c, 5, 8);
      sides[k] = HistoryDealGetInteger(d, DEAL_TYPE) == DEAL_TYPE_BUY ? 1 : -1;
     }
   if(ArraySize(posIds) == 0)
      return;
   long mode = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   string account = mode == ACCOUNT_TRADE_MODE_DEMO ? "demo" : mode == ACCOUNT_TRADE_MODE_CONTEST ? "contest" : "real";
   for(int i = 0; i < n; i++)                          // pass 2: their exits
     {
      ulong d = HistoryDealGetTicket(i);
      long e = HistoryDealGetInteger(d, DEAL_ENTRY);
      if(e != DEAL_ENTRY_OUT && e != DEAL_ENTRY_OUT_BY && e != DEAL_ENTRY_INOUT)
         continue;
      if(ExitSent(d))
         continue;
      long pos = HistoryDealGetInteger(d, DEAL_POSITION_ID);
      int k = -1;
      for(int j = 0; j < ArraySize(posIds); j++)
         if(posIds[j] == pos) { k = j; break; }
      if(k < 0)
         continue;
      double profit = HistoryDealGetDouble(d, DEAL_PROFIT) + HistoryDealGetDouble(d, DEAL_COMMISSION) +
                      HistoryDealGetDouble(d, DEAL_SWAP) + HistoryDealGetDouble(d, DEAL_FEE);
      string js = "{\"v\":1,\"event\":\"exit\"," + JS("ref", refs[k]) + "," + JL("deal", (long)d) + "," + JL("position", pos) + "," +
                  JS("symbol", HistoryDealGetString(d, DEAL_SYMBOL)) + "," + JS("account", account) + "," + JS("ea", EA_VERSION) + "," +
                  JS("side", sides[k] > 0 ? "long" : "short") + "," +
                  JN("price", HistoryDealGetDouble(d, DEAL_PRICE), 10) + "," +
                  JL("time_ms", HistoryDealGetInteger(d, DEAL_TIME_MSC) - ServerOffsetSec() * 1000) + "," +
                  JN("volume", HistoryDealGetDouble(d, DEAL_VOLUME), 4) + "," + JN("profit", profit, 2) + "," +
                  JS("reason", ExitReason(HistoryDealGetInteger(d, DEAL_REASON))) + "," +
                  JS("comment", HistoryDealGetString(d, DEAL_COMMENT)) + "}";
      string name = OUTBOX + "x_" + IntegerToString((long)d);
      int f = FileOpen(name + ".tmp", FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON);
      if(f == INVALID_HANDLE)
         continue;
      FileWriteString(f, js);
      FileClose(f);
      if(FileMove(name + ".tmp", FILE_COMMON, name + ".json", FILE_COMMON | FILE_REWRITE))
        {
         int m = ArraySize(g_exitSent);
         ArrayResize(g_exitSent, m + 1);
         g_exitSent[m] = d;
        }
     }
  }

//+------------------------------------------------------------------+
//| files                                                            |
//+------------------------------------------------------------------+
string ReadAll(const string path)
  {
   int f = FileOpen(path, FILE_READ | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ);
   if(f == INVALID_HANDLE)
      return "";
   string s = "";
   while(!FileIsEnding(f))
      s += FileReadString(f);
   FileClose(f);
   return s;
  }

void Finish(const string fname, const string prefix)
  {
   if(!FileMove(INBOX + fname, FILE_COMMON, DONE + prefix + fname, FILE_COMMON | FILE_REWRITE))
      FileDelete(INBOX + fname, FILE_COMMON);          // never handle the same file twice
  }

bool Seen(const string id)
  {
   for(int i = ArraySize(g_seen) - 1; i >= 0; i--)
      if(g_seen[i] == id) return true;
   return false;
  }

void Remember(const string id)
  {
   int n = ArraySize(g_seen);
   if(n >= 500) { ArrayRemove(g_seen, 0, 100); n = ArraySize(g_seen); }
   ArrayResize(g_seen, n + 1);
   g_seen[n] = id;
  }

//+------------------------------------------------------------------+
//| minimal JSON readers for the flat, compact signal body           |
//| (keys are unique at top level: v, id, test, symbol, root, ...)   |
//+------------------------------------------------------------------+
string JsonStr(const string js, const string key)
  {
   string pat = "\"" + key + "\":\"";
   int i = StringFind(js, pat);
   if(i < 0) return "";
   i += StringLen(pat);
   string out = "";
   for(int k = i; k < StringLen(js); k++)
     {
      ushort c = StringGetCharacter(js, k);
      if(c == '\\') { k++; out += ShortToString(StringGetCharacter(js, k)); continue; }
      if(c == '"') break;
      out += ShortToString(c);
     }
   return out;
  }

double JsonNum(const string js, const string key)
  {
   string pat = "\"" + key + "\":";
   int i = StringFind(js, pat);
   if(i < 0) return 0;
   i += StringLen(pat);
   int k = i;
   while(k < StringLen(js))
     {
      ushort c = StringGetCharacter(js, k);
      if(c == ',' || c == '}') break;
      k++;
     }
   string v = StringSubstr(js, i, k - i);
   if(v == "null") return 0;
   return StringToDouble(v);
  }

bool JsonBool(const string js, const string key)
  {
   return StringFind(js, "\"" + key + "\":true") >= 0;
  }
//+------------------------------------------------------------------+
