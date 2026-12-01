# Fidelity Signal Bot

Two entry points, same strategy engine:

- **`main.py`** — advisory only. Reads your Fidelity holdings via Plaid
  (read-only) and texts you when a signal changes. **Never places a trade.**
  You decide whether to act on it in Fidelity yourself.
- **`auto_trade.py`** — fully automated. Trades a **separate, Alpaca**
  brokerage account directly (Fidelity has no public trading API, so full
  automation requires moving funds to a broker that supports one). Still
  texts you a confirmation after every order it places.

Nothing here is financial advice, and no strategy is a "best" algorithm —
moving-average/MACD/RSI confirmation is a well-known, conservative approach,
not a guarantee of profit. Past performance of any strategy does not predict
future results.

## How the strategy works

`auto_trade.py` evaluates `BAR_TIMEFRAME_MINUTES` bars (default 15-minute),
intended to run on a matching cadence (every 15 min during market hours),
not once a day. `main.py` (advisory) still uses daily bars.

A BUY or SELL fires on **either** of two independent (alternative) triggers:

1. **Trend + momentum:** SMA(fast) vs SMA(slow) agrees with a fresh MACD
   line/signal-line crossover.
2. **Candlestick pattern:** a recognized shape on the latest bar(s) --
   bullish/bearish engulfing, hammer/shooting star, morning/evening star
   (see `app/candlestick.py`). These are classic, widely-documented patterns,
   **not** a "proven" or "best" method -- there's no strong academic
   consensus that candlestick patterns have a real statistical edge in
   modern liquid markets after costs.

Either path still requires RSI to not already be overbought (BUY) / oversold
(SELL) as a guard rail. Everything else is HOLD. You're only notified when a
symbol's signal *changes* from the last run, so you won't get repeat alerts.

Tune thresholds via environment variables (see `.env.example`).

**Nothing here "reliably compounds" on its own.** Running more often doesn't
increase expected return -- shorter timeframes mean more noise (more false
signals) and more transaction friction (more trades crossing the bid-ask
spread), not a better algorithm.

## One-time setup

### 1. Plaid (holdings, read-only)
1. Create a free account at https://dashboard.plaid.com and grab your
   `client_id` and `secret` for the **Sandbox** environment first.
2. Put those in `.env` as `PLAID_CLIENT_ID` / `PLAID_SECRET`, `PLAID_ENV=sandbox`.
3. Run `python scripts/plaid_link.py`, open http://localhost:5000, click
   "Link Fidelity account". **You log into Fidelity inside Plaid's own secure
   widget** — this app never sees your Fidelity username or password.
4. Copy the access token it prints into `.env` as `PLAID_ACCESS_TOKEN`.
5. Once that works end-to-end in Sandbox, apply for Plaid **Production**
   access (required to link your real account — Plaid reviews this), switch
   `PLAID_ENV=production`, and repeat the link step for real.

### 2. Alpha Vantage (price history)
Get a free API key at https://www.alphavantage.co/support/#api-key and set
`ALPHAVANTAGE_API_KEY`. The free tier is rate-limited (25 requests/day) —
`main.py` already spaces requests out, but if you hold more than ~20-25
symbols you'll want a paid Alpha Vantage tier.

### 2b. Alpaca (only if you want `auto_trade.py` to trade for you)
Fidelity has no API for placing orders, so full automation means funding a
*different* account at a broker that supports it.

1. Create an account at https://alpaca.markets. You get a **paper trading**
   account automatically (simulated money, real market data) — start there.
2. Grab the paper account's API key/secret, set `ALPACA_API_KEY` /
   `ALPACA_SECRET_KEY`, and leave `ALPACA_PAPER=true`.
3. Set `WATCHLIST_SYMBOLS` to the tickers you want it allowed to open new
   positions in.
4. Run `python auto_trade.py` on a schedule (or manually) for at least a
   few weeks. Watch the printed log and the texted confirmations. Check
   Alpaca's dashboard to see what it actually did.
5. **Only once you're comfortable with its behavior:** fund a *live* Alpaca
   account with real money (a transfer you initiate yourself in Alpaca's
   UI), switch to the live API key/secret, and set `ALPACA_PAPER=false`.

Position size on a new BUY isn't a flat percentage. Each BUY signal carries a
0-1 **conviction score** — a blend of how far the trend has separated, how
strong the MACD histogram is relative to price, and how much RSI headroom is
left before overbought. That score linearly scales the position between
`MIN_POSITION_SIZE_PCT` (weakest qualifying signal) and `MAX_POSITION_SIZE_PCT`
(strongest) of account equity. This is a transparent heuristic built from the
same indicators already driving the BUY/SELL decision — not a separate model,
and not a claim that higher conviction means higher expected return.

Built-in safety limits:
- `MIN_POSITION_SIZE_PCT` / `MAX_POSITION_SIZE_PCT` — the sizing range above
  (defaults 2%-10% of equity, tune in `.env`).
