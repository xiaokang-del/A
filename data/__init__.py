"""数据层：通达信二进制解析与股票池规则（不含任何业务逻辑）。"""

from .reader import read_day, read_index
from .universe import board_of, is_index_stem, is_stock_stem, iter_stock_files, limit_rate

__all__ = [
    "read_day",
    "read_index",
    "board_of",
    "is_index_stem",
    "is_stock_stem",
    "iter_stock_files",
    "limit_rate",
]
