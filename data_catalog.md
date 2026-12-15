# 数据源能力清单（数据字典）

> 目的：列清楚「本地通达信 vipdoc + 项目代码」到底能提供哪些数据，作为重构「参数提取层」的清单依据。
> 不涉及任何选股策略。所有字段名都是代码里**实际存在**的列名/键名，可用 `df.columns` 直接验证。

## 0. 三层结构

```text
第一层  原始二进制         D:\new_tdx64\vipdoc\{sh,sz,bj}\{lday,fzline,minline}\*.{day,lc5,lc1}
第二层  解析（data/）      read_day / read_minute / read_index / read_index_minute / split_by_day / minute_coverage
                          load_calendar / iter_stock_files / load_float_shares
第三层  派生指标（features/） attach_features  → 日线 37 列派生（+ 原始 7 列 = 44 列）
                          add_daily_context → 追加 high60 / dist_high60（共 46 列）
                          intraday_snapshot / volume_ladder / overhead_volume_ratio / resample_minutes → 分钟 13 项
```

| 数据集 | 目录 | 文件 | 记录 | 粒度 | 字段 | 本地历史长度 | 解析入口 |
|---|---|---|---|---|---|---|---|
| 日线 | `{market}/lday` | `{code}.day` | 32 字节 | 1 个交易日 | 7 | 很长（10 年+） | `data/reader.py:29` `read_day` |
| 5 分钟 | `{market}/fzline` | `{code}.lc5` | 32 字节 | 5 分钟 | 9 | 1~2 年 | `data/minute.py:112` `read_minute(freq="5min")` |
| 1 分钟 | `{market}/minline` | `{code}.lc1` | 32 字节 | 1 分钟 | 9 | 1~6 个月 | `data/minute.py:112` `read_minute(freq="1min")` |
| 指数日线 | `sh/lday` | `sh000001.day` | 32 字节 | 1 个交易日 | 7 | 很长 | `data/reader.py:67` `read_index` |
| 指数 1 分钟 | `sh/minline` | `sh000001.lc1` | 32 字节 | 1 分钟 | 9 | 1~6 个月 | `data/minute.py:174` `read_index_minute` |
| 流通股本 | 外部 CSV | 用户提供 | — | 按代码 | 2~3 | 取决于用户 | `data/float_shares.py:57` `load_float_shares` |

`{market}` ∈ `sh` / `sz` / `bj`（`config.py:13` `MARKETS`）。

---

## 1. 原始数据字段（未加工）

### 1.1 日线：`read_day()` → 7 列

| 列名 | 中文 | dtype | 单位 | 说明 |
|---|---|---|---|---|
| `date` | 交易日期 | `str` | — | `"YYYYMMDD"`，升序唯一（`data/reader.py:43`、`:63`） |
| `open` | 开盘价 | `float64` | 元 | 文件里是 `u4` 的「分」，÷100（`data/reader.py:44`） |
| `high` | 最高价 | `float64` | 元 | 同上 |
| `low` | 最低价 | `float64` | 元 | 同上 |
| `close` | 收盘价 | `float64` | 元 | 同上 |
| `amount` | 成交额 | `float64` | 元 | `f4` 直接读，不缩放（`data/reader.py:48`） |
| `volume` | 成交量 | `int64` | **股** | `u4` 直接读；**不是手**（`config.py:36-38` 有校验说明） |

清洗规则：丢弃 OHLC ≤ 0、`high < low`、`high < max(open,close)`、`low > min(open,close)`、`volume < 0` 的行；同日重复保留最后一条（`data/reader.py:52-63`）。

### 1.2 分钟线：`read_minute()` → 9 列（`.lc1` 与 `.lc5` 完全同构）

