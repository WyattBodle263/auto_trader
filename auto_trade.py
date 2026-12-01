"""Fully automated entry point: checks a daily loss kill-switch, evaluates
the strategy for every open Alpaca position plus your watchlist, and places
orders directly through Alpaca -- no text-and-wait-for-you step.

READ THIS FIRST:
- Defaults to Alpaca's PAPER trading (simulated money). Do not set
  ALPACA_PAPER=false until you've watched it run unattended for a while and
  are comfortable with what it does.
- A tripped daily-loss kill switch stops ALL new orders for the rest of the
  run and just texts you instead.
- NEVER trades on margin. Every BUY is capped to actual available cash, even
  on a margin-enabled account where Alpaca's buying_power would allow more.
  A signal that qualifies but there's no cash left for just gets skipped.
- NEVER sells a position on the same exchange day it was bought by this bot.
  This is a hard rule, not configurable: this account is cash (not margin),
  and repeatedly buying/selling before funds settle (T+1) risks a "good
  faith violation" that can get a cash account restricted for 90 days. A
  position bought today that would otherwise qualify for SELL just holds
  one more day.
- Position size on a new BUY isn't a flat percentage -- it scales with that
  signal's conviction score (trend strength + momentum strength + RSI
  headroom), between MIN_POSITION_SIZE_PCT and MAX_POSITION_SIZE_PCT of
  equity. A barely-qualifying signal gets the minimum; a strong one gets
  closer to the maximum. This is a transparent heuristic, not a model that
  predicts returns.
- A held position exits on EITHER a trailing stop (price down
  TRAILING_STOP_PCT from its peak since purchase) OR the trend-reversal /
  bearish-candlestick signal, whichever comes first (subject to the
  same-day-hold rule above).
- Evaluates cfg.BAR_TIMEFRAME_MINUTES bars (default 15 min), not daily bars
  -- intended to run on a matching cadence (e.g. every 15 min during market
  hours), not once a day.
- If SCREENER_ENABLED=true, it also scans the S&P 500 (beyond
  WATCHLIST_SYMBOLS) for fresh BUY signals and can open up to
  MAX_NEW_SCREENER_POSITIONS brand-new positions per run in companies you
  never explicitly chose. Off by default -- this materially increases risk
  (unfamiliar names, more capital in play) and should only be turned on
  once you trust the watchlist-only behavior.
"""

import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from app import alpaca_client, email_notifier, market_data, notifier, risk, screener, state
from app.config import Config
from app.strategy import Signal, evaluate

MIN_BUY_USD = 1.0
EXCHANGE_TZ = ZoneInfo("America/New_York")


def _today_market_date() -> str:
    return datetime.now(EXCHANGE_TZ).date().isoformat()


def _cash_capped_notional(desired_usd: float, available_cash: float) -> float:
    """Never spend more than actual settled cash -- this account must never
    trade on margin, regardless of what Alpaca's buying_power would allow."""
    return max(0.0, min(desired_usd, available_cash))


def _bought_today(signal_state, symbol: str, today: str) -> bool:
    return state.get_purchase_date(signal_state, symbol) == today


def _text(cfg, message: str) -> None:
    print(message)
    if cfg.TWILIO_ACCOUNT_SID and cfg.TWILIO_FROM_NUMBER and cfg.TWILIO_TO_NUMBER:
        try:
            notifier.send_signal(Signal("ACCOUNT", "INFO", message), cfg)
        except Exception as exc:
            print(f"SMS send failed (trading logic unaffected): {exc}", file=sys.stderr)
    if cfg.SMTP_HOST and cfg.EMAIL_FROM and cfg.EMAIL_TO:
        try:
            email_notifier.send_email("Trading bot update", message, cfg)
        except Exception as exc:
            print(f"Email send failed (trading logic unaffected): {exc}", file=sys.stderr)


