"""参数提取层的行为测试：用合成 vipdoc 覆盖日线、分钟、缓存与拦截逻辑。

运行::

    python -m unittest tests.test_params -v
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from params import (  # noqa: E402
    CN_NAMES,
    annotate,
    cn_of,
    column_label,
    extract_daily,
    extract_many,
    extract_stock,
    feature_names,
    list_features,
    normalize_code,
)
from params.config import ENTRY_TIME  # noqa: E402
from params.intraday import time_to_minute  # noqa: E402
from params.loader import StockData  # noqa: E402
from params.spec import DAILY_SPECS, INTRADAY_SPECS, RAW_DAILY_SPECS  # noqa: E402

_DAY = np.dtype([
    ("date", "<u4"),
    ("open", "<u4"),
    ("high", "<u4"),
    ("low", "<u4"),
    ("close", "<u4"),
    ("amount", "<f4"),
    ("volume", "<u4"),
    ("reserved", "<u4"),
])
_MINUTE = np.dtype([
    ("date", "<u2"),
    ("time", "<u2"),
    ("open", "<f4"),
    ("high", "<f4"),
    ("low", "<f4"),
    ("close", "<f4"),
    ("amount", "<f4"),
    ("volume", "<u4"),
    ("reserved", "<u4"),
])
_SESSION_MINUTES = list(range(571, 691)) + list(range(781, 901))  # 240 根，09:31~15:00


def _trading_days(count: int = 60, start: date = date(2024, 1, 2)) -> list[date]:
    days: list[date] = []
    cursor = start
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def _write_day(path: Path, rows: list[tuple]) -> None:
    """把 ``(date, o, h, l, c, amount, volume)`` 写成 32 字节日线记录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.zeros(len(rows), dtype=_DAY)
    for index, (day, open_, high, low, close, amount, volume) in enumerate(rows):
        arr[index] = (
            int(day),
            int(round(open_ * 100)),
            int(round(high * 100)),
            int(round(low * 100)),
            int(round(close * 100)),
            float(amount),
            int(volume),
            0,
        )
    path.write_bytes(arr.tobytes())


def _encode_minute_date(day: date) -> int:
    return (day.year - 2004) * 2048 + day.month * 100 + day.day