| 列名 | 中文 | dtype | 单位 | 说明 |
|---|---|---|---|---|
| `date` | 交易日 | `str` | — | `"YYYYMMDD"`；文件里是压缩整数 `(year-2004)*2048+month*100+day`（`data/minute.py:51-55`） |
| `time` | 时间标签 | `str` | — | `"HH:MM"`，如 `"09:31"`、`"14:50"`（`data/minute.py:78-81`） |
| `minute` | 当日第几分钟 | `int64` | 分钟 | `09:31 → 571`，`14:50 → 890`，`15:00 → 900`（`data/minute.py:138`） |
| `open` | 该 bar 开盘价 | `float64` | 元 | `f4` 原值，无需缩放（`data/minute.py:164`） |
| `high` | 该 bar 最高价 | `float64` | 元 | 同上 |
| `low` | 该 bar 最低价 | `float64` | 元 | 同上 |
| `close` | 该 bar 收盘价 | `float64` | 元 | 同上 |
| `amount` | 该 bar 成交额 | `float64` | 元 | 同上 |
| `volume` | 该 bar 成交量 | `int64` | **股** | `u4`（`data/minute.py:169`） |

清洗规则：只留 `09:15 ~ 15:00`（含集合竞价）且 OHLC > 0；按 `(date, minute)` 升序去重（`data/minute.py:139-157`）。
`days` 参数可只取指定交易日（`set[int]`，如 `{20250103}`），避免整表载入（`data/minute.py:147-148`）。

### 1.3 交易日历：`load_calendar()` → `TradingCalendar`

| 方法 | 中文 | 返回 |
|---|---|---|
| `dates` | 全部交易日序列 | `list[str]`（取自 `sh000001` 日线日期，`data/calendar.py:36-38`） |
| `contains(day)` | 是否为交易日 | `bool` |
| `offset(day, n)` | 前/后 n 个交易日 | `str | None` |
| `prev_day(day)` | 上一交易日 | `str | None` |
| `next_day(day)` | 下一交易日 | `str | None` |

### 1.4 股票池与元信息（`data/universe.py`）

| 函数 | 中文 | 说明 |
|---|---|---|
| `iter_stock_files(vipdoc)` | 遍历 A 股 `.day` 文件 | 产出 `(code, path)`，如 `("sh600000", Path(...))`（`:63-73`） |
| `is_stock_stem(stem)` | 是否 A 股个股 | sh 前缀 `60/68`；sz 前缀 `00/30`；bj 前缀 `43/83/87/88/92`（`:19-30`） |
| `is_index_stem(stem)` | 是否指数 | sh `000xxx`、sz `399xxx`（`:10-16`） |
| `board_of(stem)` | 板块 | `主板` / `创业板` / `科创板` / `北交所`（`:33-43`） |
| `limit_rate(stem)` | 涨跌幅限制 | `0.10` / `0.20`（创业、科创）/ `0.30`（北交所）（`:46-60`） |

### 1.5 分钟数据探测与切分

| 函数 | 中文 | 返回 |
|---|---|---|
| `minute_path(vipdoc, code, freq)` | 分钟文件路径 | `Path`（`data/minute.py:84-89`） |
| `minute_coverage(path)` | 覆盖区间 | `(首日, 末日, 记录数)` 或 `None`；只读首尾记录，很快（`:92-109`） |
| `split_by_day(df)` | 按日切分 | `dict[str, DataFrame]`（`:184-188`） |
| `resample_minutes(bars, n)` | 1 分钟→N 分钟聚合 | 同 9 列；09:31~09:35 归入 09:30（`features/minutes.py:198-226`） |

### 1.6 外部流通股本 CSV：`load_float_shares()` → `dict[str, float]`

| 列 | 中文 | 说明 |
|---|---|---|
| `code` | 股票代码 | `sh600000` / `600000` / `600000.SH` 均可，自动补市场前缀（`data/float_shares.py:31-47`） |
| `float_shares` | 流通股本（**股**） | 列名含 `wan` / `万` 时按万股换算（`:13`） |
| `date`（可选） | 生效日 | 同一代码取 `生效日 <= 信号日` 的最后一条（`:14`） |

---

