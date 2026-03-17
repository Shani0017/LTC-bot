import requests
import hmac
import hashlib
import time
import pandas as pd
import schedule
import os
import threading
import json

# ============================================================
# CONFIG
# ============================================================
TELEGRAM_TOKEN    = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID           = os.environ.get("CHAT_ID", "")
CHAT_ID_2         = os.environ.get("CHAT_ID_2", "")
API_KEY           = os.environ.get("API_KEY", "")
SECRET_KEY        = os.environ.get("SECRET_KEY", "")
READONLY_COMMANDS = ["/status", "/trades", "/summary", "/balance", "/help", "/start"]

BASE_URL          = "https://testnet.binance.vision"
KUCOIN_URL        = "https://api.kucoin.com"
BINANCE_SYMBOL    = "LTCUSDT"
KUCOIN_SYMBOL     = "LTC-USDT"
MAX_RISK          = 50
MAX_DAILY_LOSS    = 200
MAX_TRADES_DAY    = 20
TRADES_FILE       = "trades.json"

# ============================================================
# TELEGRAM
# ============================================================
def send_telegram(msg):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        print("Telegram not configured")
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={"chat_id": CHAT_ID, "text": msg, "parse_mode": "Markdown"},
            timeout=10
        )
    except Exception as e:
        print("Telegram error: " + str(e))

def send_telegram_to(target_chat_id, msg):
    if not TELEGRAM_TOKEN:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={"chat_id": target_chat_id, "text": msg, "parse_mode": "Markdown"},
            timeout=10
        )
    except Exception as e:
        print("Telegram error: " + str(e))

# ============================================================
# TELEGRAM LISTENER
# ============================================================
last_update_id = 0

def poll_telegram():
    global last_update_id
    while True:
        try:
            r = requests.get(
                f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getUpdates",
                params={"offset": last_update_id + 1, "timeout": 30},
                timeout=35
            )
            data = r.json()
            if data.get("ok") and data.get("result"):
                for update in data["result"]:
                    last_update_id = update["update_id"]
                    msg     = update.get("message", {})
                    chat_id = str(msg.get("chat", {}).get("id", ""))
                    text    = msg.get("text", "").strip().lower()

                    if chat_id not in [str(CHAT_ID), str(CHAT_ID_2)]:
                        continue
                    if chat_id == str(CHAT_ID_2) and text not in READONLY_COMMANDS:
                        send_telegram_to(chat_id, "You have read-only access. Allowed: /status /trades /summary /balance /help")
                        continue

                    if text in ["/start", "/help"]:
                        handle_help(chat_id)
                    elif text == "/status":
                        handle_status(chat_id)
                    elif text == "/check":
                        handle_check(chat_id)
                    elif text == "/trades":
                        handle_trades(chat_id)
                    elif text == "/summary":
                        handle_summary(chat_id)
                    elif text == "/pause":
                        handle_pause(chat_id)
                    elif text == "/resume":
                        handle_resume(chat_id)
                    elif text == "/balance":
                        handle_balance(chat_id)
                    else:
                        send_telegram_to(chat_id, "Unknown command. Type /help to see all commands.")
        except Exception as e:
            print("Poll error: " + str(e))
        time.sleep(1)

# ============================================================
# COMMAND HANDLERS
# ============================================================
def handle_help(chat_id=None):
    target = chat_id or CHAT_ID
    send_telegram_to(target,
        "*LTC EMA Crossover Bot — Commands*\n\n"
        "/status — Bot status\n"
        "/check — Run market check now\n"
        "/trades — Open trades with PnL\n"
        "/summary — Win/loss and total PnL\n"
        "/balance — Testnet USDT balance\n"
        "/pause — Pause the bot\n"
        "/resume — Resume the bot\n"
        "/help — Show this menu"
    )

def handle_status(chat_id=None):
    target  = chat_id or CHAT_ID
    price   = get_current_price()
    now     = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    summary = get_summary()
    status  = "PAUSED" if time.time() < paused_until else "RUNNING"
    send_telegram_to(target,
        "*BOT STATUS*\n\n"
        "Status: " + status + "\n"
        "Time: " + now + "\n"
        "LTC Price: $" + str(price or "unavailable") + "\n\n"
        "*Today*\n"
        "Daily trades: " + str(daily_trades) + "/" + str(MAX_TRADES_DAY) + "\n"
        "Daily losses: " + str(round(daily_losses, 2)) + " USDT\n\n"
        "*Overall*\n"
        "Total trades: " + str(summary["total"]) + "\n"
        "Open: " + str(summary["open"]) + "\n"
        "Total PnL: " + str(summary["total_pnl"]) + " USDT"
    )

