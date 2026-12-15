"""参数提取层（params）。

一行代码拿到单只股票的全部**本地可算**特征：

    from params import extract_stock

    df = extract_stock("sh600000")           # 日线 + 分时
    df = extract_daily("600000")             # 只要日线（快）
    print(annotate(df))                      # 表头下方加一行中文注释
    print(list_features())                   # 字段说明表

字段字典见 :mod:`params.spec`；数据装载见 :mod:`params.loader`。
"""
from .api import (
    annotate,
    extract_daily,
    extract_many,
    extract_stock,
    feature_names,
    list_features,
)
from .config import DEFAULT_VIPDOC, ENTRY_TIME, INDEX_SYMBOL
from .loader import StockData, normalize_code
from .spec import (
    ALL_SPECS,
    CN_NAMES,
    DAILY_SPECS,
    INTRADAY_SPECS,
    RAW_DAILY_SPECS,
    FeatureSpec,
    cn_of,
    column_label,
    describe,
    get_spec,
)

__all__ = [
    "extract_stock",
    "extract_daily",
    "extract_many",
    "annotate",
    "list_features",
    "feature_names",
    "CN_NAMES",
    "cn_of",
    "column_label",
    "StockData",
    "normalize_code",
    "FeatureSpec",
    "ALL_SPECS",
    "DAILY_SPECS",
    "INTRADAY_SPECS",
    "RAW_DAILY_SPECS",
    "describe",
    "get_spec",
    "DEFAULT_VIPDOC",
    "ENTRY_TIME",
    "INDEX_SYMBOL",
]