## 2. 派生指标：日线级（`attach_features` + `add_daily_context`）

入口：`features/features.py:15` `attach_features(df, code)`，输入 `read_day()` 的 7 列，输出 **37 列派生**（加原始 7 列共 44 列）；
再叠加 `patterns/tail_7step.py:84-90` `add_daily_context()` 的 `high60` / `dist_high60`，共 **46 列**。
窗口不足时保留 `NaN`（不 fillna），保证不会用不完整窗口产生信号（`features/features.py:3-4`）。

### 2.1 收益类（1）

| 列名 | 中文 | 单位 | 公式 | 最快可用行 |
|---|---|---|---|---|
| `pct` | 当日涨跌幅 | % | `close / close.shift(1) - 1` ×100（`:26`） | 第 2 行 |

### 2.2 均线与量能均值（9）

| 列名 | 中文 | 单位 | 公式 | 窗口 |
|---|---|---|---|---|
| `ma5` | 5 日收盘均线 | 元 | `close.rolling(5).mean()` | 5 |
| `ma10` | 10 日收盘均线 | 元 | 同上 | 10 |
| `ma20` | 20 日收盘均线（月线） | 元 | 同上 | 20 |
| `ma60` | 60 日收盘均线（季线） | 元 | 同上 | 60 |
| `vol_ma5` | 5 日均量 | 股 | `volume.rolling(5).mean()` | 5 |
| `vol_ma10` | 10 日均量 | 股 | 同上 | 10 |
| `vol_ma20` | 20 日均量 | 股 | 同上 | 20 |
| `vol_ma60` | 60 日均量 | 股 | 同上 | 60 |
| `amount_ma20` | 20 日平均成交额 | 元 | `amount.rolling(20).mean()` | 20 |

均线与均量循环生成：`features/features.py:29-31`。

### 2.3 趋势与量能比率（3）

| 列名 | 中文 | 单位 | 公式 | 含义 |
|---|---|---|---|---|
| `ma20_slope` | 20 日线斜率（5 日变化率） | 小数 | `ma20.pct_change(5)`（`:33`） | >0 表示月线向上 |
| `vol_ratio` | 日线量比 | 倍 | `volume / vol_ma20`（`:34`） | 当日量是 20 日均量的几倍 |
| `vol_ratio5` | 短期均量放大比 | 倍 | `vol_ma5 / vol_ma20`（`:35`） | >1 表示 5 日量能强于 20 日 |

### 2.4 通道与波动（4）

| 列名 | 中文 | 单位 | 公式 | 参数 |
|---|---|---|---|---|
| `boll_mid` | 布林中轨 | 元 | `close.rolling(20).mean()` | 20 |
| `boll_up` | 布林上轨 | 元 | `mid + 2×std(ddof=0)` | 20, 2σ |
| `boll_dn` | 布林下轨 | 元 | `mid - 2×std(ddof=0)` | 20, 2σ |
| `atr14` | 14 日平均真实波幅 | 元 | `TR.rolling(14).mean()`（`features/indicators.py:44-51`） | 14 |

### 2.5 动量指标（7）

| 列名 | 中文 | 单位 | 公式 | 参数 / 备注 |
|---|---|---|---|---|
| `dif` | MACD 快线（差离值） | 元 | `EMA(12) - EMA(26)` | 前 26 行置 NaN（`features/features.py:43`） |
| `dea` | MACD 慢线（信号线） | 元 | `EMA(dif, 9)` | 前 34 行 NaN（`:44`） |
| `macd` | MACD 柱 | 元 | `(dif - dea) × 2`（`:46`） | 前 34 行 NaN（`:45`） |
| `k` | KDJ 的 K 值 | 0~100 | `SMA(RSV,3,1)`，RSV 用 9 日高低（`indicators.py:25-32`） | 9,3,3 |
| `d` | KDJ 的 D 值 | 0~100 | `SMA(K,3,1)` | 9,3,3 |
| `j` | KDJ 的 J 值 | — | `3K - 2D` | 可 >100 或 <0 |
| `rsi14` | 14 日相对强弱 | 0~100 | `SMA(涨幅,14,1) / SMA(|涨跌|,14,1) ×100` | 前 14 行 NaN（`indicators.py:35-41`） |

