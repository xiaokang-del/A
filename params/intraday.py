"""分钟特征计算：只使用「截至观察时点」的 bar，不看未来。

输出字段与 :data:`params.spec.INTRADAY_SPECS` 一一对应；任何数据不足的情况
都返回**全 None 的字典**（而不是抛异常），方便上层直接落成 NaN。

口径：

- ``vwap``  = 当日累计成交额 / 累计成交量（含 09:15~09:25 集合竞价）
- ``vol_ratio`` = 截至观察时点的每分钟均量 / (前 5 日日均量 / 240)
- ``rel_strength`` = 个股自开盘涨幅 - 指数自开盘涨幅
- 量能占比类字段的分母统一是「观察时点前的总成交量」
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import (
    ABOVE_VWAP_FROM,
    AUCTION_END_MINUTE,
    ENTRY_TIME,
    FULL_SESSION_MINUTES,
    LADDER_MAX_SHARE,
    LADDER_MIN_STEP,
    LADDER_SEGMENTS,
    LADDER_UP_RATIO,
    MINUTE_BARS_MIN,
    NOON_MINUTE,
    SESSION_START_MINUTE,
    STALE_BAR_MINUTES,
)
from .spec import INTRADAY_SPECS

_EMPTY = {spec.name: None for spec in INTRADAY_SPECS}
_EMPTY["ladder_segment_volumes"] = None


def time_to_minute(label: str) -> int:
    """``"14:50"`` -> 890（当日第几分钟）。"""
    text = str(label).strip()
    if ":" not in text:
        raise ValueError(f"时间格式应为 HH:MM：{label!r}")
    hour, minute = text.split(":", 1)
    return int(hour) * 60 + int(minute)


def empty_intraday() -> dict:
    """返回一份「全部字段为 None」的结果，键与注册表一致。"""
    return dict(_EMPTY)


def compute_intraday(
    bars: pd.DataFrame,
    *,
    entry_time: str = ENTRY_TIME,
    prev_close: float | None = None,
    prev5_avg_volume: float | None = None,
    index_bars: pd.DataFrame | None = None,
    overhead_closes: np.ndarray | None = None,
    overhead_volumes: np.ndarray | None = None,
    limit_up_price: float | None = None,
    above_from: str = ABOVE_VWAP_FROM,
    min_bars: int = MINUTE_BARS_MIN,
    ladder_segments: int = LADDER_SEGMENTS,
    ladder_up_ratio: float = LADDER_UP_RATIO,
    ladder_max_share: float = LADDER_MAX_SHARE,
    ladder_min_step: float = LADDER_MIN_STEP,
) -> dict:
    """计算单日截至 ``entry_time`` 的全部分时特征。

    Args:
        bars: 单日分钟表（需含 ``minute/open/high/low/close/amount/volume/time``）。
        entry_time: 观察时点，默认 14:50。
        prev_close: 个股前收（算涨幅）。
        prev5_avg_volume: 个股前 5 个交易日日均成交量（股）。
        index_bars: 指数同日分钟表；缺失时 ``rel_strength`` 为 None。
        overhead_closes: 套牢盘窗口内的日线收盘价序列。
        overhead_volumes: 与 ``overhead_closes`` 对齐的成交量序列。
        limit_up_price: 当日涨停价；提供后才有 ``limit_up_time`` / ``seal_duration``。
        above_from: 「均价线上方占比」的统计起点。
        min_bars: 至少多少根 bar 才认为数据可用；早盘观察时点按「开盘至观察时点
            的分钟数」自动收敛（如 10:00 只需 30 根），避免早于 10:30 的时点
            整行被判为数据不足。

    Returns:
        dict，键见 ``INTRADAY_SPECS``；数据不足时全部为 None。
    """
    result = empty_intraday()
    if bars is None or len(bars) == 0 or prev_close is None or float(prev_close) <= 0:
        return result

    cutoff = time_to_minute(entry_time)
    if cutoff <= SESSION_START_MINUTE:
        return result
    use = bars[bars["minute"] <= cutoff]
    # 门槛随时点收敛：10:00 只有 30 根 bar，不能按全天 60 根的要求直接判死
    required = min(int(min_bars), cutoff - SESSION_START_MINUTE)
    if len(use) < required:
        return result
    if int(use["minute"].iat[-1]) < cutoff - STALE_BAR_MINUTES:
        return result

    volume = use["volume"].to_numpy(dtype=np.float64)
    amount = use["amount"].to_numpy(dtype=np.float64)
    close = use["close"].to_numpy(dtype=np.float64)
    high = use["high"].to_numpy(dtype=np.float64)
    low = use["low"].to_numpy(dtype=np.float64)
    open_ = use["open"].to_numpy(dtype=np.float64)
    minutes = use["minute"].to_numpy(dtype=np.int64)
    time_labels = use["time"].tolist()

    total_volume = float(volume.sum())
    if total_volume <= 0 or float(amount.sum()) <= 0:
        return result

    # ---------------- 价格与均价线
    price = float(close[-1])
    result["intraday_price"] = price
    result["intraday_pct"] = price / float(prev_close) - 1.0
    result["bar_count"] = int(len(use))

    cum_volume = np.cumsum(volume)
    cum_amount = np.cumsum(amount)
    with np.errstate(divide="ignore", invalid="ignore"):
        running_vwap = np.where(cum_volume > 0, cum_amount / cum_volume, np.nan)
    vwap = float(cum_amount[-1] / cum_volume[-1])
    result["vwap"] = vwap
    if vwap > 0:
        result["vwap_dev"] = price / vwap - 1.0

    start = time_to_minute(above_from)
    above_mask = minutes >= start
    if int(above_mask.sum()) < 5:
        above_mask = np.ones(len(use), dtype=bool)
    valid = ~np.isnan(running_vwap[above_mask])
    if bool(valid.any()):
        result["above_vwap_ratio"] = float(
            (close[above_mask][valid] >= running_vwap[above_mask][valid]).mean()
        )

    # ---------------- 量比
    if prev5_avg_volume is not None and float(prev5_avg_volume) > 0:
        per_minute = total_volume / len(use)
        result["intraday_vol_ratio"] = float(
            per_minute / (float(prev5_avg_volume) / FULL_SESSION_MINUTES)
        )

    # ---------------- 相对大盘
    if index_bars is not None and len(index_bars) > 0 and "minute" in index_bars.columns:
        index_use = index_bars[index_bars["minute"] <= cutoff]
        if len(index_use) >= 2:
            index_open = float(index_use["open"].iat[0])
            index_last = float(index_use["close"].iat[-1])
            stock_open = float(open_[0])
            if index_open > 0 and stock_open > 0:
                result["rel_strength"] = (price / stock_open - 1.0) - (
                    index_last / index_open - 1.0
                )

    # ---------------- 日内形态
    result["intraday_amplitude"] = float(high.max() - low.min()) / float(prev_close)
    result["high_time"] = str(time_labels[int(np.argmax(high))])
    result["low_time"] = str(time_labels[int(np.argmin(low))])
    result["max_bar_volume"] = float(volume.max())
    result["avg_bar_amount"] = float(amount.mean())
    weights = volume / total_volume
    result["vol_hhi"] = float(np.sum(weights**2))

    up_volume = float(volume[close > open_].sum())
    down_volume = float(volume[close < open_].sum())
    if down_volume > 0:
        result["up_down_vol_ratio"] = up_volume / down_volume
    result["intraday_rv"] = _realized_vol(close)
    result["up_bar_streak_max"] = _max_up_streak(close)

    # ---------------- 竞价与开盘
    first_open = float(open_[0])
    result["gap_open"] = first_open / float(prev_close) - 1.0
    auction = use[use["minute"] <= AUCTION_END_MINUTE]
    result["auction_volume"] = float(auction["volume"].sum()) if len(auction) else 0.0
    continuous = use[use["minute"] >= SESSION_START_MINUTE]
    if len(continuous):
        result["auction_pct"] = float(continuous["open"].iat[0]) / float(prev_close) - 1.0

    # ---------------- 量能时间分布
    result["open30_vol_share"] = (
        float(volume[minutes <= SESSION_START_MINUTE + 30].sum()) / total_volume
    )
    result["close30_vol_share"] = float(volume[minutes >= cutoff - 30].sum()) / total_volume
    morning = float(volume[minutes <= NOON_MINUTE].sum())
    afternoon = total_volume - morning
    if afternoon > 0:
        result["am_pm_vol_ratio"] = morning / afternoon

    # ---------------- 涨停相关（可选）
    if limit_up_price is not None and float(limit_up_price) > 0:
        limit_price = float(limit_up_price)
        touched = np.where(high >= limit_price - 0.005)[0]
        if len(touched):
            result["limit_up_time"] = str(time_labels[int(touched[0])])
        result["seal_duration"] = int(np.sum(low >= limit_price - 0.005))

    # ---------------- 套牢盘（可选）
    if overhead_closes is not None and overhead_volumes is not None:
        result["overhead_ratio"] = _overhead_ratio(overhead_closes, overhead_volumes, price)

    # ---------------- 量能阶梯
    result.update(
        _ladder(use, ladder_segments, ladder_up_ratio, ladder_max_share, ladder_min_step)
    )
    return result

def _realized_vol(close: np.ndarray) -> float | None:
    """bar 收益率的总体标准差（ddof=0）；样本不足返回 None。"""
    if close.size < 3:
        return None
    returns = np.diff(close) / close[:-1]
    returns = returns[np.isfinite(returns)]
    if returns.size < 2:
        return None
    return float(np.std(returns, ddof=0))


def _max_up_streak(close: np.ndarray) -> int:
    """最长连续上涨 bar 数（严格大于前一根）。"""
    best = 0
    current = 0
    for index in range(1, close.size):
        if close[index] > close[index - 1]:
            current += 1
            if current > best:
                best = current
        else:
            current = 0
    return int(best)


def _overhead_ratio(closes: np.ndarray, volumes: np.ndarray, price: float) -> float:
    """套牢盘占比：窗口内收盘价高于现价的成交量 / 总成交量。"""
    closes = np.asarray(closes, dtype=np.float64)
    volumes = np.asarray(volumes, dtype=np.float64)
    if closes.size == 0 or volumes.size != closes.size:
        return 1.0
    total = float(volumes.sum())
    if total <= 0:
        return 1.0
    return float(volumes[closes > price].sum() / total)


def _ladder(
    use: pd.DataFrame,
    segments: int,
    up_ratio: float,
    max_share: float,
    min_step: float,
) -> dict:
    """量能阶梯：把已走 bar 按数量等分，比较各段每分钟均量。"""
    out: dict = {
        "ladder_ok": None,
        "ladder_up_ratio": None,
        "ladder_max_share": None,
        "ladder_min_step": None,
        "ladder_segment_volumes": None,
    }
    if segments < 2 or len(use) < segments * 2:
        return out

    volume = use["volume"].to_numpy(dtype=np.float64)
    if float(volume.sum()) <= 0:
        return out

    groups = np.array_split(np.arange(len(use)), segments)
    segment_sum = np.array([float(volume[group].sum()) for group in groups], dtype=np.float64)
    segment_per_bar = np.array(
        [segment_sum[k] / max(1, len(group)) for k, group in enumerate(groups)],
        dtype=np.float64,
    )
    total = float(segment_sum.sum())
    shares = segment_sum / total

    diffs = np.diff(segment_per_bar)
    steps = len(diffs)
    up_ratio_value = float((diffs > 0).sum() / steps) if steps else 0.0
    step_ratios = np.divide(
        segment_per_bar[1:],
        segment_per_bar[:-1],
        out=np.zeros(steps, dtype=np.float64),
        where=segment_per_bar[:-1] > 0,
    )
    min_step_value = float(step_ratios.min()) if steps else 0.0

    out["ladder_up_ratio"] = up_ratio_value
    out["ladder_max_share"] = float(shares.max())
    out["ladder_min_step"] = min_step_value
    out["ladder_segment_volumes"] = [float(value) for value in segment_sum]
    out["ladder_ok"] = bool(
        up_ratio_value >= up_ratio
        and segment_per_bar[-1] > segment_per_bar[0]
        and float(shares.max()) <= max_share
        and min_step_value >= min_step
    )
    return out
