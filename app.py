from __future__ import annotations

from datetime import datetime
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from mtf_engine import analyze_symbol, find_zones, download_data, detect_harmonic_patterns
from backtest_engine import run_backtest

st.set_page_config(page_title="MTF | Supply & Demand", page_icon="📊", layout="wide")

st.title("MTF — Multi-Timeframe Supply & Demand")
st.caption("Daily zone → 4H overlap → completed 5-minute rejection → minimum 1:5 risk/reward")

with st.sidebar:
    st.header("Scanner settings")
    symbols_text = st.text_area("NSE symbols (comma or line separated)",
                                "RELIANCE, TCS, HDFCBANK, INFY, ICICIBANK")
    period = st.selectbox("5-minute history", ["60d", "30d", "15d"], index=0)
    min_rr = st.number_input("Minimum risk/reward", min_value=5.0, max_value=10.0,
                             value=5.0, step=0.5)
    atr_buffer = st.number_input("Stop ATR buffer", min_value=0.0, max_value=2.0,
                                 value=0.25, step=0.05)
    run_scan = st.button("Run MTF scan", type="primary", use_container_width=True)

if "paper_trades" not in st.session_state:
    st.session_state.paper_trades = []

tab_scan, tab_chart, tab_backtest, tab_paper, tab_rules = st.tabs(
    ["Scanner", "Symbol analysis", "Backtest", "Paper journal", "Strategy rules"]
)