EMA / SMA 均为「通达信口径」：`EMA = ewm(span=n, adjust=False)`，`SMA(X,N,M) = ewm(alpha=M/N, adjust=False)`（`indicators.py:8-15`）。

### 2.6 位置类（5）

| 列名 | 中文 | 单位 | 公式 | 含义 |
|---|---|---|---|---|
| `dist_high20` | 距 20 日最高价 | 小数 | `close / max(high,20) - 1`（`:54`） | 0 表示就在新高 |
| `dist_low20` | 距 20 日最低价 | 小数 | `close / min(low,20) - 1`（`:55`） | 正数表示离底部多远 |
| `high60` | 60 日最高价（`add_daily_context` 追加） | 元 | `high.rolling(60).max()`（`patterns/tail_7step.py:88`） | 窗口由 `overhead_window` 控制，默认 60 |
| `dist_high60` | 距 60 日最高价 | 小数 | `close / high60 - 1`（`patterns/tail_7step.py:89`） | 与 `dist_high20` 同口径（都用 high 的最高） |
| `ma20_bias` | 20 日乖离率 | 小数 | `close / ma20 - 1`（`:56`） | 偏离月线幅度 |

### 2.7 K 线形态（3）

| 列名 | 中文 | 单位 | 公式 | 备注 |
|---|---|---|---|---|
| `upper_shadow` | 上影线占比 | 0~1 | `(high - max(open,close)) / (high-low)`（`:58`） | 一字板分母为 0 → 0 |
| `lower_shadow` | 下影线占比 | 0~1 | `(min(open,close) - low) / (high-low)`（`:59`） | 同上 |
| `gap` | 隔夜跳空幅度 | 小数 | `open / close.shift(1) - 1`（`:60`） | 正=高开，负=低开 |

### 2.8 涨跌停与连续板（6）

| 列名 | 中文 | 单位 | 公式 | 备注 |
|---|---|---|---|---|
| `limit_price_up` | 涨停价 | 元 | `round(prev_close × (1+rate), 2)`（`:64`） | `rate` 由代码前缀决定 |
| `limit_price_down` | 跌停价 | 元 | `round(prev_close × (1-rate), 2)`（`:65`） | 同上 |
| `is_limit_up` | 是否涨停收盘 | bool | `close >= 涨停价 - 0.005`（`:66`） | 容差 0.5 分 |
| `is_limit_down` | 是否跌停收盘 | bool | `close <= 跌停价 + 0.005`（`:67`） | 同上 |
| `limit_up_streak` | 连续涨停天数 | int | 按 `is_limit_up` 分段累加（`:69-70`） | 含当日 |
| — | 涨跌幅限制本身 | 小数 | `limit_rate(code)`：主板 0.10 / 创业科创 0.20 / 北交所 0.30 | 不是列，是函数（`data/universe.py:46`） |

### 2.9 复权与异常（2）

| 列名 | 中文 | 类型 | 公式 | 备注 |
|---|---|---|---|---|
| `ex_right_flag` | 疑似除权日 | bool | `pct <= -(rate×100 + 2)`（`:73-74`） | 只识别大比例送转，小额分红识别不到 |
| `ex_right_blackout` | 除权后黑名单 | bool | `ex_right_flag` 在 `20+1` 日窗口内取 max（`:75-77`） | 窗口长度 `ex_right_lookback=20` |

> 注意：`attach_features` **不包含**换手率与流通市值（本地无股本），需要用 `load_float_shares` + `volume/float_shares` 自行补（`features/features.py:79` 有注释）。

---

## 3. 派生指标：分钟级（单日、截至某时点）

三个函数全部只使用「截至观察时点」的数据，不看未来（`features/minutes.py:3-9`）。参数默认面向 14:50 尾盘。

