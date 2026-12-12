from dataclasses import dataclass
import pandas as pd
from config import BotConfig
from indicators import enrich_indicators


@dataclass
class TradePlan:
    action: str  # "LONG", "SHORT", or "HOLD"
    reason: str
    htf_bias: str  # "BULLISH", "BEARISH", or "NEUTRAL"
    entry_price: float
    sl_price: float
    tp1_price: float
    tp2_price: float
    sl_pct_actual: float
    tp1_pct_actual: float
    tp2_pct_actual: float
    metrics: dict


def calculate_sl_tp_levels(
    side: str, entry_price: float, atr_value: float, cfg: BotConfig
) -> tuple[float, float, float, float, float, float]:
    """
    Tính SL, TP1 (chốt 50% + dời SL về hòa vốn), TP2 (gồng sóng Swing) theo phong cách trader Yy.
    - Nếu bật ATR dynamic: co giãn theo độ biến động thực tế của ETH nhưng luôn khóa trong biên an toàn:
      * SL: 2.0 * ATR, kẹp trong [1.8%, 3.2%] giá ETH (ở 5x tương đương lỗ 9% - 16% margin lệnh, rất xa vùng cháy ~18.5%).
      * TP1: 1.6 * ATR, kẹp trong [1.5%, 2.5%] giá ETH -> chốt 50% lệnh, dời SL phần còn lại về Entry.
      * TP2: 3.4 * ATR, kẹp trong [3.2%, 5.5%] giá ETH -> ăn trọn con sóng Swing (6h - 36h).
    """
    if cfg.use_atr_dynamic_sl_tp and atr_value > 0 and entry_price > 0:
        atr_pct = atr_value / entry_price
        sl_pct = min(max(2.0 * atr_pct, 0.018), 0.032)
        tp1_pct = min(max(1.6 * atr_pct, 0.015), 0.025)
        tp2_pct = min(max(3.4 * atr_pct, 0.032), 0.055)
    else:
        sl_pct = cfg.sl_pct
        tp1_pct = cfg.tp1_pct
        tp2_pct = cfg.tp2_pct

    if side.upper() == "LONG":
        sl_price = entry_price * (1.0 - sl_pct)
        tp1_price = entry_price * (1.0 + tp1_pct)
        tp2_price = entry_price * (1.0 + tp2_pct)
    else:
        sl_price = entry_price * (1.0 + sl_pct)
        tp1_price = entry_price * (1.0 - tp1_pct)
        tp2_price = entry_price * (1.0 - tp2_pct)

    return sl_price, tp1_price, tp2_price, sl_pct, tp1_pct, tp2_pct


