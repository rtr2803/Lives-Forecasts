# Lives-Forecasts

Builds the **OPHANIM TRADES** macro briefing: a dark, multi-page PDF covering recent and upcoming macro catalysts for DXY, EUR/USD, Nasdaq 100 and XAU/USD.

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

## Data sources

Everything works without keys, with less coverage. A source that is missing, refused, rate-limited or malformed is recorded on the audit page, and the run carries on.

| Source | Key | What it adds |
|---|---|---|
| FinancialJuice REST and WebSocket | `FINANCIALJUICE_API_KEY`, optional `FINANCIALJUICE_WS_URL` | Real-time calendar and news. Paid plan. |
| FRED | `FRED_API_KEY` (free) | Yields, dollar index, macro series. Uses the public CSV download without a key. |
| Finnhub | `FINNHUB_API_KEY` | Vendor calendar. Paid plan; free keys get HTTP 403. |
| Financial Modeling Prep | `FMP_API_KEY` | Vendor calendar and **live quotes**. Without it, live prices show `Source Pending`. |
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
src/pdf/                 drawing kit and page layout (ReportLab)
scripts/                 fixture generator, PDF layout check
snapshots/               captured real responses, replayable
fixtures/synthetic/      invented data for offline runs
```

To add an event, add an entry under `events` in `config/pipeline.yaml` with a `match` pattern. To add a source, write `fetch(ctx) -> Bundle` and list it in `src/connectors/__init__.py`.

**Time zones:** Morocco moved to permanent GMT on 20 September 2026. Older time zone data prints Casablanca an hour late, so the pipeline uses the `tzdata` package and stops if it is out of date.

Fonts are IBM Plex, under the SIL Open Font License in `assets/fonts/`.
