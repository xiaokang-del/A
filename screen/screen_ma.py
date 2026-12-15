"""全市场筛选：收盘价「连续站上」或「占比站上」N 日均线。

运行::

    python screen/screen_ma.py

只调用 ``params`` 现有接口（``extract_daily``），不需要修改 API。
所有需要手改的地方都在下面的「宏定义」区，改完直接重新运行即可。
"""
from __future__ import annotations

import sys
from pathlib import Path

# 允许 ``python screen/screen_ma.py`` 直接运行：把项目根目录加入 import 路径
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import time  # noqa: E402

import pandas as pd  # noqa: E402

from data.universe import iter_stock_files  # noqa: E402
from params import DEFAULT_VIPDOC, extract_daily, normalize_code  # noqa: E402

# ============================== 宏定义（只改这里） ==============================

MA_WINDOW = 20                 # 日线级别：N 日均线（任意正整数，常用 5 / 10 / 20 / 30 / 60）

# 条件 A：「连续在均线之上」
COND_A_MIN_DAYS = 21           # 连续站上 N 日均线的最少交易日数（1 个月 ≈ 21）
COND_A_SCOPE = "latest"        # "latest"=截至最新交易日仍连续站上；"any"=历史上出现过即算

# 条件 B：「一段时间里占比站上」
COND_B_WINDOW_DAYS = 42        # 统计窗口（2 个月 ≈ 42 个交易日）
COND_B_MIN_RATIO = 0.90        # 窗口内「收盘价 > N 日均线」的占比下限（0~1，0.90 = 90%）

# 命中规则
MATCH_MODE = "any"             # "any"=A 或 B；"all"=A 且 B；"A"=只要 A；"B"=只要 B

# 数据与输出
VIPDOC = None                  # 通达信数据目录；None = params 默认 D:\new_tdx64\vipdoc
STOCK_LIMIT = None             # 只扫前 N 只（调试用）；None = 全市场
SKIP_EX_RIGHT = True           # 窗口内出现「疑似除权日」的股票直接剔除（复权会让均线失真）
OUTPUT_CSV = "outputs/screen_ma.csv"
OUTPUT_XLSX = "outputs/screen_ma.xlsx"
PRINT_TOP = 20                 # 控制台预览行数

# ============================== 以下为逻辑，无需修改 ==============================

PROGRESS_EVERY = 500           # 每扫多少只打印一次进度


def _signal_column(ma_window: int) -> str:
    """结果表里的均线列名，如 ``ma20``。"""
    return f"ma{ma_window}"


def _ratio_column(cond_b_window: int) -> str:
    """结果表里的占比列名，如 ``ratio_42d``。"""
    return f"ratio_{cond_b_window}d"


def _moving_average(frame: pd.DataFrame, window: int) -> pd.Series:
    """N 日均线：params 已算好的 ``ma{N}`` 列直接复用，其它周期用 close 现算。"""
    column = _signal_column(window)
    if column in frame.columns:
        return pd.to_numeric(frame[column], errors="coerce")
    return pd.to_numeric(frame["close"], errors="coerce").rolling(window).mean()


def _longest_streak(flags) -> int:
    """最长连续 True 的个数（看整段历史）。"""
    best = current = 0
    for flag in flags:
        current = current + 1 if bool(flag) else 0
        if current > best:
            best = current
    return best


def _trailing_streak(flags) -> int:
    """从最后一天往前数，连续 True 的个数（「截至最新」的那一段）。"""
    count = 0
    for index in range(len(flags) - 1, -1, -1):
        if not bool(flags[index]):
            break
        count += 1
    return count


def _matches(record: dict, mode: str = MATCH_MODE) -> bool:
    """按 ``MATCH_MODE`` 判断是否命中。"""
    hit_a, hit_b = record["hit_A"], record["hit_B"]
    mode = str(mode).lower()
    if mode == "a":
        return hit_a
    if mode == "b":
        return hit_b
    if mode == "all":
        return hit_a and hit_b
    return hit_a or hit_b