### 3.1 `intraday_snapshot()` → 7 项（`:29-109`）

| 键名 | 中文 | 单位 | 公式 | 备注 |
|---|---|---|---|---|
| `price` | 观察时点价 | 元 | `bars[minute<=890].close.iloc[-1]`（`:67`） | 14:50 价 |
| `pct` | 相对前收涨幅 | 小数 | `price / prev_close - 1`（`:68`） | 不是 %，需要 ×100 |
| `vwap` | 当日均价（分时均价线） | 元 | `Σamount / Σvolume`（`:74`） | 含 09:15~09:25 竞价 |
| `above_vwap_ratio` | 均价线上方 bar 占比 | 0~1 | `mean(close >= 运行中VWAP)`，只统计 `minute>=570`（`:76-85`） | bar 太少时退化为全量 |
| `vol_ratio` | 分时量比 | 倍 | `(ΣV/bar数) / (前5日日均量/240)`（`:87-89`） | 分母固定 240 分钟 |
| `rel_strength` | 相对大盘强度 | 小数 | `个股自开盘涨幅 - 指数自开盘涨幅`（`:91-99`） | 指数缺失 → `None` |
| `bar_count` | 已走 bar 数 | int | `len(use)`（`:108`） | 数据完整性指标 |

入参：`bars`（单日分钟表）、`entry_time="14:50"`、`prev_close`、`prev5_avg_volume`、`index_bars`、`above_from="09:30"`、`min_bars=60`。
返回 `None` 的情况：bar 不足 `min_bars`、最后 bar 距观察时点 >5 分钟、量额合计 ≤0（`:51-59`、`:64-65`）。

### 3.2 `volume_ladder()` → 5 项（`:112-176`）

| 键名 | 中文 | 单位 | 含义 |
|---|---|---|---|
| `ladder_ok` | 是否阶梯放大 | bool | 4 个条件同时满足（`:164-169`） |
| `ladder_up_ratio` | 递增段占比 | 0~1 | 相邻段递增的对数 / 总对数；4 段 → 3 对（`:152-155`） |
| `ladder_max_share` | 最大单段量占比 | 0~1 | 防止「脉冲放量」（`:149-150`） |
| `ladder_min_step` | 最小环比 | 倍 | 相邻段每分钟均量的最小比值（`:156-162`） |
| `ladder_segment_volumes` | 各段成交量 | 股 | `list[float]`，长度 = `segments`（`:175`） |

入参：`bars`、`entry_time="14:50"`、`segments=4`、`up_ratio=0.66`、`max_share=0.55`、`min_step=0.85`。
分段方式：按 **bar 数**等分（`np.array_split`），1 分钟与 5 分钟的分段边界不同（`:143-148`）。

### 3.3 `overhead_volume_ratio()` → 1 个 float（`:179-195`）

| 名称 | 中文 | 单位 | 公式 |
|---|---|---|---|
| `overhead_ratio` | 套牢盘占比 | 0~1 | `Σ volume[close > 现价] / Σ volume`，窗口由调用方给（通常 60 日） |

数据依赖：日线 `close` / `volume` 的最近 N 日切片 + 当前价（14:50 价）。窗口内 `close > price` 的量占比越小越「轻」。

---

## 4. 数据源支持、但当前代码**尚未实现**的指标

这些全部只用已有的 OHLCV / 分钟 bar 就能算出来，不需要新数据源。重构提取层时可直接纳入。

### 4.1 日线级（不依赖外部数据）