def handle_check(chat_id=None):
    target = chat_id or CHAT_ID
    send_telegram_to(target, "Running market check now...")
    try:
        run_bot()
    except Exception as e:
        send_telegram_to(target, "Check failed: " + str(e))

def handle_trades(chat_id=None):
    target = chat_id or CHAT_ID
    trades = load_trades()
    open_t = [t for t in trades if t["status"] == "open"]
    if not open_t:
        send_telegram_to(target, "No open trades right now.")
        return
    price = get_current_price()
    msg   = "*OPEN TRADES*\n\n"
    for t in open_t:
        entry    = t["entry_price"]
        current  = price if price else entry
        pnl_pct  = round(((current - entry) / entry) * 100, 2)
        pnl_usdt = round((pnl_pct / 100) * t["size_usdt"], 2)
        sign     = "+" if pnl_usdt >= 0 else ""
        msg += (
            "ID: " + str(t["order_id"]) + " | " + t["side"] + "\n"
            "Entry: $" + str(entry) + " | Now: $" + str(round(current, 4)) + "\n"
            "PnL: " + sign + str(pnl_usdt) + " USDT (" + sign + str(pnl_pct) + "%)\n"
            "Stop: $" + str(t["stop_price"]) + " | TP1: $" + str(t["tp1_price"]) + "\n\n"
        )
    send_telegram_to(target, msg)

def handle_summary(chat_id=None):
    target  = chat_id or CHAT_ID
    summary = get_summary()
    trades  = load_trades()
    closed  = [t for t in trades if t["status"] != "open"]
    tp1     = len([t for t in closed if t["status"] == "closed_tp1"])
    sl      = len([t for t in closed if t["status"] == "closed_sl"])
    trail   = len([t for t in closed if t["status"] == "closed_trail"])
    sign    = "+" if summary["total_pnl"] >= 0 else ""
    send_telegram_to(target,
        "*TRADE SUMMARY*\n\n"
        "Total: " + str(summary["total"]) + " | Open: " + str(summary["open"]) + "\n"
        "Wins: " + str(summary["wins"]) + " | Losses: " + str(summary["losses"]) + "\n"
        "Win rate: " + str(summary["win_rate"]) + "%\n\n"
        "*Exits*\n"
        "TP1: " + str(tp1) + " | Trail: " + str(trail) + "\n"
        "Stop losses: " + str(sl) + "\n\n"
        "Total PnL: " + sign + str(summary["total_pnl"]) + " USDT"
    )

def handle_pause(chat_id=None):
    global paused_until
    target       = chat_id or CHAT_ID
    paused_until = time.time() + 24 * 3600
    send_telegram_to(target, "Bot paused for 24 hours.\nSend /resume to restart early.")

def handle_resume(chat_id=None):
    global paused_until
    target       = chat_id or CHAT_ID
    paused_until = 0
    send_telegram_to(target, "Bot resumed. Next check in 5 minutes or /check to run now.")

def handle_balance(chat_id=None):
    target = chat_id or CHAT_ID
    send_telegram_to(target, "Testnet USDT Balance: " + str(get_balance()) + " USDT")

# ============================================================
# TRADE LOGGER
# ============================================================
def load_trades():
    if not os.path.exists(TRADES_FILE):
        return []
    try:
        with open(TRADES_FILE, "r") as f:
            return json.load(f)
    except:
        return []

def save_trades(trades):
    with open(TRADES_FILE, "w") as f:
        json.dump(trades, f, indent=2)

