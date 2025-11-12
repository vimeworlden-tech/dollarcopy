import ccxt
import telegram
import time
import hashlib
import hmac
from datetime import datetime
import json
import os
import pytz

# === НАЛАШТУВАННЯ ===
MEXC_API_KEY = os.getenv('MEXC_API_KEY')
MEXC_SECRET = os.getenv('MEXC_SECRET')
TELEGRAM_TOKEN = os.getenv('TELEGRAM_TOKEN')
CHAT_ID = os.getenv('CHAT_ID')  # @канал або ID
WATCHED_SYMBOLS = []  # Порожній = всі
TIMEZONE = pytz.timezone('Europe/Kiev')  # UTC+2

# === ІНІЦІАЛІЗАЦІЯ ===
exchange = ccxt.mexc({
    'apiKey': MEXC_API_KEY,
    'secret': MEXC_SECRET,
    'enableRateLimit': True,
    'options': {'defaultType': 'future'}
})

bot = telegram.Bot(token=TELEGRAM_TOKEN)

STATE_FILE = 'state.json'
LOG_FILE = 'daily_log.json'

state = {
    'positions': {},      # {symbol: data}
    'pinned': {},         # {symbol: message_id}
    'daily_trades': []    # логи угод
}
def main():
    print("MEXC Ф'ючерс Копітрейд — МИТТЄВИЙ СИГНАЛ (0 сек)")
    
    # ТЕСТОВЕ ПОВІДОМЛЕННЯ
    try:
        bot.send_message(chat_id=CHAT_ID, text="БОТ ЗАПУЩЕНИЙ! Чекаю угод на MEXC Ф’ючерсах...")
        print("Тестове повідомлення надіслано!")
    except Exception as e:
        print(f"ПОМИЛКА ТЕСТУ: {e}")
    
    load_state()
    
def load_state():
    global state
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, 'r') as f:
            loaded = json.load(f)
            state.update(loaded)

def save_state():
    with open(STATE_FILE, 'w') as f:
        json.dump(state, f, indent=2)

def log_trade(trade):
    trades = []
    if os.path.exists(LOG_FILE):
        with open(LOG_FILE, 'r') as f:
            trades = json.load(f)
    trades.append(trade)
    with open(LOG_FILE, 'w') as f:
        json.dump(trades, f, indent=2)

def create_signature(params, secret):
    query_string = '&'.join([f"{k}={params[k]}" for k in sorted(params.keys())])
    return hmac.new(secret.encode(), query_string.encode(), hashlib.sha256).hexdigest()

def get_positions():
    try:
        params = {'timestamp': int(time.time() * 1000)}
        params['signature'] = create_signature(params, MEXC_SECRET)
        return exchange.fetch_positions(params=params)
    except Exception as e:
        print(f"Помилка: {e}")
        return []

def format_number(x):
    return f"{float(x):.4f}".rstrip('0').rstrip('.')

def send_and_pin(message_text):
    msg = bot.send_message(chat_id=CHAT_ID, text=message_text, parse_mode='Markdown')
    bot.pin_chat_message(chat_id=CHAT_ID, message_id=msg.message_id, disable_notification=True)
    return msg.message_id

def update_pinned(symbol, new_text):
    if symbol in state['pinned']:
        try:
            bot.edit_message_text(
                chat_id=CHAT_ID,
                message_id=state['pinned'][symbol],
                text=new_text,
                parse_mode='Markdown'
            )
        except:
            state['pinned'][symbol] = send_and_pin(new_text)
    else:
        state['pinned'][symbol] = send_and_pin(new_text)

