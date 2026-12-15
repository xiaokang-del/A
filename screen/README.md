# screen —— 全市场均线筛选

用 `params` 的日线接口 `extract_daily` 扫全市场（约 5500 只），找出
「收盘价连续站上 N 日均线」或「最近一段时间里占比站上 N 日均线」的股票，结果写成表格。

## 运行

```powershell
python screen/screen_ma.py        # 或 python -m screen.screen_ma
```

输出（路径在宏里改）：

- `outputs/screen_ma.csv`（utf-8-sig，Excel 直接打开）
- `outputs/screen_ma.xlsx`

## 手改点：`screen/screen_ma.py` 顶部的「宏定义」

| 宏 | 默认 | 含义 |
|---|---|---|
| `MA_WINDOW` | `20` | 日线级别：N 日均线（任意正整数；5/10/20/60 复用 params 已算列，其它周期用 close 现算） |
| `COND_A_MIN_DAYS` | `21` | 条件 A：连续站上均线的**最少交易日数**（1 个月 ≈ 21） |
| `COND_A_SCOPE` | `"latest"` | `"latest"` = 截至最新交易日仍连续站上；`"any"` = 历史上出现过即可 |
| `COND_B_WINDOW_DAYS` | `42` | 条件 B：统计窗口（2 个月 ≈ 42 个交易日） |
| `COND_B_MIN_RATIO` | `0.90` | 条件 B：窗口内 `close > ma` 的占比下限（0~1） |
| `MATCH_MODE` | `"any"` | `"any"`=A 或 B；`"all"`=A 且 B；`"A"`；`"B"` |
| `SKIP_EX_RIGHT` | `True` | 窗口内出现「疑似除权日」的股票直接剔除（默认开） |
| `VIPDOC` | `None` | 数据目录；`None` = `params.DEFAULT_VIPDOC` |
| `STOCK_LIMIT` | `None` | 只扫前 N 只（调试）；`None` = 全市场 |
| `OUTPUT_CSV` / `OUTPUT_XLSX` | `outputs/screen_ma.csv` / `.xlsx` | 输出路径；设 `None` 可跳过 |
| `PRINT_TOP` | `20` | 控制台预览行数 |

条件口径：先把 `ma` 为 NaN 的均线预热行去掉，再判定 `close > ma`（**严格大于**，等于不算）。
停牌日不在 `.day` 里，天然被跳过，不算断档。

## 输出列（Excel 里是中文表头）

| 列 | 中文 | 说明 |
|---|---|---|
| `code` | 股票代码 | 统一 `sh600000` 形式 |
| `date` | 最新交易日 | 该股最后一根日线 |
| `close` | 最新收盘价 | |
| `ma20`（随 `MA_WINDOW` 变） | 20日均线 | |
| `dev_pct` | 偏离均线(%) | `(close/ma - 1) * 100` |
| `streak_latest` | 最新连续站上天数 | 从最新交易日前数，连续站上的天数 |
| `streak_max` | 历史最长连续站上天数 | 整段历史的最长连续 |
| `ratio_42d`（随窗口变） | 近42日站上占比 | 最近 42 个有效交易日里站上的比例，不足 42 天为空 |
| `hit_A` / `hit_B` | 条件A / 条件B | 布尔命中 |

按 `hit_A`、`streak_latest`、`ratio` 降序排。

## 代码结构

- `screen/screen_ma.py`
  - 顶部宏定义 → `evaluate(frame, **kwargs)`（单只判定，纯函数，可单测）
  - `screen(codes=None, vipdoc=None, limit=None, mode=..., **eval_kwargs)` → 结果 DataFrame（英文列）
  - `write_outputs(result, csv_path, xlsx_path)` → 写出文件
  - `main()` → 用宏跑全市场 + 打印摘要
- `screen/__init__.py` 导出 `evaluate / screen / write_outputs`
- `tests/test_screen.py` 用合成数据测判定逻辑（不依赖本地行情）

## 与 params 的关系

只调 `params.extract_daily(code, vipdoc)`，**未修改 params 任何接口**。
需要更快的全市场扫描时，可在 `evaluate` 之前换成只读 `.day` 收盘价的轻量路径（不改变筛选口径）。
