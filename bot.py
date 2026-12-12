import argparse
import logging
import sys
import time
from pathlib import Path

from config import BotConfig
from exchange_client import BinanceFuturesClient
from strategy import calculate_sl_tp_levels, evaluate_swing_strategy


def setup_logging(log_file: Path) -> logging.Logger:
    logger = logging.getLogger("eth_swing_bot")
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return logger

    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )

    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(fmt)
    logger.addHandler(ch)

    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    return logger


def print_status_report(client: BinanceFuturesClient, cfg: BotConfig, logger: logging.Logger) -> None:
    env_label = "DEMO TRADING (demo.binance.com)" if cfg.demo_mode else "MAINNET (TIỀN THẬT)"
    init_info = client.initialize()
    bal = client.fetch_usdt_balance()
    live_price = client.fetch_live_price()

    df_ltf = client.fetch_ohlcv_df(cfg.timeframe, limit=220)
    df_htf = client.fetch_ohlcv_df(cfg.htf_timeframe, limit=220)
    plan = evaluate_swing_strategy(df_ltf, df_htf, live_price, cfg)
    sizing = client.calculate_order_quantities(live_price, bal["free"])

    pos = client.get_open_position()
    open_orders = client.fetch_all_open_orders()

    print("\n" + "=" * 68)
    print(f" ETH SWING BOT - TRẠNG THÁI HỆ THỐNG [{env_label}]")
    print("=" * 68)
    print(f"• Cặp giao dịch   : {cfg.symbol} | Margin: {cfg.margin_mode.upper()} | Đòn bẩy: x{cfg.leverage}")
    print(f"• Chế độ vị thế   : {'Hedge Mode' if init_info['hedged_mode'] else 'One-Way Mode'} | Min Notional: {init_info['min_notional']} USDT")
    print(f"• Ví USDT Futures : Tổng = {bal['total']:.2f} USDT | Khả dụng = {bal['free']:.2f} USDT")
    print("-" * 68)
    print(" QUẢN LÝ VỐN KIỂU TRADER YY ($20 NGÂN SÁCH / ĐÒN BẨY x5)")
    print(f"• Ngân sách áp dụng : {sizing['effective_budget_usdt']:.2f} USDT")
    print(f"• Margin vào lệnh   : ~{sizing['deployed_margin_usdt']:.2f} USDT (80%) -> Giá trị lệnh ~{sizing['actual_notional_usdt']:.2f} USDT")
    print(f"• Margin dự phòng   : ~{sizing['reserve_margin_usdt']:.2f} USDT (20% đệm an toàn)")
    print(
        f"• Khối lượng dự kiến: {sizing['total_qty']} ETH "
        f"(TP1 chốt: {sizing['tp1_qty']} ETH + dời SL hòa vốn | TP2 gồng: {sizing['tp2_qty']} ETH)"
    )
    print("-" * 68)
    m = plan.metrics
    print(f" CHỈ SỐ THỊ TRƯỜNG ({cfg.htf_timeframe} Xu hướng & {cfg.timeframe} Điểm vào)")
    print(f"• Giá ETH hiện tại  : {live_price:.2f} USDT")
    print(
        f"• Khung {cfg.htf_timeframe:<4}        : Xu hướng = {plan.htf_bias} | Close={m['htf_close']} | "
        f"EMA20={m['htf_ema20']} | EMA50={m['htf_ema50']} | RSI={m['htf_rsi']}"
    )
    print(
        f"• Khung {cfg.timeframe:<4}        : Close={m['ltf_close']} | EMA20={m['ltf_ema20']} | "
        f"EMA50={m['ltf_ema50']} | RSI={m['ltf_rsi']} | ATR={m['ltf_atr']} | MACD_H={m['ltf_macd_hist']}"
    )
    if not m["cb_enabled"]:
        cb_status_str = "ĐANG TẮT"
    elif m["cb_tripped"]:
        cb_status_str = f"ĐANG NGẮT MẠCH BẢO VỆ VỐN ({'; '.join(m['cb_reasons'])})"
    else:
        cb_status_str = (
            f"AN TOÀN (ATR Spike={m['cb_atr_spike_ratio']}x/{cfg.cb_max_atr_spike_ratio}x | "
            f"Max nến 15m={m['cb_max_15m_range_pct']}%/{cfg.cb_max_candle_range_pct*100:.1f}% | "
            f"Biên độ 1h={m['cb_1h_swing_pct']}%/{cfg.cb_max_1h_swing_pct*100:.1f}%)"
        )
    print(f"• Chốt 5 (Cầu chì)  : {cb_status_str}")
    print(f"• Tín hiệu hiện tại : [{plan.action}] - {plan.reason}")
    print(
        f"• Mức SL/TP tham chiếu: SL={client.round_price(plan.sl_price)} (-{plan.sl_pct_actual*100:.2f}%) | "
        f"TP1={client.round_price(plan.tp1_price)} (+{plan.tp1_pct_actual*100:.2f}%) | "
        f"TP2={client.round_price(plan.tp2_price)} (+{plan.tp2_pct_actual*100:.2f}%)"
    )
    print("-" * 68)
    if pos:
        print(
            f"• Vị thế đang mở    : {pos['side']} {pos['contracts']} ETH @ {pos['entry_price']:.2f} USDT | "
            f"PnL tạm tính: {pos['unrealized_pnl']:+.2f} USDT"
        )
    else:
        print("• Vị thế đang mở    : Không có vị thế nào.")

    print(f"• Lệnh SL/TP chờ    : {len(open_orders)} lệnh trên sàn")
    for o in open_orders:
        otype = o.get("type") or (o.get("info") or {}).get("orderType")
        trig = o.get("triggerPrice") or o.get("stopPrice") or (o.get("info") or {}).get("triggerPrice")
        print(f"    - ID={o.get('id')} | {o.get('side').upper()} {o.get('amount')} ETH | {otype} @ {trig}")
    print("=" * 68 + "\n")


