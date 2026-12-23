from __future__ import annotations

from datetime import datetime
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from mtf_engine import analyze_symbol, find_zones, download_data
from backtest_engine import run_backtest

st.set_page_config(page_title="MTF | Supply & Demand", page_icon="📊", layout="wide")

st.title("MTF — Multi-Timeframe Supply & Demand")
st.caption("Daily zone → 4H overlap → completed 1H rejection → minimum 1:3 risk/reward")

with st.sidebar:
    st.header("Scanner settings")
    symbols_text = st.text_area("NSE symbols (comma or line separated)",
                                "RELIANCE, TCS, HDFCBANK, INFY, ICICIBANK")
    period = st.selectbox("Hourly history", ["730d", "365d", "180d"], index=0)
    min_rr = st.number_input("Minimum risk/reward", min_value=3.0, max_value=10.0,
                             value=3.0, step=0.5)
    atr_buffer = st.number_input("Stop ATR buffer", min_value=0.0, max_value=2.0,
                                 value=0.25, step=0.05)
    run_scan = st.button("Run MTF scan", type="primary", use_container_width=True)

if "paper_trades" not in st.session_state:
    st.session_state.paper_trades = []

tab_scan, tab_chart, tab_backtest, tab_paper, tab_rules = st.tabs(
    ["Scanner", "Symbol analysis", "Backtest", "Paper journal", "Strategy rules"]
)

def parse_symbols(raw: str) -> list[str]:
    return list(dict.fromkeys(x.strip().upper().replace(".NS", "")
                              for x in raw.replace("\n", ",").split(",") if x.strip()))

if run_scan:
    symbols = parse_symbols(symbols_text)
    rows = []
    progress = st.progress(0)
    status = st.empty()
    for i, symbol in enumerate(symbols):
        status.write(f"Analyzing {symbol} ({i+1}/{len(symbols)})…")
        try:
            setup, _ = analyze_symbol(symbol, period, min_rr, atr_buffer)
            rows.append(setup.as_dict())
        except Exception as exc:
            rows.append({"symbol": symbol, "side": "—", "status": "DATA ERROR",
                         "entry": None, "stop": None, "target": None, "rr": None,
                         "zone_low": None, "zone_high": None, "reason": str(exc)})
        progress.progress((i + 1) / max(len(symbols), 1))
    st.session_state.scan_results = pd.DataFrame(rows)
    status.success("Scan complete.")

with tab_scan:
    st.subheader("Market scan")
    if "scan_results" in st.session_state:
        results = st.session_state.scan_results
        st.dataframe(results, use_container_width=True, hide_index=True)
        csv = results.to_csv(index=False).encode("utf-8")
        st.download_button("Download scan CSV", csv, "mtf_scan.csv", "text/csv")
        trades = results[results["status"] == "TRADE"]
        st.metric("Confirmed trade setups", len(trades))
    else:
        st.info("Enter NSE symbols in the sidebar and click Run MTF scan.")

with tab_chart:
    st.subheader("Detailed symbol analysis")
    symbol = st.text_input("NSE symbol", "RELIANCE")
    if st.button("Analyze symbol", key="single_analyze"):
        try:
            setup, (daily, h4, hourly) = analyze_symbol(symbol, period, min_rr, atr_buffer)
            st.session_state.single_setup = setup.as_dict()
            st.session_state.single_data = (daily, h4, hourly)
        except Exception as exc:
            st.error(str(exc))
    if "single_setup" in st.session_state:
        setup = st.session_state.single_setup
        st.write(f"**{setup['symbol']} — {setup['side']} — {setup['status']}**")
        st.write(setup["reason"])
        c1, c2, c3 = st.columns(3)
        c1.metric("Entry", "—" if pd.isna(setup["entry"]) else f"₹{setup['entry']:.2f}")
        c2.metric("Stop-loss", "—" if pd.isna(setup["stop"]) else f"₹{setup['stop']:.2f}")
        c3.metric("Target", "—" if pd.isna(setup["target"]) else f"₹{setup['target']:.2f}")
        daily, h4, hourly = st.session_state.single_data
        view = hourly.tail(120)
        fig = go.Figure(data=[go.Candlestick(x=view.index, open=view.Open, high=view.High,
                                              low=view.Low, close=view.Close, name="1H")])
        if pd.notna(setup["zone_low"]) and pd.notna(setup["zone_high"]):
            fig.add_hrect(y0=setup["zone_low"], y1=setup["zone_high"],
                          fillcolor="rgba(30,160,90,0.18)" if setup["side"] == "BUY"
                          else "rgba(220,70,70,0.18)", line_width=0,
                          annotation_text="Daily / 4H overlap")
        if pd.notna(setup["stop"]):
            fig.add_hline(y=setup["stop"], line_dash="dash", line_color="red",
                          annotation_text="Stop")
            fig.add_hline(y=setup["target"], line_dash="dash", line_color="green",
                          annotation_text="Target")
        fig.update_layout(height=520, xaxis_rangeslider_visible=False,
                          title=f"{symbol.upper()} — 1H chart")
        st.plotly_chart(fig, use_container_width=True)
        if setup["status"] == "TRADE":
            qty = st.number_input("Paper quantity", min_value=1, value=1, step=1)
            if st.button("Add to paper journal"):
                trade = dict(setup)
                trade.update({"quantity": int(qty), "logged_at": datetime.now().isoformat(timespec="seconds"),
                              "state": "OPEN"})
                st.session_state.paper_trades.append(trade)
                st.success("Added to this session's paper journal.")