| 建议列名 | 中文 | 公式 | 依赖 |
|---|---|---|---|
| `amplitude` | 振幅 | `(high - low) / close.shift(1)` | OHLC |
| `avg_price` | 当日成交均价（日 VWAP） | `amount / volume` | amount, volume |
| `body_ratio` | K 线实体占比 | `abs(close - open) / (high - low)` | OHLC |
| `boll_width` | 布林带宽 | `(boll_up - boll_dn) / boll_mid` | 已有 boll_* |
| `ret5` / `ret10` / `ret20` / `ret60` | N 日累计涨幅 | `close / close.shift(N) - 1` | close |
| `vol20` | 20 日收益率标准差（波动率） | `pct.rolling(20).std()` | pct |
| `mdd20` | 20 日最大回撤 | `close / close.rolling(20).max() - 1` 的最小值 | close |
| `up_days20` | 20 日内上涨天数 | `(pct > 0).rolling(20).sum()` | pct |
| `limit_up_cnt20` | 20 日内涨停次数 | `is_limit_up.rolling(20).sum()` | 已有 is_limit_up |
| `vol_price_corr20` | 20 日量价相关性 | `pct.rolling(20).corr(vol_ratio)` | pct, vol_ratio |
| `obv` | 能量潮 | `sign(pct) × volume` 累加 | close, volume |
| `vr26` | 成交量变异率 | `Σ(上涨日量) / Σ(下跌日量) × 100` | pct, volume |
| `mfi14` | 资金流量指标 | 典型价 `(h+l+c)/3` 加权量的 RSI 变体 | OHLC, volume |
| `cci14` | 顺势指标 | `(TP - MA(TP)) / (0.015 × 平均绝对偏差)` | OHLC |
| `wr14` | 威廉指标 | `(HHV(high,14) - close) / (HHV - LLV) × 100` | high, low, close |
| `bias6/12/24` | 乖离率 | `(close - maN) / maN × 100` | 已有 maN |
| `roc12` | 变动率 | `close / close.shift(12) - 1` | close |
| `trix` | 三重指数平滑 | `EMA(EMA(EMA(close,12),12),12).pct_change()` | close |
| `psy12` | 心理线 | `(pct > 0).rolling(12).mean() × 100` | pct |
| `rps60` | 相对强弱排名（需全市场截面） | 60 日涨幅的横截面百分位 | 全市场 close |

### 4.2 日线级（需要外部数据）

| 建议列名 | 中文 | 公式 | 缺什么 |
|---|---|---|---|
| `turnover` | 换手率 | `volume / float_shares × 100` | 流通股本 CSV |
| `mcap` | 流通市值（亿） | `close × float_shares / 1e8` | 流通股本 CSV |
| `total_mcap` | 总市值 | `close × total_shares` | 总股本（本地无） |
| `pe` / `pb` / `ps` | 估值 | 价格 / 每股收益等 | 财务数据（本地无） |

### 4.3 分钟级（单日统计量）

| 建议键名 | 中文 | 公式 | 依赖 |
|---|---|---|---|
| `open30_vol_share` | 开盘 30 分钟量占比 | `ΣV[09:30~10:00] / ΣV[全天]` | 分钟 bar |
| `close30_vol_share` | 尾盘 30 分钟量占比 | `ΣV[14:30~15:00] / ΣV[全天]` | 分钟 bar |
| `am_pm_vol_ratio` | 上下午量比 | `ΣV[上午] / ΣV[下午]` | 分钟 bar |
| `intraday_amplitude` | 日内振幅 | `(max(high) - min(low)) / prev_close` | 分钟 bar |
| `high_time` / `low_time` | 日内最高/最低出现时刻 | `idxmax(high)` / `idxmin(low)` 的 `time` | 分钟 bar |
| `vwap_dev` | 现价对均价线偏离 | `(price - vwap) / vwap` | 已有 vwap |
| `max_bar_volume` | 单 bar 最大成交量 | `max(volume)` | 分钟 bar |
| `vol_hhi` | 量能集中度（HHI） | `Σ(volume/ΣV)²` | 分钟 bar |
| `up_down_vol_ratio` | 买卖压力（涨 bar 量 / 跌 bar 量） | `ΣV[close>open] / ΣV[close<open]` | 分钟 bar |
| `intraday_rv` | 日内已实现波动率 | `std(每分钟收益率)` | 分钟 bar |
| `avg_bar_amount` | 单 bar 平均成交额（大单近似） | `Σamount / bar数` | 分钟 bar |
| `auction_volume` | 集合竞价成交量 | `ΣV[minute <= 570 且 minute >= 565]` | 分钟 bar（含竞价） |
| `auction_pct` | 集合竞价涨幅 | `open[571] / prev_close - 1` | 分钟 bar |
| `gap_open` | 开盘跳空（分钟口径） | `open[第一根] / prev_close - 1` | 分钟 bar |
| `limit_up_time` | 首次触及涨停时刻 | 首个 `high >= 涨停价` 的 `time` | 分钟 bar + 涨停价 |
| `seal_duration` | 涨停封板时长 | 满足 `low >= 涨停价` 的 bar 数 | 分钟 bar + 涨停价 |
| `up_bar_streak_max` | 最长连续上涨 bar 数 | run-length of `close > prev_close` | 分钟 bar |

