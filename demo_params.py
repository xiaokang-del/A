"""参数提取层使用示例：以 600000（浦发银行）为例。

运行::

    python demo_params.py

不依赖任何策略代码，只演示「怎么拿数据」。
"""
from __future__ import annotations

import pandas as pd

from params import annotate, extract_daily, extract_stock, list_features
from params.loader import StockData

pd.set_option("display.width", 200)
pd.set_option("display.max_columns", 50)

CODE = "600000"          # 等价写法：sh600000 / 600000.SH / 600000.SS 由 normalize_code 处理
START = "20250101"       # 只看 2025 年之后（指标仍按全历史算，切片在计算之后）

# ---------------------------------------------------------------- 0. 先看有什么
print("=" * 80)
print("0. 字段清单（前 10 行，完整 76 行用 list_features()）")
print("=" * 80)
print(list_features().head(10).to_string(index=False))

# ---------------------------------------------------------------- 1. 原始数据自检
print("\n" + "=" * 80)
print("1. 该股票本地有什么数据")
print("=" * 80)
data = StockData.load(CODE)
print(f"代码（规范化）：{data.code}")
print(f"日线：{data.dates[0]} ~ {data.dates[-1]}，共 {data.bars} 根")
print(f"1min 覆盖：{data.coverage('1min')}")
print(f"5min 覆盖：{data.coverage('5min')}")

# ---------------------------------------------------------------- 2. 只要日线
print("\n" + "=" * 80)
print("2. extract_daily —— 只要日线（46 列，不读分钟文件，最快）")
print("=" * 80)
daily = extract_daily(CODE, start=START)
print(f"shape = {daily.shape}   # 行 = 交易日，列 = date + 7 原始 + 39 日线")
cols = ["date", "close", "pct", "ma20", "vol_ratio", "is_limit_up"]
print(annotate(daily[cols].tail(5)).to_string(index=False))   # 列名/首行都带中文

# ---------------------------------------------------------------- 3. 日线 + 分时
print("\n" + "=" * 80)
print("3. extract_stock —— 日线 + 分时（77 列，默认观察时点 14:50）")
print("=" * 80)
full = extract_stock(CODE, start=START)
print(f"shape = {full.shape}   # 行 = 交易日，列 = date + code + 7 原始 + 39 日线 + 30 分时")
print(f"有分时数据的天数：{int(full['bar_count'].notna().sum())} / {len(full)}")
cols = ["date", "close", "pct", "vwap", "intraday_price", "intraday_pct", "above_vwap_ratio", "bar_count"]
print(annotate(full[cols].tail(5)).to_string(index=False))    # 列名/首行都带中文

# ---------------------------------------------------------------- 4. 指定观察时点
print("\n" + "=" * 80)
print("4. 换一个观察时点：entry_time=\"10:00\"（分时列会按 10:00 重新截断）")
print("=" * 80)
morning = extract_stock(CODE, start=START, entry_time="10:00")
cols = ["date", "intraday_price", "intraday_pct", "vwap", "bar_count"]
print(annotate(morning[cols].tail(5)).to_string(index=False))  # 列名/首行都带中文

# ---------------------------------------------------------------- 5. 存成文件
print("\n" + "=" * 80)
print("5. 导出 CSV / 查看单行全部字段")
print("=" * 80)
annotate(full).to_csv("600000_params.csv", index=False, encoding="utf-8-sig")
print("已写入 600000_params.csv（列名带中文，第 2 行也是中文注释）")
last_day = full.iloc[-1]["date"]
print(f"\n最后一天 {last_day} 的全部字段（字段名带中文注释）：")
print(annotate(full.iloc[[-1]], cn_row=False).T.to_string(header=False))
