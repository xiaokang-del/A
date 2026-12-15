"""A 股股票池与板块规则。"""
from __future__ import annotations

from pathlib import Path
from typing import Iterator

# 与 vipdoc 目录结构一致；单独定义，避免数据层反向依赖上层配置
MARKETS = ("sh", "sz", "bj")


def is_index_stem(stem: str) -> bool:
    """文件主干名是否为指数：沪市 000xxx、深市 399xxx。"""
    s = stem.lower()
    market, code = s[:2], s[2:]
    return (market == "sh" and code.startswith("000")) or (
        market == "sz" and code.startswith("399")
    )


def is_stock_stem(stem: str) -> bool:
    """是否为 A 股个股（排除指数、基金、B 股、债券）。"""
    s = stem.lower()
    if is_index_stem(s):
        return False
    market, code = s[:2], s[2:]
    prefixes = {
        "sh": ("60", "68"),
        "sz": ("00", "30"),
        "bj": ("43", "83", "87", "88", "92"),
    }
    return bool(code) and code.startswith(prefixes.get(market, ()))


def board_of(stem: str) -> str:
    """返回板块名称。"""
    s = stem.lower()
    market, code = s[:2], s[2:]
    if market == "bj":
        return "北交所"
    if market == "sh" and code.startswith("68"):
        return "科创板"
    if market == "sz" and code.startswith("30"):
        return "创业板"
    return "主板"


def limit_rate(stem: str) -> float:
    """按代码前缀返回涨跌幅限制。

    注意：本地 vipdoc 没有股票名称，ST 的 5% 限制无法识别；
    v0 对所有股票按板块常规阈值处理，ST 暂不单独处理。
    """
    s = stem.lower()
    market, code = s[:2], s[2:]
    if market == "bj":
        return 0.30
    if (market == "sh" and code.startswith("68")) or (
        market == "sz" and code.startswith("30")
    ):
        return 0.20
    return 0.10


def iter_stock_files(vipdoc: str | Path) -> Iterator[tuple[str, Path]]:
    """遍历股票池内的 .day 文件，产出 (code, path)。"""
    root = Path(vipdoc)
    for market in MARKETS:
        d = root / market / "lday"
        if not d.exists():
            continue
        for path in sorted(d.glob("*.day")):
            stem = path.stem.lower()
            if is_stock_stem(stem):
                yield stem, path