def log_trade(order):
    trades = load_trades()
    trades.append({
        "order_id":        order["order_id"],
        "side":            order["side"],
        "entry_price":     order["entry_price"],
        "current_price":   order["entry_price"],
        "quantity":        order["quantity"],
        "size_usdt":       order["size_usdt"],
        "stop_price":      order["stop_price"],
        "tp1_price":       order["tp1_price"],
        "tp2_price":       order["tp2_price"],
        "trail_stop":      None,
        "tp1_hit":         False,
        "breakeven_moved": False,
        "pnl_usdt":        0.0,
        "pnl_pct":         0.0,
        "status":          "open",
        "open_time":       time.time(),
        "time":            time.strftime("%Y-%m-%d %H:%M", time.gmtime())
    })
    save_trades(trades)

def update_trade(order_id, current_price):
    trades = load_trades()
    for t in trades:
        if t["order_id"] == order_id and t["status"] == "open":
            entry    = t["entry_price"]
            pnl_pct  = ((current_price - entry) / entry) * 100
            pnl_usdt = (pnl_pct / 100) * t["size_usdt"]
            t["current_price"] = round(current_price, 2)
            t["pnl_pct"]       = round(pnl_pct, 2)
            t["pnl_usdt"]      = round(pnl_usdt, 2)
    save_trades(trades)

def close_trade_log(order_id, reason, current_price):
    trades   = load_trades()
    pnl_usdt = 0
    for t in trades:
        if t["order_id"] == order_id:
            entry    = t["entry_price"]
            pnl_pct  = ((current_price - entry) / entry) * 100
            pnl_usdt = round((pnl_pct / 100) * t["size_usdt"], 2)
            t["current_price"] = round(current_price, 2)
            t["pnl_pct"]       = round(pnl_pct, 2)
            t["pnl_usdt"]      = pnl_usdt
            t["status"]        = reason
            t["close_time"]    = time.strftime("%Y-%m-%d %H:%M", time.gmtime())
    save_trades(trades)
    return pnl_usdt

def get_summary():
    trades    = load_trades()
    closed    = [t for t in trades if t["status"] != "open"]
    open_t    = [t for t in trades if t["status"] == "open"]
    total_pnl = sum(t.get("pnl_usdt", 0) for t in closed)
    wins      = len([t for t in closed if t.get("pnl_usdt", 0) > 0])
    losses    = len([t for t in closed if t.get("pnl_usdt", 0) <= 0])
    win_rate  = round((wins / len(closed)) * 100, 1) if closed else 0
    return {
        "total": len(trades), "open": len(open_t), "closed": len(closed),
        "wins": wins, "losses": losses, "win_rate": win_rate,
        "total_pnl": round(total_pnl, 2)
    }

# ============================================================
# STATE
# ============================================================
open_trades        = []
daily_trades       = 0
daily_losses       = 0.0
consecutive_losses = 0
paused_until       = 0

# ============================================================
# MODULE 1 — CONNECTION
# ============================================================
def get_balance():
    if not API_KEY or not SECRET_KEY:
        return 0
    try:
        timestamp = int(time.time() * 1000)
        qs        = f"timestamp={timestamp}"
        sig       = hmac.new(SECRET_KEY.encode(), qs.encode(), hashlib.sha256).hexdigest()
        url       = f"{BASE_URL}/api/v3/account?{qs}&signature={sig}"
        data      = requests.get(url, headers={"X-MBX-APIKEY": API_KEY}, timeout=10).json()
        if "balances" in data:
            for asset in data["balances"]:
                if asset["asset"] == "USDT":
                    return float(asset["free"])
    except Exception as e:
        print("Balance error: " + str(e))
    return 0

# ============================================================
# MODULE 2 — MARKET DATA
# ============================================================
def get_candles(symbol=KUCOIN_SYMBOL, interval="5min", limit=100):
    try:
        r    = requests.get(KUCOIN_URL + "/api/v1/market/candles",
                            params={"symbol": symbol, "type": interval}, timeout=10)
        data = r.json()
        if data.get("code") != "200000":
            return []
        raw = list(reversed(data["data"]))[:limit]
        return [{"time": int(c[0]), "open": float(c[1]), "close": float(c[2]),
                 "high": float(c[3]), "low": float(c[4]), "volume": float(c[5])}
                for c in raw]
    except Exception as e:
        print("Candle error: " + str(e))
        return []

def get_current_price():
    try:
        r    = requests.get(KUCOIN_URL + "/api/v1/market/orderbook/level1",
                            params={"symbol": KUCOIN_SYMBOL}, timeout=10)
        data = r.json()
        if data.get("code") == "200000":
            return float(data["data"]["price"])
    except:
        pass
    return None