with tab_backtest:
    st.subheader("Historical walk-forward backtest")
    st.caption("Daily/4H overlap plus completed 1H rejection. Historical signals are replayed without using later candles to form the zones.")
    bt_symbol = st.text_input("Backtest NSE symbol", "RELIANCE", key="bt_symbol")
    bt_period = st.selectbox("Backtest data period", ["730d", "365d", "180d"], key="bt_period")
    bt_limit = st.slider("Maximum hourly candles to replay", 500, 2500, 1800, 100)
    if st.button("Run historical backtest", type="primary", key="run_backtest"):
        try:
            with st.spinner("Downloading data and replaying historical candles..."):
                d, h4, h1 = download_data(bt_symbol, bt_period)
                trades, curve = run_backtest(bt_symbol.upper(), d, h1,
                                             min_rr=min_rr, atr_buffer=atr_buffer,
                                             max_bars=bt_limit)
            st.session_state.bt_trades = trades
            st.session_state.bt_curve = curve
            st.session_state.bt_data = (d, h4, h1)
            st.session_state.bt_symbol_result = bt_symbol.upper()
        except Exception as exc:
            st.error(f"Backtest failed: {exc}")

    if "bt_trades" in st.session_state:
        trades = st.session_state.bt_trades
        if trades.empty:
            st.warning("No qualifying overlap-and-rejection setups were found in this sample.")
        else:
            closed = trades[trades["result"].isin(["WIN", "LOSS"])]
            wins = int((closed["result"] == "WIN").sum())
            win_rate = wins / len(closed) * 100 if len(closed) else 0.0
            net_r = float(closed["R_multiple"].sum())
            gross_profit = float(closed.loc[closed["R_multiple"] > 0, "R_multiple"].sum())
            gross_loss = abs(float(closed.loc[closed["R_multiple"] < 0, "R_multiple"].sum()))
            pf = gross_profit / gross_loss if gross_loss else (float("inf") if gross_profit else 0.0)
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Closed trades", len(closed))
            m2.metric("Win rate", f"{win_rate:.1f}%")
            m3.metric("Net result", f"{net_r:.2f}R")
            m4.metric("Profit factor", "∞" if pf == float("inf") else f"{pf:.2f}")

            curve = st.session_state.bt_curve
            if not curve.empty:
                eq = go.Figure(go.Scatter(x=curve["trade"], y=curve["equity_R"],
                                          mode="lines+markers", name="Cumulative R"))
                eq.update_layout(title="Backtest equity curve", height=350,
                                 xaxis_title="Closed trade", yaxis_title="Cumulative R")
                st.plotly_chart(eq, use_container_width=True)

            st.subheader("Identified patterns and trade results")
            d, h4, h1 = st.session_state.bt_data
            view = h1.tail(300)
            pattern = go.Figure(go.Candlestick(x=view.index, open=view.Open, high=view.High,
                                               low=view.Low, close=view.Close, name="1H"))
            for _, trade in trades.tail(30).iterrows():
                pattern.add_hrect(y0=float(trade["zone_low"]), y1=float(trade["zone_high"]),
                                  fillcolor="rgba(35,150,90,0.10)" if trade["side"] == "BUY"
                                  else "rgba(210,65,65,0.10)", line_width=0)
                pattern.add_trace(go.Scatter(
                    x=[trade["entry_time"]], y=[trade["entry"]], mode="markers",
                    marker=dict(symbol="triangle-up" if trade["side"] == "BUY" else "triangle-down", size=12),
                    name=trade["side"] + " entry"
                ))
                pattern.add_trace(go.Scatter(
                    x=[trade["exit_time"]], y=[trade["exit"]], mode="markers",
                    marker=dict(symbol="x", size=10), name=trade["result"]
                ))
            pattern.update_layout(title=st.session_state.bt_symbol_result + " — Daily/4H overlap patterns",
                                  height=560, xaxis_rangeslider_visible=False)
            st.plotly_chart(pattern, use_container_width=True)

            st.subheader("Trade log")
            st.dataframe(trades, use_container_width=True, hide_index=True)
            st.download_button("Download backtest CSV", trades.to_csv(index=False).encode("utf-8"),
                               st.session_state.bt_symbol_result + "_mtf_backtest.csv", "text/csv")

        st.info("Simulation assumptions: one trade at a time; entry at the 1H signal close; fixed configured R target; no brokerage, taxes or slippage; stop is assumed first if stop and target are both touched in the same hourly candle. Open trades at sample end are marked to the final close.")

with tab_paper:
    st.subheader("Paper trading journal")
    if st.session_state.paper_trades:
        journal = pd.DataFrame(st.session_state.paper_trades)
        st.dataframe(journal, use_container_width=True, hide_index=True)
        st.download_button("Download paper journal", journal.to_csv(index=False).encode("utf-8"),
                           "mtf_paper_journal.csv", "text/csv")
    else:
        st.info("No paper trades logged in this session. This journal is local to the running app session.")

with tab_rules:
    st.subheader("Strict strategy rules")
    st.markdown("""
1. **Daily:** identify major supply and demand zones.
2. **4H:** identify zones and require a same-side price overlap with a Daily zone.
3. **1H:** use the latest completed hourly candle only; require bullish rejection for demand or bearish rejection for supply.
4. **Entry:** latest available hourly close after confirmation.
5. **Stop-loss:** outside the overlap boundary plus an ATR buffer.
6. **Target:** at least 3R from entry. Setups failing this check are invalid.
7. **No overlap:** no trade. **Overlap without 1H confirmation:** WATCH only.
8. **Execution:** paper journal only; no broker orders are sent.
""")
    st.warning("Yahoo Finance data may be delayed, incomplete, rate-limited, or unavailable for some NSE symbols. Validate data and signals before any live use.")