### 4.4 跨周期

| 建议列名 | 中文 | 公式 |
|---|---|---|
| `close_vs_1450` | 收盘价相对 14:50 价偏离 | `close / price_1450 - 1`（尾盘 10 分钟强弱） |
| `vol_1450_share` | 14:50 前成交量占全天比 | `ΣV[minute<=890] / ΣV[全天]` |
| `min1_vs_min5_vol` | 1 分钟与 5 分钟聚合量差异 | 数据一致性校验用 |

---

## 5. 数据源**不提供**的字段（硬限制）

| 缺失内容 | 影响 | 现状处理 |
|---|---|---|
| 复权因子 | 长期均线/历史高点在除权处断裂 | 只识别「跌幅 > 跌停+2%」的极端除权（`ex_right_flag`） |
| 股票名称 / ST 标记 | 无法按 5% 涨跌停处理 ST | 一律按板块 10/20/30%（`data/universe.py:46-60` 有注释） |
| 行业 / 概念 / 指数成分 | 无法做行业中性、板块轮动 | 无 |
| 财务数据（净利、ROE、营收） | 无法做估值/成长因子 | 无 |
| 总股本 / 流通股本 | 无法算换手率、市值 | 可选外部 CSV（`data/float_shares.py`） |
| 龙虎榜 / 主力资金 / 北向 | 无法做资金流因子 | 无 |
| Level-2 逐笔、委托队列 | 无法算真实大单、撤单 | 只能用「单 bar 平均成交额」近似 |
| 分红送转明细 | 无法精确复权 | 无 |
| 停牌标记 | 停牌日直接没有 bar（缺口即停牌） | 按缺失处理 |
| 两融 / 融券余额 | 无 | 无 |
| 股指期货 / 期权 | 无 | 无 |

---

## 6. 重构建议：以「单只股票」为对象的提取器

### 6.1 目标目录

```text
features/
├── spec.py          # 指标注册表：name / 中文名 / 单位 / 公式 / 依赖 / 最小窗口
├── loaders.py       # 单股票数据装载（日线 + 按需分钟 + 指数），带缓存
├── daily.py         # 日线指标（现 features.py 的指标部分迁入）
├── intraday.py      # 分钟指标（现 minutes.py + 新增统计量）
└── extract.py       # 对外唯一入口：extract_stock(...)
```

### 6.2 核心接口

```python
@dataclass
class StockData:
    """单只股票的原始数据容器，分钟数据按需加载。"""
    code: str                 # sh600000
    daily: pd.DataFrame       # 日线 7 列，必须
    vipdoc: Path              # 数据根目录
    _min1: pd.DataFrame | None = None   # 1 分钟，懒加载
    _min5: pd.DataFrame | None = None   # 5 分钟，懒加载

    def minute(self, freq: str = "1min") -> pd.DataFrame: ...
    def day(self, trade_date: str) -> pd.DataFrame: ...        # 单日分钟切片
    def index_day(self, trade_date: str) -> pd.DataFrame: ...  # 指数单日分钟


def extract_stock(
    code: str,
    vipdoc: str | Path,
    *,
    entry_time: str = "14:50",
    date_range: tuple[str, str] | None = None,
    daily_only: bool = False,
    float_shares: float | None = None,
    index_by_day: dict[str, pd.DataFrame] | None = None,
    spec: list[FeatureSpec] | None = None,
) -> pd.DataFrame:
    """提取单只股票的全部特征，一行 = 一个交易日。

    Returns:
        宽表：date + 日线原始 7 列 + 日线指标 + 分钟指标（daily_only=True 时为空）。
    """
```