def _handle_held_position(client, cfg, signal_state, symbol, position, current_price, today, actions_taken):
    """Returns True if a trailing-stop SELL was placed (caller should skip
    the trend-based evaluation for this symbol this run)."""
    held_qty = float(position.qty)
    prior_peak = state.get_peak_price(signal_state, symbol) or float(position.avg_entry_price)
    peak = max(prior_peak, current_price)
    state.set_peak_price(signal_state, symbol, peak)

    if not risk.trailing_stop_tripped(current_price, peak, cfg):
        return False

    if _bought_today(signal_state, symbol, today):
        print(f"[{symbol}] trailing stop tripped but bought today -- holding to avoid a cash-account violation")
        return True

    drawdown_pct = (peak - current_price) / peak
    reason = f"trailing stop: {drawdown_pct:.1%} off peak ${peak:.2f}"
    print(f"[{symbol}] SELL (trailing stop): {reason} (held: {held_qty})")
    try:
        alpaca_client.submit_sell_all(client, symbol, held_qty)
        _text(cfg, f"SOLD {held_qty} shares of {symbol}: {reason}")
        state.set_action(signal_state, symbol, "SELL")
        state.clear_peak_price(signal_state, symbol)
        state.clear_purchase_date(signal_state, symbol)
        actions_taken.append(f"SOLD {symbol} (trailing stop, {drawdown_pct:.1%} off peak)")
    except Exception as exc:
        print(f"[{symbol}] sell order failed: {exc}", file=sys.stderr)
    return True


