"""screen.screen_ma 判定逻辑的单元测试（用合成数据，不依赖本地行情）。"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from screen.screen_ma import _matches, _moving_average, evaluate, write_outputs  # noqa: E402


def _flags_frame(flags, ma_window: int = 5) -> pd.DataFrame:
    """用 close/ma 关系构造指定「站上均线」序列的日线表（均线固定 10.0）。"""
    n = len(flags)
    return pd.DataFrame(
        {
            "date": pd.date_range("2024-01-02", periods=n, freq="B").strftime("%Y%m%d"),
            "close": [11.0 if flag else 9.0 for flag in flags],
            f"ma{ma_window}": [10.0] * n,
            "ex_right_flag": [False] * n,
        }
    )


def _closes_frame(closes) -> pd.DataFrame:
    n = len(closes)
    return pd.DataFrame(
        {
            "date": pd.date_range("2024-01-02", periods=n, freq="B").strftime("%Y%m%d"),
            "close": [float(value) for value in closes],
            "ex_right_flag": [False] * n,
        }
    )


def _rising_frame(days: int = 40) -> pd.DataFrame:
    return _closes_frame([100.0 + i for i in range(days)])


def _falling_frame(days: int = 40) -> pd.DataFrame:
    return _closes_frame([200.0 - i for i in range(days)])


def test_moving_average_reuses_column_and_falls_back_to_rolling():
    frame = _flags_frame([True] * 10, ma_window=5)
    assert _moving_average(frame, 5).iloc[-1] == 10.0
    # 没有 ma3 列时用 close 现算
    rolling = _moving_average(frame, 3)
    assert rolling.iloc[-1] == 11.0
    assert pd.isna(rolling.iloc[0])


def test_rising_prices_hit_a_and_b():
    record = evaluate(
        _rising_frame(days=40),
        ma_window=5,
        cond_a_min_days=21,
        cond_b_window=10,
        cond_b_min_ratio=0.90,
    )
    assert record is not None
    assert record["hit_A"] is True
    assert record["hit_B"] is True
    assert record["streak_latest"] >= 21
    assert record["ratio_10d"] == 1.0
    assert record["ma5"] > 0 and record["dev_pct"] > 0


def test_falling_prices_hit_nothing():
    record = evaluate(
        _falling_frame(days=40),
        ma_window=5,
        cond_a_min_days=21,
        cond_b_window=10,
        cond_b_min_ratio=0.90,
    )
    assert record is not None
    assert record["hit_A"] is False
    assert record["hit_B"] is False
    assert record["streak_latest"] == 0
    assert record["ratio_10d"] == 0.0


def test_hit_a_latest_scope_vs_any_scope():
    flags = [True] * 25 + [False] * 3  # 历史最长 25 天，但最新一段已断
    frame = _flags_frame(flags, ma_window=5)
    latest = evaluate(frame, ma_window=5, cond_a_min_days=21, cond_a_scope="latest",
                      cond_b_window=10, cond_b_min_ratio=0.90)
    any_scope = evaluate(frame, ma_window=5, cond_a_min_days=21, cond_a_scope="any",
                         cond_b_window=10, cond_b_min_ratio=0.90)
    assert latest["hit_A"] is False and latest["streak_latest"] == 0
    assert latest["streak_max"] == 25
    assert any_scope["hit_A"] is True


def test_trailing_streak_is_not_history_max():
    # 历史上曾连 25 天，之后断 1 天，最新只连了 13 天
    flags = [True] * 25 + [False] + [True] * 13
    record = evaluate(
        _flags_frame(flags),
        ma_window=5,
        cond_a_min_days=21,
        cond_a_scope="latest",
        cond_b_window=10,
        cond_b_min_ratio=0.90,
    )
    assert record["streak_max"] == 25
    assert record["streak_latest"] == 13
    assert record["hit_A"] is False
    assert record["ratio_10d"] == 1.0


def test_latest_streak_and_ratio_are_consistent():
    # 最新连续天数覆盖整个窗口时，占比必须 100%（防回归：二者曾互相矛盾）
    frame = _closes_frame([100.0 + i for i in range(60)])
    record = evaluate(
        frame,
        ma_window=5,
        cond_a_min_days=21,
        cond_a_scope="latest",
        cond_b_window=42,
        cond_b_min_ratio=0.90,
    )
    assert record["streak_latest"] >= 42
    assert record["ratio_42d"] == 1.0
    assert record["hit_A"] is True and record["hit_B"] is True


def test_hit_b_ratio_boundary():
    # 最近 10 天里 9 天站上 = 0.9
    flags = [False, False] + [True] * 9 + [False]
    frame = _flags_frame(flags, ma_window=5)
    at_90 = evaluate(frame, ma_window=5, cond_b_window=10, cond_b_min_ratio=0.90,
                     skip_ex_right=False)
    above_90 = evaluate(frame, ma_window=5, cond_b_window=10, cond_b_min_ratio=0.91,
                        skip_ex_right=False)
    assert at_90["ratio_10d"] == 0.9
    assert at_90["hit_B"] is True
    assert above_90["hit_B"] is False


def test_short_history_never_hits_b():
    frame = _rising_frame(days=10)
    record = evaluate(frame, ma_window=5, cond_a_min_days=21,
                      cond_b_window=42, cond_b_min_ratio=0.90)
    assert record["hit_B"] is False
    assert record["ratio_42d"] is None


def test_ex_right_in_window_is_skipped():
    frame = _rising_frame(days=40)
    frame.loc[frame.index[-5], "ex_right_flag"] = True
    assert evaluate(frame, ma_window=5, cond_a_min_days=21,
                    cond_b_window=10, skip_ex_right=True) is None
    assert evaluate(frame, ma_window=5, cond_a_min_days=21,
                    cond_b_window=10, skip_ex_right=False) is not None


def test_match_mode():
    hit_a = {"hit_A": True, "hit_B": False}
    hit_b = {"hit_A": False, "hit_B": True}
    both = {"hit_A": True, "hit_B": True}
    assert _matches(hit_a, "any") and _matches(hit_b, "any") and _matches(both, "any")
    assert _matches(hit_a, "A") and not _matches(hit_a, "all")
    assert _matches(hit_b, "B") and not _matches(hit_b, "A")
    assert _matches(both, "all")


def test_write_outputs_chinese_header(tmp_path):
    result = pd.DataFrame(
        [
            {
                "code": "sh600000",
                "date": "20241231",
                "close": 10.0,
                "ma20": 9.0,
                "dev_pct": 11.1,
                "streak_latest": 25,
                "streak_max": 25,
                "ratio_42d": 1.0,
                "hit_A": True,
                "hit_B": True,
            }
        ]
    )
    csv_path = tmp_path / "a.csv"
    xlsx_path = tmp_path / "a.xlsx"
    written = write_outputs(result, csv_path=str(csv_path), xlsx_path=str(xlsx_path))
    assert [p.name for p in written] == ["a.csv", "a.xlsx"]
    assert csv_path.exists() and xlsx_path.exists()
    head = pd.read_csv(csv_path, encoding="utf-8-sig")
    assert "股票代码" in head.columns
    assert head.loc[0, "股票代码"] == "sh600000"