def run_test_order(side: str, client: BinanceFuturesClient, cfg: BotConfig, logger: logging.Logger) -> None:
    if not cfg.demo_mode:
        logger.error("Lệnh --test-order chỉ cho phép chạy khi DEMO_MODE=true để bảo vệ tiền thật!")
        sys.exit(1)

    client.initialize()
    pos = client.get_open_position()
    if pos:
        logger.warning(
            f"Đang có sẵn vị thế {pos['side']} {pos['contracts']} ETH. Hãy chạy --close trước khi test lệnh mới."
        )
        return

    live_price = client.fetch_live_price()
    df_ltf = client.fetch_ohlcv_df(cfg.timeframe, limit=100)
    plan = evaluate_swing_strategy(df_ltf, df_ltf, live_price, cfg)
    atr_val = float(plan.metrics["ltf_atr"])

    pos_side = side.upper()
    sl, tp1, tp2, sl_p, tp1_p, tp2_p = calculate_sl_tp_levels(pos_side, live_price, atr_val, cfg)

    logger.info(
        f"[TEST DEMO] Mở lệnh {pos_side} tại ~{live_price:.2f} | "
        f"SL={client.round_price(sl)} ({sl_p*100:.2f}%) | "
        f"TP1={client.round_price(tp1)} ({tp1_p*100:.2f}%) | "
        f"TP2={client.round_price(tp2)} ({tp2_p*100:.2f}%)"
    )
    res = client.open_swing_position_with_sl_tp(pos_side, live_price, sl, tp1, tp2)
    logger.info(
        f"[THÀNH CÔNG] Đã khớp {pos_side} {res['sizing']['total_qty']} ETH! "
        f"SL Order ID: {res['sl_order'].get('id')} | "
        f"Số lệnh TP đã đặt: {len(res['tp_orders'])}. Bạn có thể kiểm tra ngay trên web demo.binance.com!"
    )