def evaluate(
    frame: pd.DataFrame,
    *,
    ma_window: int = MA_WINDOW,
    cond_a_min_days: int = COND_A_MIN_DAYS,
    cond_a_scope: str = COND_A_SCOPE,
    cond_b_window: int = COND_B_WINDOW_DAYS,
    cond_b_min_ratio: float = COND_B_MIN_RATIO,
    skip_ex_right: bool = SKIP_EX_RIGHT,
) -> dict | None:
    """对单只股票的日线表算指标并判定 A / B 是否命中（不做最终过滤）。

    Args:
        frame: 含 ``date / close / ex_right_flag`` 的日线表（``extract_daily`` 的返回值）。
        ma_window: 均线周期 N。
        cond_a_min_days: 条件 A 的连续天数下限。
        cond_a_scope: ``"latest"`` 看最新一段连续；``"any"`` 看历史最长一段。
        cond_b_window: 条件 B 的统计窗口（交易日）。
        cond_b_min_ratio: 条件 B 的占比下限。
        skip_ex_right: 窗口内出现疑似除权日时返回 None。

    Returns:
        指标字典（不含 ``code``）；数据不足时返回 None。
    """
    if frame is None or frame.empty or "close" not in frame.columns:
        return None
    table = frame.copy()
    table["_ma"] = _moving_average(table, ma_window)
    table = table.dropna(subset=["_ma"])
    if table.empty:
        return None

    lookback = max(int(cond_a_min_days), int(cond_b_window))
    recent = table.tail(lookback)
    if skip_ex_right and "ex_right_flag" in recent.columns:
        flags = recent["ex_right_flag"].fillna(False).astype(bool)
        if bool(flags.any()):
            return None

    close = pd.to_numeric(table["close"], errors="coerce")
    above = (close > table["_ma"]).fillna(False).to_numpy()
    streak_max = _longest_streak(above)
    streak_latest = _trailing_streak(above)
    hit_a = bool(
        streak_latest >= cond_a_min_days
        if str(cond_a_scope).lower() == "latest"
        else streak_max >= cond_a_min_days
    )

    ratio = float("nan")
    if len(table) >= int(cond_b_window):
        ratio = float(above[-int(cond_b_window):].mean())
    hit_b = bool(ratio >= cond_b_min_ratio) if ratio == ratio else False  # NaN -> False

    last = table.iloc[-1]
    ma_value = float(last["_ma"])
    last_close = float(last["close"])
    return {
        "date": str(last["date"]) if "date" in table.columns else None,
        "close": last_close,
        _signal_column(ma_window): ma_value,
        "dev_pct": round((last_close / ma_value - 1.0) * 100.0, 3) if ma_value > 0 else None,
        "streak_latest": int(streak_latest),
        "streak_max": int(streak_max),
        _ratio_column(cond_b_window): round(ratio, 4) if ratio == ratio else None,
        "hit_A": hit_a,
        "hit_B": hit_b,
    }


