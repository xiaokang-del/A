"""单只股票的数据装载层。

设计原则：

1. **一个对象代表一只股票**：``StockData`` 持有代码、日线，以及按需加载的分钟线；
   上层再也不用同时传 ``vipdoc / code / day / m1 / m5`` 五六个参数。
2. **日报必读、分钟懒加载**：只算日线特征时不会碰 ``.lc1/.lc5``，全市场扫描也扛得住。
3. **按日切分只做一次**：``day()`` 内部缓存 ``{日期: 当日分钟表}``，
   指数分钟表用进程级 ``lru_cache``，避免每只股票重复 groupby。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

import pandas as pd

from data.minute import minute_coverage as _minute_coverage
from data.minute import minute_path, read_index_minute, read_minute, split_by_day
from data.reader import read_day, read_index

from .config import DEFAULT_VIPDOC, INDEX_SYMBOL

MARKETS = ("sh", "sz", "bj")
FREQS = ("1min", "5min")
_EMPTY = pd.DataFrame()


def normalize_code(raw: str | int) -> str:
    """把 ``600000`` / ``600000.SH`` / ``SH600000`` 统一成 ``sh600000``。

    Raises:
        ValueError: 无法从入参提取出数字代码。
    """
    text = str(raw).strip().lower()
    digits = "".join(ch for ch in text if ch.isdigit())
    if not digits:
        raise ValueError(f"无法识别的股票代码：{raw!r}")
    if text[:2] in MARKETS and len(digits) < len(text):
        market = text[:2]
    elif text.endswith(tuple(f".{mkt}" for mkt in MARKETS)):
        market = text[-2:]
    elif digits.startswith(("4", "8", "92")):
        market = "bj"
    elif digits.startswith(("6", "9", "5")):
        market = "sh"
    else:
        market = "sz"
    return f"{market}{digits.zfill(6)}"


def day_path(vipdoc: str | Path, code: str) -> Path:
    """日线文件路径：``{vipdoc}/{market}/lday/{code}.day``。"""
    stem = normalize_code(code)
    return Path(vipdoc) / stem[:2] / "lday" / f"{stem}.day"


def _date_key(value: str | int | date) -> str:
    """把 ``date`` / ``"2024-02-28"`` / ``20240228`` 统一成 ``20240228``。"""
    return str(value).strip().replace("-", "").replace("/", "")


@lru_cache(maxsize=8)
def index_by_day(vipdoc: str, symbol: str = INDEX_SYMBOL, freq: str = "1min") -> dict[str, pd.DataFrame]:
    """按日切分好的指数分钟表（进程内缓存）。"""
    return split_by_day(read_index_minute(vipdoc, symbol, freq=freq))


@lru_cache(maxsize=8)
def trading_dates(vipdoc: str, symbol: str = INDEX_SYMBOL) -> tuple[str, ...]:
    """交易日序列，取自指数日线。"""
    return tuple(read_index(vipdoc, symbol)["date"].tolist())


@dataclass
class StockData:
    """单只股票的原始数据容器。

    Attributes:
        code: 规范化代码，如 ``sh600000``。
        vipdoc: 通达信数据根目录。
        daily: 日线表（``date/open/high/low/close/amount/volume``）。
        index_symbol: 大盘基准代码，默认上证指数。
    """

    code: str
    vipdoc: Path
    daily: pd.DataFrame
    index_symbol: str = INDEX_SYMBOL
    _frames: dict[str, pd.DataFrame] = field(default_factory=dict, repr=False)
    _by_day: dict[str, dict[str, pd.DataFrame]] = field(default_factory=dict, repr=False)

    # ------------------------------------------------------------ 构造
    @classmethod
    def load(
        cls,
        code: str | int,
        vipdoc: str | Path | None = None,
        index_symbol: str = INDEX_SYMBOL,
    ) -> "StockData":
        """读取日线并返回对象（分钟仍然懒加载）。

        Raises:
            FileNotFoundError: ``.day`` 不存在。
        """
        root = Path(vipdoc) if vipdoc is not None else Path(DEFAULT_VIPDOC)
        stem = normalize_code(code)
        path = day_path(root, stem)
        if not path.exists():
            raise FileNotFoundError(f"日线文件不存在：{path}")
        return cls(code=stem, vipdoc=root, daily=read_day(path), index_symbol=index_symbol)

    # ------------------------------------------------------------ 元信息
    @property
    def dates(self) -> list[str]:
        """日线覆盖的全部交易日（升序）。"""
        return self.daily["date"].tolist()

    @property
    def bars(self) -> int:
        """日线根数。"""
        return int(len(self.daily))

    def coverage(self, freq: str = "1min") -> tuple[str, str, int] | None:
        """分钟线覆盖区间 ``(首日, 末日, 记录数)``；文件缺失返回 None。"""
        return _minute_coverage(minute_path(self.vipdoc, self.code, freq))

    # ------------------------------------------------------------ 分钟访问
    def minute(self, freq: str = "1min") -> pd.DataFrame:
        """整表分钟数据（首次调用时读文件，之后复用）。"""
        if freq not in FREQS:
            raise ValueError(f"不支持的分钟周期：{freq}")
        if freq not in self._frames:
            self._frames[freq] = read_minute(minute_path(self.vipdoc, self.code, freq), freq=freq)
        return self._frames[freq]

    def day(self, trade_date: str | int | date, freq: str = "1min") -> pd.DataFrame:
        """某一天的分钟表；当天没有数据时返回空表。"""
        if freq not in self._by_day:
            self._by_day[freq] = split_by_day(self.minute(freq))
        return self._by_day[freq].get(_date_key(trade_date), _EMPTY)

    def index_day(self, trade_date: str | int | date, freq: str = "1min") -> pd.DataFrame:
        """指数同一天的分钟表；缺失时返回空表。"""
        table = index_by_day(str(self.vipdoc), self.index_symbol, freq)
        return table.get(_date_key(trade_date), _EMPTY)