def run_bot_loop(client: BinanceFuturesClient, cfg: BotConfig, logger: logging.Logger) -> None:
    env_label = "DEMO (demo.binance.com)" if cfg.demo_mode else "MAINNET (TIỀN THẬT)"
    init_info = client.initialize()
    logger.info(
        f"Khởi động ETH Swing Bot [{env_label}] | {cfg.symbol} x{cfg.leverage} ({cfg.margin_mode.upper()}) | "
        f"Ngân sách: ${cfg.total_margin_usdt} (Vào lệnh: ${cfg.deployed_margin_usdt}, Dự phòng: ${cfg.reserve_margin_usdt})"
    )

    last_logged_candle_ts = None

    while True:
        try:
            pos = client.get_open_position()

            if pos:
                # Đang có vị thế -> quản lý dời SL về hòa vốn khi khớp TP1 & đảm bảo luôn có SL
                msg = client.manage_open_position_breakeven(pos)
                if msg:
                    logger.info(msg)
                else:
                    logger.info(
                        f"Đang giữ {pos['side']} {pos['contracts']} ETH @ {pos['entry_price']:.2f} | "
                        f"PnL: {pos['unrealized_pnl']:+.2f} USDT"
                    )
            else:
                # Không có vị thế -> dọn sạch các lệnh SL/TP mồ côi nếu lệnh vừa đóng xong
                open_orders = client.fetch_all_open_orders()
                if open_orders:
                    n_cancel = client.cancel_all_symbol_orders()
                    client.clear_state()
                    logger.info(f"Vị thế đã đóng -> Đã dọn {n_cancel} lệnh SL/TP chờ còn sót lại.")

                # Quét chỉ báo tìm điểm vào Swing mới
                live_price = client.fetch_live_price()
                df_ltf = client.fetch_ohlcv_df(cfg.timeframe, limit=220)
                df_htf = client.fetch_ohlcv_df(cfg.htf_timeframe, limit=220)
                closed_candle_ts = int(df_ltf.iloc[-2]["timestamp"])

                plan = evaluate_swing_strategy(df_ltf, df_htf, live_price, cfg)

                if plan.action in ("LONG", "SHORT"):
                    logger.info(f"PHÁT HIỆN TÍN HIỆU [{plan.action}]: {plan.reason}")
                    res = client.open_swing_position_with_sl_tp(
                        pos_side=plan.action,
                        entry_ref_price=live_price,
                        sl_price=plan.sl_price,
                        tp1_price=plan.tp1_price,
                        tp2_price=plan.tp2_price,
                    )
                    logger.info(
                        f"ĐÃ VÀO LỆNH {plan.action} {res['sizing']['total_qty']} ETH | "
                        f"SL={res['state']['sl_price']} | TP1={res['state']['tp1_price']} | TP2={res['state']['tp2_price']}"
                    )
                    last_logged_candle_ts = closed_candle_ts
                else:
                    # Chỉ in log chi tiết mỗi khi đóng nến 15m mới để log gọn gàng dễ đọc
                    if closed_candle_ts != last_logged_candle_ts:
                        logger.info(f"[QUÉT NẾN {cfg.timeframe} MỚI] Giá={live_price:.2f} | {plan.reason}")
                        last_logged_candle_ts = closed_candle_ts

        except KeyboardInterrupt:
            logger.info("Đã dừng bot theo yêu cầu người dùng (Ctrl+C).")
            break
        except Exception as exc:
            logger.error(f"Lỗi trong vòng lặp (tự thử lại sau {cfg.poll_interval_seconds}s): {exc}")

        time.sleep(cfg.poll_interval_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description="ETH 5x Swing Trading Bot (Binance Futures)")
    parser.add_argument(
        "--status",
        action="store_true",
        help="Kiểm tra kết nối API, số dư, chỉ số ETH 1H/15M và kế hoạch đi vốn $20 x5",
    )
    parser.add_argument(
        "--test-order",
        choices=["long", "short", "LONG", "SHORT"],
        help="Đặt thử ngay 1 lệnh LONG hoặc SHORT kèm SL + TP1 + TP2 trên tài khoản DEMO",
    )
    parser.add_argument(
        "--close",
        action="store_true",
        help="Đóng ngay vị thế ETH đang mở và hủy toàn bộ lệnh SL/TP chờ",
    )
    args = parser.parse_args()

    cfg = BotConfig.from_env()
    logger = setup_logging(Path(__file__).resolve().parent / "bot.log")
    client = BinanceFuturesClient(cfg)

    if args.status:
        print_status_report(client, cfg, logger)
    elif args.test_order:
        run_test_order(args.test_order, client, cfg, logger)
    elif args.close:
        client.initialize()
        res = client.close_position_now()
        if res:
            logger.info(f"Đã đóng toàn bộ vị thế ETH thành công (Order ID: {res.get('id')}).")
        else:
            logger.info("Hiện không có vị thế ETH nào đang mở (đã dọn sạch lệnh chờ nếu có).")
    else:
        run_bot_loop(client, cfg, logger)


if __name__ == "__main__":
    main()
