# MTF — Multi-Timeframe Supply & Demand

A clean Python + Streamlit NSE stock scanner based on one strategy only:

**Daily supply/demand zone → 4H same-side overlap → completed 5-minute rejection → minimum 1:5 risk/reward.**

## Run locally

Python 3.10+ recommended.

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
streamlit run app.py
```

## Current features

- NSE ticker normalization (for example, `RELIANCE` becomes `RELIANCE.NS`).
- Daily history and 15-minute intraday data from Yahoo Finance (intraday history limited to 60 days).
- 4H candles resampled from 5-minute candles.
- Swing-based supply and demand zones.
- Same-side Daily / 4H zone overlap selection.
- Completed 15-minute rejection confirmation.
- ATR-buffered stop-loss and minimum 5R target.
- Multi-symbol scanner, CSV export, chart view and session-only paper journal.

## Signal states

- `TRADE`: overlap and 15-minute confirmation found; risk/reward check passed.
- `WATCH`: overlap found, but 15-minute confirmation is absent.
- `NO SETUP`: no nearby same-side Daily / 4H overlap.
- `INVALID`: risk/reward validation failed.
- `DATA ERROR`: data could not be retrieved or processed.

## Important data limitations

Yahoo Finance intraday history is limited and may vary by symbol. This app derives approximate 4H candles from 15-minute data, so 4H coverage is limited by the available intraday history. The 4H resampling is a clock-based approximation, not an exchange-session calendar. Verify candle boundaries and data quality before relying on signals.

## Risk and execution

This is a research and paper-trading tool, not an automated execution system. It does not place broker orders. Signals are not guaranteed and should be independently validated before any financial decision.