# ============================================================
# MODULE 3 — INDICATORS
# ============================================================
def calculate_indicators(candles):
    df          = pd.DataFrame(candles)
    df["ema9"]  = df["close"].ewm(span=9,  adjust=False).mean()
    df["ema21"] = df["close"].ewm(span=21, adjust=False).mean()
    delta       = df["close"].diff()
    gain        = delta.where(delta > 0, 0).rolling(14).mean()
    loss        = -delta.where(delta < 0, 0).rolling(14).mean()
    df["rsi"]   = 100 - (100 / (1 + gain / loss))
    return df

# ============================================================
# MODULE 4 — EMA CROSSOVER SIGNAL
# ============================================================
def check_signal(df):
    l    = df.iloc[-1]
    prev = df.iloc[-2]

    ema9      = round(float(l["ema9"]),  4)
    ema21     = round(float(l["ema21"]), 4)
    prev_ema9 = round(float(prev["ema9"]),  4)
    prev_ema21= round(float(prev["ema21"]), 4)
    rsi       = round(float(l["rsi"]), 2)
    price     = l["close"]

    direction = None

    # Golden cross: EMA9 crosses above EMA21
    golden_cross = bool(prev_ema9 <= prev_ema21 and ema9 > ema21)
    # Death cross: EMA9 crosses below EMA21
    death_cross  = bool(prev_ema9 >= prev_ema21 and ema9 < ema21)

    # RSI filter: not overbought for longs, not oversold for shorts
    rsi_ok_long  = bool(rsi < 75)
    rsi_ok_short = bool(rsi > 25)

    signals = []

    if golden_cross and rsi_ok_long:
        direction = "BUY"
        signals = [
            "Golden Cross ✅ (EMA9 crossed above EMA21)",
            "EMA9: $" + str(ema9) + " | EMA21: $" + str(ema21),
            "RSI: " + str(rsi) + " (not overbought ✅)"
        ]
    elif death_cross and rsi_ok_short:
        direction = "SELL"
        signals = [
            "Death Cross ✅ (EMA9 crossed below EMA21)",
            "EMA9: $" + str(ema9) + " | EMA21: $" + str(ema21),
            "RSI: " + str(rsi) + " (not oversold ✅)"
        ]
    else:
        # No cross — show current state
        cross_state = "EMA9 above EMA21" if ema9 > ema21 else "EMA9 below EMA21"
        signals = [
            "No crossover — " + cross_state,
            "EMA9: $" + str(ema9) + " | EMA21: $" + str(ema21),
            "RSI: " + str(rsi),
            "Watching for crossover..."
        ]

    return direction, signals, l, rsi

# ============================================================
# MODULE 5 — ORDER EXECUTOR
# ============================================================
def place_order(direction, price, size_usdt):
    try:
        stop_pct = 0.02
        tp1_pct  = 0.03
        tp2_pct  = 0.05

        if direction == "BUY":
            stop = round(price * (1 - stop_pct), 2)
            tp1  = round(price * (1 + tp1_pct), 2)
            tp2  = round(price * (1 + tp2_pct), 2)
        else:
            stop = round(price * (1 + stop_pct), 2)
            tp1  = round(price * (1 - tp1_pct), 2)
            tp2  = round(price * (1 - tp2_pct), 2)

        qty = round(size_usdt / price, 0)

        ts  = int(time.time() * 1000)
        p   = {"symbol": BINANCE_SYMBOL, "side": direction, "type": "MARKET",
               "quantity": qty, "timestamp": ts}
        qs  = "&".join([f"{k}={v}" for k, v in p.items()])
        sig = hmac.new(SECRET_KEY.encode(), qs.encode(), hashlib.sha256).hexdigest()
        res = requests.post(BASE_URL + "/api/v3/order?" + qs + "&signature=" + sig,
                            headers={"X-MBX-APIKEY": API_KEY}, timeout=10).json()

        if "orderId" in res:
            cross_type = "Golden Cross" if direction == "BUY" else "Death Cross"
            order = {
                "order_id":        res["orderId"],
                "side":            direction,
                "entry_price":     price,
                "quantity":        qty,
                "size_usdt":       size_usdt,
                "stop_price":      stop,
                "tp1_price":       tp1,
                "tp2_price":       tp2,
                "trail_stop":      None,
                "tp1_hit":         False,
                "breakeven_moved": False,
                "open_time":       time.time(),
                "time":            time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
            }
            log_trade(order)
            send_telegram(
                "*" + direction + " — LTC/USDT*\n"
                "Signal: " + cross_type + "\n"
                "Entry: $" + str(price) + "\n"
                "Size: $" + str(size_usdt) + " USDT\n"
                "Stop: $" + str(stop) + " (-2%)\n"
                "TP1: $" + str(tp1) + " (+3%)\n"
                "TP2: $" + str(tp2) + " (+5%)\n"
                "Max Loss: " + str(MAX_RISK) + " USDT"
            )
            return order
        else:
            print("Order failed: " + str(res))
            send_telegram("Order failed: " + str(res))
            return None
    except Exception as e:
        print("Order error: " + str(e))
        return None