- `MAX_DAILY_LOSS_PCT` — daily loss kill switch (default 3%). Once tripped,
  it places zero new orders for the rest of that run and just notifies you.
- **Never trades on margin** — every BUY is capped to actual available cash
  (`alpaca_client.get_cash`), even on a margin-enabled account where
  Alpaca's `buying_power` would allow more. A qualifying signal with no cash
  left just gets skipped. This is not configurable, since the whole point is
  to prevent uncontrolled leverage growth from repeated BUYs.
- **Never sells a position the same exchange day it was bought** — hardcoded,
  not configurable. This account is cash-settled (not margin), and rapid
  same-day buy/sell cycles risk a "good faith violation" that can get a cash
  account restricted to settled-funds-only trading for 90 days. A SELL
  signal (trend, pattern, or trailing stop) on something bought today just
  waits one more day.

These are basic guardrails, not a substitute for watching the account. There
is no limit on how many *different* symbols in `WATCHLIST_SYMBOLS` can signal
BUY in the same run, so a volatile watchlist can still deploy more capital in
one day than you might expect — keep the watchlist short while you're
building confidence.

### 2c. Optional: let it pick new stocks beyond your watchlist (screener)
By default `auto_trade.py` only ever trades `WATCHLIST_SYMBOLS` plus whatever
it's currently holding — it never looks for anything else. Setting
`SCREENER_ENABLED=true` turns on an additional scan of the S&P 500
(`app/sp500_tickers.txt`, a static snapshot — refresh it periodically) for
fresh BUY signals using the exact same strategy, and can open up to
`MAX_NEW_SCREENER_POSITIONS` brand-new positions per run in companies you
never explicitly chose.

This is a meaningfully bigger risk surface than the fixed watchlist: more
unfamiliar names, more capital in play, no "I recognize this company" check
from you. It's off by default — only turn it on after you've watched the
watchlist-only behavior for a while and trust it, and start with a low
`MAX_NEW_SCREENER_POSITIONS` (default 3).

### 3. Notifications: email and/or Twilio SMS (either, or both)
Both channels are independent and optional -- `auto_trade.py` sends through
whichever is configured.

**Email (simpler, recommended):** set `SMTP_HOST`/`SMTP_PORT`/`SMTP_USERNAME`/
`SMTP_PASSWORD`/`EMAIL_FROM`/`EMAIL_TO`. For iCloud Mail: `smtp.mail.me.com`,
port 587, and an **app-specific password** from appleid.apple.com (never
your real Apple ID password). Gmail and other providers work the same way
with their own SMTP host and app password.

**Twilio SMS:** create an account at https://www.twilio.com, buy a number,
and set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`, and
`TWILIO_TO_NUMBER`. US numbers require A2P 10DLC campaign registration
before SMS will actually send -- budget for review time and note that the
campaign must describe genuine application-to-person business messaging,
not personal/peer-to-peer use, or it will be rejected.

### 4. Run it locally first
```bash
pip install -r requirements.txt
python main.py          # advisory: Fidelity holdings, texts only
python auto_trade.py    # automated: trades your (paper) Alpaca account
```
Confirm you see sensible BUY/HOLD/SELL output before deploying either one.

## Deploying to Railway

1. Push this repo to GitHub, then create a new Railway project from it.
2. Add all the `.env` variables as Railway environment variables/secrets
   (never commit your real `.env`). Set `STATE_FILE=/data/state.json` to
   match the volume below.
3. Add a **Volume** mounted at `/data` so `state.json` persists between cron
   runs — otherwise every run looks like a fresh signal and you'll get
   duplicate texts/orders.
4. Set the service's cron schedule. `auto_trade.py` is intended to run every
   `BAR_TIMEFRAME_MINUTES` (default 15) during market hours -- e.g.
   `*/15 14-21 * * 1-5` (roughly 9am-4:45pm ET; adjust the hour range for
   daylight saving). The Dockerfile defaults to running `auto_trade.py`;
   override the start command to `python main.py` for the advisory-only
   script (which should instead run once daily, shortly after close).

## Limitations, read before relying on this

- Plaid's Investments product can lag real-time Fidelity data by hours.
- Alpha Vantage free tier is end-of-day data only, not intraday.
- This strategy is a conservative, well-documented combination of classic
  indicators — it is **not** a "best" algorithm and has no guarantee of
  future performance. Backtest it against historical data before trusting
  it with real decisions.
- `auto_trade.py` runs unattended and spends real money once `ALPACA_PAPER`
  is false. The kill switch and position-size cap reduce how much a bad
  day or a bug can cost you, but they don't eliminate the risk. Treat
  `ALPACA_PAPER=true` as the default, not a formality — give it real time
  in paper mode before trusting it with a live account, and only fund the
  live account with money you can afford to lose.
