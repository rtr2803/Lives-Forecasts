# Lives-Forecasts

Builds the **OPHANIM TRADES** macro briefing: a dark, multi-page PDF covering recent and upcoming macro catalysts for DXY, EUR/USD, Nasdaq 100 and XAU/USD.

It also has a **desktop terminal** that shows the same report with live prices.

Latest committed report: `reports/ophanim_trades_macro_2026-12-22.pdf`.

This is a research tool, not financial advice. The bias model uses judgement-set weights and has not been fitted or back-tested.

## Quick start

Needs Python 3.11 or newer.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env                      # optional: add any keys you have

python -m src.pipeline                    # live run, writes reports/ophanim_trades_macro_YYYY-MM-DD.pdf
python -m src.pipeline --mode fixture     # offline dry run on synthetic data, writes reports/fixture/
python -m src.pipeline --mode snapshot --data snapshots/2026-12-22    # rebuild the committed report
```

`--strict` makes a live run exit with code 3 when no market series or no upcoming events were found. The PDF is still written.

## Terminal

From source: `python -m src.terminal`, or `python -m src.terminal --demo` for the bundled 22 December 2026 capture, which needs no keys or network.

As an app: open **Actions > Terminal app**, pick the latest run and download the file for your system. Python is not needed.

| System | Start it |
|---|---|
| Windows | Unzip, double-click `OphanimTerminal.exe`. SmartScreen may warn because the file is not signed: **More info > Run anyway**. |
| macOS (Apple silicon) | Unzip, then in Terminal: `chmod +x OphanimTerminal && xattr -d com.apple.quarantine OphanimTerminal && ./OphanimTerminal` |
| Linux | Unzip, `chmod +x OphanimTerminal`, run it. |

Press **API keys** in the window and paste your keys. The app keeps them, unencrypted, in `OphanimTrades/.env` in your home folder and saves PDFs in `OphanimTrades/reports`. From source it uses the repository's `.env` and `reports/`.

- Prices stream from London Strategic Edge. The report rebuilds every 15 minutes, and 90 seconds after each scheduled release.
- DXY is computed from six FX rates with the ICE formula, because the feed has no DXY symbol. It can differ slightly from the ICE quote.
- The live NAS100 price is the Nasdaq futures contract. Key levels use the cash index.
- The window runs on `127.0.0.1` only. With `--host` set to anything else it becomes read-only and cannot show or change keys.

To build it yourself: `pip install pyinstaller==6.22.3 && pyinstaller packaging/ophanim.spec`. It builds for the system you run it on. The workflow builds all three when `packaging/` changes, on a `terminal-v*` tag, or by hand.

## Put it online with Vercel

1. On vercel.com choose **Add New > Project** and import this repository. Leave the build settings alone; `vercel.json` sets them.
2. Before pressing **Deploy**, add these under **Environment Variables**:

   | Name | Value |
   |---|---|
   | `TERMINAL_PASSWORD` | Required, 12 characters or more. The site stays closed without it. |
   | `LSE_API_KEY` | Live prices and levels |
   | `FRED_API_KEY` | Yields and macro series |

   `FINANCIALJUICE_API_KEY`, `FINNHUB_API_KEY` and `FMP_API_KEY` work here too.
3. Open the site. The browser asks for a user name and password: any user name works.

Vercel publishes `main` to the live address, and other branches to preview addresses. After changing a variable, redeploy for it to take effect.

**Keep the password to yourself.** The [London Strategic Edge licence](https://londonstrategicedge.com/licence/) covers personal use only. Showing its data to other people, even free of charge, needs an Enterprise licence. To open the site to others, remove `LSE_API_KEY` first and check the terms of your other sources.

How it differs from the desktop app:

- Prices refresh every 45 seconds instead of tick by tick, because Vercel does not keep a stream open in the background.
- The report rebuilds when you have the page open and it is more than 15 minutes old, or 90 seconds after a release. The first load after a quiet spell builds a new one, which can take a minute or so.
- Keys are set in Vercel, not in the window.
- The desktop app and the site share the LSE limit of 60 calls a minute, so avoid running both at once.

## Data sources

Everything works without keys, with less coverage. A source that is missing, refused, rate-limited or malformed is recorded on the audit page, and the run carries on.

| Source | Key | What it adds |
|---|---|---|
| FinancialJuice REST and WebSocket | `FINANCIALJUICE_API_KEY`, optional `FINANCIALJUICE_WS_URL` | Real-time calendar and news. Paid plan. |
| London Strategic Edge | `LSE_API_KEY` (free plan) | **Live prices and key levels**, daily candles, calendar with consensus, US and German yields, implied volatility, futures positioning. |
| FRED | `FRED_API_KEY` (free) | Yields, dollar index, macro series. Uses the public CSV download without a key. |
| Finnhub | `FINNHUB_API_KEY` | Vendor calendar. Paid plan; free keys get HTTP 403. |
| Financial Modeling Prep | `FMP_API_KEY` | Vendor calendar and a second quote source. With neither this nor LSE, live prices show `Source Pending`. |
| Forex Factory weekly export | none | This week's consensus. Never carries actuals. |
| RSS (Fed, ECB, FinancialJuice) | none | Headlines, speeches, some prints. |
| Desk ledger, `data/curated/releases.json` | none | Hand-checked values, each with a link and retrieval time. |

Keys are read from the environment or `.env`. They are never written to logs or the PDF.

### Keeping the desk ledger current

The ledger is a dated file, not a feed. Without a calendar key it is the only source for actuals that FRED does not carry (ISM, consumer confidence, ECB, the control group), for past consensus, and for release dates beyond this week. Add rows to `data/curated/releases.json` as releases come out. Its age is shown on the audit page, and rows outside the forecast window are ignored.

## Rules the report follows

- Every previous, forecast and actual value shows a source tag and retrieval time. Anything unavailable prints `N/A (Unverified)`.
- When sources disagree, the order is official, wire, vendor, aggregator, press. The losing values are listed in section 5b.
- Consensus is never taken from an official source or a model forecast.
- Revised figures replace the first print, which is shown beside them.
- Key levels come from a data feed or show `Source Pending`. Levels quoted in articles are listed separately as reference.
- Central bank speakers have their own section, apart from scheduled data.
- Rates, volatility and positioning readings (section 1d) are context. They do not change the bias score.
- The data quality score measures sourcing and freshness, not the chance that a view is right.

## Schedule

`.github/workflows/briefing.yml` runs lint, tests and the offline dry run on every pull request and push to `main`. On weekdays at 11:45 and 21:30 UTC it also makes a live briefing and uploads the PDF as a workflow artifact, kept for 90 days. You can start one by hand from the Actions tab.

Scheduled runs start only once the workflow is on the default branch. Add keys under **Settings > Secrets and variables > Actions**, using the names above.

## Layout

```
config/pipeline.yaml     window, sources, event list, bias weights, score weights
src/connectors/          one module per source
src/normalize.py         vendor text to numbers, event names, reference periods
src/reconcile.py         merges sources, tracks revisions and conflicts
src/forecast/            factors, correlation regimes, scenario trees, bias, playbooks
src/terminal.py          desktop terminal: local server, price stream, rebuild loop
src/web.py, app.py       the same terminal as a password-protected site for Vercel
src/terminal_ui/         its window (plain HTML, CSS, JavaScript)
src/pdf/                 drawing kit and page layout (ReportLab)
packaging/               PyInstaller build of the terminal
scripts/                 fixture generator, PDF layout check
snapshots/               captured real responses, replayable
fixtures/synthetic/      invented data for offline runs
```

To add an event, add an entry under `events` in `config/pipeline.yaml` with a `match` pattern. To add a source, write `fetch(ctx) -> Bundle` and list it in `src/connectors/__init__.py`.

**Time zones:** Morocco moved to permanent GMT on 20 September 2026. Older time zone data prints Casablanca an hour late, so the pipeline uses the `tzdata` package and stops if it is out of date.

Fonts are IBM Plex, under the SIL Open Font License in `assets/fonts/`.