def main() -> None:
    cfg = Config()
    cfg.require("ALPACA_API_KEY", "ALPACA_SECRET_KEY")
    sms_ready = cfg.TWILIO_ACCOUNT_SID and cfg.TWILIO_FROM_NUMBER and cfg.TWILIO_TO_NUMBER
    email_ready = cfg.SMTP_HOST and cfg.EMAIL_FROM and cfg.EMAIL_TO
    if not sms_ready and not email_ready:
        print("No notification channel configured -- logging actions to console only.")
    client = alpaca_client.get_client(cfg)
    today = _today_market_date()

    day_pl_pct = alpaca_client.get_day_pl_pct(client)
    if risk.kill_switch_tripped(day_pl_pct, cfg):
        _text(
            cfg,
            f"Kill switch tripped: account down {day_pl_pct:.1%} today "
            f"(limit {cfg.MAX_DAILY_LOSS_PCT:.1%}). No orders placed this run.",
        )
        return

    equity = alpaca_client.get_equity(client)
    available_cash = alpaca_client.get_cash(client)
    signal_state = state.load(cfg.STATE_FILE)
    actions_taken: list[str] = []

    positions_by_symbol = {p.symbol: p for p in client.get_all_positions()}
    symbols = sorted(set(positions_by_symbol) | set(cfg.WATCHLIST_SYMBOLS))

    if not symbols:
        print("No open positions and no WATCHLIST_SYMBOLS configured -- nothing to do.")
        return

    for symbol in symbols:
        try:
            ohlc = market_data.get_bars_alpaca(symbol, cfg)
        except Exception as exc:
            print(f"[{symbol}] skipped, price fetch failed: {exc}", file=sys.stderr)
            continue

        current_price = float(ohlc["close"].iloc[-1])
        position = positions_by_symbol.get(symbol)

        if position is not None:
            if _handle_held_position(client, cfg, signal_state, symbol, position, current_price, today, actions_taken):
                continue

        signal = evaluate(symbol, ohlc, cfg)
        previous = state.last_action(signal_state, symbol)
        held_qty = float(position.qty) if position else 0.0
        print(f"[{symbol}] {signal.action}: {signal.reason} (held: {held_qty})")

        if signal.action == "BUY" and signal.action != previous and held_qty == 0:
            desired = risk.dynamic_position_size_usd(equity, signal.conviction, cfg)
            notional = _cash_capped_notional(desired, available_cash)
            if notional < MIN_BUY_USD:
                print(f"[{symbol}] BUY skipped: insufficient cash (${available_cash:.2f} available, no margin used)")
            else:
                try:
                    alpaca_client.submit_buy(client, symbol, notional)
                    _text(cfg, f"BOUGHT ~${notional:.2f} of {symbol}: {signal.reason}")
                    state.set_peak_price(signal_state, symbol, current_price)
                    state.set_purchase_date(signal_state, symbol, today)
                    actions_taken.append(f"BOUGHT ~${notional:.2f} {symbol}")
                    available_cash -= notional
                except Exception as exc:
                    print(f"[{symbol}] buy order failed: {exc}", file=sys.stderr)

        elif signal.action == "SELL" and held_qty > 0:
            if _bought_today(signal_state, symbol, today):
                print(f"[{symbol}] SELL signal but bought today -- holding to avoid a cash-account violation")
                # Deliberately skip state.set_action below: don't record this
                # as "handled," so every run keeps re-checking until the
                # hold expires (otherwise "previous == SELL" would make the
                # unchanged-signal check above suppress retries forever).
                continue
            if signal.action != previous:
                try:
                    alpaca_client.submit_sell_all(client, symbol, held_qty)
                    _text(cfg, f"SOLD {held_qty} shares of {symbol}: {signal.reason}")
                    state.clear_peak_price(signal_state, symbol)
                    state.clear_purchase_date(signal_state, symbol)
                    actions_taken.append(f"SOLD {symbol} (trend/pattern reversal)")
                except Exception as exc:
                    print(f"[{symbol}] sell order failed: {exc}", file=sys.stderr)

        state.set_action(signal_state, symbol, signal.action)

    if cfg.SCREENER_ENABLED:
        already_tracked = set(positions_by_symbol) | set(cfg.WATCHLIST_SYMBOLS)
        try:
            candidates = screener.find_new_buy_candidates(
                already_tracked, cfg, cfg.MAX_NEW_SCREENER_POSITIONS
            )
        except Exception as exc:
            print(f"Screener scan failed: {exc}", file=sys.stderr)
            candidates = []

        for signal, current_price in candidates:
            desired = risk.dynamic_position_size_usd(equity, signal.conviction, cfg)
            notional = _cash_capped_notional(desired, available_cash)
            print(f"[{signal.symbol}] BUY (screener): {signal.reason}")
            if notional < MIN_BUY_USD:
                print(f"[{signal.symbol}] BUY skipped: insufficient cash (${available_cash:.2f} available, no margin used)")
                continue
            try:
                alpaca_client.submit_buy(client, signal.symbol, notional)
                _text(cfg, f"BOUGHT ~${notional:.2f} of {signal.symbol} (screener pick): {signal.reason}")
                state.set_action(signal_state, signal.symbol, "BUY")
                state.set_peak_price(signal_state, signal.symbol, current_price)
                state.set_purchase_date(signal_state, signal.symbol, today)
                actions_taken.append(f"BOUGHT ~${notional:.2f} {signal.symbol} (screener)")
                available_cash -= notional
            except Exception as exc:
                print(f"[{signal.symbol}] screener buy order failed: {exc}", file=sys.stderr)

    state.save(cfg.STATE_FILE, signal_state)

    closing_equity = alpaca_client.get_equity(client)
    held_count = len(client.get_all_positions())
    summary = (
        f"Update: equity ${closing_equity:,.2f} ({day_pl_pct:+.1%} today), "
        f"{held_count} positions held. Actions: {'; '.join(actions_taken)}."
    )
    # At a 15-min cadence, only actually notify (SMS/email) when something
    # happened -- otherwise this would be ~28 "no trades" pings per trading
    # day. _text() always prints too, so the full record stays in the logs.
    if actions_taken:
        _text(cfg, summary)
    else:
        print(summary)


if __name__ == "__main__":
    main()