def screen(
    codes=None,
    vipdoc: str | None = None,
    limit: int | None = None,
    *,
    mode: str = MATCH_MODE,
    progress: bool = True,
    **eval_kwargs,
) -> pd.DataFrame:
    """扫描股票池，返回命中的股票表（英文列名）。

    Args:
        codes: 代码列表；None = 用 ``data.universe.iter_stock_files`` 取全市场。
        vipdoc: 通达信数据目录；None 时用宏 ``VIPDOC``，再缺省用 params 默认目录。
        limit: 只扫前 N 只（调试）。
        mode: 命中规则，见宏 ``MATCH_MODE``。
        progress: 是否打印扫描进度。
        **eval_kwargs: 透传给 :func:`evaluate`（如 ``ma_window=10``）。

    Returns:
        DataFrame，列为 ``code / date / close / maN / dev_pct / streak_latest /
        streak_max / ratio_Md / hit_A / hit_B``；无命中时为空表（列齐全）。
    """
    root = vipdoc if vipdoc is not None else VIPDOC
    if codes is None:
        codes = [code for code, _ in iter_stock_files(root or DEFAULT_VIPDOC)]
    codes = list(codes)
    if limit:
        codes = codes[:limit]

    rows: list[dict] = []
    total = len(codes)
    for index, code in enumerate(codes, start=1):
        try:
            frame = extract_daily(code, root)
        except (FileNotFoundError, ValueError):
            continue
        record = evaluate(frame, **eval_kwargs)
        if record is None or not _matches(record, mode):
            continue
        rows.append({"code": normalize_code(code), **record})
        if progress and index % PROGRESS_EVERY == 0:
            print(f"  ... 已扫 {index}/{total}，命中 {len(rows)}", flush=True)

    ratio_col = _ratio_column(eval_kwargs.get("cond_b_window", COND_B_WINDOW_DAYS))
    columns = [
        "code", "date", "close", _signal_column(eval_kwargs.get("ma_window", MA_WINDOW)),
        "dev_pct", "streak_latest", "streak_max", ratio_col, "hit_A", "hit_B",
    ]
    result = pd.DataFrame(rows, columns=columns)
    if result.empty:
        return result
    return result.sort_values(
        ["hit_A", "streak_latest", ratio_col], ascending=False, na_position="last"
    ).reset_index(drop=True)


def _chinese_table(result: pd.DataFrame) -> pd.DataFrame:
    """把结果表的列名换成中文，便于直接看表格。"""
    labels = {
        "code": "股票代码",
        "date": "最新交易日",
        "close": "最新收盘价",
        _signal_column(MA_WINDOW): f"{MA_WINDOW}日均线",
        "dev_pct": "偏离均线(%)",
        "streak_latest": "最新连续站上天数",
        "streak_max": "历史最长连续站上天数",
        _ratio_column(COND_B_WINDOW_DAYS): f"近{COND_B_WINDOW_DAYS}日站上占比",
        "hit_A": f"条件A(连续≥{COND_A_MIN_DAYS}天)",
        "hit_B": f"条件B(占比≥{COND_B_MIN_RATIO:.0%})",
    }
    rename = {key: value for key, value in labels.items() if key in result.columns}
    return result.rename(columns=rename)


def write_outputs(
    result: pd.DataFrame,
    csv_path: str | None = OUTPUT_CSV,
    xlsx_path: str | None = OUTPUT_XLSX,
) -> list[Path]:
    """把结果表写成 CSV / Excel，返回写出的文件路径列表。"""
    table = _chinese_table(result)
    written: list[Path] = []
    if csv_path:
        path = Path(csv_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        table.to_csv(path, index=False, encoding="utf-8-sig")
        written.append(path)
    if xlsx_path:
        path = Path(xlsx_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        table.to_excel(path, index=False)
        written.append(path)
    return written


def main() -> None:
    started = time.perf_counter()
    result = screen(vipdoc=VIPDOC, limit=STOCK_LIMIT)
    elapsed = time.perf_counter() - started

    total = len(result)
    hit_a = int(result["hit_A"].sum()) if total else 0
    hit_b = int(result["hit_B"].sum()) if total else 0
    both = int((result["hit_A"] & result["hit_B"]).sum()) if total else 0

    print("=" * 78)
    print(f"MA{MA_WINDOW} 筛选完成：命中 {total} 只，耗时 {elapsed:.1f}s")
    print(f"条件A（连续≥{COND_A_MIN_DAYS}天，{COND_A_SCOPE}）: {hit_a} 只")
    print(f"条件B（近{COND_B_WINDOW_DAYS}日占比≥{COND_B_MIN_RATIO:.0%}）: {hit_b} 只")
    print(f"A、B 同时命中: {both} 只；命中规则 MATCH_MODE={MATCH_MODE!r}")
    print("=" * 78)

    if total:
        print(_chinese_table(result).head(PRINT_TOP).to_string(index=False))

    for path in write_outputs(result):
        print(f"已写出：{path}")


if __name__ == "__main__":
    main()