# ============================================================
# MODULE 6 — EXIT MANAGER
# ============================================================
def monitor_exits():
    global open_trades, consecutive_losses, daily_losses
    if not open_trades:
        return
    price = get_current_price()
    if not price:
        return

    for trade in open_trades[:]:
        entry = trade["entry_price"]
        side  = trade["side"]
        size  = trade["size_usdt"]

        if side == "BUY":
            pnl_pct = ((price - entry) / entry) * 100
        else:
            pnl_pct = ((entry - price) / entry) * 100
        pnl_usdt = round((pnl_pct / 100) * size, 2)

        update_trade(trade["order_id"], price)

        # Breakeven at +MAX_RISK
        if not trade.get("breakeven_moved") and pnl_usdt >= MAX_RISK:
            trade["stop_price"]      = entry
            trade["breakeven_moved"] = True
            trades = load_trades()
            for t in trades:
                if t["order_id"] == trade["order_id"]:
                    t["stop_price"]      = entry
                    t["breakeven_moved"] = True
            save_trades(trades)
            send_telegram("*BREAKEVEN* — LTC/USDT\nStop moved to $" + str(entry))

        # TP1 — close 75%
        tp1_hit = (side == "BUY"  and price >= trade["tp1_price"]) or \
                  (side == "SELL" and price <= trade["tp1_price"])

        if tp1_hit and not trade.get("tp1_hit"):
            trade["tp1_hit"] = True
            partial_pnl      = round(pnl_usdt * 0.75, 2)
            if side == "BUY":
                trade["trail_stop"] = round(price * 0.985, 2)
            else:
                trade["trail_stop"] = round(price * 1.015, 2)
            trades = load_trades()
            for t in trades:
                if t["order_id"] == trade["order_id"]:
                    t["tp1_hit"]    = True
                    t["trail_stop"] = trade["trail_stop"]
            save_trades(trades)
            send_telegram(
                "*TP1 HIT — LTC/USDT*\n"
                "75% closed at $" + str(price) + "\n"
                "Locked: +" + str(partial_pnl) + " USDT\n"
                "Runner trailing at $" + str(trade["trail_stop"])
            )

        # Trailing stop for runner
        elif trade.get("tp1_hit") and trade.get("trail_stop"):
            if side == "BUY":
                new_trail = round(price * 0.985, 2)
                if new_trail > trade["trail_stop"]:
                    trade["trail_stop"] = new_trail
                if price <= trade["trail_stop"]:
                    pnl = close_trade_log(trade["order_id"], "closed_trail", price)
                    open_trades.remove(trade)
                    send_telegram("*TRAIL STOP — LTC/USDT*\n$" + str(price) + " | Runner PnL: +" + str(pnl) + " USDT")
            else:
                new_trail = round(price * 1.015, 2)
                if new_trail < trade["trail_stop"]:
                    trade["trail_stop"] = new_trail
                if price >= trade["trail_stop"]:
                    pnl = close_trade_log(trade["order_id"], "closed_trail", price)
                    open_trades.remove(trade)
                    send_telegram("*TRAIL STOP — LTC/USDT*\n$" + str(price) + " | Runner PnL: +" + str(pnl) + " USDT")

        # Stop loss
        sl_hit = (side == "BUY"  and price <= trade["stop_price"]) or \
                 (side == "SELL" and price >= trade["stop_price"])
        if sl_hit and not trade.get("tp1_hit"):
            pnl = close_trade_log(trade["order_id"], "closed_sl", price)
            open_trades.remove(trade)
            consecutive_losses += 1
            daily_losses += abs(pnl)
            send_telegram(
                "*STOP LOSS — LTC/USDT*\n"
                "Exit: $" + str(price) + " | Loss: " + str(pnl) + " USDT\n"
                "Consecutive: " + str(consecutive_losses)
            )

        # Time stop — 6 hours
        elif (time.time() - trade.get("open_time", time.time())) > 6 * 3600:
            pnl = close_trade_log(trade["order_id"], "closed_time", price)
            open_trades.remove(trade)
            send_telegram("*TIME STOP — LTC/USDT*\n6hr limit | PnL: " + str(pnl) + " USDT")

