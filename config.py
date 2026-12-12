import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _get_bool(key: str, default: bool) -> bool:
    val = os.getenv(key)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class BotConfig:
    api_key: str
    api_secret: str
    demo_mode: bool

    symbol: str
    timeframe: str
    htf_timeframe: str

    # Capital Management ($20 budget, 5x leverage, Yy-style allocation)
    total_margin_usdt: float
    leverage: int
    margin_mode: str  # 'isolated' or 'cross'
    active_margin_ratio: float  # e.g., 0.80 -> deploy $16 margin ($80 notional), keep $4 reserve
    tp1_close_ratio: float      # e.g., 0.50 -> close 50% at TP1, move SL to breakeven, let 50% ride to TP2

    # SL / TP configuration
    sl_pct: float
    tp1_pct: float
    tp2_pct: float
    use_atr_dynamic_sl_tp: bool

    # Gate 5: Volatility & News-Shock Circuit Breaker (Capital Preservation)
    enable_circuit_breaker: bool
    cb_max_atr_spike_ratio: float
    cb_max_candle_range_pct: float
    cb_max_1h_swing_pct: float
    cb_max_atr_pct: float

    poll_interval_seconds: int
    state_file: Path

    @classmethod
    def from_env(cls) -> "BotConfig":
        api_key = os.getenv("BINANCE_API_KEY", "").strip()
        api_secret = os.getenv("BINANCE_API_SECRET", "").strip()

        if not api_key or not api_secret:
            raise ValueError(
                "Thiếu BINANCE_API_KEY hoặc BINANCE_API_SECRET trong file .env!"
            )

        return cls(
            api_key=api_key,
            api_secret=api_secret,
            demo_mode=_get_bool("DEMO_MODE", True),
            symbol=os.getenv("SYMBOL", "ETH/USDT:USDT").strip(),
            timeframe=os.getenv("TIMEFRAME", "15m").strip(),
            htf_timeframe=os.getenv("HTF_TIMEFRAME", "1h").strip(),
            total_margin_usdt=float(os.getenv("TOTAL_MARGIN_USDT", "20.0")),
            leverage=int(os.getenv("LEVERAGE", "5")),
            margin_mode=os.getenv("MARGIN_MODE", "isolated").strip().lower(),
            active_margin_ratio=float(os.getenv("ACTIVE_MARGIN_RATIO", "0.80")),
            tp1_close_ratio=float(os.getenv("TP1_CLOSE_RATIO", "0.50")),
            sl_pct=float(os.getenv("SL_PCT", "0.030")),
            tp1_pct=float(os.getenv("TP1_PCT", "0.020")),
            tp2_pct=float(os.getenv("TP2_PCT", "0.045")),
            use_atr_dynamic_sl_tp=_get_bool("USE_ATR_DYNAMIC_SL_TP", True),
            enable_circuit_breaker=_get_bool("ENABLE_CIRCUIT_BREAKER", True),
            cb_max_atr_spike_ratio=float(os.getenv("CB_MAX_ATR_SPIKE_RATIO", "2.2")),
            cb_max_candle_range_pct=float(os.getenv("CB_MAX_CANDLE_RANGE_PCT", "0.028")),
            cb_max_1h_swing_pct=float(os.getenv("CB_MAX_1H_SWING_PCT", "0.048")),
            cb_max_atr_pct=float(os.getenv("CB_MAX_ATR_PCT", "0.015")),
            poll_interval_seconds=int(os.getenv("POLL_INTERVAL_SECONDS", "30")),
            state_file=BASE_DIR / "bot_state.json",
        )

    @property
    def deployed_margin_usdt(self) -> float:
        """Margin sử dụng cho mỗi vị thế (mặc định 80% của $20 = $16, giữ $4 dự phòng)."""
        return round(self.total_margin_usdt * self.active_margin_ratio, 2)

    @property
    def reserve_margin_usdt(self) -> float:
        """Margin dự phòng không đụng tới ($4)."""
        return round(self.total_margin_usdt - self.deployed_margin_usdt, 2)

    @property
    def target_notional_usdt(self) -> float:
        """Tổng giá trị vị thế (Notional = Margin * Leverage, vd: $16 * 5 = $80 USDT)."""
        return round(self.deployed_margin_usdt * self.leverage, 2)