### 6.3 设计要点

1. **单一对象贯穿**：`StockData` 持有 code + 日线 + 懒加载分钟，上层只需 `extract_stock(code)` 一行，不再传 6~7 个参数。
2. **一次装配、多处消费**：选股逻辑只读 `extract_stock()` 的输出表，不再直接碰 `read_minute` / `intraday_snapshot`。
3. **指标注册表驱动**：`params/spec.py` 的 `FeatureSpec`（name / cn / unit / group / dtype / min_window / note）是唯一数据源，同时产出 DataFrame 列名、`list_features()` 说明表与文档，替掉原先散落三处的列名映射。
4. **只用本地数据**：换手率、市值、ST、行业、财务、L2 等依赖外部数据的字段一律不实现。
5. **缓存策略**：`StockData` 缓存单只股票的整表分钟数据与按日切片；指数分钟表用进程级 `lru_cache`，全市场扫描不会重复 groupby。

---

## 7. 字段总量汇总

| 层 | 数量 | 明细 |
|---|---|---|
| 原始日线字段 | 7 | date / open / high / low / close / amount / volume |
| 原始分钟字段 | 9 | date / time / minute / open / high / low / close / amount / volume |
| 日线派生（`params/daily.py`） | **39** | 收益 1 + 均线量均 9 + 趋势比率 3 + 通道波动 4 + 动量 7 + 位置 5 + 形态 3 + 涨跌停 5 + 复权 2 |
| **日线宽表合计** | **46** | 7 原始 + 39（`extract_daily` 输出列数） |
| 分钟派生（`params/intraday.py`） | **30** | 分时快照 7 + 分时扩展 18 + 量能阶梯 4 + 套牢盘 1 |
| **extract_stock 宽表** | **77** | date + code + 7 原始 + 39 日线 + 30 分时 |
| 元信息（非数值列） | 6 | code / market / board / limit_rate / date / 交易日历 |
| 已列但未实现（第 4 节） | ≈ 20 | 依赖外部数据的 4 项 + 需更长窗口/跨周期的若干项 |

---

## 8. 自检命令（验证本文件的字段清单）

```powershell
# 1) 字段注册表：76 个字段（7 原始 + 39 日线 + 30 分时）
python -c "from params import list_features; t = list_features(); print(len(t)); print(t.to_string())"

# 2) 单只股票宽表：77 列 = date + code + 7 原始 + 39 日线 + 30 分时
python -c "
from params import extract_stock
df = extract_stock('sh600000')
print('列数:', len(df.columns), '行数:', len(df))
print(list(df.columns))
print(df.tail(3).to_string())
"

# 3) 只算日线：46 列，不读分钟文件（快 10 倍以上）
python -c "from params import extract_daily; df = extract_daily('sh600000'); print(len(df.columns), len(df))"

# 4) 分钟覆盖（决定能取多长的分时历史；没覆盖的日子分时列为 NaN）
python -c "
from data.minute import minute_coverage, minute_path
v = r'D:\new_tdx64\vipdoc'
for code, freq in (('sh000001','1min'), ('sh600000','1min'), ('sh600000','5min')):
    print(code, freq, minute_coverage(minute_path(v, code, freq)))
"

# 5) 接口回归测试：30 个用例，纯合成数据，不依赖真实 vipdoc
python -m unittest tests.test_params -v
```