def evaluate_swing_strategy(
    df_ltf_raw: pd.DataFrame,
    df_htf_raw: pd.DataFrame,
    live_price: float,
    cfg: BotConfig,
) -> TradePlan:
    """
    Chiến lược Multi-Timeframe Swing (1H Xu hướng lớn + 15M Điểm vào sóng):
    - Dùng nến ĐÃ ĐÓNG (iloc[-2]) để tránh tín hiệu giả (repainting).
    - 1H xác định phe chủ đạo (EMA20 & EMA50).
    - 15M tìm điểm vào theo 2 kịch bản kinh điển của Swing Trader:
      1) Giao cắt bứt phá xu hướng mới (EMA20 cắt lên/xuống EMA50 kèm MACD ủng hộ).
      2) Nhịp hồi về vùng EMA20 (Pullback / Retest EMA20 rồi rút chân đóng nến thuận xu hướng).
    """
    df_ltf = enrich_indicators(df_ltf_raw)
    df_htf = enrich_indicators(df_htf_raw)

    # Nến vừa đóng hoàn tất (-2) và nến trước đó (-3)
    c = df_ltf.iloc[-2]
    prev = df_ltf.iloc[-3]
    h = df_htf.iloc[-2]
    h_prev = df_htf.iloc[-3]

    entry_ref = live_price if live_price > 0 else float(c["close"])
    atr_val = float(c["atr"])

    # 1. Đánh giá xu hướng khung lớn (1H)
    htf_bull = (h["close"] > h["ema50"]) and (h["ema20"] >= h["ema50"] * 0.998)
    htf_bear = (h["close"] < h["ema50"]) and (h["ema20"] <= h["ema50"] * 1.002)

    if htf_bull and not htf_bear:
        htf_bias = "BULLISH"
    elif htf_bear and not htf_bull:
        htf_bias = "BEARISH"
    else:
        htf_bias = "NEUTRAL"

    # Đánh giá Chốt 5 - Cầu chì bảo vệ vốn (quét 4 nến 15m đã đóng = 1h + nến đang chạy trực tiếp)
    recent_window = df_ltf.iloc[-5:]
    max_recent_candle_range = float(recent_window["candle_range_pct"].max())
    window_high = max(float(recent_window["high"].max()), entry_ref)
    window_low = min(float(recent_window["low"].min()), entry_ref)
    window_1h_swing_pct = (window_high - window_low) / max(window_low, 1e-10)
    atr_spike_ratio = float(c["atr_spike_ratio"]) if pd.notna(c["atr_spike_ratio"]) else 1.0
    atr_pct = float(c["atr_pct"])

    cb_reasons = []
    if cfg.enable_circuit_breaker:
        if atr_spike_ratio > cfg.cb_max_atr_spike_ratio:
            cb_reasons.append(
                f"ATR vọt {atr_spike_ratio:.2f}x > {cfg.cb_max_atr_spike_ratio:.2f}x"
            )
        if max_recent_candle_range > cfg.cb_max_candle_range_pct:
            cb_reasons.append(
                f"Nến 15m giật sốc {max_recent_candle_range*100:.2f}% > {cfg.cb_max_candle_range_pct*100:.2f}%"
            )
        if window_1h_swing_pct > cfg.cb_max_1h_swing_pct:
            cb_reasons.append(
                f"Biên độ 1h quá gắt {window_1h_swing_pct*100:.2f}% > {cfg.cb_max_1h_swing_pct*100:.2f}%"
            )
        if atr_pct > cfg.cb_max_atr_pct:
            cb_reasons.append(
                f"ATR/Giá={atr_pct*100:.2f}% > {cfg.cb_max_atr_pct*100:.2f}%"
            )

    cb_tripped = len(cb_reasons) > 0

    metrics = {
        "live_price": round(entry_ref, 2),
        "ltf_close": round(float(c["close"]), 2),
        "ltf_ema20": round(float(c["ema20"]), 2),
        "ltf_ema50": round(float(c["ema50"]), 2),
        "ltf_rsi": round(float(c["rsi"]), 2),
        "ltf_atr": round(atr_val, 2),
        "ltf_macd_hist": round(float(c["macd_hist"]), 4),
        "htf_close": round(float(h["close"]), 2),
        "htf_ema20": round(float(h["ema20"]), 2),
        "htf_ema50": round(float(h["ema50"]), 2),
        "htf_rsi": round(float(h["rsi"]), 2),
        "htf_ema20_rising": bool(h["ema20"] >= h_prev["ema20"]),
        "cb_enabled": cfg.enable_circuit_breaker,
        "cb_tripped": cb_tripped,
        "cb_reasons": cb_reasons,
        "cb_atr_spike_ratio": round(atr_spike_ratio, 2),
        "cb_max_15m_range_pct": round(max_recent_candle_range * 100, 2),
        "cb_1h_swing_pct": round(window_1h_swing_pct * 100, 2),
        "cb_atr_pct": round(atr_pct * 100, 2),
    }

    # Chốt 5: Nếu cầu chì ngắt mạch kích hoạt -> Khóa cả LONG lẫn SHORT để giữ vốn tuyệt đối
    if cb_tripped:
        ref_side = "SHORT" if htf_bias == "BEARISH" else "LONG"
        sl, tp1, tp2, sl_p, tp1_p, tp2_p = calculate_sl_tp_levels(ref_side, entry_ref, atr_val, cfg)
        return TradePlan(
            action="HOLD",
            reason=(
                f"[CHỐT 5 - CẦU CHÌ BẢO VỆ VỐN] Khóa cả LONG & SHORT do bão biến động "
                f"({'; '.join(cb_reasons)})"
            ),
            htf_bias=htf_bias,
            entry_price=entry_ref,
            sl_price=sl,
            tp1_price=tp1,
            tp2_price=tp2,
            sl_pct_actual=sl_p,
            tp1_pct_actual=tp1_p,
            tp2_pct_actual=tp2_p,
            metrics=metrics,
        )

    # 2. Điều kiện vào LONG trên khung 15m
    ltf_uptrend = c["ema20"] > c["ema50"]
    ema_bull_cross = (prev["ema20"] <= prev["ema50"]) and (c["ema20"] > c["ema50"])
    ema_bull_pullback = (
        ltf_uptrend
        and (c["low"] <= c["ema20"] + 0.35 * atr_val)
        and (c["close"] > c["ema20"])
        and (c["close"] > c["open"])
    )
    macd_bull_ok = (c["macd_hist"] > 0) or (c["macd_hist"] > prev["macd_hist"])
    rsi_bull_ok = 44.0 <= c["rsi"] <= 68.0

    if htf_bias == "BULLISH" and rsi_bull_ok and macd_bull_ok and (ema_bull_cross or ema_bull_pullback):
        setup_name = "EMA20 cắt lên EMA50" if ema_bull_cross else "Giá test EMA20 rút chân tăng"
        sl, tp1, tp2, sl_p, tp1_p, tp2_p = calculate_sl_tp_levels("LONG", entry_ref, atr_val, cfg)
        return TradePlan(
            action="LONG",
            reason=f"1H thuận tăng (BULLISH) + 15m {setup_name}, RSI={c['rsi']:.1f}",
            htf_bias=htf_bias,
            entry_price=entry_ref,
            sl_price=sl,
            tp1_price=tp1,
            tp2_price=tp2,
            sl_pct_actual=sl_p,
            tp1_pct_actual=tp1_p,
            tp2_pct_actual=tp2_p,
            metrics=metrics,
        )

    # 3. Điều kiện vào SHORT trên khung 15m
    ltf_downtrend = c["ema20"] < c["ema50"]
    ema_bear_cross = (prev["ema20"] >= prev["ema50"]) and (c["ema20"] < c["ema50"])
    ema_bear_pullback = (
        ltf_downtrend
        and (c["high"] >= c["ema20"] - 0.35 * atr_val)
        and (c["close"] < c["ema20"])
        and (c["close"] < c["open"])
    )
    macd_bear_ok = (c["macd_hist"] < 0) or (c["macd_hist"] < prev["macd_hist"])
    rsi_bear_ok = 32.0 <= c["rsi"] <= 56.0

    if htf_bias == "BEARISH" and rsi_bear_ok and macd_bear_ok and (ema_bear_cross or ema_bear_pullback):
        setup_name = "EMA20 cắt xuống EMA50" if ema_bear_cross else "Giá hồi chạm EMA20 bị từ chối giảm"
        sl, tp1, tp2, sl_p, tp1_p, tp2_p = calculate_sl_tp_levels("SHORT", entry_ref, atr_val, cfg)
        return TradePlan(
            action="SHORT",
            reason=f"1H thuận giảm (BEARISH) + 15m {setup_name}, RSI={c['rsi']:.1f}",
            htf_bias=htf_bias,
            entry_price=entry_ref,
            sl_price=sl,
            tp1_price=tp1,
            tp2_price=tp2,
            sl_pct_actual=sl_p,
            tp1_pct_actual=tp1_p,
            tp2_pct_actual=tp2_p,
            metrics=metrics,
        )

    # Mặc định: Đứng ngoài chờ setup đẹp (HOLD), vẫn tính sẵn mức SL/TP tham khảo
    ref_side = "SHORT" if htf_bias == "BEARISH" else "LONG"
    sl, tp1, tp2, sl_p, tp1_p, tp2_p = calculate_sl_tp_levels(ref_side, entry_ref, atr_val, cfg)
    hold_reason = (
        f"Chưa đủ điều kiện vào lệnh (Xu hướng 1H: {htf_bias}, "
        f"15m Close={c['close']:.2f}, EMA20={c['ema20']:.2f}, EMA50={c['ema50']:.2f}, RSI={c['rsi']:.1f})"
    )
    return TradePlan(
        action="HOLD",
        reason=hold_reason,
        htf_bias=htf_bias,
        entry_price=entry_ref,
        sl_price=sl,
        tp1_price=tp1,
        tp2_price=tp2,
        sl_pct_actual=sl_p,
        tp1_pct_actual=tp1_p,
        tp2_pct_actual=tp2_p,
        metrics=metrics,
    )
