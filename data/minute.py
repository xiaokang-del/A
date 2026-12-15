"""通达信 1/5 分钟线（``.lc1`` / ``.lc5``）解析。

二进制布局与 ``tdx_viewer.read_minute_file`` 完全一致：

- 记录 32 字节：``date(H) time(H) open(f) high(f) low(f) close(f) amount(f) volume(I) reserved(I)``
- ``date`` 为压缩日期：``(year - 2004) * 2048 + month * 100 + day``
- ``time`` 为「当日第几分钟」（例如 09:31 -> 571），不是 HHMM
- 价格已是 float32 元，无需 ÷100；``volume`` 单位「股」，``amount`` 单位「元」

数据契约（与 ``data.reader.read_day`` 对齐）：

- 列：``date(str YYYYMMDD) / time("HH:MM") / minute(int) / open / high / low / close / amount / volume``
- 按 ``(date, minute)`` 升序、唯一
- 只保留交易时段 ``09:15 ~ 15:00`` 且 OHLC > 0 的记录

本地通达信的分钟线覆盖长度远短于日线（常见 1 分钟 1~6 个月、5 分钟 1~2 年），
因此所有调用方都必须先用 :func:`minute_coverage` 判断覆盖区间。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

_MINUTE_DTYPE = np.dtype([
    ("date", "<u2"),
    ("time", "<u2"),
    ("open", "<f4"),
    ("high", "<f4"),
    ("low", "<f4"),
    ("close", "<f4"),
    ("amount", "<f4"),
    ("volume", "<u4"),
    ("reserved", "<u4"),
])
MINUTE_RECORD_SIZE = 32

SESSION_OPEN = 9 * 60 + 15    # 09:15，保留集合竞价
SESSION_CLOSE = 15 * 60       # 15:00 收盘
AUCTION_MINUTE = 9 * 60 + 25  # 09:25 集合竞价

_COLUMNS = [
    "date", "time", "minute", "open", "high", "low", "close", "amount", "volume",
]

FREQ_DIRS = {"1min": "minline", "5min": "fzline"}
FREQ_SUFFIXES = {"1min": ".lc1", "5min": ".lc5"}


def decode_minute_date(raw: int) -> str:
    """单条压缩日期 -> ``YYYYMMDD``。"""
    year = int(raw) // 2048 + 2004
    rem = int(raw) % 2048
    return f"{year:04d}{rem // 100:02d}{rem % 100:02d}"


def _decode_dates(raw: np.ndarray) -> np.ndarray:
    """批量解码为 ``int64`` 的 YYYYMMDD，便于过滤，避免先转字符串。"""
    values = raw.astype(np.int64)
    year = values // 2048 + 2004
    rem = values % 2048
    return year * 10000 + (rem // 100) * 100 + (rem % 100)


def _decode_date_strings(numbers: np.ndarray) -> np.ndarray:
    year = numbers // 10000
    month = (numbers // 100) % 100
    day = numbers % 100
    parts = (
        pd.Series(year).astype(str).str.zfill(4)
        + pd.Series(month).astype(str).str.zfill(2)
        + pd.Series(day).astype(str).str.zfill(2)
    )
    return parts.to_numpy()


def _format_minutes(minutes: np.ndarray) -> np.ndarray:
    hour = pd.Series(minutes // 60).astype(str).str.zfill(2)
    minute = pd.Series(minutes % 60).astype(str).str.zfill(2)
    return (hour + ":" + minute).to_numpy()


def minute_path(vipdoc: str | Path, code: str, freq: str = "1min") -> Path:
    """返回某只股票/指数的分钟线文件路径。"""
    if freq not in FREQ_DIRS:
        raise ValueError(f"不支持的分钟周期：{freq}")
    stem = str(code).strip().lower()
    return Path(vipdoc) / stem[:2] / FREQ_DIRS[freq] / f"{stem}{FREQ_SUFFIXES[freq]}"


def minute_coverage(path: str | Path) -> tuple[str, str, int] | None:
    """只读文件首尾记录，返回 ``(首日, 末日, 记录数)``；文件不存在返回 None。"""
    p = Path(path)
    if not p.exists():
        return None
    size = p.stat().st_size
    n = size // MINUTE_RECORD_SIZE
    if n <= 0:
        return None
    with p.open("rb") as fh:
        first = np.frombuffer(fh.read(MINUTE_RECORD_SIZE), dtype=_MINUTE_DTYPE)
        fh.seek((n - 1) * MINUTE_RECORD_SIZE)
        last = np.frombuffer(fh.read(MINUTE_RECORD_SIZE), dtype=_MINUTE_DTYPE)
    return (
        decode_minute_date(int(first["date"][0])),
        decode_minute_date(int(last["date"][0])),
        n,
    )


def read_minute(
    path: str | Path,
    days: set[int] | None = None,
    freq: str = "1min",
) -> pd.DataFrame:
    """读取分钟线。

    Args:
        path: ``.lc1`` / ``.lc5`` 文件。
        days: 只保留这些 ``YYYYMMDD``（整数）的交易日；None 表示全部。
        freq: 用于校验文件后缀（``1min`` / ``5min``）。

    Returns:
        标准分钟 DataFrame，列见模块说明；文件不存在或为空时返回空表。
    """
    p = Path(path)
    if not p.exists():
        return pd.DataFrame(columns=_COLUMNS)
    raw = p.read_bytes()
    if not raw:
        return pd.DataFrame(columns=_COLUMNS)
    if len(raw) % MINUTE_RECORD_SIZE:
        raise ValueError(f"{p} 长度 {len(raw)} 不是 {MINUTE_RECORD_SIZE} 的整数倍")

    arr = np.frombuffer(raw, dtype=_MINUTE_DTYPE)
    dates = _decode_dates(arr["date"])
    minutes = arr["time"].astype(np.int64)
    select = (
        (minutes >= SESSION_OPEN)
        & (minutes <= SESSION_CLOSE)
        & (arr["close"] > 0)
        & (arr["open"] > 0)
        & (arr["high"] > 0)
        & (arr["low"] > 0)
    )
    if days is not None:
        select &= np.isin(dates, np.fromiter(days, dtype=np.int64, count=len(days)))

    if not select.any():
        return pd.DataFrame(columns=_COLUMNS)
    dates = dates[select]
    minutes = minutes[select]
    order = np.lexsort((minutes, dates))
    dates, minutes = dates[order], minutes[order]
    keep = np.ones(len(dates), dtype=bool)
    keep[1:] = (dates[1:] != dates[:-1]) | (minutes[1:] != minutes[:-1])

    picked = arr[select][order][keep]
    df = pd.DataFrame({
        "date": _decode_date_strings(dates[keep]),
        "time": _format_minutes(minutes[keep]),
        "minute": minutes[keep],
        "open": picked["open"].astype(np.float64),
        "high": picked["high"].astype(np.float64),
        "low": picked["low"].astype(np.float64),
        "close": picked["close"].astype(np.float64),
        "amount": picked["amount"].astype(np.float64),
        "volume": picked["volume"].astype(np.int64),
    })
    return df.reset_index(drop=True)


def read_index_minute(
    vipdoc: str | Path,
    symbol: str = "sh000001",
    freq: str = "1min",
    days: set[int] | None = None,
) -> pd.DataFrame:
    """读取指数分钟线，供「强于大盘」与基准收益使用。"""
    return read_minute(minute_path(vipdoc, symbol, freq), days=days, freq=freq)


def split_by_day(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """按日期切分分钟表，返回 ``{date: 该日分钟表}``。"""
    if df.empty:
        return {}
    return {str(day): part.reset_index(drop=True) for day, part in df.groupby("date", sort=True)}
