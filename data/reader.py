"""通达信 .day 解析。

与 tdx_viewer.py 的解析公式一致，但补上了回测必需的数据契约：
- 文件长度必须是 32 字节的整数倍
- 日期升序、唯一
- 剔除明显损坏的 OHLC 行
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

_DAY = np.dtype([
    ("date", "<u4"),
    ("open", "<u4"),
    ("high", "<u4"),
    ("low", "<u4"),
    ("close", "<u4"),
    ("amount", "<f4"),
    ("volume", "<u4"),
    ("reserved", "<u4"),
])
_RECORD_SIZE = 32
_COLUMNS = ["date", "open", "high", "low", "close", "amount", "volume"]


def read_day(path: str | Path) -> pd.DataFrame:
    """读取日线文件并返回标准 DataFrame。

    列：date(str YYYYMMDD) / open / high / low / close / amount(元) / volume(股)。
    """
    p = Path(path)
    raw = p.read_bytes()
    if not raw:
        return pd.DataFrame(columns=_COLUMNS)
    if len(raw) % _RECORD_SIZE:
        raise ValueError(f"{p} 长度 {len(raw)} 不是 32 的整数倍")

    arr = np.frombuffer(raw, dtype=_DAY)
    df = pd.DataFrame({
        "date": [f"{int(v):08d}" for v in arr["date"]],
        "open": arr["open"].astype(np.float64) / 100.0,
        "high": arr["high"].astype(np.float64) / 100.0,
        "low": arr["low"].astype(np.float64) / 100.0,
        "close": arr["close"].astype(np.float64) / 100.0,
        "amount": arr["amount"].astype(np.float64),
        "volume": arr["volume"].astype(np.int64),
    })

    valid = (
        df["open"].gt(0)
        & df["high"].gt(0)
        & df["low"].gt(0)
        & df["close"].gt(0)
        & df["high"].ge(df["low"])
        & df["high"].ge(df[["open", "close"]].max(axis=1))
        & df["low"].le(df[["open", "close"]].min(axis=1))
        & df["volume"].ge(0)
    )
    df = df.loc[valid]
    df = df.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
    return df


def read_index(vipdoc: str | Path, symbol: str = "sh000001") -> pd.DataFrame:
    """读取指数日线，供交易日历与基准使用。"""
    stem = symbol.lower()
    path = Path(vipdoc) / stem[:2] / "lday" / f"{stem}.day"
    if not path.exists():
        raise FileNotFoundError(f"指数文件不存在：{path}")
    return read_day(path)
