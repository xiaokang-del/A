"""指标注册表：参数提取层唯一的「字段说明书」。

所有列名、中文名、单位、分组、最小窗口都只在这里定义一次，
DataFrame 列、Excel 批注、文档、``list_features()`` 全部从这张表派生。

用法::

    from params.spec import DAILY_SPECS, INTRADAY_SPECS, describe

    for spec in DAILY_SPECS:
        print(spec.name, spec.cn, spec.unit)
"""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class FeatureSpec:
    """单个数据字段的完整说明。

    Attributes:
        name: DataFrame 列名（英文，代码里直接使用）。
        cn: 中文名（报表 / 文档展示）。
        unit: 单位，``元`` / ``股`` / ``%`` / ``倍`` / ``小数`` / ``0~1`` / ``—``。
        group: 分类，用于分组展示与文档生成。
        dtype: ``float`` / ``int`` / ``bool`` / ``str``。
        min_window: 计算该字段至少要多少根历史（0 表示当根即可）。
        note: 口径补充说明。
    """

    name: str
    cn: str
    unit: str
    group: str
    dtype: str = "float"
    min_window: int = 0
    note: str = ""


# ------------------------------------------------------------------ 原始日线
RAW_DAILY_SPECS: tuple[FeatureSpec, ...] = (
    FeatureSpec("date", "交易日", "—", "原始", "str", 1, "YYYYMMDD"),
    FeatureSpec("open", "开盘价", "元", "原始", "float", 1),
    FeatureSpec("high", "最高价", "元", "原始", "float", 1),
    FeatureSpec("low", "最低价", "元", "原始", "float", 1),
    FeatureSpec("close", "收盘价", "元", "原始", "float", 1),
    FeatureSpec("amount", "成交额", "元", "原始", "float", 1),
    FeatureSpec("volume", "成交量", "股", "原始", "int", 1, "不是手"),
)

# ------------------------------------------------------------------ 日线派生
DAILY_SPECS: tuple[FeatureSpec, ...] = (
    # 收益
    FeatureSpec("pct", "当日涨跌幅", "%", "收益", "float", 2, "close / 前收 - 1"),
    # 均线与均量
    FeatureSpec("ma5", "5日收盘均线", "元", "均线", "float", 5),
    FeatureSpec("ma10", "10日收盘均线", "元", "均线", "float", 10),
    FeatureSpec("ma20", "20日收盘均线（月线）", "元", "均线", "float", 20),
    FeatureSpec("ma60", "60日收盘均线（季线）", "元", "均线", "float", 60),
    FeatureSpec("vol_ma5", "5日均量", "股", "均线", "float", 5),
    FeatureSpec("vol_ma10", "10日均量", "股", "均线", "float", 10),
    FeatureSpec("vol_ma20", "20日均量", "股", "均线", "float", 20),
    FeatureSpec("vol_ma60", "60日均量", "股", "均线", "float", 60),
    FeatureSpec("amount_ma20", "20日平均成交额", "元", "均线", "float", 20),
    # 趋势与量能比率
    FeatureSpec("ma20_slope", "20日线斜率（5日变化率）", "小数", "量能", "float", 25, ">0 表示月线向上"),
    FeatureSpec("vol_ratio", "日线量比", "倍", "量能", "float", 20, "当日量 / 20日均量"),
    FeatureSpec("vol_ratio5", "短期均量放大比", "倍", "量能", "float", 20, "5日均量 / 20日均量"),
    # 通道与波动
    FeatureSpec("boll_mid", "布林中轨", "元", "通道", "float", 20),
    FeatureSpec("boll_up", "布林上轨", "元", "通道", "float", 20, "中轨 + 2σ"),
    FeatureSpec("boll_dn", "布林下轨", "元", "通道", "float", 20, "中轨 - 2σ"),
    FeatureSpec("atr14", "14日平均真实波幅", "元", "通道", "float", 15),
    # 动量
    FeatureSpec("dif", "MACD快线（DIF）", "元", "动量", "float", 26, "EMA12 - EMA26"),
    FeatureSpec("dea", "MACD慢线（DEA）", "元", "动量", "float", 34, "EMA(DIF, 9)"),
    FeatureSpec("macd", "MACD柱", "元", "动量", "float", 34, "(DIF - DEA) * 2"),
    FeatureSpec("k", "KDJ的K值", "0~100", "动量", "float", 9),
    FeatureSpec("d", "KDJ的D值", "0~100", "动量", "float", 9),
    FeatureSpec("j", "KDJ的J值", "—", "动量", "float", 9, "可大于 100 或小于 0"),
    FeatureSpec("rsi14", "14日相对强弱", "0~100", "动量", "float", 15),
    # 位置
    FeatureSpec("dist_high20", "距20日最高价", "小数", "位置", "float", 20),
    FeatureSpec("dist_low20", "距20日最低价", "小数", "位置", "float", 20),
    FeatureSpec("high60", "60日最高价", "元", "位置", "float", 60),
    FeatureSpec("dist_high60", "距60日最高价", "小数", "位置", "float", 60),
    FeatureSpec("ma20_bias", "20日乖离率", "小数", "位置", "float", 20),
    # 形态
    FeatureSpec("upper_shadow", "上影线占比", "0~1", "形态", "float", 1),
    FeatureSpec("lower_shadow", "下影线占比", "0~1", "形态", "float", 1),
    FeatureSpec("gap", "隔夜跳空幅度", "小数", "形态", "float", 2, "正=高开"),
    # 涨跌停
    FeatureSpec("limit_price_up", "涨停价", "元", "涨跌停", "float", 2),
    FeatureSpec("limit_price_down", "跌停价", "元", "涨跌停", "float", 2),
    FeatureSpec("is_limit_up", "是否涨停收盘", "—", "涨跌停", "bool", 2),
    FeatureSpec("is_limit_down", "是否跌停收盘", "—", "涨跌停", "bool", 2),
    FeatureSpec("limit_up_streak", "连续涨停天数", "天", "涨跌停", "int", 2, "含当日"),
    # 复权
    FeatureSpec("ex_right_flag", "疑似除权日", "—", "复权", "bool", 2, "跌幅 > 跌停 + 2%"),
    FeatureSpec("ex_right_blackout", "除权后黑名单", "—", "复权", "bool", 21),
)

