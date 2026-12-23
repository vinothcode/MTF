"""Daily / 4H supply-demand overlap with 5-minute rejection confirmation."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Optional

import numpy as np
import pandas as pd
import yfinance as yf


@dataclass
class Zone:
    kind: str
    low: float
    high: float
    timeframe: str
    timestamp: str
    strength: float = 0.0


@dataclass
class Setup:
    symbol: str
    side: str
    status: str
    entry: float
    stop: float
    target: float
    rr: float
    zone_low: float
    zone_high: float
    reason: str

    def as_dict(self):
        return asdict(self)


def normalize_symbol(symbol: str) -> str:
    s = symbol.strip().upper()
    if not s:
        raise ValueError("Enter an NSE symbol.")
    return s if s.endswith(".NS") else f"{s}.NS"


def download_data(symbol: str, period: str = "60d") -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    ticker = normalize_symbol(symbol)
    intraday = yf.download(ticker, period=period, interval="5m", auto_adjust=True,
                         progress=False, threads=False)
    daily = yf.download(ticker, period="5y", interval="1d", auto_adjust=True,
                        progress=False, threads=False)
    intraday = _clean_ohlcv(intraday)
    daily = _clean_ohlcv(daily)
    if intraday.empty or daily.empty:
        raise ValueError(f"No Yahoo Finance data returned for {ticker}. Check the symbol or try again.")
    # 5-minute intraday data are resampled to approximate 4-hour buckets.
    four_hour = intraday.resample("4h", origin="start_day").agg({
        "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
    }).dropna()
    return daily, four_hour, intraday


def _clean_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    required = ["Open", "High", "Low", "Close", "Volume"]
    if not all(c in df.columns for c in required):
        return pd.DataFrame()
    out = df[required].copy()
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out.dropna(subset=["Open", "High", "Low", "Close"])


def atr(df: pd.DataFrame, length: int = 14) -> float:
    if len(df) < 2:
        return max(float(df["High"].iloc[-1] - df["Low"].iloc[-1]), 0.01)
    prev = df["Close"].shift(1)
    tr = pd.concat([
        df["High"] - df["Low"],
        (df["High"] - prev).abs(),
        (df["Low"] - prev).abs()
    ], axis=1).max(axis=1)
    value = tr.rolling(length).mean().iloc[-1]
    return float(value if pd.notna(value) and value > 0 else tr.tail(length).mean())


def find_zones(df: pd.DataFrame, timeframe: str, lookback: int = 180,
               pivot_width: int = 3) -> list[Zone]:
    """Build simple, reproducible zones around confirmed swing candles."""
    data = df.tail(lookback).copy()
    if len(data) < pivot_width * 2 + 10:
        return []
    volatility = atr(data)
    zones: list[Zone] = []
    highs = data["High"].to_numpy()
    lows = data["Low"].to_numpy()
    for i in range(pivot_width, len(data) - pivot_width):
        left_h = highs[i-pivot_width:i]
        right_h = highs[i+1:i+pivot_width+1]
        left_l = lows[i-pivot_width:i]
        right_l = lows[i+1:i+pivot_width+1]
        row = data.iloc[i]
        stamp = str(data.index[i])
        body_low = float(min(row["Open"], row["Close"]))
        body_high = float(max(row["Open"], row["Close"]))
        if highs[i] >= max(left_h.max(), right_h.max()):
            low = body_low
            high = float(highs[i])
            if high > low:
                zones.append(Zone("supply", low, high, timeframe, stamp,
                                  round((high-low) / max(volatility, 1e-9), 2)))
        if lows[i] <= min(left_l.min(), right_l.min()):
            low = float(lows[i])
            high = body_high
            if high > low:
                zones.append(Zone("demand", low, high, timeframe, stamp,
                                  round((high-low) / max(volatility, 1e-9), 2)))
    return zones


def best_overlap(daily_zones: list[Zone], h4_zones: list[Zone],
                 price: float) -> Optional[tuple[str, float, float, Zone, Zone]]:
    candidates = []
    for dz in daily_zones:
        for hz in h4_zones:
            if dz.kind != hz.kind:
                continue
            low, high = max(dz.low, hz.low), min(dz.high, hz.high)
            if low >= high:
                continue
            # Prefer nearby zones; a zone must not be excessively far from price.
            distance = abs(price - (low + high) / 2) / max(price, 1e-9)
            if distance <= 0.15:
                candidates.append((distance, dz.kind, low, high, dz, hz))
    if not candidates:
        return None
    _, kind, low, high, dz, hz = min(candidates, key=lambda x: x[0])
    return kind, low, high, dz, hz


def _intraday_confirmation(intraday: pd.DataFrame, side: str, low: float, high: float) -> bool:
    # Use the latest completed 5-minute candle, not a still-forming candle.
    if len(intraday) < 3:
        return False
    candle = intraday.iloc[-2]
    touched = float(candle["Low"]) <= high and float(candle["High"]) >= low
    body = abs(float(candle["Close"]) - float(candle["Open"]))
    lower_wick = min(float(candle["Open"]), float(candle["Close"])) - float(candle["Low"])
    upper_wick = float(candle["High"]) - max(float(candle["Open"]), float(candle["Close"]))
    if side == "BUY":
        return touched and candle["Close"] > candle["Open"] and lower_wick >= body * 0.5
    return touched and candle["Close"] < candle["Open"] and upper_wick >= body * 0.5



def detect_harmonic_patterns(intraday: pd.DataFrame, lookback: int = 240) -> list[dict]:
    """Detect completed XABCD harmonic structures from confirmed 5-minute swing pivots."""
    data = intraday.tail(lookback)
    if len(data) < 30:
        return []
    highs, lows = data["High"].to_numpy(), data["Low"].to_numpy()
    pivots = []
    width = 3
    for i in range(width, len(data) - width):
        is_high = highs[i] >= max(highs[i-width:i+width+1])
        is_low = lows[i] <= min(lows[i-width:i+width+1])
        if is_high and is_low:
            continue
        if is_high:
            pivots.append((i, float(highs[i]), "H"))
        elif is_low:
            pivots.append((i, float(lows[i]), "L"))
    # Keep alternating pivots, retaining the more extreme point in a same-side run.
    alternating = []
    for p in pivots:
        if alternating and alternating[-1][2] == p[2]:
            if (p[1] > alternating[-1][1]) if p[2] == "H" else (p[1] < alternating[-1][1]):
                alternating[-1] = p
        else:
            alternating.append(p)
    if len(alternating) < 5:
        return []
    patterns = []
    # Evaluate recent XABCD windows, allowing a completed pattern per D pivot.
    for end in range(4, len(alternating)):
        pts = alternating[end-4:end+1]
        kinds = "".join(p[2] for p in pts)
        if kinds not in ("HLHLH", "LHLHL"):
            continue
        X, A, B, C, D = pts
        xa, ab, bc, cd = abs(A[1]-X[1]), abs(B[1]-A[1]), abs(C[1]-B[1]), abs(D[1]-C[1])
        ad = abs(D[1]-A[1])
        if min(xa, ab, bc, cd) <= 0:
            continue
        r_ab, r_bc, r_cd, r_ad = ab/xa, bc/ab, cd/bc, ad/xa
        name = None
        # Ratio bands are deliberately tolerant for noisy 5-minute candles.
        if 0.58 <= r_ab <= 0.68 and 0.35 <= r_bc <= 0.90 and 1.10 <= r_cd <= 1.75 and 0.72 <= r_ad <= 0.86:
            name = "Gartley"
        elif 0.35 <= r_ab <= 0.55 and 0.35 <= r_bc <= 0.90 and 1.50 <= r_cd <= 2.90 and 0.82 <= r_ad <= 0.95:
            name = "Bat"
        elif 0.72 <= r_ab <= 0.88 and 0.35 <= r_bc <= 0.90 and 1.50 <= r_cd <= 2.90 and 1.20 <= r_ad <= 1.75:
            name = "Butterfly"
        elif 0.35 <= r_ab <= 0.70 and 0.35 <= r_bc <= 0.90 and 2.00 <= r_cd <= 4.00 and 1.45 <= r_ad <= 1.80:
            name = "Crab"
        elif 0.35 <= r_ab <= 0.70 and 1.00 <= r_bc <= 1.70 and 1.00 <= r_cd <= 2.00:
            name = "Shark"
        if name:
            patterns.append({
                "name": name, "points": [(data.index[p[0]], p[1]) for p in pts],
                "side": "BUY" if kinds == "LHLHL" else "SELL",
                "completion_time": data.index[D[0]], "completion_price": D[1],
                "ratios": {"AB_XA": round(r_ab, 3), "BC_AB": round(r_bc, 3),
                           "CD_BC": round(r_cd, 3), "AD_XA": round(r_ad, 3)}
            })
    # Deduplicate by D timestamp and pattern; keep the latest 12 completed patterns.
    unique = {}
    for p in patterns:
        unique[(p["name"], p["completion_time"])] = p
    return list(unique.values())[-12:]


def analyze(symbol: str, daily: pd.DataFrame, h4: pd.DataFrame,
            intraday: pd.DataFrame, min_rr: float = 5.0,
            atr_buffer: float = 0.25) -> Setup:
    price = float(intraday["Close"].iloc[-1])
    dz = find_zones(daily, "Daily", lookback=250)
    hz = find_zones(h4, "4H", lookback=350)
    overlap = best_overlap(dz, hz, price)
    if overlap is None:
        return Setup(symbol, "NONE", "NO SETUP", price, np.nan, np.nan, 0,
                     np.nan, np.nan, "No nearby same-side Daily / 4H zone overlap.")
    kind, low, high, _, _ = overlap
    side = "BUY" if kind == "demand" else "SELL"
    confirmed = _intraday_confirmation(intraday, side, low, high)
    if not confirmed:
        return Setup(symbol, side, "WATCH", price, np.nan, np.nan, 0, low, high,
                     "Daily / 4H overlap found; waiting for completed 5-minute rejection confirmation.")
    buffer = atr(intraday.tail(100)) * atr_buffer
    entry = price
    stop = low - buffer if side == "BUY" else high + buffer
    risk = abs(entry - stop)
    target = entry + min_rr * risk if side == "BUY" else entry - min_rr * risk
    rr = abs(target - entry) / risk if risk else 0
    if (side == "BUY" and entry <= stop) or (side == "SELL" and entry >= stop) or rr < min_rr:
        return Setup(symbol, side, "INVALID", entry, stop, target, rr, low, high,
                     "Risk/reward validation failed.")
    return Setup(symbol, side, "TRADE", entry, stop, target, rr, low, high,
                 "5-minute rejection confirmed at same-side Daily / 4H overlap.")


def analyze_symbol(symbol: str, period: str = "60d", min_rr: float = 5.0,
                   atr_buffer: float = 0.25) -> tuple[Setup, tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]]:
    daily, h4, intraday = download_data(symbol, period)
    return analyze(symbol, daily, h4, intraday, min_rr, atr_buffer), (daily, h4, intraday)
