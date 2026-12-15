"""日线特征计算：纯本地 OHLCV 派生，不依赖任何外部数据。

口径约定（与通达信一致）：

- 所有 rolling 窗口**包含当日**；窗口不足时保留 ``NaN``，不向前填充。
- ``volume`` 单位是「股」，``amount`` 单位是「元」。
- 涨跌停幅度按代码前缀：主板 10%，创业板/科创板 20%，北交所 30%。
- 只有「跌幅 > 跌停幅度 + 2%」才会被标记为疑似除权（小额分红识别不到）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from data.universe import limit_rate

from .config import EX_RIGHT_LOOKBACK, HIGH_WINDOW, MA_WINDOWS
from .indicators import atr, kdj, macd, rsi


def compute_daily(
    daily: pd.DataFrame,
    code: str,
    *,
    ex_right_lookback: int = EX_RIGHT_LOOKBACK,
    high_window: int = HIGH_WINDOW,
) -> pd.DataFrame:
    """在日线原始 7 列上追加 39 个派生字段，返回新表。

    Args:
        daily: ``read_day()`` 的输出，需含 ``date/open/high/low/close/amount/volume``。
        code: 规范化代码（决定涨跌停幅度），如 ``sh600000``。
        ex_right_lookback: 疑似除权后的黑名单长度。
        high_window: 距最高价指标的窗口，默认 60。

    Returns:
        新 DataFrame，**不修改**入参；列顺序 = 原始列 + 派生列。
    """
    if daily is None or len(daily) == 0:
        return pd.DataFrame(columns=list(daily.columns) if daily is not None else [])

    out = daily.copy()
    close = out["close"].astype("float64")
    high = out["high"].astype("float64")
    low = out["low"].astype("float64")
    open_ = out["open"].astype("float64")
    volume = out["volume"].astype("float64")
    amount = out["amount"].astype("float64")
    rate = limit_rate(code)

    # ---------------- 收益
    out["pct"] = close.pct_change() * 100.0

    # ---------------- 均线与量能均值
    for window in MA_WINDOWS:
        out[f"ma{window}"] = close.rolling(window, min_periods=window).mean()
        out[f"vol_ma{window}"] = volume.rolling(window, min_periods=window).mean()
    out["amount_ma20"] = amount.rolling(20, min_periods=20).mean()

    # ---------------- 趋势与量能比率
    out["ma20_slope"] = out["ma20"].pct_change(5)
    out["vol_ratio"] = volume / out["vol_ma20"]
    out["vol_ratio5"] = out["vol_ma5"] / out["vol_ma20"]

    # ---------------- 布林通道
    mid = close.rolling(20, min_periods=20).mean()
    std = close.rolling(20, min_periods=20).std(ddof=0)
    out["boll_mid"] = mid
    out["boll_up"] = mid + 2.0 * std
    out["boll_dn"] = mid - 2.0 * std
    out["atr14"] = atr(high, low, close, 14)

    # ---------------- 动量：MACD / KDJ / RSI
    dif, dea, hist = macd(close)
    dif.iloc[:26] = np.nan
    dea.iloc[:34] = np.nan
    hist.iloc[:34] = np.nan
    out["dif"], out["dea"], out["macd"] = dif, dea, hist

    k, d, j = kdj(high, low, close, 9)
    out["k"], out["d"], out["j"] = k, d, j
    out["rsi14"] = rsi(close, 14)

    # ---------------- 位置
    out["dist_high20"] = close / high.rolling(20, min_periods=20).max() - 1.0
    out["dist_low20"] = close / low.rolling(20, min_periods=20).min() - 1.0
    out["high60"] = high.rolling(high_window, min_periods=high_window).max()
    out["dist_high60"] = close / out["high60"] - 1.0
    out["ma20_bias"] = close / out["ma20"] - 1.0

    # ---------------- K 线形态
    span = (high - low).replace(0, np.nan)
    out["upper_shadow"] = ((high - out[["open", "close"]].max(axis=1)) / span).fillna(0.0)
    out["lower_shadow"] = ((out[["open", "close"]].min(axis=1) - low) / span).fillna(0.0)
    out["gap"] = open_ / close.shift(1) - 1.0

    # ---------------- 涨跌停
    prev_close = close.shift(1)
    out["limit_price_up"] = (prev_close * (1.0 + rate)).round(2)
    out["limit_price_down"] = (prev_close * (1.0 - rate)).round(2)
    out["is_limit_up"] = (close >= out["limit_price_up"] - 0.005).fillna(False).astype(bool)
    out["is_limit_down"] = (close <= out["limit_price_down"] + 0.005).fillna(False).astype(bool)

    up = out["is_limit_up"].astype(int)
    out["limit_up_streak"] = up.groupby((up == 0).cumsum()).cumsum().astype(int)

    # ---------------- 复权异常
    threshold = -(rate * 100.0 + 2.0)
    out["ex_right_flag"] = (out["pct"] <= threshold).fillna(False).astype(bool)
    out["ex_right_blackout"] = (
        out["ex_right_flag"]
        .astype(int)
        .rolling(ex_right_lookback + 1, min_periods=1)
        .max()
        .astype(bool)
    )
    return out