# ------------------------------------------------------------------ 分钟派生
INTRADAY_SPECS: tuple[FeatureSpec, ...] = (
    # 分时快照
    FeatureSpec("intraday_price", "观察时点价", "元", "分时", "float", 1, "默认 14:50"),
    FeatureSpec("intraday_pct", "相对前收涨幅", "小数", "分时", "float", 1, "乘 100 才是 %"),
    FeatureSpec("vwap", "当日分时均价线", "元", "分时", "float", 1, "Σ成交额/Σ成交量，含竞价"),
    FeatureSpec("above_vwap_ratio", "均价线上方占比", "0~1", "分时", "float", 1, "从 09:30 起统计"),
    FeatureSpec("intraday_vol_ratio", "分时量比", "倍", "分时", "float", 1, "每分钟均量 / 前5日每分钟均量"),
    FeatureSpec("rel_strength", "相对大盘强度", "小数", "分时", "float", 1, "个股涨幅 - 指数涨幅"),
    FeatureSpec("bar_count", "已走bar数", "根", "分时", "int", 1),
    # 分时扩展
    FeatureSpec("vwap_dev", "现价对均价线偏离", "小数", "分时", "float", 1, "(price - vwap) / vwap"),
    FeatureSpec("intraday_amplitude", "日内振幅", "小数", "分时", "float", 1, "(最高 - 最低) / 前收"),
    FeatureSpec("high_time", "日内最高价时刻", "—", "分时", "str", 1, "HH:MM"),
    FeatureSpec("low_time", "日内最低价时刻", "—", "分时", "str", 1, "HH:MM"),
    FeatureSpec("gap_open", "开盘跳空", "小数", "分时", "float", 1, "首根 open / 前收 - 1"),
    FeatureSpec("auction_volume", "集合竞价成交量", "股", "分时", "float", 1, "09:15~09:30"),
    FeatureSpec("auction_pct", "集合竞价涨幅", "小数", "分时", "float", 1, "09:30 首根 open / 前收 - 1"),
    FeatureSpec("open30_vol_share", "开盘30分钟量占比", "0~1", "分时", "float", 1, "占观察时点前总量"),
    FeatureSpec("close30_vol_share", "尾盘30分钟量占比", "0~1", "分时", "float", 1, "占观察时点前总量"),
    FeatureSpec("am_pm_vol_ratio", "上下午量比", "倍", "分时", "float", 1, "上午量 / 下午量"),
    FeatureSpec("max_bar_volume", "单bar最大成交量", "股", "分时", "float", 1),
    FeatureSpec("avg_bar_amount", "单bar平均成交额", "元", "分时", "float", 1, "大单近似"),
    FeatureSpec("vol_hhi", "量能集中度（HHI）", "0~1", "分时", "float", 1, "Σ(占比²)，越大越集中"),
    FeatureSpec("up_down_vol_ratio", "买卖压力", "倍", "分时", "float", 1, "涨bar量 / 跌bar量"),
    FeatureSpec("intraday_rv", "日内已实现波动率", "小数", "分时", "float", 1, "bar 收益率标准差"),
    FeatureSpec("up_bar_streak_max", "最长连涨bar数", "根", "分时", "int", 1),
    FeatureSpec("limit_up_time", "首次触及涨停时刻", "—", "分时", "str", 1, "需传入涨停价"),
    FeatureSpec("seal_duration", "涨停封板bar数", "根", "分时", "int", 1, "需传入涨停价"),
    # 量能结构
    FeatureSpec("ladder_ok", "是否阶梯放大", "—", "量能结构", "bool", 8),
    FeatureSpec("ladder_up_ratio", "递增段占比", "0~1", "量能结构", "float", 8, "4段→3个相邻对"),
    FeatureSpec("ladder_max_share", "最大单段量占比", "0~1", "量能结构", "float", 8),
    FeatureSpec("ladder_min_step", "最小环比", "倍", "量能结构", "float", 8, "相邻段最小比值"),
    # 筹码
    FeatureSpec("overhead_ratio", "套牢盘占比", "0~1", "筹码", "float", 1, "60日窗口内现价上方量占比"),
)

