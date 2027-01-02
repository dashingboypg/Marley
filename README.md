# Marley (Superbot)

A long-only grid bot for Delta Exchange India, run on one EC2 server, plus the login server for the Meryl app.

## Update the server (the only routine you need)
1. On GitHub, upload the changed files (they replace the old ones).
2. On EC2:
```
cd ~/Marley && git pull && bash update.sh
```
3. Bots keep running the old code until you restart each one: `bot restart NAME`.

`VERSION` (printed by update.sh) tells you which build is on the server. Never upload keys, `.pem` files or `state-*` folders (`.gitignore` blocks them).

## Commands (`bot NAME` = the AWS secret's name)
| Command | What it does |
|---|---|
| `bot start NAME` | starts; reads your Delta position and the secret, lays the whole grid fresh |
| `bot stop NAME` | stops and cancels its pending orders (position stays) |
| `bot restart NAME` | stop, cancel the bot's own orders, start: the SAVED grid is laid again at the same prices (same as `bot repair`) |
| `bot fresh NAME` | a NEW grid from your position at today's price: the only command that moves the grid |
| `bot restart NAME --keep-orders` | restart without touching the live orders |
| `bot preview NAME` | shows the grid it would lay, places nothing |
| `bot logs NAME` / `bot status NAME` / `bot list` | look at it |

## The secret (AWS Secrets Manager, one per bot)
Rows (names are not case-sensitive), see the two `*_secret_example.json` files:

| Row | Meaning |
|---|---|
| API_Key, API_Secret | Delta keys (trade permission only, server IP whitelisted) |
| Symbol | e.g. SOXLBUSD |
| Step | buy levels this far apart |
| Counter_Step | each lot sells this far above where it was bought (default = Step) |

Strategy and Analyze have a **Counter step** box next to the step; leave it blank for the same as Step. The cycle count, profit, fees, capital and return are then worked out with each lot sold that far above its buy (paper loss and Keep at least depend only on the buy levels and do not change). Strategy saves it as Counter_Step when it starts the bot. "Compare steps" varies the step and keeps the counter step you typed.
| Order_Size | lots per order (default 1) |
| Max_Position | the most lots it may hold; the only size limit |
| Leverage | used to show margin needs |
| Max_Open_Orders | order limit, shared between sells and buys by need |
| Order_Range_Pct | only orders within this % of the price stay live (default 10, 0 = all) |
| Compound | true: when profit reaches the price of 1 lot, buy one more lot and sell it above the highest sell |
| Floor_Price | optional: no buying below this price |

Any other row is ignored, and the bot lists what it ignored in the log.

## How it behaves
- It follows your real Delta position: every lot you hold gets one sell, one step apart, starting just above the current price (even if the price is below what the lots cost). A lot sold below its cost is booked as a real loss, and with Compound it counts against the profit pot. Lots you add or sell by hand are noticed.
- A clean start (no live orders) rebuilds the grid from the position and the current secret, so a changed Step takes effect on the next start. Totals (cycles, profit, fees) carry over. Held lots are costed at your average entry price from Delta, for the profit numbers only.
- A crash or automatic restart with live orders keeps the grid as it was.
- If Delta refuses buys (for example reduce-only mode around ETF dividends), the bot says so in one line, keeps selling, and tries buys again every 30 seconds.