def add_harmonic_overlays(fig, candles, patterns, day_only=None):
    """Draw X-A-B-C-D legs and labels for detected completed 5-minute patterns."""
    for pattern in patterns:
        if day_only is not None and pd.Timestamp(pattern["completion_time"]).date() != pd.Timestamp(day_only).date():
            continue
        points = pattern["points"]
        fig.add_trace(go.Scatter(
            x=[p[0] for p in points], y=[p[1] for p in points],
            mode="lines+markers+text", text=["X", "A", "B", "C", "D"],
            textposition="top center", name=f'{pattern["name"]} {pattern["side"]}',
            line=dict(width=2, dash="dot"),
            marker=dict(size=8, symbol="diamond")
        ))
        fig.add_annotation(
            x=points[-1][0], y=points[-1][1],
            text=f'{pattern["name"]} {pattern["side"]}',
            showarrow=True, arrowhead=2, ax=35, ay=-35
        )
    return fig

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
            setup, (daily, h4, intraday) = analyze_symbol(symbol, period, min_rr, atr_buffer)
            st.session_state.single_setup = setup.as_dict()
            st.session_state.single_data = (daily, h4, intraday)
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
        daily, h4, intraday = st.session_state.single_data
        view = intraday.tail(120)
        fig = go.Figure(data=[go.Candlestick(x=view.index, open=view.Open, high=view.High,
                                              low=view.Low, close=view.Close, name="5m")])
        if pd.notna(setup["zone_low"]) and pd.notna(setup["zone_high"]):
            fig.add_hrect(y0=setup["zone_low"], y1=setup["zone_high"],
                          fillcolor="rgba(30,160,90,0.18)" if setup["side"] == "BUY"
                          else "rgba(220,70,70,0.18)", line_width=0,
                          annotation_text="Daily / 4H overlap")
        patterns = detect_harmonic_patterns(intraday, lookback=240)
        add_harmonic_overlays(fig, view, patterns)
        if pd.notna(setup["stop"]):
            fig.add_hline(y=setup["stop"], line_dash="dash", line_color="red",
                          annotation_text="Stop")
            fig.add_hline(y=setup["target"], line_dash="dash", line_color="green",
                          annotation_text="Target")
        fig.update_layout(height=520, xaxis_rangeslider_visible=False,
                          title=f"{symbol.upper()} — 5-minute chart")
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
    st.caption("Experiment C: require Daily and 4H swing structure to agree with the trade direction, in addition to zone overlap and completed 5-minute rejection. Baseline is run alongside for comparison.")
    bt_symbol = st.text_input("Backtest NSE symbol", "RELIANCE", key="bt_symbol")
    bt_period = st.selectbox("Backtest data period", ["60d", "30d", "15d"], key="bt_period")
    bt_limit = st.slider("Maximum 5-minute candles to replay", 500, 10000, 5000, 250)
    if st.button("Run historical backtest", type="primary", key="run_backtest"):
        try:
            with st.spinner("Downloading data and replaying historical candles..."):
                d, h4, h1 = download_data(bt_symbol, bt_period)
                baseline_trades, baseline_curve = run_backtest(
                    bt_symbol.upper(), d, h1, min_rr=min_rr,
                    atr_buffer=atr_buffer, max_bars=bt_limit,
                    require_trend_alignment=False
                )
                aligned_trades, aligned_curve = run_backtest(
                    bt_symbol.upper(), d, h1, min_rr=min_rr,
                    atr_buffer=atr_buffer, max_bars=bt_limit,
                    require_trend_alignment=True
                )
            st.session_state.bt_baseline_trades = baseline_trades
            st.session_state.bt_baseline_curve = baseline_curve
            st.session_state.bt_trades = aligned_trades
            st.session_state.bt_curve = aligned_curve
            st.session_state.bt_data = (d, h4, h1)
            st.session_state.bt_symbol_result = bt_symbol.upper()
        except Exception as exc:
            st.error(f"Backtest failed: {exc}")

    if "bt_trades" in st.session_state:
        baseline = st.session_state.bt_baseline_trades
        filtered = st.session_state.bt_trades

        def backtest_stats(frame):
            closed_frame = frame[frame["result"].isin(["WIN", "LOSS"])] if not frame.empty else frame
            count = len(closed_frame)
            win_count = int((closed_frame["result"] == "WIN").sum()) if count else 0
            gross_win = float(closed_frame.loc[closed_frame["R_multiple"] > 0, "R_multiple"].sum()) if count else 0.0
            gross_loss = abs(float(closed_frame.loc[closed_frame["R_multiple"] < 0, "R_multiple"].sum())) if count else 0.0
            pf_value = gross_win / gross_loss if gross_loss else (float("inf") if gross_win else 0.0)
            return {"Trades": count, "Wins": win_count,
                    "Win rate %": round(win_count / count * 100, 2) if count else 0.0,
                    "Net R": round(float(closed_frame["R_multiple"].sum()), 2) if count else 0.0,
                    "Profit factor": round(pf_value, 2) if pf_value != float("inf") else "∞"}

        st.subheader("Experiment C — baseline comparison")
        comparison = pd.DataFrame([
            {"Model": "A — Original overlap + 5m rejection", **backtest_stats(baseline)},
            {"Model": "C — Daily + 4H trend alignment + 5m", **backtest_stats(filtered)}
        ])
        st.dataframe(comparison, use_container_width=True, hide_index=True)
        st.caption("Trend classification uses the two latest confirmed swing highs and swing lows: higher highs + higher lows = bullish; lower highs + lower lows = bearish. Mixed structure is neutral and is filtered out in Experiment C.")

        trades = filtered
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

            st.subheader("Individual historical setup charts")
            d, h4, h1 = st.session_state.bt_data
            # One chart per identified historical setup, focused on its entry trading day.
            chart_rows = trades.reset_index(drop=True).copy()
            chart_rows["chart_label"] = chart_rows.apply(
                lambda row: f"{pd.Timestamp(row['entry_time']).strftime('%Y-%m-%d %H:%M')} | "
                            f"{row['side']} | {row['result']} | {row['R_multiple']:+.2f}R", axis=1)
            selected_label = st.selectbox(
                "Select an identified historical setup",
                chart_rows["chart_label"].tolist(),
                index=len(chart_rows) - 1,
                key="bt_selected_pattern"
            )
            selected = chart_rows.loc[chart_rows["chart_label"] == selected_label].iloc[0]
            entry_ts = pd.Timestamp(selected["entry_time"])
            if h1.index.tz is not None and entry_ts.tzinfo is None:
                entry_ts = entry_ts.tz_localize(h1.index.tz)
            elif h1.index.tz is None and entry_ts.tzinfo is not None:
                entry_ts = entry_ts.tz_localize(None)
            day_start = entry_ts.normalize()
            day_end = day_start + pd.Timedelta(days=1)
            day_view = h1.loc[(h1.index >= day_start) & (h1.index < day_end)].copy()
            # Include the preceding session's candles if the data feed has few bars for the entry date.
            if len(day_view) < 3:
                day_view = h1.loc[h1.index <= entry_ts].tail(12)
            if day_view.empty:
                st.warning("No 5-minute candles are available for the selected entry day.")
            else:
                side = str(selected["side"])
                zone_low = float(selected["zone_low"])
                zone_high = float(selected["zone_high"])
                entry_price = float(selected["entry"])
                stop_price = float(selected["stop"])
                target_price = float(selected["target"])
                fig_day = go.Figure(go.Candlestick(
                    x=day_view.index, open=day_view.Open, high=day_view.High,
                    low=day_view.Low, close=day_view.Close, name="5-minute candles"
                ))
                zone_color = "rgba(35,150,90,0.20)" if side == "BUY" else "rgba(210,65,65,0.20)"
                fig_day.add_hrect(y0=zone_low, y1=zone_high, fillcolor=zone_color,
                                  line_width=1, line_color="green" if side == "BUY" else "red",
                                  annotation_text="Daily / 4H overlap zone")
                fig_day.add_hline(y=entry_price, line_dash="solid", line_color="blue",
                                  annotation_text=f"Entry ₹{entry_price:.2f}")
                fig_day.add_hline(y=stop_price, line_dash="dash", line_color="red",
                                  annotation_text=f"Stop ₹{stop_price:.2f}")
                fig_day.add_hline(y=target_price, line_dash="dash", line_color="green",
                                  annotation_text=f"Target ₹{target_price:.2f}")
                fig_day.add_trace(go.Scatter(
                    x=[selected["entry_time"]], y=[entry_price], mode="markers+text",
                    text=["ENTRY"], textposition="top center",
                    marker=dict(symbol="triangle-up" if side == "BUY" else "triangle-down",
                                size=15, color="blue"), name="Entry"
                ))
                exit_ts = pd.Timestamp(selected["exit_time"])
                if exit_ts.date() == pd.Timestamp(selected["entry_time"]).date():
                    fig_day.add_trace(go.Scatter(
                        x=[selected["exit_time"]], y=[float(selected["exit"])],
                        mode="markers+text", text=["EXIT"], textposition="bottom center",
                        marker=dict(symbol="x", size=13, color="black"), name="Exit"
                    ))
                # Detect patterns completed on the selected entry day, with preceding 5m context.
                history_to_day = h1.loc[h1.index <= day_end].tail(240)
                day_patterns = detect_harmonic_patterns(history_to_day, lookback=240)
                add_harmonic_overlays(fig_day, day_view, day_patterns, day_only=entry_ts)
                fig_day.update_layout(
                    title=f"{st.session_state.bt_symbol_result} — {side} setup — "
                          f"{pd.Timestamp(selected['entry_time']).strftime('%d %b %Y')}",
                    height=560, xaxis_rangeslider_visible=False,
                    xaxis_title="Entry trading day (5-minute candles)", yaxis_title="Price (₹)",
                    legend_orientation="h"
                )
                st.plotly_chart(fig_day, use_container_width=True)
                st.caption(
                    f"Entry: {pd.Timestamp(selected['entry_time'])} | "
                    f"Exit: {pd.Timestamp(selected['exit_time'])} | "
                    f"Outcome: {selected['result']} | Return: {float(selected['R_multiple']):+.2f}R"
                )

            st.subheader("All identified setups — overview")
            overview = go.Figure(go.Candlestick(
                x=h1.tail(500).index, open=h1.tail(500).Open, high=h1.tail(500).High,
                low=h1.tail(500).Low, close=h1.tail(500).Close, name="5m"
            ))
            overview.update_layout(title="Recent historical price action", height=420,
                                   xaxis_rangeslider_visible=False)
            st.plotly_chart(overview, use_container_width=True)

            st.subheader("Trade log")
            st.dataframe(trades, use_container_width=True, hide_index=True)
            st.download_button("Download backtest CSV", trades.to_csv(index=False).encode("utf-8"),
                               st.session_state.bt_symbol_result + "_mtf_backtest.csv", "text/csv")

        st.info("Simulation assumptions: one trade at a time; entry at the 5-minute signal close; fixed configured R target; no brokerage, taxes or slippage; stop is assumed first if stop and target are both touched in the same 5-minute candle. Open trades at sample end are marked to the final close. Yahoo Finance 5-minute history is limited to approximately 60 days.")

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
3. **5-minute:** use the latest completed candle only; require bullish rejection for demand or bearish rejection for supply.
4. **Entry:** latest completed 5-minute candle close after confirmation.
5. **Stop-loss:** outside the overlap boundary plus an ATR buffer.
6. **Target:** at least 5R from entry. Setups failing this check are invalid.
7. **No overlap:** no trade. **Overlap without 5-minute confirmation:** WATCH only.
8. **Execution:** paper journal only; no broker orders are sent.
""")
    st.warning("Yahoo Finance data may be delayed, incomplete, rate-limited, or unavailable for some NSE symbols. Validate data and signals before any live use.")