# ============================================================
# MODULE 7 — CIRCUIT BREAKERS
# ============================================================
def check_circuit_breakers():
    global paused_until
    if time.time() < paused_until:
        return False, "Paused"
    if daily_trades >= MAX_TRADES_DAY:
        return False, "Max trades reached"
    if len(open_trades) >= 2:
        return False, "Max concurrent trades"
    if consecutive_losses >= 4:
        paused_until = time.time() + 2 * 3600
        send_telegram("4 consecutive losses — XRP bot paused 2 hours")
        return False, "4 losses — paused"
    if daily_losses >= MAX_DAILY_LOSS:
        paused_until = time.time() + 24 * 3600
        send_telegram("Daily loss limit (" + str(MAX_DAILY_LOSS) + " USDT) — paused until tomorrow")
        return False, "Drawdown limit"
    return True, "All clear"

# ============================================================
# MAIN LOOP
# ============================================================
def run_bot():
    global daily_trades, consecutive_losses, daily_losses

    now = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    print("\n============================")
    print("Bot check: " + now)
    print("============================")

    monitor_exits()

    cb_ok, cb_msg = check_circuit_breakers()
    if not cb_ok:
        print("Circuit breaker: " + cb_msg)
        return

    candles = get_candles()
    if not candles:
        print("No candles — skipping")
        return

    price = candles[-1]["close"]
    print("LTC Price: $" + str(price))

    df                         = calculate_indicators(candles)
    direction, signals, l, rsi = check_signal(df)
    summary                    = get_summary()

    if direction:
        size_usdt = min(round(MAX_RISK / 0.02, 2), 1000)
        order     = place_order(direction, price, size_usdt)
        if order:
            open_trades.append(order)
            daily_trades      += 1
            consecutive_losses = 0
    else:
        signal_text = "\n".join(signals)
        send_telegram(
            "*XRP CHECK — " + now + "*\n\n"
            "LTC: $" + str(price) + "\n\n"
            "*Signals:*\n" + signal_text + "\n\n"
            "*SUMMARY*\n"
            "Trades: " + str(summary["total"]) + " | Open: " + str(summary["open"]) + "\n"
            "Wins: " + str(summary["wins"]) + " | Losses: " + str(summary["losses"]) + "\n"
            "PnL: " + str(summary["total_pnl"]) + " USDT"
        )

# ============================================================
# START
# ============================================================
send_telegram(
    "*LTC EMA Crossover Bot — ONLINE*\n\n"
    "Symbol: " + KUCOIN_SYMBOL + "\n"
    "Strategy: EMA9 / EMA21 Crossover\n"
    "Timeframe: 5 minutes\n"
    "Max risk/trade: " + str(MAX_RISK) + " USDT\n"
    "Max daily trades: " + str(MAX_TRADES_DAY) + "\n"
    "Daily loss limit: " + str(MAX_DAILY_LOSS) + " USDT\n\n"
    "Type /help to see all commands."
)

threading.Thread(target=poll_telegram, daemon=True).start()
schedule.every(5).minutes.do(run_bot)

try:
    run_bot()
except Exception as e:
    msg = "CRASH: " + str(e)
    print(msg)
    send_telegram(msg)

print("LTC bot running. Checking every 5 minutes.")

while True:
    try:
        monitor_exits()
        schedule.run_pending()
    except Exception as e:
        print("Loop error: " + str(e))
    time.sleep(15)