def send_daily_report():
    now = datetime.now(TIMEZONE)
    if now.hour != 0 or now.minute > 1:  # 00:00 — 00:01
        return False

    today = now.date()
    trades = []
    if os.path.exists(LOG_FILE):
        with open(LOG_FILE, 'r') as f:
            trades = json.load(f)

    today_trades = [t for t in trades if datetime.fromisoformat(t['open_time']).date() == today]
    opened = len(today_trades)
    closed = len([t for t in today_trades if t.get('close_time')])
    total_pnl = sum(float(t.get('pnl', 0)) for t in today_trades if t.get('pnl'))
    total_margin = sum(float(t.get('margin', 0)) for t in today_trades if t.get('margin'))
    total_pnl_percent = (total_pnl / total_margin * 100) if total_margin > 0 else 0
    profitable = len([t for t in today_trades if float(t.get('pnl', 0)) > 0])
    profitable_pnl = sum(float(t.get('pnl', 0)) for t in today_trades if float(t.get('pnl', 0)) > 0)
    losing = len([t for t in today_trades if float(t.get('pnl', 0)) < 0])
    losing_pnl = sum(float(t.get('pnl', 0)) for t in today_trades if float(t.get('pnl', 0)) < 0)

    report = f"""
**Результати за день: {today.strftime('%d.%m.%Y')}**

Угод відкрито: {opened}
Угод закрито: {closed}
Прибуткові угоди: {profitable} (+{profitable_pnl:.2f}$)
Збиткові угоди: {losing} ({losing_pnl:+.2f}$)
Загальний PNL: {total_pnl:+.2f}$ ({total_pnl_percent:+.2f}%)

#MEXC #Futures #Results
    """.strip()

    bot.send_message(CHAT_ID, report, parse_mode='Markdown')
    
    # Очищення логу за день
    with open(LOG_FILE, 'w') as f:
        json.dump([t for t in trades if datetime.fromisoformat(t['open_time']).date() != today], f)
    
    return True

