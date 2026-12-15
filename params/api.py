"""参数提取层的唯一对外入口。

后续所有策略 / 回测 / 报表都只调用这里的函数，不再自己读二进制、不再自己算指标。

典型用法::

    from params import extract_stock, extract_daily, list_features

    df = extract_stock("sh600000")                    # 日线 + 分时（14:50）
    df = extract_stock("600000", start="20240101")    # 指定起始日
    df = extract_daily("600000")                      # 只要日线，快 10 倍以上
    print(list_features())                            # 76 个字段的说明书
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .config import (
    DEFAULT_VIPDOC,
    ENTRY_TIME,
    INDEX_SYMBOL,
    OVERHEAD_WINDOW,
    VOLUME_RATIO_DAYS,
)
from .daily import compute_daily
from .intraday import compute_intraday
from .loader import StockData
from .spec import (
    DAILY_SPECS,
    INTRADAY_SPECS,
    RAW_DAILY_SPECS,
    FeatureSpec,
    cn_of,
    column_label,
    describe,
    spec_names,
)


def list_features(
    *,
    include_raw: bool = True,
    include_daily: bool = True,
    include_intraday: bool = True,
) -> pd.DataFrame:
    """返回字段说明书（中文表头）。

    Args:
        include_raw: 是否包含日线原始 7 列。
        include_daily: 是否包含日线派生字段。
        include_intraday: 是否包含分钟派生字段。
    """
    specs: list[FeatureSpec] = []
    if include_raw:
        specs.extend(RAW_DAILY_SPECS)
    if include_daily:
        specs.extend(DAILY_SPECS)
    if include_intraday:
        specs.extend(INTRADAY_SPECS)
    return describe(tuple(specs))


def feature_names(
    *,
    include_raw: bool = True,
    include_daily: bool = True,
    include_intraday: bool = True,
) -> list[str]:
    """返回字段名列表（保持注册顺序）。"""
    names: list[str] = []
    if include_raw:
        names.extend(spec_names(RAW_DAILY_SPECS))
    if include_daily:
        names.extend(spec_names(DAILY_SPECS))
    if include_intraday:
        names.extend(spec_names(INTRADAY_SPECS))
    return names


def annotate(
    frame: pd.DataFrame,
    *,
    cn_row: bool = True,
    cn_columns: bool = True,
) -> pd.DataFrame:
    """给参数表加中文注释，方便打印 / 导出 Excel。

    两件事可以分别开关：

    - ``cn_columns``：列名改成「英文（中文）」，如 ``close（收盘价）``；
    - ``cn_row``：在表头下方插入一行中文名，如 ``收盘价``。

    **结果只用于展示，不要参与计算**；要做数值运算请用原 ``frame``，
    或对结果取 ``annotated.iloc[1:]`` 并去掉列名前缀。

    Args:
        frame: :func:`extract_stock` / :func:`extract_daily` 的返回值。
        cn_row: 是否在表头下方插入中文注释行。
        cn_columns: 是否把列名改成 ``英文（中文）`` 形式。

    Returns:
        新 DataFrame（两开关都为 False 时原样返回入参）。
    """
    if frame is None or len(frame.columns) == 0 or not (cn_row or cn_columns):
        return frame
    original = list(frame.columns)
    out = frame
    if cn_row:
        notes = {str(column): cn_of(str(column)) for column in original}
        head = pd.DataFrame([notes], columns=original)
        out = pd.concat([head, out], ignore_index=True)
    if cn_columns:
        out = out.rename(columns={column: column_label(str(column)) for column in original})
    out.attrs["cn_row"] = bool(cn_row)
    return out


def extract_daily(
    code: str | int,
    vipdoc: str | Path | None = None,
    *,
    start: str | int | None = None,
    end: str | int | None = None,
    include_raw: bool = True,
) -> pd.DataFrame:
    """只提取日线特征（不读分钟文件），返回「一天一行」。

    Args:
        code: 股票代码，``600000`` / ``sh600000`` 均可。
        vipdoc: 数据根目录，默认 :data:`params.config.DEFAULT_VIPDOC`。
        start: 起始日期（含），``YYYYMMDD``。
        end: 结束日期（含），``YYYYMMDD``。
        include_raw: 是否保留 OHLCV 原始列。
    """
    data = StockData.load(code, vipdoc)
    frame = compute_daily(data.daily, data.code)
    if not include_raw:
        drop = [name for name in spec_names(RAW_DAILY_SPECS) if name != "date"]
        frame = frame.drop(columns=[name for name in drop if name in frame.columns])
    frame = _slice(frame, start, end)
    return frame


def extract_stock(
    code: str | int,
    vipdoc: str | Path | None = None,
    *,
    start: str | int | None = None,
    end: str | int | None = None,
    entry_time: str = ENTRY_TIME,
    include_intraday: bool = True,
    include_raw: bool = True,
    index_symbol: str = INDEX_SYMBOL,
    overhead_window: int = OVERHEAD_WINDOW,
) -> pd.DataFrame:
    """提取单只股票的**全部**本地可算特征，返回「一个交易日一行」。

    日线字段整列计算（向量化）；分时字段逐日按 ``entry_time`` 截断后计算，
    因此**不含未来信息**。某天没有分钟数据时，该天的分时列为 ``NaN``，
    行本身保留（可用 ``bar_count`` 是否为空判断）。

    Args:
        code: 股票代码。
        vipdoc: 数据根目录。
        start: 起始日期（含）。
        end: 结束日期（含）。
        entry_time: 分时观察时点，默认 ``14:50``。
        include_intraday: 是否计算分钟特征（需要 ``.lc1`` 文件）。
        include_raw: 是否保留 OHLCV 原始列。
        index_symbol: 相对强度用的指数，默认上证指数。
        overhead_window: 套牢盘统计窗口（交易日）。

    Returns:
        DataFrame，列 = ``date, code, [原始列], 日线派生..., 分时派生...``。
    """
    data = StockData.load(code, vipdoc, index_symbol=index_symbol)
    frame = compute_daily(data.daily, data.code)
    frame.insert(1, "code", data.code)

    if include_intraday and len(frame):
        intraday_columns = {spec.name: [] for spec in INTRADAY_SPECS}
        ladder_volumes: list[list[float] | None] = []

        closes = frame["close"].to_numpy(dtype=np.float64)
        volumes = frame["volume"].to_numpy(dtype=np.float64)
        vol_ma5 = frame["vol_ma5"].to_numpy(dtype=np.float64)
        limit_up = frame["limit_price_up"].to_numpy(dtype=np.float64)
        dates = frame["date"].tolist()

        for position, trade_date in enumerate(dates):
            prev_close = float(closes[position - 1]) if position >= 1 else None
            if position >= 1 and np.isfinite(vol_ma5[position - 1]):
                prev5_volume = float(vol_ma5[position - 1])
            else:
                prev5_volume = _prev_avg_volume(volumes, position, VOLUME_RATIO_DAYS)

            window_start = max(0, position - overhead_window + 1)
            limit_price = (
                float(limit_up[position]) if np.isfinite(limit_up[position]) else None
            )
            row = compute_intraday(
                data.day(trade_date),
                entry_time=entry_time,
                prev_close=prev_close,
                prev5_avg_volume=prev5_volume,
                index_bars=data.index_day(trade_date),
                overhead_closes=closes[window_start : position + 1],
                overhead_volumes=volumes[window_start : position + 1],
                limit_up_price=limit_price,
            )
            for name, bucket in intraday_columns.items():
                bucket.append(row.get(name))
            ladder_volumes.append(row.get("ladder_segment_volumes"))

        for name, values in intraday_columns.items():
            frame[name] = values

    if not include_raw:
        drop = [name for name in spec_names(RAW_DAILY_SPECS) if name != "date"]
        frame = frame.drop(columns=[name for name in drop if name in frame.columns])

    frame = _slice(frame, start, end)
    return frame

def extract_many(
    codes,
    vipdoc: str | Path | None = None,
    *,
    start: str | int | None = None,
    end: str | int | None = None,
    entry_time: str = ENTRY_TIME,
    include_intraday: bool = True,
    include_raw: bool = True,
    index_symbol: str = INDEX_SYMBOL,
    on_error: str = "skip",
) -> pd.DataFrame:
    """批量提取多只股票，按行纵向拼接。

    Args:
        codes: 代码可迭代对象。
        on_error: ``"skip"`` 跳过缺失文件，``"raise"`` 直接抛错。
    """
    frames: list[pd.DataFrame] = []
    for code in codes:
        try:
            frames.append(
                extract_stock(
                    code,
                    vipdoc,
                    start=start,
                    end=end,
                    entry_time=entry_time,
                    include_intraday=include_intraday,
                    include_raw=include_raw,
                    index_symbol=index_symbol,
                )
            )
        except (FileNotFoundError, ValueError):
            if on_error == "raise":
                raise
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def _prev_avg_volume(volumes: np.ndarray, position: int, window: int) -> float | None:
    """前 ``window`` 个交易日的日均成交量（仅用观察日之前的数据）。"""
    if position <= 0:
        return None
    chunk = volumes[max(0, position - window) : position]
    chunk = chunk[np.isfinite(chunk)]
    if chunk.size == 0:
        return None
    return float(chunk.mean())


def _slice(frame: pd.DataFrame, start: str | int | None, end: str | int | None) -> pd.DataFrame:
    """按 ``YYYYMMDD`` 做闭区间过滤（日期在计算完成后再裁，保证指标窗口完整）。"""
    if start is not None and len(frame):
        frame = frame[frame["date"].astype(str) >= str(start)]
    if end is not None and len(frame):
        frame = frame[frame["date"].astype(str) <= str(end)]
    return frame.reset_index(drop=True)
