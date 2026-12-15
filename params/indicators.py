"""通达信口径的技术指标公式。

与 ``tdx_viewer.attach_indicators`` 保持同一口径，但这里返回独立 Series，
方便被其他模块自由组合：

- ``EMA``  : 从第一根递推，等价 ``ewm(span=n, adjust=False)``
- ``SMA``  : ``SMA(X,N,M) = (M*X + (N-M)*prev) / N``，等价 ``ewm(alpha=M/N, adjust=False)``
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def tdx_ema(series: pd.Series, n: int) -> pd.Series:
    """通达信 EMA：从第一根递推。"""
    return series.ewm(span=n, adjust=False).mean()


def tdx_sma(series: pd.Series, n: int, m: int = 1) -> pd.Series:
    """通达信 SMA(X,N,M)。"""
    return series.ewm(alpha=m / n, adjust=False).mean()


def macd(close: pd.Series) -> tuple[pd.Series, pd.Series, pd.Series]:
    """MACD(12,26,9)：返回 ``(dif, dea, macd柱)``，柱 = (dif - dea) * 2。"""
    dif = tdx_ema(close, 12) - tdx_ema(close, 26)
    dea = tdx_ema(dif, 9)
    return dif, dea, (dif - dea) * 2.0


def kdj(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    n: int = 9,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """KDJ(9,3,3)：返回 ``(k, d, j)``，``j = 3k - 2d``。"""
    llv = low.rolling(n, min_periods=n).min()
    hhv = high.rolling(n, min_periods=n).max()
    rsv = (close - llv) / (hhv - llv).replace(0, np.nan) * 100.0
    k = tdx_sma(rsv.fillna(0.0), 3, 1).where(rsv.notna())
    d = tdx_sma(k.fillna(0.0), 3, 1).where(rsv.notna())
    return k, d, 3.0 * k - 2.0 * d


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """RSI(N)：通达信 SMA 平滑版本，前 N 行为 NaN。"""
    diff = close.diff()
    up = tdx_sma(diff.clip(lower=0).fillna(0.0), n, 1)
    total = tdx_sma(diff.abs().fillna(0.0), n, 1)
    out = up / total.replace(0, np.nan) * 100.0
    out.iloc[:n] = np.nan
    return out


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    """ATR(N)：真实波幅的简单移动平均。"""
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.rolling(n, min_periods=n).mean()