def _write_minute(
    path: Path,
    days: list[date],
    bases: list[float],
    *,
    tail_multiplier: float = 1.0,
    volume: int = 1_000,
) -> None:
    """每个交易日写 240 根 1 分钟 bar，``bases`` 与 ``days`` 一一对应。

    ``tail_multiplier`` 只放大 14:50 之后的 bar，用来验证「不看未来」。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    cutoff = time_to_minute(ENTRY_TIME)
    records: list[tuple] = []
    for day, base in zip(days, bases):
        prices = [base + 0.001 * index + 0.002 * (1 if index % 2 else -1) for index in range(240)]
        for index, minute in enumerate(_SESSION_MINUTES):
            price = prices[index]
            open_ = prices[index - 1] if index else base
            if minute > cutoff:
                price *= tail_multiplier
                open_ *= tail_multiplier
            records.append((
                _encode_minute_date(day),
                minute,
                float(open_),
                float(max(open_, price) + 0.001),
                float(min(open_, price) - 0.001),
                float(price),
                float(price * volume),
                int(volume),
                0,
            ))
    arr = np.zeros(len(records), dtype=_MINUTE)
    for index, record in enumerate(records):
        arr[index] = record
    path.write_bytes(arr.tobytes())


class _VipdocFixture(unittest.TestCase):
    """准备一份 60 天日线 + 最后 2 天分钟线的临时 vipdoc。"""

    vipdoc: Path
    days: list[date]
    minute_days: list[date]

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.vipdoc = Path(cls._tmp.name)
        cls.days = _trading_days(60)
        cls.minute_days = cls.days[-2:]

        rows = []
        for index, day in enumerate(cls.days):
            close = 10.0 + 0.05 * index
            volume = 1_000_000 + 10_000 * index
            rows.append((
                day.strftime("%Y%m%d"),
                close - 0.02,
                close + 0.05,
                close - 0.05,
                close,
                close * volume,
                volume,
            ))
        cls.rows = rows
        _write_day(cls.vipdoc / "sh" / "lday" / "sh600000.day", rows)
        _write_day(cls.vipdoc / "sh" / "lday" / "sh600001.day", rows)
        _write_day(cls.vipdoc / "sh" / "lday" / "sh000001.day", rows)

        cls.stock_bases = [10.0 + 0.05 * cls.days.index(day) for day in cls.minute_days]
        cls.index_bases = [3000.0 + 0.5 * cls.days.index(day) for day in cls.minute_days]

        _write_minute(cls.vipdoc / "sh" / "minline" / "sh600000.lc1", cls.minute_days, cls.stock_bases)
        _write_minute(cls.vipdoc / "sh" / "minline" / "sh000001.lc1", cls.minute_days, cls.index_bases)
        # 600001 的 14:50 之后价格被放大 3 倍，用来验证「不看未来」
        _write_minute(
            cls.vipdoc / "sh" / "minline" / "sh600001.lc1",
            cls.minute_days,
            cls.stock_bases,
            tail_multiplier=3.0,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()


class TestSpec(unittest.TestCase):
    def test_register_counts(self) -> None:
        self.assertEqual(len(RAW_DAILY_SPECS), 7)
        self.assertEqual(len(DAILY_SPECS), 39)
        self.assertEqual(len(INTRADAY_SPECS), 30)

    def test_names_unique_and_complete(self) -> None:
        names = feature_names()
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(names), 76)

    def test_list_features_has_chinese_header(self) -> None:
        table = list_features()
        self.assertEqual(len(table), 76)
        self.assertIn("中文名", table.columns)
        self.assertEqual(table["字段名"].iloc[0], "date")
        self.assertEqual(table["字段名"].iloc[-1], "overhead_ratio")

    def test_list_features_filters(self) -> None:
        self.assertEqual(len(list_features(include_raw=False, include_intraday=False)), 39)
        self.assertEqual(len(list_features(include_daily=False, include_raw=False)), 30)

    def test_cn_names_cover_every_feature(self) -> None:
        for name in feature_names():
            self.assertIn(name, CN_NAMES)
        self.assertEqual(CN_NAMES["code"], "股票代码")
        self.assertEqual(cn_of("close"), "收盘价")
        self.assertEqual(cn_of("not_a_feature"), "not_a_feature")
        self.assertEqual(column_label("close"), "close（收盘价）")
        self.assertEqual(column_label("not_a_feature"), "not_a_feature")

    def test_annotate_adds_chinese_row(self) -> None:
        frame = pd.DataFrame({"date": ["20261215"], "close": [10.32], "custom": [1.0]})
        annotated = annotate(frame)
        self.assertEqual(len(annotated), len(frame) + 1)
        # 列名带中文注释，未注册的列保持原样
        self.assertEqual(
            list(annotated.columns), ["date（交易日）", "close（收盘价）", "custom"]
        )
        self.assertEqual(annotated.iloc[0, 0], "交易日")
        self.assertEqual(annotated.iloc[0, 1], "收盘价")
        self.assertEqual(annotated.iloc[0, 2], "custom")
        self.assertEqual(annotated.iloc[1, 1], 10.32)
        # 原表不受影响
        self.assertEqual(len(frame), 1)
        self.assertAlmostEqual(float(frame.iloc[0]["close"]), 10.32)

    def test_annotate_cn_columns_only(self) -> None:
        frame = pd.DataFrame({"close": [10.32]})
        annotated = annotate(frame, cn_row=False)
        self.assertEqual(len(annotated), 1)
        self.assertEqual(list(annotated.columns), ["close（收盘价）"])
        self.assertAlmostEqual(float(annotated.iloc[0, 0]), 10.32)

    def test_annotate_can_be_disabled(self) -> None:
        frame = pd.DataFrame({"close": [1.0]})
        self.assertIs(annotate(frame, cn_row=False, cn_columns=False), frame)

    def test_time_to_minute(self) -> None:
        self.assertEqual(time_to_minute("14:50"), 890)
        self.assertEqual(time_to_minute("09:30"), 570)
        with self.assertRaises(ValueError):
            time_to_minute("1450")


class TestLoader(_VipdocFixture):
    def test_normalize_code(self) -> None:
        cases = {
            "600000": "sh600000",
            "sh600000": "sh600000",
            "600000.SH": "sh600000",
            600000: "sh600000",
            "000001": "sz000001",
            "300750": "sz300750",
            "688981": "sh688981",
            "430047": "bj430047",
            "920001": "bj920001",
        }
        for raw, expected in cases.items():
            self.assertEqual(normalize_code(raw), expected)

    def test_normalize_code_rejects_garbage(self) -> None:
        with self.assertRaises(ValueError):
            normalize_code("abc")

    def test_missing_day_file(self) -> None:
        with self.assertRaises(FileNotFoundError):
            StockData.load("000002", self.vipdoc)

    def test_day_cache_and_missing_date(self) -> None:
        data = StockData.load("600000", self.vipdoc)
        first = data.day(self.minute_days[0])
        second = data.day(self.minute_days[0])
        self.assertIs(first, second)
        self.assertEqual(len(first), 240)
        self.assertTrue(data.day("19990101").empty)

    def test_coverage(self) -> None:
        data = StockData.load("600000", self.vipdoc)
        coverage = data.coverage("1min")
        self.assertIsNotNone(coverage)
        first_day, last_day, records = coverage
        self.assertEqual(first_day, self.minute_days[0].strftime("%Y%m%d"))
        self.assertEqual(last_day, self.minute_days[-1].strftime("%Y%m%d"))
        self.assertEqual(records, 240 * len(self.minute_days))


class TestDaily(_VipdocFixture):
    def test_columns(self) -> None:
        frame = extract_daily("600000", self.vipdoc)
        self.assertEqual(len(frame), len(self.days))
        self.assertEqual(len(frame.columns), 7 + 39)
        for spec in DAILY_SPECS:
            self.assertIn(spec.name, frame.columns)

    def test_without_raw(self) -> None:
        frame = extract_daily("600000", self.vipdoc, include_raw=False)
        self.assertNotIn("close", frame.columns)
        self.assertIn("date", frame.columns)
        self.assertEqual(len(frame.columns), 1 + 39)

    def test_pct(self) -> None:
        frame = extract_daily("600000", self.vipdoc)
        self.assertTrue(np.isnan(frame["pct"].iloc[0]))
        close = frame["close"].to_numpy()
        expected = (close[1] / close[0] - 1.0) * 100.0
        self.assertAlmostEqual(frame["pct"].iloc[1], expected, places=8)

    def test_warmup_keeps_nan(self) -> None:
        frame = extract_daily("600000", self.vipdoc)
        self.assertTrue(np.isnan(frame["ma60"].iloc[58]))
        self.assertFalse(np.isnan(frame["ma60"].iloc[59]))
        self.assertTrue(np.isnan(frame["high60"].iloc[58]))
        self.assertFalse(np.isnan(frame["high60"].iloc[59]))

    def test_limit_and_ex_right_flags(self) -> None:
        frame = extract_daily("600000", self.vipdoc)
        self.assertFalse(frame["is_limit_up"].any())
        self.assertFalse(frame["is_limit_down"].any())
        self.assertFalse(frame["ex_right_flag"].any())
        self.assertFalse(frame["ex_right_blackout"].any())

    def test_slice_keeps_indicator_history(self) -> None:
        start = self.days[25].strftime("%Y%m%d")
        end = self.days[34].strftime("%Y%m%d")
        frame = extract_daily("600000", self.vipdoc, start=start, end=end)
        self.assertEqual(len(frame), 10)
        self.assertEqual(frame["date"].iloc[0], start)
        self.assertEqual(frame["date"].iloc[-1], end)
        self.assertFalse(np.isnan(frame["ma20"].iloc[0]))


class TestIntraday(_VipdocFixture):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.frame = extract_stock("600000", cls.vipdoc)
        cls.data = StockData.load("600000", cls.vipdoc)
        cls.filled = cls.frame[cls.frame["bar_count"].notna()].reset_index(drop=True)

    def test_columns(self) -> None:
        self.assertEqual(len(self.frame.columns), 7 + 1 + 39 + 30)
        for spec in INTRADAY_SPECS:
            self.assertIn(spec.name, self.frame.columns)

    def test_only_minute_days_filled(self) -> None:
        self.assertEqual(len(self.filled), len(self.minute_days))
        self.assertEqual(
            set(self.filled["date"]),
            {day.strftime("%Y%m%d") for day in self.minute_days},
        )
        self.assertEqual(int(self.filled["bar_count"].iloc[0]), 230)

    def test_daily_columns_not_polluted(self) -> None:
        daily = extract_daily("600000", self.vipdoc)
        np.testing.assert_allclose(
            self.frame["close"].to_numpy(), daily["close"].to_numpy()
        )

    def test_price_and_vwap(self) -> None:
        cutoff = time_to_minute(ENTRY_TIME)
        for _, row in self.filled.iterrows():
            bars = self.data.day(row["date"])
            use = bars[bars["minute"] <= cutoff]
            self.assertAlmostEqual(
                float(row["intraday_price"]), float(use["close"].iloc[-1]), delta=1e-6
            )
            expected = float(use["amount"].sum() / use["volume"].sum())
            self.assertAlmostEqual(float(row["vwap"]), expected, delta=abs(expected) * 1e-4)

    def test_pct_uses_previous_close(self) -> None:
        for _, row in self.filled.iterrows():
            position = self.days.index(datetime.strptime(row["date"], "%Y%m%d").date())
            prev_close = 10.0 + 0.05 * (position - 1)
            self.assertAlmostEqual(
                float(row["intraday_pct"]), float(row["intraday_price"]) / prev_close - 1.0, places=6
            )

    def test_no_lookahead(self) -> None:
        tampered = extract_stock("600001", self.vipdoc)
        other = tampered[tampered["bar_count"].notna()].reset_index(drop=True)
        self.assertEqual(len(other), len(self.filled))
        for name in ("intraday_price", "vwap", "intraday_pct", "intraday_amplitude", "intraday_vol_ratio"):
            np.testing.assert_allclose(
                other[name].to_numpy(dtype=float),
                self.filled[name].to_numpy(dtype=float),
                err_msg=name,
            )

    def test_vol_ratio_positive(self) -> None:
        self.assertTrue(self.filled["intraday_vol_ratio"].notna().all())
        self.assertTrue((self.filled["intraday_vol_ratio"] > 0).all())

    def test_ratio_columns_in_range(self) -> None:
        for name in ("open30_vol_share", "close30_vol_share", "above_vwap_ratio", "vol_hhi"):
            self.assertTrue(self.filled[name].between(0.0, 1.0).all(), name)
        self.assertTrue(self.filled["overhead_ratio"].between(0.0, 1.0).all())
        self.assertTrue((self.filled["overhead_ratio"] < 0.2).all())

    def test_auction_and_session(self) -> None:
        self.assertTrue((self.filled["auction_volume"] == 0.0).all())
        self.assertTrue(self.filled["auction_pct"].notna().all())
        self.assertTrue(self.filled["am_pm_vol_ratio"].notna().all())
        self.assertEqual(self.filled["high_time"].iloc[0], "14:50")
        self.assertEqual(self.filled["low_time"].iloc[0], "09:31")

    def test_ladder(self) -> None:
        share = float(self.filled["ladder_max_share"].iloc[0])
        self.assertTrue(0.24 < share < 0.26)
        self.assertAlmostEqual(float(self.filled["ladder_min_step"].iloc[0]), 1.0, places=6)
        self.assertFalse(bool(self.filled["ladder_ok"].iloc[0]))

    def test_limit_columns_when_not_touched(self) -> None:
        self.assertTrue(self.filled["limit_up_time"].isna().all())
        self.assertTrue((self.filled["seal_duration"] == 0).all())

    def test_early_entry_time_still_filled(self) -> None:
        """早盘观察时点（10:00，仅 30 根 bar）也要能算出分时特征。"""
        early = extract_stock("600000", self.vipdoc, entry_time="10:00")
        rows = early[early["bar_count"].notna()].reset_index(drop=True)
        self.assertEqual(len(rows), len(self.minute_days))
        self.assertTrue((rows["bar_count"] == 30).all())
        self.assertTrue(rows["intraday_price"].notna().all())
        self.assertTrue(rows["vwap"].notna().all())
        # 10:00 的价格与 14:50 的价格不同（观察时点确实生效）
        self.assertFalse(
            np.allclose(
                rows["intraday_price"].to_numpy(dtype=float),
                self.filled["intraday_price"].to_numpy(dtype=float),
            )
        )

    def test_before_open_returns_empty(self) -> None:
        """开盘前不存在可用的连续竞价 bar，全部字段为 NaN。"""
        pre = extract_stock("600000", self.vipdoc, entry_time="09:30")
        self.assertTrue(pre["bar_count"].isna().all())
        self.assertTrue(pre["intraday_price"].isna().all())


class TestBatch(_VipdocFixture):
    def test_skip_missing_code(self) -> None:
        frame = extract_many(
            ["600000", "000002", "600001"], self.vipdoc, include_intraday=False
        )
        self.assertEqual(len(frame), 2 * len(self.days))
        self.assertEqual(set(frame["code"]), {"sh600000", "sh600001"})

    def test_raise_on_missing(self) -> None:
        with self.assertRaises(FileNotFoundError):
            extract_many(["000002"], self.vipdoc, on_error="raise")

    def test_empty_codes(self) -> None:
        self.assertTrue(extract_many([], self.vipdoc).empty)


if __name__ == "__main__":
    unittest.main()
