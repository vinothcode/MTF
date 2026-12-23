"""Walk-forward backtest for Daily/4H overlap + 5-minute rejection."""
from __future__ import annotations

import numpy as np
import pandas as pd

from mtf_engine import atr, find_zones, best_overlap


def _resample_4h(intraday: pd.DataFrame) -> pd.DataFrame:
    return intraday.resample("4h", origin="start_day").agg({
        "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
    }).dropna()


def _daily_history_before(daily: pd.DataFrame, bar_timestamp) -> pd.DataFrame:
    """Return completed daily candles before the intraday session, with aligned datetime types."""
    d = daily.copy()
    d_index = pd.DatetimeIndex(pd.to_datetime(d.index))
    if d_index.tz is not None:
        d_index = d_index.tz_localize(None)
    d.index = d_index.astype("datetime64[ns]")
    cutoff = pd.Timestamp(bar_timestamp)
    if cutoff.tzinfo is not None:
        cutoff = cutoff.tz_localize(None)
    cutoff = cutoff.normalize().to_datetime64().astype("datetime64[ns]")
    return d.loc[d.index < cutoff]


def _structure_trend(zones) -> str:
    """Classify structure from the two latest confirmed swing highs and lows."""
    supplies = sorted((z for z in zones if z.kind == "supply"), key=lambda z: z.timestamp)
    demands = sorted((z for z in zones if z.kind == "demand"), key=lambda z: z.timestamp)
    if len(supplies) < 2 or len(demands) < 2:
        return "NEUTRAL"
    prev_high = (supplies[-2].low + supplies[-2].high) / 2
    last_high = (supplies[-1].low + supplies[-1].high) / 2
    prev_low = (demands[-2].low + demands[-2].high) / 2
    last_low = (demands[-1].low + demands[-1].high) / 2
    if last_high > prev_high and last_low > prev_low:
        return "BULLISH"
    if last_high < prev_high and last_low < prev_low:
        return "BEARISH"
    return "NEUTRAL"


def _rejection(candle: pd.Series, side: str, low: float, high: float) -> bool:
    touched = float(candle["Low"]) <= high and float(candle["High"]) >= low
    body = abs(float(candle["Close"]) - float(candle["Open"]))
    lower = min(float(candle["Open"]), float(candle["Close"])) - float(candle["Low"])
    upper = float(candle["High"]) - max(float(candle["Open"]), float(candle["Close"]))
    if side == "BUY":
        return bool(touched and candle["Close"] > candle["Open"] and lower >= body * 0.5)
    return bool(touched and candle["Close"] < candle["Open"] and upper >= body * 0.5)


def run_backtest(symbol: str, daily: pd.DataFrame, intraday: pd.DataFrame,
                 min_rr: float = 5.0, atr_buffer: float = 0.25,
                 max_bars: int = 5000,
                 require_trend_alignment: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    """No-lookahead walk-forward simulation on 5-minute bars. Entries occur at signal-bar close."""
    bars = intraday.tail(max_bars).copy()
    trades = []
    i = 350
    while i < len(bars) - 2:
        ts = bars.index[i]
        d_hist = _daily_history_before(daily, ts)
        h_hist = bars.iloc[:i + 1]
        if len(d_hist) < 40 or len(h_hist) < 100:
            i += 1
            continue
        h4_hist = _resample_4h(h_hist)
        dz = find_zones(d_hist, "Daily", lookback=250)
        hz = find_zones(h4_hist, "4H", lookback=350)
        price = float(bars["Close"].iloc[i])
        overlap = best_overlap(dz, hz, price)
        if overlap is None:
            i += 1
            continue
        kind, zlow, zhigh, _, _ = overlap
        side = "BUY" if kind == "demand" else "SELL"
        daily_trend = _structure_trend(dz)
        h4_trend = _structure_trend(hz)
        required_trend = "BULLISH" if side == "BUY" else "BEARISH"
        if require_trend_alignment and not (
            daily_trend == required_trend and h4_trend == required_trend
        ):
            i += 1
            continue
        candle = bars.iloc[i]
        if not _rejection(candle, side, zlow, zhigh):
            i += 1
            continue

        entry = float(candle["Close"])
        buffer = atr(h_hist.tail(100)) * atr_buffer
        stop = zlow - buffer if side == "BUY" else zhigh + buffer
        risk = entry - stop if side == "BUY" else stop - entry
        if risk <= 0:
            i += 1
            continue
        target = entry + min_rr * risk if side == "BUY" else entry - min_rr * risk

        exit_price = None
        exit_time = None
        outcome = "OPEN"
        exit_i = len(bars) - 1
        for j in range(i + 1, len(bars)):
            bar = bars.iloc[j]
            if side == "BUY":
                hit_stop = float(bar["Low"]) <= stop
                hit_target = float(bar["High"]) >= target
            else:
                hit_stop = float(bar["High"]) >= stop
                hit_target = float(bar["Low"]) <= target
            # If both levels are crossed in one OHLC bar, assume stop first (conservative).
            if hit_stop:
                exit_price, outcome, exit_i = stop, "LOSS", j
                break
            if hit_target:
                exit_price, outcome, exit_i = target, "WIN", j
                break
        if exit_price is None:
            exit_price = float(bars["Close"].iloc[-1])
            outcome = "OPEN"
        pnl_r = ((exit_price - entry) / risk) if side == "BUY" else ((entry - exit_price) / risk)
        trades.append({
            "symbol": symbol, "side": side, "entry_time": ts, "exit_time": bars.index[exit_i],
            "entry": entry, "stop": stop, "target": target, "exit": exit_price,
            "zone_low": zlow, "zone_high": zhigh, "result": outcome,
            "daily_trend": daily_trend, "h4_trend": h4_trend,
            "trend_aligned": daily_trend == required_trend and h4_trend == required_trend,
            "R_multiple": round(float(pnl_r), 3)
        })
        # One position at a time; resume after its exit.
        i = max(i + 1, exit_i + 1)

    frame = pd.DataFrame(trades)
    if frame.empty:
        return frame, pd.DataFrame(columns=["trade", "equity_R"])
    frame["equity_R"] = frame["R_multiple"].cumsum()
    curve = frame[["equity_R"]].copy()
    curve.insert(0, "trade", np.arange(1, len(curve) + 1))
    return frame, curve
