import json
import logging
from pathlib import Path
from typing import Optional
import ccxt
import pandas as pd
from config import BotConfig

logger = logging.getLogger("eth_swing_bot")


class BinanceFuturesClient:
    def __init__(self, cfg: BotConfig):
        self.cfg = cfg
        self.symbol = cfg.symbol

        self.exchange = ccxt.binance(
            {
                "apiKey": cfg.api_key,
                "secret": cfg.api_secret,
                "enableRateLimit": True,
                "options": {
                    "defaultType": "future",
                    "adjustForTimeDifference": True,
                },
            }
        )

        if cfg.demo_mode:
            self.exchange.enable_demo_trading(True)

        self.market = None
        self.hedged_mode = False
        self.min_notional = 20.0
        self.min_amount = 0.001

    def initialize(self) -> dict:
        """Tải thông tin thị trường, kiểm tra Position Mode và cài đặt Margin/Leverage."""
        markets = self.exchange.load_markets()
        if self.symbol not in markets:
            raise ValueError(f"Không tìm thấy cặp giao dịch {self.symbol} trên Binance Futures.")

        self.market = markets[self.symbol]
        limits = self.market.get("limits", {})
        cost_min = (limits.get("cost") or {}).get("min")
        amt_min = (limits.get("amount") or {}).get("min")
        if cost_min:
            self.min_notional = float(cost_min)
        if amt_min:
            self.min_amount = float(amt_min)

        # Kiểm tra One-Way Mode hay Hedge Mode để tránh lỗi -4061 của Binance
        try:
            pos_mode = self.exchange.fetch_position_mode(self.symbol)
            self.hedged_mode = bool(pos_mode.get("hedged", False))
        except Exception as exc:
            logger.warning(f"Không đọc được position mode (mặc định One-Way): {exc}")
            self.hedged_mode = False

        # Cài đặt Margin Mode (ISOLATED / CROSS)
        try:
            self.exchange.set_margin_mode(self.cfg.margin_mode, self.symbol)
        except Exception as exc:
            msg = str(exc)
            if (
                "-4046" not in msg
                and "-4067" not in msg
                and "No need to change margin type" not in msg
            ):
                logger.warning(f"Lưu ý khi set margin mode ({self.cfg.margin_mode}): {msg}")

        # Cài đặt Đòn bẩy (x5)
        try:
            self.exchange.set_leverage(self.cfg.leverage, self.symbol)
        except Exception as exc:
            logger.warning(f"Lưu ý khi set leverage x{self.cfg.leverage}: {exc}")

        return {
            "symbol": self.symbol,
            "demo_mode": self.cfg.demo_mode,
            "hedged_mode": self.hedged_mode,
            "min_notional": self.min_notional,
            "min_amount": self.min_amount,
            "leverage": self.cfg.leverage,
            "margin_mode": self.cfg.margin_mode,
        }

    def round_amount(self, qty: float) -> float:
        return float(self.exchange.amount_to_precision(self.symbol, qty))

    def round_price(self, price: float) -> float:
        return float(self.exchange.price_to_precision(self.symbol, price))

    def fetch_usdt_balance(self) -> dict:
        bal = self.exchange.fetch_balance()
        usdt = bal.get("USDT", {})
        total = float(usdt.get("total") or 0.0)
        free = float(usdt.get("free") or 0.0)
        used = float(usdt.get("used") or 0.0)
        return {"total": total, "free": free, "used": used}

    def fetch_live_price(self) -> float:
        ticker = self.exchange.fetch_ticker(self.symbol)
        return float(ticker.get("last") or ticker.get("close") or 0.0)

    def fetch_ohlcv_df(self, timeframe: str, limit: int = 220) -> pd.DataFrame:
        ohlcv = self.exchange.fetch_ohlcv(self.symbol, timeframe=timeframe, limit=limit)
        df = pd.DataFrame(
            ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"]
        )
        df["datetime"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        return df

    def get_open_position(self) -> Optional[dict]:
        """Lấy vị thế ETH hiện đang mở (nếu có)."""
        positions = self.exchange.fetch_positions([self.symbol])
        for pos in positions:
            contracts = float(pos.get("contracts") or 0.0)
            if abs(contracts) > 0:
                side = (pos.get("side") or "").upper()  # 'LONG' or 'SHORT'
                entry_price = float(pos.get("entryPrice") or 0.0)
                unrealized_pnl = float(pos.get("unrealizedPnl") or 0.0)
                notional = abs(float(pos.get("notional") or (contracts * entry_price)))
                leverage = int(pos.get("leverage") or self.cfg.leverage)
                return {
                    "side": side,
                    "contracts": abs(contracts),
                    "entry_price": entry_price,
                    "unrealized_pnl": unrealized_pnl,
                    "notional": notional,
                    "leverage": leverage,
                    "raw": pos,
                }
        return None

    def fetch_all_open_orders(self) -> list[dict]:
        """Lấy cả lệnh thường và lệnh điều kiện (trigger/stop) đang chờ trên sàn."""
        regular_orders = []
        trigger_orders = []
        try:
            regular_orders = self.exchange.fetch_open_orders(self.symbol)
        except Exception as exc:
            logger.warning(f"Lỗi đọc regular open orders: {exc}")

        try:
            trigger_orders = self.exchange.fetch_open_orders(
                self.symbol, params={"trigger": True}
            )
        except Exception:
            pass

        seen_ids = set()
        merged = []
        for o in regular_orders + trigger_orders:
            oid = str(o.get("id"))
            if oid not in seen_ids:
                seen_ids.add(oid)
                merged.append(o)
        return merged

    def cancel_all_symbol_orders(self) -> int:
        """Hủy toàn bộ lệnh chờ và lệnh SL/TP cũ của ETHUSDT."""
        cancelled = 0
        open_orders = self.fetch_all_open_orders()
        for o in open_orders:
            oid = o.get("id")
            is_trigger = bool(o.get("triggerPrice") or o.get("stopPrice") or (o.get("info") or {}).get("algoId"))
            try:
                if is_trigger:
                    self.exchange.cancel_order(oid, self.symbol, params={"trigger": True})
                else:
                    self.exchange.cancel_order(oid, self.symbol)
                cancelled += 1
            except Exception:
                try:
                    self.exchange.cancel_order(oid, self.symbol)
                    cancelled += 1
                except Exception as exc2:
                    logger.warning(f"Không hủy được order {oid}: {exc2}")
        return cancelled

    def calculate_order_quantities(self, entry_price: float, free_usdt: float) -> dict:
        """
        Tính khối lượng vào lệnh theo cách đi vốn của trader Yy cho ngân sách $20 x5:
        - Giữ 20% dự phòng ($4), chỉ đưa tối đa 80% ($16 margin -> $80 notional) vào vị thế.
        - Nếu số dư khả dụng thực tế thấp hơn $20, tự động co theo số dư thực để không bị lỗi thiếu margin.
        - Chia chốt lời thành 2 phần: TP1 (50% = ~$40 notional) + TP2 (50% = ~$40 notional),
          đảm bảo mỗi phần đều >= MIN_NOTIONAL (20 USDT) của Binance.
        """
        effective_budget = min(self.cfg.total_margin_usdt, free_usdt)
        deployed_margin = round(effective_budget * self.cfg.active_margin_ratio, 2)
        target_notional = deployed_margin * self.cfg.leverage

        if target_notional < self.min_notional:
            raise ValueError(
                f"Giá trị lệnh dự kiến ({target_notional:.2f} USDT) nhỏ hơn mức tối thiểu "
                f"của Binance ({self.min_notional:.2f} USDT). Hãy kiểm tra số dư ví Futures."
            )

        raw_qty = target_notional / entry_price
        total_qty = self.round_amount(raw_qty)

        # Nếu làm tròn xuống làm hụt min_notional thì cộng thêm 1 bước min_amount
        if total_qty * entry_price < self.min_notional:
            total_qty = self.round_amount(total_qty + self.min_amount)

        # Tính khối lượng TP1 và TP2
        tp1_qty = self.round_amount(total_qty * self.cfg.tp1_close_ratio)
        tp2_qty = self.round_amount(total_qty - tp1_qty)

        # Kiểm tra cả 2 phần TP1 & TP2 có đủ chuẩn >= min_notional không
        can_split_tp = (
            tp1_qty >= self.min_amount
            and tp2_qty >= self.min_amount
            and (tp1_qty * entry_price >= self.min_notional)
            and (tp2_qty * entry_price >= self.min_notional)
        )

        if not can_split_tp:
            tp1_qty = 0.0
            tp2_qty = total_qty

        actual_notional = round(total_qty * entry_price, 2)
        actual_margin = round(actual_notional / self.cfg.leverage, 2)

        return {
            "effective_budget_usdt": round(effective_budget, 2),
            "deployed_margin_usdt": actual_margin,
            "reserve_margin_usdt": round(max(effective_budget - actual_margin, 0.0), 2),
            "actual_notional_usdt": actual_notional,
            "total_qty": total_qty,
            "tp1_qty": tp1_qty,
            "tp2_qty": tp2_qty,
            "can_split_tp": can_split_tp,
        }

    def _position_params(self, pos_side: str, is_reduce: bool) -> dict:
        """Tạo params tương thích cho cả One-Way Mode và Hedge Mode."""
        params = {}
        if self.hedged_mode:
            params["positionSide"] = pos_side.upper()  # 'LONG' or 'SHORT'
        else:
            if is_reduce:
                params["reduceOnly"] = True
        return params

    def place_protective_trigger(
        self,
        kind: str,  # "SL" or "TP"
        pos_side: str,  # "LONG" or "SHORT"
        qty: float,
        trigger_price: float,
    ) -> dict:
        """Đặt lệnh STOP_MARKET hoặc TAKE_PROFIT_MARKET trực tiếp lên server Binance."""
        close_order_side = "sell" if pos_side.upper() == "LONG" else "buy"
        rounded_qty = self.round_amount(qty)
        rounded_trigger = self.round_price(trigger_price)

        order_type = "STOP_MARKET" if kind.upper() == "SL" else "TAKE_PROFIT_MARKET"
        params = self._position_params(pos_side, is_reduce=True)
        params["triggerPrice"] = rounded_trigger
        params["workingType"] = "MARK_PRICE"

        order = self.exchange.create_order(
            symbol=self.symbol,
            type=order_type,
            side=close_order_side,
            amount=rounded_qty,
            price=None,
            params=params,
        )
        return order

    def open_swing_position_with_sl_tp(
        self,
        pos_side: str,  # "LONG" or "SHORT"
        entry_ref_price: float,
        sl_price: float,
        tp1_price: float,
        tp2_price: float,
    ) -> dict:
        """
        Thực thi trọn bộ quy trình vào lệnh an toàn:
        1. Hủy các lệnh rác còn sót (nếu có).
        2. Vào lệnh MARKET theo khối lượng chuẩn quản lý vốn $20 x5.
        3. Đặt ngay SL tổng + TP1 (50%) + TP2 (50%) lên sàn.
        4. Lưu trạng thái vào bot_state.json để theo dõi dời SL về hòa vốn khi khớp TP1.
        """
        self.cancel_all_symbol_orders()

        balance = self.fetch_usdt_balance()
        sizing = self.calculate_order_quantities(entry_ref_price, balance["free"])
        total_qty = sizing["total_qty"]

        entry_order_side = "buy" if pos_side.upper() == "LONG" else "sell"
        entry_params = self._position_params(pos_side, is_reduce=False)

        logger.info(
            f"Đang gửi lệnh {pos_side} {total_qty} ETH (~{sizing['actual_notional_usdt']} USDT, "
            f"Margin ~{sizing['deployed_margin_usdt']} USDT, Dự phòng ~{sizing['reserve_margin_usdt']} USDT)..."
        )
        entry_order = self.exchange.create_order(
            symbol=self.symbol,
            type="market",
            side=entry_order_side,
            amount=total_qty,
            price=None,
            params=entry_params,
        )

        filled_price = float(entry_order.get("average") or entry_ref_price)

        # Đặt Stop Loss bảo vệ toàn bộ vị thế ngay lập tức
        try:
            sl_order = self.place_protective_trigger("SL", pos_side, total_qty, sl_price)
        except Exception as exc:
            logger.error(f"LỖI ĐẶT SL! Đóng khẩn cấp vị thế vừa mở để bảo vệ tài khoản: {exc}")
            close_side = "sell" if pos_side.upper() == "LONG" else "buy"
            self.exchange.create_order(
                self.symbol,
                "market",
                close_side,
                total_qty,
                None,
                self._position_params(pos_side, is_reduce=True),
            )
            raise

        tp_orders = []
        if sizing["can_split_tp"] and sizing["tp1_qty"] > 0:
            tp1_order = self.place_protective_trigger(
                "TP", pos_side, sizing["tp1_qty"], tp1_price
            )
            tp2_order = self.place_protective_trigger(
                "TP", pos_side, sizing["tp2_qty"], tp2_price
            )
            tp_orders = [tp1_order, tp2_order]
        else:
            tp2_order = self.place_protective_trigger(
                "TP", pos_side, total_qty, tp2_price
            )
            tp_orders = [tp2_order]

        state = {
            "side": pos_side.upper(),
            "entry_price": filled_price,
            "initial_qty": total_qty,
            "tp1_qty": sizing["tp1_qty"],
            "tp2_qty": sizing["tp2_qty"],
            "sl_price": self.round_price(sl_price),
            "tp1_price": self.round_price(tp1_price),
            "tp2_price": self.round_price(tp2_price),
            "sl_order_id": str(sl_order.get("id")),
            "breakeven_moved": False,
        }
        self.save_state(state)

        return {
            "entry_order": entry_order,
            "sl_order": sl_order,
            "tp_orders": tp_orders,
            "sizing": sizing,
            "state": state,
        }

    def manage_open_position_breakeven(self, pos: dict) -> Optional[str]:
        """
        Kiểm tra vị thế đang mở:
        - Nếu TP1 (50%) đã khớp -> tự động hủy SL cũ và dời SL phần còn lại về Hòa Vốn (+0.12% bù phí).
        - Nếu vị thế đang mở mà không có bất kỳ lệnh SL nào trên sàn -> tự động đặt lại SL khẩn cấp.
        """
        state = self.load_state()
        open_orders = self.fetch_all_open_orders()

        pos_side = pos["side"].upper()
        current_qty = pos["contracts"]
        entry_price = pos["entry_price"]

        # Tìm các lệnh SL đang active trên sàn
        close_side = "sell" if pos_side == "LONG" else "buy"
        active_sl_orders = []
        for o in open_orders:
            otype = str(o.get("type") or "").upper()
            oside = str(o.get("side") or "").lower()
            raw_type = str((o.get("info") or {}).get("orderType") or (o.get("info") or {}).get("type") or "").upper()
            if oside == close_side and ("STOP" in otype or "STOP" in raw_type):
                active_sl_orders.append(o)

        # Trường hợp 1: TP1 vừa khớp -> dời SL về hòa vốn (+0.12% phí giao dịch)
        if (
            state
            and not state.get("breakeven_moved", False)
            and state.get("tp1_qty", 0) > 0
            and current_qty <= (state["initial_qty"] - state["tp1_qty"] * 0.85)
        ):
            fee_buffer = 0.0012
            be_price = (
                entry_price * (1.0 + fee_buffer)
                if pos_side == "LONG"
                else entry_price * (1.0 - fee_buffer)
            )
            live_price = self.fetch_live_price()
            # Chỉ dời khi giá hiện tại đang có lợi hơn mức breakeven
            can_move = (pos_side == "LONG" and live_price > be_price) or (
                pos_side == "SHORT" and live_price < be_price
            )
            if can_move:
                for sl_o in active_sl_orders:
                    oid = sl_o.get("id")
                    try:
                        self.exchange.cancel_order(oid, self.symbol, params={"trigger": True})
                    except Exception:
                        try:
                            self.exchange.cancel_order(oid, self.symbol)
                        except Exception:
                            pass

                new_sl = self.place_protective_trigger("SL", pos_side, current_qty, be_price)
                state["breakeven_moved"] = True
                state["sl_price"] = self.round_price(be_price)
                state["sl_order_id"] = str(new_sl.get("id"))
                self.save_state(state)
                return (
                    f"TP1 đã khớp! Còn lại {current_qty} ETH -> Đã dời Stop Loss về Hòa Vốn "
                    f"({self.round_price(be_price)} USDT) để gồng TP2 không rủi ro."
                )

        # Trường hợp 2: Đang có vị thế nhưng không thấy lệnh SL nào trên sàn -> tự đặt SL bảo vệ
        if not active_sl_orders:
            fallback_sl = (
                entry_price * (1.0 - self.cfg.sl_pct)
                if pos_side == "LONG"
                else entry_price * (1.0 + self.cfg.sl_pct)
            )
            new_sl = self.place_protective_trigger("SL", pos_side, current_qty, fallback_sl)
            return (
                f"Phát hiện vị thế {pos_side} {current_qty} ETH chưa có SL trên sàn -> "
                f"Đã tự động bổ sung SL tại {self.round_price(fallback_sl)} USDT (ID: {new_sl.get('id')})."
            )

        return None

    def close_position_now(self) -> Optional[dict]:
        """Đóng ngay lập tức vị thế ETH đang mở và hủy toàn bộ SL/TP đi kèm."""
        pos = self.get_open_position()
        self.cancel_all_symbol_orders()
        self.clear_state()
        if not pos:
            return None

        close_side = "sell" if pos["side"].upper() == "LONG" else "buy"
        params = self._position_params(pos["side"], is_reduce=True)
        order = self.exchange.create_order(
            symbol=self.symbol,
            type="market",
            side=close_side,
            amount=self.round_amount(pos["contracts"]),
            price=None,
            params=params,
        )
        return order

    def save_state(self, data: dict) -> None:
        self.cfg.state_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def load_state(self) -> Optional[dict]:
        if not self.cfg.state_file.exists():
            return None
        try:
            return json.loads(self.cfg.state_file.read_text(encoding="utf-8"))
        except Exception:
            return None

    def clear_state(self) -> None:
        if self.cfg.state_file.exists():
            try:
                self.cfg.state_file.unlink()
            except Exception:
                pass