## Login server (app)
`marley_api.py` (served by `install_api.sh`: waitress + Caddy, https://marleyandme.in). Logins: `venv/bin/python marley_api.py adduser NAME [--bots A,B]`. Friends can sign up themselves with a one-time invite code: make yourself admin once (`marley_api.py setadmin NAME`), then make codes in the app (Account tab) or with `marley_api.py invite`. A new user adds their own Delta keys in the app, then picks the instrument and settings on the Bot screen. Up to 15 users (`MARLEY_MAX_USERS`). Needs the policy in `aws_policy_marley_api.json` on the IAM role.

## Files
- bot: `superbot_core.py` (the grid engine), `superbot_run.py` (runner, secret reader), `delta_adapter.py` (Delta API), `reinvest.py`
- tools: `cancel_orders.py`, `count_moves.py`, `moves.py`, `candles.py`, `delta_probe.py`
- login server for the app: `marley_api.py`, `install_api.sh`, `aws_policy_marley_api.json`
- server setup: `bot_command.sh`, `update.sh`, `superbot@.service`, `requirements.txt`
- tests: `test_*.py`, run with `python3 -m pytest -q`
- examples: `SOXL_secret_example.json`, `SNXX_secret_example.json`


## Formulas and candles
Every money formula lives in `formulas.py` (server) and `app_logic.js` (app) and is checked against each other by `test_formulas.py`. Candle sizes are 3 min, 5 min, 15 min, 1 hour, 1 day; 1 minute candles are gone and their saved files are deleted on start. One fee rate everywhere: 0.02% maker plus 18% GST per side.
`/api/plan/range` counts the cycles of the plan's whole range (fixed levels Top to Bottom) on 12 months of 3 minute candles: a lot is bought when the price falls through a level and sold one step higher, and a level can repeat. `range_cycles` in `formulas.py` is checked against a level-by-level count in `test_formulas.py`.

The start-price replay is gone. Analyze (`/api/moves`) walks fixed levels from the period's highest to its lowest price (or your Bottom / Most lots limits) and Strategy (`/api/plan/range`) walks your own Top to Bottom; both use `range_cycles` in `formulas.py`, so the same Top, Bottom, step and candles always give the same numbers.

**Updates from the phone.** Every successful app build is published as the public release `latest` (file `Meryl.apk`, notes `build=<number>`); Account > App version checks it and has a Download button (Android still asks you to tap Install). Admin only: Account > Server > Update the server runs the fixed command `git pull --ff-only && bash update.sh` in its own systemd unit (`marley-update`) and shows the end of `update.log`. It needs passwordless `sudo` for the server's user (the default on EC2) and changes nothing else; running bots are not restarted.

**Restart keeps the grid.** `bot restart NAME` (same as `bot repair NAME`; `--check` only looks) cancels only the bot's own orders and the bot lays them again at the SAVED sell prices on the SAME grid. Stop then Start behaves the same. Lots bought by hand get a sell (nearest sell minus a step, or the farthest plus a step); lots sold by hand drop the highest sells. Only `bot fresh NAME` (app: Start fresh grid) builds a new grid at today's price.
**Settings.** Changing Step or Counter Step re-lays the whole grid on the new step (the anchor and lots stay; the lowest sell stays where it is). Order size and Max position only apply to buys placed afterwards, and never move or remove sells already placed.
**Safety.** The bot's record is written whole or not at all; a damaged record stops the bot instead of laying a new grid. Start, Restart, Repair and Start fresh grid are refused while another bot runs on the same Delta account and instrument, and only one command per bot runs at a time.

**Order range.** `Order_Range_Pct` (the app calls it Buy range) now limits only how far below the price buys are placed. Every lot you hold keeps its sell on Delta, however far above the price (the order limit still caps the total, nearest sells first). An empty row means 10, and the Bot screen now shows that 10 instead of an empty box. A sell Delta refuses is retried after a minute, not every tick.

**Lots bought by hand.** Each one gets exactly one sell, placed one lot at a time: if the nearest sell is 2 or more steps above today's price the new sell goes one step below the nearest sell; otherwise one step above the farthest sell. (With no sells yet, just above the price.) Never two sells at one price. The bot's automatic catch-up and `bot repair` both use this rule; `bot repair` also accepts Delta holding MORE lots than the record (it refuses when Delta holds fewer).

**Analyze: two ways to count.** "From the start price" (the default) treats the first price of the period as Top, as for a bot started then, so there are no lots above it; "Whole range" uses the period's highest price as Top. Bottom is the period's lowest in both. The same Top, Bottom, step and candles give the same numbers as Strategy (`/api/moves?start=1`).

## Place orders once (one-time ladder)
Home -> Once. Puts a buy ladder (Top down to Bottom) and/or a sell ladder (From up to To) on Delta **once**. No bot runs, and nothing is placed again when an order fills.
- Preview first (every price, lots, margin); nothing is sent until you confirm.
- Prices are rounded to 0.2 by default (never finer than the tick). Buys only below the price, sells only above it.
- Sells are reduce-only: they can only close lots you already hold, so no short selling.
- If margin is short, the order limit is passed or the sells exceed your lots, nothing is placed and the shortfall is shown.
- Refused while a bot is running on the same account and instrument (a bot restart would cancel these orders).
- The preview also shows the paper loss if the price fell to the lowest buy (with your lots already held), the money to keep at least (loss + margin on those lots + 10%) and your free margin against it. A short free margin warns but does not block.
- Any Delta instrument can be used on the chosen account (instrument picker; Leverage box for the margin numbers). The "bot is running" block applies only to the instrument chosen.
- The orders are tagged `so-`. The bots never touch them; "Cancel these orders" cancels exactly these.


## Outlook: what happened before

Home -> Outlook. Everything is a count over past daily candles (up to about 3 years), with the number of cases shown. It never says buy or sell and is not a forecast.

- **After days like today:** the past days closest to today in volatility, last-week move and distance below the 30-day high (at least 5 days apart), and what followed over 7, 30 and 90 days: spread of the return, deepest dip, chance of falling 5/10/20/30% and of touching your Bottom, each against all days.
- **Support and resistance:** price zones where swing highs and lows piled up, with touches, held and broke. **Ranges:** usual 30-day range and what came after it.
- **Bollinger bands and a Nadaraya-Watson envelope:** what followed touches of the lower/upper band against a normal day. The envelope uses only candles up to each day (it never repaints), so it looks less flattering than the TradingView one.
- **Your grid:** notes on step against the daily move, Bottom against the lows, range width; a stress test of the 5 worst 30-day falls on record (loss, keep at least, money left); gaps in grid steps; the step that would have returned most on the last 90 days of hourly candles.
- **Track record:** (1) looking back: at each past point only the candles up to then are used, the 30-day odds are written down and compared with what happened (right side of 50%, calibration table, and a miss score against simply quoting normal odds); (2) live: each odds line the app shows is saved once a day per instrument (`outlook_log.json`) and scored after 30 days.
- **Bot check:** pick a bot to replay its Step / Counter step on past candles for the days the server recorded, against what it really did.

Server: `outlook.py` (pure maths, tests in `test_outlook.py`), endpoints `/api/outlook`, `/api/outlook/log`, `/api/bots/<name>/reality`.

**Data releases and Fed decisions.** `events.py` holds the FOMC decision days (2021 to 2027), CPI dates (exact from 2026) and the jobs report (BLS rule before late 2025, exact after). Outlook shows the next ones and how wide price's range was on such days against a normal day, and the next day, in your grid steps when a step is filled in. It measures size, not direction. To add or correct dates without a new build, put a file `events_extra.json` in the server folder, e.g. `{"cpi": ["2027-04-14"]}`.

**Other changes (2027-01-02).** Account screen: Add a Delta account sits just above Sign out, which is now the last item. Return %: Strategy shows the return on your own cash at the leverage as well as on the lots' cost; Analyze has an optional Leverage box for the same. The "keep at least" of other bots now lays their future buys on each bot's own grid (its saved anchor). Account value without Delta's net equity now adds the dollar wallets (USD, USDT, USDC) instead of taking only the largest one. The APK is built for 64-bit phones only (about a third smaller), and each build deletes the older Actions build files.

**Outlook Summary.** The top card gives a grid verdict (OK / Caution / Risky, with the reasons: chance of touching the Bottom, the stress test against your money, step against the daily move, gaps, a data release within 7 days, wild volatility) and a soft direction lean. The lean needs at least 2 agreeing signals and is shown only when the engine's own looking-back odds for this instrument beat normal odds; otherwise it says "No lean" and why. Each lean is saved in the live record and scored after 30 days.