# 非标量键：单独返回，不落进 DataFrame
LIST_KEYS: tuple[str, ...] = ("ladder_segment_volumes",)

ALL_SPECS: tuple[FeatureSpec, ...] = RAW_DAILY_SPECS + DAILY_SPECS + INTRADAY_SPECS
SPEC_BY_NAME: dict[str, FeatureSpec] = {spec.name: spec for spec in ALL_SPECS}

# 列名 -> 中文名；「code」不是 FeatureSpec，但它会出现在 extract_stock 的结果里
CN_NAMES: dict[str, str] = {spec.name: spec.cn for spec in ALL_SPECS}
CN_NAMES["code"] = "股票代码"


def cn_of(name: str) -> str:
    """取列的中文名；未注册的列原样返回。"""
    return CN_NAMES.get(name, name)


def column_label(name: str) -> str:
    """列名带上中文注释，如 ``close（收盘价）``；未注册的列原样返回。"""
    cn = CN_NAMES.get(name)
    return f"{name}（{cn}）" if cn and cn != name else name

_CN_COLUMNS = {
    "name": "字段名",
    "cn": "中文名",
    "unit": "单位",
    "group": "分类",
    "dtype": "类型",
    "min_window": "最小窗口",
    "note": "口径说明",
}


def get_spec(name: str) -> FeatureSpec:
    """按字段名取说明；不存在时抛 ``KeyError``。"""
    try:
        return SPEC_BY_NAME[name]
    except KeyError as exc:
        raise KeyError(f"未注册的字段：{name}") from exc


def spec_names(specs: tuple[FeatureSpec, ...] = ALL_SPECS) -> list[str]:
    """取出字段名列表（保持注册顺序）。"""
    return [spec.name for spec in specs]


def describe(specs: tuple[FeatureSpec, ...] = ALL_SPECS):
    """把注册表转成中文表头的 DataFrame，便于打印或写入文档。"""
    import pandas as pd

    frame = pd.DataFrame([asdict(spec) for spec in specs])
    return frame.rename(columns=_CN_COLUMNS)


def spec_frame(specs: tuple[FeatureSpec, ...]) -> list[dict]:
    """返回 ``list[dict]``，供不需要 pandas 的场景使用。"""
    return [asdict(spec) for spec in specs]