def main():
    print("MEXC Ф'ючерс Копітрейд — МИТТЄВИЙ СИГНАЛ (0 сек)")
    load_state()

    last_tp = {}
    last_sl = {}
    last_report_date = None

    while True:
        try:
            now = datetime.now(TIMEZONE)
            positions = get_positions()
            current_symbols = set()

            # Щоденний звіт
            if last_report_date != now.date():
                if send_daily_report():
                    last_report_date = now.date()

            for pos in positions:
                symbol = pos['symbol']
                if not symbol.endswith('USDT') or 'PERP' not in symbol:
                    continue
                if WATCHED_SYMBOLS and symbol not in WATCHED_SYMBOLS:
                    continue

                contracts = float(pos.get('contracts', 0))
                if contracts <= 0:
                    continue

                current_symbols.add(symbol)

                # Дані
                side = "ЛОНГ" if pos['side'] == 'long' else "ШОРТ"
                margin = float(pos.get('margin', 0))
                notional = float(pos.get('notional', 0))
                entry = float(pos['entryPrice'])
                mark = float(pos.get('markPrice', entry))
                pnl = float(pos.get('unrealizedPnl', 0))
                pnl_percent = (pnl / margin * 100) if margin > 0 else 0
                leverage = int(pos.get('leverage', 1))
                liq_price = pos.get('liquidationPrice', '0')
                margin_mode = "Кросс" if pos.get('marginMode') == 'cross' else "Ізольована"
                tvh = entry * (1 - 1/leverage) if side == "ЛОНГ" else entry * (1 + 1/leverage)

                # НОВА ПОЗИЦІЯ — МИТТЄВО
                if symbol not in state['positions']:
                    open_msg = f"""
# {symbol.replace('USDT', '')} — {side} ({margin_mode})
Маржа: {format_number(margin)}$
Объём: {format_number(notional)}$
ТВХ: {format_number(tvh)}
Ликвидация: {liq_price}
Плечо: {leverage}x
PNL: {pnl:+.4f}$ ({pnl_percent:+.2f}%)
                    """.strip()

                    state['positions'][symbol] = {
                        'side': side,
                        'margin': margin,
                        'notional': notional,
                        'entry': entry,
                        'leverage': leverage,
                        'margin_mode': margin_mode,
                        'tvh': tvh,
                        'liq_price': liq_price
                    }
                    state['pinned'][symbol] = send_and_pin(open_msg)

                    # Лог
                    log_trade({
                        'symbol': symbol,
                        'open_time': now.isoformat(),
                        'margin': margin,
                        'notional': notional
                    })

                else:
                    old = state['positions'][symbol]
                    # Часткове закриття
                    if notional < old['notional'] * 0.95:
                        closed_usd = old['notional'] - notional
                        closed_percent = (closed_usd / old['notional']) * 100
                        bot.send_message(CHAT_ID, f"""
Частично закрыл {symbol.replace('USDT', '')}
-{format_number(closed_usd)}$ ({closed_percent:.2f}%)
Новая маржа: {format_number(margin)}$
Новый объём: {format_number(notional)}$
PNL: {pnl:+.4f}$ ({pnl_percent:+.2f}%)
                        """.strip())

                    # Оновлення закріпленого
                    update_msg = f"""
# {symbol.replace('USDT', '')} — {side} ({margin_mode})
Маржа: {format_number(margin)}$
Объём: {format_number(notional)}$
ТВХ: {format_number(tvh)}
Ликвидация: {liq_price}
Плечо: {leverage}x
PNL: {pnl:+.4f}$ ({pnl_percent:+.2f}%)
                    """.strip()
                    update_pinned(symbol, update_msg)

                    state['positions'][symbol].update({
                        'margin': margin,
                        'notional': notional,
                        'pnl': pnl,
                        'pnl_percent': pnl_percent
                    })

                # TP/SL
                current_tp = pos.get('takeProfitPrice')
                current_sl = pos.get('stopLossPrice')
                if symbol in last_tp and last_tp[symbol] != current_tp:
                    action = "Добавлен тейк-профит" if current_tp else "Удалён тейк-профит"
                    bot.send_message(CHAT_ID, f"{action}: {current_tp or ''}".strip())
                if symbol in last_sl and last_sl[symbol] != current_sl:
                    action = "Добавлен стоп-лосс" if current_sl else "Удалён стоп-лосс"
                    bot.send_message(CHAT_ID, f"{action}: {current_sl or ''}".strip())
                last_tp[symbol] = current_tp
                last_sl[symbol] = current_sl

            # ЗАКРИТТЯ ПОЗИЦІЇ
            for symbol in list(state['positions'].keys()):
                if symbol not in current_symbols:
                    old = state['positions'][symbol]
                    last_pos = next((p for p in positions if p['symbol'] == symbol), None)
                    pnl = float(last_pos['unrealizedPnl']) if last_pos else old.get('pnl', 0)
                    pnl_percent = old.get('pnl_percent', 0)

                    close_time = now.strftime('%d.%m.%Y %H:%M')
                    bot.send_message(CHAT_ID, f"""
# {symbol.replace('USDT', '')} — {old['side']} ({old['margin_mode']})
Маржа: {format_number(old['margin'])}$
Объём: {format_number(old['notional'])}$
ТВХ: {format_number(old['tvh'])}
Ликвидация: {old['liq_price']}
Плечо: {old['leverage']}x
PNL: {pnl:+.4f}$ ({pnl_percent:+.2f}%)
Закрыта: {close_time}
                    """.strip())

                    # Лог закриття
                    trades = json.load(open(LOG_FILE, 'r')) if os.path.exists(LOG_FILE) else []
                    for t in trades:
                        if t['symbol'] == symbol and not t.get('close_time'):
                            t.update({
                                'close_time': now.isoformat(),
                                'pnl': pnl,
                                'pnl_percent': pnl_percent
                            })
                    json.dump(trades, open(LOG_FILE, 'w'))

                    # Відкріпити
                    if symbol in state['pinned']:
                        try:
                            bot.unpin_chat_message(CHAT_ID, state['pinned'][symbol])
                        except:
                            pass
                        del state['pinned'][symbol]

                    del state['positions'][symbol]
                    last_tp.pop(symbol, None)
                    last_sl.pop(symbol, None)

            save_state()
            time.sleep(3)  # перевірка кожні 3 сек

        except Exception as e:
            print(f"Помилка: {e}")
            time.sleep(10)

if __name__ == '__main__':

    main()
