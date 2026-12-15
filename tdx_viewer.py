r"""通达信本地行情可视化工具（单文件）。

目录树按 vipdoc 的真实结构组织，并把「大盘（指数）」和「个股」分开：

    vipdoc
    ├── 沪市(sh)
    │   ├── 日线 · 个股   (2319 个)
    │   ├── 日线 · 大盘   (66 个)      ← 上证指数、沪深300 等
    │   └── 1分钟线 · 个股 / 大盘
    ├── 深市(sz)
    └── 北交所(bj)

- 点击「深市 / 日线 · 个股」这类**目录节点** = 把该目录下所有个股作为数据集打开，
  自动显示第一条，可用「上一条 / 下一条 / 自动播放」逐条浏览。
- 点击**文件名** = 直接打开该文件。
- 搜索框输入代码片段 + 回车 = 在当前数据集内跳转到第一条匹配。
- 快捷键：Ctrl+← / Ctrl+→ 上一条 / 下一条，Ctrl+空格 播放/暂停。

勾选 **「对比大盘」** 后，图表会多出一条面板，把个股与所选指数在同一时间轴上
归一化为「区间累计涨跌 %」做比较，并用红/绿填充标出跑赢、跑输区间；
左下角信息栏同时给出该区间的**超额收益**。

右侧四联图（对比模式下为五联）：K线(MA/BOLL) / 个股vs大盘 / 成交量 / MACD / KDJ，
底部为逐行原始数据表（全部行），鼠标悬停任意一根 K 线可看到该根的全部字段。

用法::

    python tdx_viewer.py
    python tdx_viewer.py --vipdoc D:\new_tdx64\vipdoc
    python tdx_viewer.py --symbol sh000001 --screenshot shot.png

依赖：PyQt5 + matplotlib + pandas + numpy
"""
from __future__ import annotations

import argparse
import re
import struct
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import matplotlib

matplotlib.use("Qt5Agg")
matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial Unicode MS"]
matplotlib.rcParams["axes.unicode_minus"] = False

from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qt5agg import NavigationToolbar2QT as NavigationToolbar
from matplotlib.collections import PolyCollection
from matplotlib.figure import Figure

from PyQt5.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QKeySequence
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QPushButton, QShortcut, QSplitter, QTableView,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

# ==================================================================
# 一、通达信二进制解析
# ==================================================================
DEFAULT_VIPDOC = r"D:\new_tdx64\vipdoc"

_DAY = struct.Struct("<IIIIIfII")    # 日线：date, O, H, L, C, amount, volume, reserved
_MIN = struct.Struct("<HHfffffII")   # 分钟：date, time, O, H, L, C, amount, volume, reserved

MARKETS = (("sh", "沪市"), ("sz", "深市"), ("bj", "北交所"))
DATASETS = (("lday", ".day", "日线"), ("fzline", ".lc5", "5分钟线"), ("minline", ".lc1", "1分钟线"))


def _decode_min_date(raw: int) -> str:
    """分钟线压缩日期 -> YYYYMMDD：``(year-2004)*2048 + month*100 + day``。"""
    year = raw // 2048 + 2004
    rem = raw % 2048
    return f"{year:04d}{rem // 100:02d}{rem % 100:02d}"


def read_day_file(path: str | Path) -> pd.DataFrame:
    """解析日线 .day：每条 32 字节，价格存「分」，需 /100。"""
    raw = Path(path).read_bytes()
    n = len(raw) // _DAY.size
    rows = [
        (str(d), o / 100, h / 100, l / 100, c / 100, amt, vol)
        for d, o, h, l, c, amt, vol, _ in (_DAY.unpack_from(raw, i * _DAY.size) for i in range(n))
    ]
    return pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "amount", "volume"])


def read_minute_file(path: str | Path) -> pd.DataFrame:
    """解析 1/5 分钟线 .lc1/.lc5：价格本身是 float32，无需缩放。"""
    raw = Path(path).read_bytes()
    n = len(raw) // _MIN.size
    rows = []
    for i in range(n):
        d, t, o, h, l, c, amt, vol, _ = _MIN.unpack_from(raw, i * _MIN.size)
        rows.append((_decode_min_date(d), f"{t // 60:02d}:{t % 60:02d}", o, h, l, c, amt, vol))
    return pd.DataFrame(rows, columns=["date", "time", "open", "high", "low", "close", "amount", "volume"])


def read_any_file(path: str | Path) -> pd.DataFrame:
    """按扩展名选择解析器，并按日期（分钟线再加时间）排序。"""
    p = Path(path)
    df = read_day_file(p) if p.suffix.lower() == ".day" else read_minute_file(p)
    return df.sort_values([c for c in ("date", "time") if c in df.columns]).reset_index(drop=True)


def infer_path(vipdoc: str | Path, symbol: str) -> Path:
    """把 ``600519`` / ``sh600519`` / ``000001.SZ`` 解析成真实文件路径。"""
    s = str(symbol).strip().lower()
    if s[:2] in ("sh", "sz", "bj") and s[2:].isdigit():
        market, code = s[:2], s[2:]
    else:
        code = re.sub(r"\D", "", s)
        if code.startswith(("6", "9", "5")):
            market = "sh"
        elif code.startswith(("4", "8")) or code.startswith("92"):
            market = "bj"
        else:
            market = "sz"
    return Path(vipdoc) / market / "lday" / f"{market}{code}.day"


# ==================================================================
# 二、技术指标（对齐通达信口径）
# ==================================================================
def tdx_ema(s: pd.Series, n: int) -> pd.Series:
    """通达信 EMA：从第一根递推，等价 ewm(span=n, adjust=False)。"""
    return s.ewm(span=n, adjust=False).mean()


def tdx_sma(s: pd.Series, n: int, m: int = 1) -> pd.Series:
    """通达信 SMA(X,N,M)：(M*X + (N-M)*prev)/N。"""
    return s.ewm(alpha=m / n, adjust=False).mean()


def attach_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """追加 MA / BOLL / MACD / KDJ / RSI / 涨跌幅列。"""
    out = df.copy()
    close, high, low = out["close"], out["high"], out["low"]
    out["pct"] = close.pct_change().fillna(0.0) * 100

    for n in (5, 10, 20, 60):
        out[f"ma{n}"] = close.rolling(n, min_periods=1).mean()
        out[f"vol_ma{n}"] = out["volume"].rolling(n, min_periods=1).mean()

    out["mid"] = close.rolling(20, min_periods=1).mean()
    std = close.rolling(20, min_periods=1).std(ddof=0)
    out["upper"], out["lower"] = out["mid"] + 2 * std, out["mid"] - 2 * std

    dif = tdx_ema(close, 12) - tdx_ema(close, 26)
    dea = tdx_ema(dif, 9)
    out["dif"], out["dea"], out["macd"] = dif, dea, (dif - dea) * 2

    llv = low.rolling(9, min_periods=1).min()
    hhv = high.rolling(9, min_periods=1).max()
    rsv = ((close - llv) / (hhv - llv).replace(0, np.nan) * 100).fillna(0.0)
    k = tdx_sma(rsv, 3, 1)
    d = tdx_sma(k, 3, 1)
    out["k"], out["d"], out["j"] = k, d, 3 * k - 2 * d

    diff = close.diff()
    up = tdx_sma(diff.clip(lower=0).fillna(0.0), 14, 1)
    total = tdx_sma(diff.abs().fillna(0.0), 14, 1)
    out["rsi14"] = (up / total.replace(0, np.nan) * 100).fillna(50.0)
    return out


# ==================================================================
# 三、数据表模型（只渲染可见行，切换股票时毫秒级）
# ==================================================================
class BarModel(QAbstractTableModel):
    """以 DataFrame 为后端，供 QTableView 使用。"""

    HEADERS = ["日期", "开", "高", "低", "收", "涨跌%", "量(万股)", "额(亿)",
               "MA5", "MA20", "DIF", "DEA", "MACD", "K", "D", "J"]
    KEYS = ["date", "open", "high", "low", "close", "pct", "volume", "amount",
            "ma5", "ma20", "dif", "dea", "macd", "k", "d", "j"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._df = pd.DataFrame(columns=self.KEYS)
        self._headers = list(self.HEADERS)      # 第 6 列会按标的是个股/指数变化

    def set_volume_unit(self, unit: str):
        """个股成交量按「股」存，指数按「手」存，表头随标的切换。"""
        text = f"量(万{unit})"
        if self._headers[6] != text:
            self._headers[6] = text
            self.headerDataChanged.emit(Qt.Horizontal, 6, 6)

    def set_df(self, df: pd.DataFrame):
        self.beginResetModel()
        # 表格默认「最新在前」，与图表的从左到右时间顺序互为镜像
        self._df = df.iloc[::-1].reset_index(drop=True)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._df)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.KEYS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self._headers[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self._df.iloc[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            return self._format(row, col)
        if role == Qt.ForegroundRole and col == 5:
            return QColor("#ef5350") if row["pct"] >= 0 else QColor("#26a69a")
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def _format(self, row, col: int) -> str:
        if col == 0:
            t = row.get("time") if hasattr(row, "get") else None
            return f"{row['date']} {t}" if isinstance(t, str) and t else str(row["date"])
        key = self.KEYS[col]
        v = row[key]
        if col == 1 or col in (2, 3, 4):
            return f"{v:.2f}"
        if col == 5:
            return f"{v:+.2f}"
        if col == 6:
            return f"{v / 1e4:.1f}"
        if col == 7:
            return f"{v / 1e8:.2f}"
        if col in (8, 9):
            return f"{v:.2f}"
        if col in (10, 11, 12):
            return f"{v:+.3f}"
        return f"{v:.2f}"

    def sort(self, column: int, order=Qt.AscendingOrder):
        key = self.KEYS[column]
        self.layoutAboutToBeChanged.emit()
        self._df = self._df.sort_values(key, ascending=(order == Qt.AscendingOrder)).reset_index(drop=True)
        self.layoutChanged.emit()


# ==================================================================
# 四、图表控件
# ==================================================================
BG = "#12141a"
FG = "#c9ced6"
GRID = "#262b36"
UP = "#ef5350"      # 阳线红
DOWN = "#26a69a"    # 阴线绿
CROSS = "#8a93a5"
MA_COLORS = {"ma5": "#f5c542", "ma10": "#e87ba7", "ma20": "#7c9cff", "ma60": "#b58cff"}


class ChartCanvas(FigureCanvas):
    """四联图：K线 / 成交量 / MACD / KDJ，共用 X 轴。"""

    def __init__(self, parent=None):
        self.fig = Figure(figsize=(10, 7), dpi=100)
        super().__init__(self.fig)
        self.setParent(parent)
        self._df: pd.DataFrame | None = None
        self._bg = None
        self.on_hover = None
        self._has_cmp = False
        self._build_layout(False)
        self._init_cross()
        self.mpl_connect("motion_notify_event", self._on_move)
        self.mpl_connect("figure_leave_event", self._on_leave)
        self.mpl_connect("draw_event", self._on_draw)

    def _build_layout(self, with_cmp: bool):
        """重建坐标系：对比模式多出一条「个股 vs 大盘」面板。"""
        self.fig.clear()
        self.fig.patch.set_facecolor(BG)
        ratios = [3.0, 1.3, 1.0, 1.2, 1.2] if with_cmp else [3.4, 1.0, 1.2, 1.2]
        gs = self.fig.add_gridspec(
            len(ratios), 1, height_ratios=ratios, hspace=0.08,
            left=0.055, right=0.99, top=0.975, bottom=0.075,
        )
        idx = 0
        self.ax_price = self.fig.add_subplot(gs[idx]); idx += 1
        if with_cmp:
            self.ax_cmp = self.fig.add_subplot(gs[idx], sharex=self.ax_price); idx += 1
        else:
            self.ax_cmp = None
        self.ax_vol = self.fig.add_subplot(gs[idx], sharex=self.ax_price); idx += 1
        self.ax_macd = self.fig.add_subplot(gs[idx], sharex=self.ax_price); idx += 1
        self.ax_kdj = self.fig.add_subplot(gs[idx], sharex=self.ax_price)
        self.axes_all = [a for a in (self.ax_price, self.ax_cmp,
                                     self.ax_vol, self.ax_macd, self.ax_kdj) if a is not None]
        for ax in self.axes_all:
            self._style(ax)
        for ax in self.axes_all[:-1]:
            ax.tick_params(labelbottom=False)
        self._has_cmp = with_cmp
        self._bg = None

    @staticmethod
    def _style(ax):
        ax.set_facecolor(BG)
        ax.tick_params(colors=FG, labelsize=8, length=2)
        for sp in ax.spines.values():
            sp.set_color(GRID)
        ax.grid(True, color=GRID, lw=0.5, alpha=0.35)

    def _init_cross(self):
        self._vlines = [ax.axvline(0, color=CROSS, lw=0.7, ls="--", visible=False, zorder=10)
                        for ax in self.axes_all]
        self._hline = self.ax_price.axhline(0, color=CROSS, lw=0.7, ls="--",
                                            visible=False, zorder=10)

    def plot(self, df: pd.DataFrame, title: str, cmp: dict | None = None,
             vol_unit: str = "股"):
        with_cmp = cmp is not None
        if with_cmp != self._has_cmp:
            self._build_layout(with_cmp)
            self._init_cross()
        self._df = df.reset_index(drop=True)
        d = self._df
        n = len(d)
        x = np.arange(n)
        up = d["close"].to_numpy() >= d["open"].to_numpy()
        colors = np.where(up, UP, DOWN)

        # ---- 价格 ----
        ax = self.ax_price
        ax.clear()
        self._style(ax)
        ax.vlines(x, d["low"], d["high"], color=colors, lw=0.7, zorder=2)
        # 实体用单个 PolyCollection 绘制，比逐根 ax.bar 快一个数量级
        body_verts = [
            [(xi - 0.36, o), (xi + 0.36, o), (xi + 0.36, c), (xi - 0.36, c)]
            for xi, o, c in zip(x, d["open"].to_numpy(), d["close"].to_numpy())
        ]
        ax.add_collection(PolyCollection(body_verts, facecolors=colors, edgecolors=colors,
                                         linewidths=0.4, zorder=3))
        for col, color in MA_COLORS.items():
            ax.plot(x, d[col], color=color, lw=0.9, label=col.upper(), zorder=4)
        ax.fill_between(x, d["lower"], d["upper"], color="#4a5568", alpha=0.12,
                        label="BOLL", zorder=1)
        lo = float(min(d["low"].min(), d["lower"].min()))
        hi = float(max(d["high"].max(), d["upper"].max()))
        pad = (hi - lo) * 0.06 or 1.0
        ax.set_ylim(lo - pad, hi + pad)
        ax.set_xlim(-1, n)
        ax.set_title(title, color=FG, fontsize=11, loc="left")
        ax.legend(loc="upper left", frameon=False, fontsize=7,
                  labelcolor=FG, ncol=5, handlelength=1.2)

        # ---- 成交量 ----
        ax = self.ax_vol
        ax.clear()
        self._style(ax)
        vol = d["volume"].to_numpy() / 1e4
        vol_verts = [
            [(xi - 0.36, 0.0), (xi + 0.36, 0.0), (xi + 0.36, vv), (xi - 0.36, vv)]
            for xi, vv in zip(x, vol)
        ]
        ax.add_collection(PolyCollection(vol_verts, facecolors=colors, edgecolors=colors,
                                         linewidths=0, alpha=0.75))
        ax.plot(x, d["vol_ma20"] / 1e4, color="#f5c542", lw=0.8)
        ax.set_ylim(0, float(max(vol.max(), (d["vol_ma20"] / 1e4).max())) * 1.12)
        ax.set_ylabel(f"量(万{vol_unit})", color=FG, fontsize=8)

        # ---- MACD ----
        ax = self.ax_macd
        ax.clear()
        self._style(ax)
        macd_v = d["macd"].to_numpy()
        macd_verts = [
            [(xi - 0.36, 0.0), (xi + 0.36, 0.0), (xi + 0.36, mv), (xi - 0.36, mv)]
            for xi, mv in zip(x, macd_v)
        ]
        ax.add_collection(PolyCollection(macd_verts,
                                         facecolors=np.where(macd_v >= 0, UP, DOWN),
                                         edgecolors=np.where(macd_v >= 0, UP, DOWN),
                                         linewidths=0, alpha=0.85))
        ax.plot(x, d["dif"], color="#f5c542", lw=0.9, label="DIF")
        ax.plot(x, d["dea"], color="#4fc3f7", lw=0.9, label="DEA")
        ax.axhline(0, color=GRID, lw=0.6)
        m_lo = float(min(macd_v.min(), d["dif"].min(), d["dea"].min()))
        m_hi = float(max(macd_v.max(), d["dif"].max(), d["dea"].max()))
        m_pad = (m_hi - m_lo) * 0.1 or 1.0
        ax.set_ylim(m_lo - m_pad, m_hi + m_pad)
        ax.legend(loc="upper left", frameon=False, fontsize=7, labelcolor=FG, ncol=2)

        # ---- KDJ ----
        ax = self.ax_kdj
        ax.clear()
        self._style(ax)
        ax.plot(x, d["k"], color="#f5c542", lw=0.9, label="K")
        ax.plot(x, d["d"], color="#4fc3f7", lw=0.9, label="D")
        ax.plot(x, d["j"], color="#e87ba7", lw=0.9, label="J")
        ax.axhline(80, color=GRID, lw=0.6, ls="--")
        ax.axhline(20, color=GRID, lw=0.6, ls="--")
        ax.set_ylim(min(-20, float(d["j"].min())), max(120, float(d["j"].max())))
        ax.set_ylabel("KDJ", color=FG, fontsize=8)
        ax.legend(loc="upper left", frameon=False, fontsize=7, labelcolor=FG, ncol=3)

        # ---- 个股 vs 大盘（归一化累计涨跌）----
        if with_cmp:
            ax = self.ax_cmp
            ax.clear()
            self._style(ax)
            s_arr = np.asarray(cmp["stock"], dtype=float)
            i_arr = np.asarray(cmp["index"], dtype=float)
            ax.axhline(0, color=GRID, lw=0.6)
            ax.fill_between(x, s_arr, i_arr, where=(s_arr >= i_arr),
                            color=UP, alpha=0.16, interpolate=True)
            ax.fill_between(x, s_arr, i_arr, where=(s_arr < i_arr),
                            color=DOWN, alpha=0.16, interpolate=True)
            ax.plot(x, s_arr, color=UP, lw=1.1, label=cmp["stock_name"])
            ax.plot(x, i_arr, color="#f5c542", lw=1.1, label=cmp["index_name"])
            vals = np.concatenate([s_arr[~np.isnan(s_arr)], i_arr[~np.isnan(i_arr)]])
            lo, hi = float(np.min(vals)), float(np.max(vals))
            pad = (hi - lo) * 0.12 or 1.0
            ax.set_ylim(lo - pad, hi + pad)
            ax.set_ylabel("累计%", color=FG, fontsize=8)
            ax.legend(loc="upper left", frameon=False, fontsize=7, labelcolor=FG, ncol=2)

        # ---- X 轴刻度 ----
        step = max(1, n // 9)
        ticks = list(range(0, n, step))
        ax.set_xticks(ticks)
        ax.set_xticklabels([self._tick_label(d, i) for i in ticks], fontsize=7)
        ax.tick_params(colors=FG)

        for line in self._vlines:
            line.set_visible(False)
        self._hline.set_visible(False)
        self.draw_idle()

    @staticmethod
    def _tick_label(d: pd.DataFrame, i: int) -> str:
        date = str(d["date"].iloc[i])
        if "time" in d.columns:
            return f"{date[4:6]}/{date[6:8]} {d['time'].iloc[i]}"
        return f"{date[2:4]}/{date[4:6]}"

    # ---------------- 十字光标（blit 局部重绘） ----------------
    def _on_draw(self, _evt):
        if self._df is not None:
            self._bg = [self.copy_from_bbox(ax.bbox) for ax in self.axes_all]

    def _on_leave(self, _evt):
        if self._bg is None:
            return
        for line in self._vlines:
            line.set_visible(False)
        self._hline.set_visible(False)
        self.draw()

    def _on_move(self, event):
        if self._df is None or self._bg is None:
            return
        if event.inaxes not in self.axes_all or event.xdata is None:
            return
        idx = int(round(event.xdata))
        if not 0 <= idx < len(self._df):
            return
        row = self._df.iloc[idx]

        for i, ax in enumerate(self.axes_all):
            self.restore_region(self._bg[i])
        for ax, line in zip(self.axes_all, self._vlines):
            line.set_xdata([idx, idx])
            line.set_visible(True)
            ax.draw_artist(line)
        self._hline.set_ydata([row["close"], row["close"]])
        self._hline.set_visible(True)
        self.ax_price.draw_artist(self._hline)
        for ax in self.axes_all:
            self.blit(ax.bbox)

        if callable(self.on_hover):
            self.on_hover(idx, row)


# ==================================================================
# 五、主窗口
# ==================================================================
ROLE_KIND = Qt.UserRole
ROLE_PATH = Qt.UserRole + 1
ROLE_EXT = Qt.UserRole + 2
ROLE_COUNT = Qt.UserRole + 3
ROLE_FILTER = Qt.UserRole + 4      # "stock" / "index"
MAX_LEAVES = 1000

# 对比用的大盘指数（代码带市场前缀，避免 sh000001 / sz000001 混淆）
INDEX_CHOICES = (
    ("上证指数", "sh000001"),
    ("沪深300", "sh000300"),
    ("上证50", "sh000016"),
    ("中证500", "sh000905"),
    ("中证1000", "sh000852"),
    ("科创50", "sh000688"),
    ("深证成指", "sz399001"),
    ("创业板指", "sz399006"),
)


def is_index_stem(stem: str) -> bool:
    """文件主干名是否为指数：沪市 000xxx、深市 399xxx。"""
    market, code = stem[:2], stem[2:]
    return (market == "sh" and code.startswith("000")) or (market == "sz" and code.startswith("399"))


def is_stock_stem(stem: str) -> bool:
    """文件主干名是否为 A 股个股（排除指数、基金、B 股）。"""
    market, code = stem[:2], stem[2:]
    if is_index_stem(stem):
        return False
    prefixes = {"sh": ("60", "68"), "sz": ("00", "30"), "bj": ("43", "83", "87", "92")}
    return code.startswith(prefixes.get(market, ()))


class MainWindow(QMainWindow):
    def __init__(self, vipdoc: str = ""):
        super().__init__()
        self.setWindowTitle("通达信本地行情可视化")
        self.resize(1560, 980)
        self._apply_style()
        self.vipdoc = Path(vipdoc or DEFAULT_VIPDOC)

        self._files: list[Path] = []
        self._index: int = -1
        self._df: pd.DataFrame | None = None
        self._title = ""
        self._dataset_name = ""
        self._cur_path: Path | None = None
        self._last_cmp: dict | None = None
        self._vol_unit = "股"

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.next_record)

        self._build_ui()
        self._build_tree()
        self._startup()

    # ---------------- 样式 ----------------
    def _apply_style(self):
        self.setStyleSheet(
            f"""
            QMainWindow, QWidget {{ background:{BG}; color:{FG}; }}
            QLineEdit, QDoubleSpinBox, QComboBox {{
                background:#1b1f27; border:1px solid #2a2f3a; border-radius:4px;
                padding:3px 6px; color:{FG}; selection-background-color:#3a4a63;
            }}
            QComboBox QAbstractItemView {{
                background:#1b1f27; color:{FG}; selection-background-color:#2b3547;
            }}
            QTreeWidget {{
                background:#171a21; border:1px solid #232833; color:{FG}; outline:none;
            }}
            QTreeWidget::item {{ padding:3px 4px; }}
            QTreeWidget::item:selected {{ background:#2b3547; color:#ffffff; }}
            QTreeWidget::item:hover {{ background:#20242d; }}
            QPushButton {{
                background:#222733; border:1px solid #2f3542; border-radius:4px;
                padding:5px 10px; color:{FG};
            }}
            QPushButton:hover {{ background:#2b3240; }}
            QPushButton:pressed {{ background:#1a1e26; }}
            QPushButton:checked {{ background:#31405a; border-color:#48608a; }}
            QSplitter::handle {{ background:#222733; }}
            QHeaderView::section {{
                background:#222733; color:{FG}; border:none; padding:3px;
            }}
            QTableView {{
                background:#171a21; alternate-background-color:#1d2129;
                gridline-color:{GRID}; color:{FG};
            }}
            QScrollBar:vertical {{ background:#171a21; width:10px; margin:0; }}
            QScrollBar::handle:vertical {{ background:#3a4150; border-radius:5px; min-height:24px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
            QToolTip {{ background:#222733; color:{FG}; border:1px solid #2f3542; }}
            """
        )

    # ---------------- UI ----------------
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # ---------- 左侧 ----------
        left = QWidget()
        left.setFixedWidth(280)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(6)

        self.search = QLineEdit()
        self.search.setPlaceholderText("在当前数据集内搜索代码，回车跳转")
        self.search.returnPressed.connect(self._jump_by_search)
        lv.addWidget(self.search)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setFont(QFont("Microsoft YaHei", 9))
        self.tree.setIndentation(14)
        self.tree.itemClicked.connect(self._on_item_clicked)
        self.tree.itemExpanded.connect(self._on_expand)
        lv.addWidget(self.tree, 1)

        btn_open = QPushButton("打开单个 .day 文件…")
        btn_open.clicked.connect(self._open_file)
        lv.addWidget(btn_open)

        self.info = QLabel("点击左侧「市场 / 数据类型」加载数据集")
        self.info.setWordWrap(True)
        self.info.setStyleSheet(f"color:{FG}; font-size:11px;")
        lv.addWidget(self.info)

        # ---------- 右侧 ----------
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(4)

        # 播放控制条
        nav = QHBoxLayout()
        nav.setSpacing(6)
        self.btn_prev = QPushButton("◀ 上一条")
        self.btn_prev.clicked.connect(self.prev_record)
        self.btn_next = QPushButton("下一条 ▶")
        self.btn_next.clicked.connect(self.next_record)
        self.btn_play = QPushButton("▶ 自动播放")
        self.btn_play.setCheckable(True)
        self.btn_play.clicked.connect(self.toggle_play)

        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.1, 10.0)
        self.speed.setSingleStep(0.1)
        self.speed.setValue(0.8)
        self.speed.setSuffix(" 秒/条")
        self.speed.valueChanged.connect(self._apply_speed)

        self.range = QComboBox()
        for text, n in (("最近 120 根", 120), ("最近 250 根", 250),
                        ("最近 600 根", 600), ("全部", 0)):
            self.range.addItem(text, n)
        self.range.setCurrentIndex(1)
        self.range.currentIndexChanged.connect(self._replot)

        # 大盘对比
        self.compare = QCheckBox("对比大盘")
        self.compare.toggled.connect(self._replot)
        self.cmp_choice = QComboBox()
        for name, code in INDEX_CHOICES:
            self.cmp_choice.addItem(name, code)
        self.cmp_choice.currentIndexChanged.connect(self._replot)

        self.progress = QLabel("— / —")
        self.progress.setFont(QFont("Consolas", 9))
        self.code_label = QLabel("")
        self.code_label.setFont(QFont("Consolas", 10, QFont.Bold))
        self.code_label.setStyleSheet("color:#f5c542;")

        nav.addWidget(self.btn_prev)
        nav.addWidget(self.btn_next)
        nav.addWidget(self.btn_play)
        nav.addWidget(QLabel("间隔"))
        nav.addWidget(self.speed)
        nav.addWidget(QLabel("显示"))
        nav.addWidget(self.range)
        nav.addSpacing(10)
        nav.addWidget(self.compare)
        nav.addWidget(self.cmp_choice)
        nav.addSpacing(10)
        nav.addWidget(self.progress)
        nav.addSpacing(10)
        nav.addWidget(self.code_label)
        nav.addStretch(1)
        rv.addLayout(nav)

        self.canvas = ChartCanvas()
        self.canvas.on_hover = self._on_hover
        self.toolbar = NavigationToolbar(self.canvas, right)
        self.toolbar.setStyleSheet(f"background:{BG}; color:{FG};")
        rv.addWidget(self.toolbar)

        self.status = QLabel("把鼠标移到 K 线上，显示该根全部数据")
        self.status.setFont(QFont("Consolas", 9))

        split = QSplitter(Qt.Vertical)
        split.addWidget(self.canvas)
        split.addWidget(self._build_table())
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        rv.addWidget(split, 1)
        rv.addWidget(self.status)

        root.addWidget(left)
        root.addWidget(right, 1)

        # 快捷键
        QShortcut(QKeySequence("Ctrl+Right"), self, self.next_record)
        QShortcut(QKeySequence("Ctrl+Left"), self, self.prev_record)
        QShortcut(QKeySequence("Ctrl+Space"), self, self.toggle_play)

    def _build_table(self):
        self.model = BarModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setFont(QFont("Consolas", 8))
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setDefaultSectionSize(76)
        self.table.setColumnWidth(0, 118)
        self.table.setSortingEnabled(True)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        return self.table

    # ---------------- 目录树 ----------------
    def _build_tree(self):
        self.tree.clear()
        for market, label in MARKETS:
            mdir = self.vipdoc / market
            if not mdir.exists():
                continue
            mitem = QTreeWidgetItem([f"{label}  ({market})"])
            mitem.setData(0, ROLE_KIND, "market")
            mitem.setData(0, ROLE_PATH, str(mdir))
            for sub, ext, sublabel in DATASETS:
                sdir = mdir / sub
                stems = [f.stem for f in sdir.glob(f"*{ext}")] if sdir.exists() else []
                n_stock = sum(1 for s in stems if is_stock_stem(s))
                n_index = sum(1 for s in stems if is_index_stem(s))
                if n_stock + n_index == 0:
                    empty = QTreeWidgetItem([f"{sublabel}  (0 个)"])
                    empty.setData(0, ROLE_KIND, "empty")
                    empty.setForeground(0, QColor("#5a626f"))
                    mitem.addChild(empty)
                    continue
                for kind, kind_label, count in (("stock", "个股", n_stock),
                                                ("index", "大盘", n_index)):
                    if count == 0:
                        continue
                    item = QTreeWidgetItem([f"{sublabel} · {kind_label}  ({count} 个)"])
                    item.setData(0, ROLE_KIND, "dataset")
                    item.setData(0, ROLE_PATH, str(sdir))
                    item.setData(0, ROLE_EXT, ext)
                    item.setData(0, ROLE_FILTER, kind)
                    item.setData(0, ROLE_COUNT, count)
                    if kind == "index":
                        item.setForeground(0, QColor("#f5c542"))
                    mitem.addChild(item)
            self.tree.addTopLevelItem(mitem)
        for i in range(self.tree.topLevelItemCount()):
            self.tree.topLevelItem(i).setExpanded(True)

    @staticmethod
    def _filter_files(files: list[Path], kind: str) -> list[Path]:
        if kind == "stock":
            return [f for f in files if is_stock_stem(f.stem)]
        if kind == "index":
            return [f for f in files if is_index_stem(f.stem)]
        return files

    def _on_expand(self, item: QTreeWidgetItem):
        """展开「数据类型」节点时才列出文件（懒加载）。"""
        if item.data(0, ROLE_KIND) != "dataset" or item.childCount() > 0:
            return
        sdir = Path(item.data(0, ROLE_PATH))
        ext = item.data(0, ROLE_EXT)
        files = sorted(sdir.glob(f"*{ext}")) if sdir.exists() else []
        files = self._filter_files(files, item.data(0, ROLE_FILTER) or "all")
        for f in files[:MAX_LEAVES]:
            leaf = QTreeWidgetItem([f.name])
            leaf.setData(0, ROLE_KIND, "file")
            leaf.setData(0, ROLE_PATH, str(f))
            item.addChild(leaf)
        if len(files) > MAX_LEAVES:
            more = QTreeWidgetItem([f"… 其余 {len(files) - MAX_LEAVES} 个（用「下一条」浏览）"])
            more.setForeground(0, QColor("#5a626f"))
            item.addChild(more)

    def _on_item_clicked(self, item: QTreeWidgetItem, _col: int):
        kind = item.data(0, ROLE_KIND)
        if kind == "dataset":
            self.open_dataset(Path(item.data(0, ROLE_PATH)),
                              item.data(0, ROLE_EXT),
                              item.data(0, ROLE_FILTER) or "all")
        elif kind == "file":
            self.open_file(Path(item.data(0, ROLE_PATH)))

    # ---------------- 数据集与播放 ----------------
    def open_dataset(self, sdir: Path, ext: str, kind: str = "all"):
        files = sorted(sdir.glob(f"*{ext}")) if sdir.exists() else []
        files = self._filter_files(files, kind)
        if not files:
            self.stop_play()
            self._files, self._index = [], -1
            self.progress.setText("0 / 0")
            self.status.setText(f"{sdir} 下没有 {ext} 文件")
            return
        self.stop_play()
        self._files = files
        self._dataset_name = f"{sdir.parent.name}/{sdir.name}"
        self._load_index(0)

    def open_file(self, path: Path):
        """打开单个文件；若同属一个目录，则沿用该目录作为数据集。"""
        self.stop_play()
        if not (self._files and path.parent == self._files[0].parent):
            self._files = sorted(path.parent.glob(f"*{path.suffix}"))
            self._dataset_name = f"{path.parent.parent.name}/{path.parent.name}"
        try:
            self._index = self._files.index(path)
        except ValueError:
            self._index = 0
        self._load_index(self._index)

    def _load_index(self, idx: int):
        if not self._files:
            return
        idx %= len(self._files)          # 首尾循环
        self._index = idx
        path = self._files[idx]
        try:
            raw = read_any_file(path)
        except Exception as exc:  # noqa: BLE001
            self.status.setText(f"读取 {path.name} 失败：{exc}")
            return
        self._df = attach_indicators(raw)
        self._cur_path = path
        self._vol_unit = "手" if is_index_stem(path.stem) else "股"
        self.model.set_volume_unit(self._vol_unit)
        self._title = f"{path.stem}   {self._dataset_name}"
        self.code_label.setText(path.stem)
        self.progress.setText(f"{idx + 1} / {len(self._files)}")
        self._plot_current()
        self.model.set_df(self._df)

    def _build_comparison(self, view: pd.DataFrame) -> dict | None:
        """把大盘按日期对齐到当前窗口，换算成「区间累计涨跌 %」。"""
        if "time" in view.columns:      # 分钟线暂不做对比
            return None
        code = self.cmp_choice.currentData()
        if not code:
            return None
        path = infer_path(self.vipdoc, code)
        if not path.exists():
            return None
        try:
            idx_df = read_day_file(path)
        except Exception:  # noqa: BLE001
            return None
        idx_map = dict(zip(idx_df["date"].astype(str), idx_df["close"].to_numpy()))
        closes = view["close"].to_numpy(dtype=float)
        aligned = np.array([idx_map.get(str(d), np.nan) for d in view["date"]], dtype=float)
        if np.isfinite(aligned).sum() < 2:
            return None
        k0 = int(np.argmax(np.isfinite(aligned)))
        stock_pct = (closes / closes[k0] - 1.0) * 100.0
        index_pct = (aligned / aligned[k0] - 1.0) * 100.0
        name = self._cur_path.stem if self._cur_path else "个股"
        return {
            "stock": stock_pct,
            "index": index_pct,
            "stock_name": f"{name}",
            "index_name": f"{self.cmp_choice.currentText()} ({code})",
        }

    def _plot_current(self):
        if self._df is None:
            return
        n = self.range.currentData()
        view = self._df if not n else self._df.tail(n)
        cmp_data = self._build_comparison(view) if self.compare.isChecked() else None
        self._last_cmp = cmp_data
        self.canvas.plot(view, self._title, cmp_data, self._vol_unit)
        if self._cur_path is not None:
            self._update_info(self._cur_path)

    def _replot(self):
        self._plot_current()

    def next_record(self):
        if self._files:
            self._load_index(self._index + 1)

    def prev_record(self):
        if self._files:
            self._load_index(self._index - 1)

    def toggle_play(self):
        if self.timer.isActive():
            self.stop_play()
        else:
            if not self._files:
                self.btn_play.setChecked(False)
                self.status.setText("请先在左侧点击一个「市场 / 数据类型」")
                return
            self.timer.start(int(self.speed.value() * 1000))
            self.btn_play.setChecked(True)
            self.btn_play.setText("⏸ 暂停")

    def stop_play(self):
        if self.timer.isActive():
            self.timer.stop()
        self.btn_play.setChecked(False)
        self.btn_play.setText("▶ 自动播放")

    def _apply_speed(self):
        if self.timer.isActive():
            self.timer.start(int(self.speed.value() * 1000))

    def _jump_by_search(self):
        text = self.search.text().strip().lower()
        if not text:
            return
        for i, f in enumerate(self._files):
            if text in f.stem.lower():
                self.stop_play()
                self._load_index(i)
                return
        self.status.setText(f"当前数据集中找不到包含「{text}」的文件")

    def _open_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择通达信数据文件", str(self.vipdoc),
            "通达信数据 (*.day *.lc1 *.lc5);;所有文件 (*.*)",
        )
        if path:
            self.open_file(Path(path))

    # ---------------- 展示 ----------------
    def _update_info(self, path: Path):
        df = self._df
        first, last = df.iloc[0], df.iloc[-1]
        ret = (last["close"] / first["close"] - 1) * 100
        dd = (df["close"] / df["close"].cummax() - 1).min() * 100
        text = (
            f"<b>{path.stem}</b><br>"
            f"数据集：{self._dataset_name}（{len(self._files)} 条）<br>"
            f"记录数：{len(df)}<br>"
            f"区间：{first.date} ~ {last.date}<br>"
            f"最新收盘：<b>{last.close:.2f}</b><br>"
            f"区间涨跌：{ret:+.2f}%<br>"
            f"最大回撤：{dd:.2f}%<br>"
            f"日均成交额：{df['amount'].mean() / 1e8:.1f} 亿"
        )
        cmp_data = self._last_cmp
        if cmp_data:
            s_last = float(cmp_data["stock"][-1])
            i_last = float(cmp_data["index"][-1])
            text += (
                f"<br><span style='color:#f5c542'>对比 {cmp_data['index_name']}："
                f"{i_last:+.2f}%，超额 {s_last - i_last:+.2f}%</span>"
            )
        self.info.setText(text)

    def _on_hover(self, idx: int, row):
        date = f"{row.date} {row.time}" if hasattr(row, "time") else row.date
        self.status.setText(
            f"{date}  开 {row.open:.2f}  高 {row.high:.2f}  低 {row.low:.2f}  "
            f"收 {row.close:.2f}  涨跌 {row.pct:+.2f}%  "
            f"量 {row.volume / 1e4:.1f} 万{self._vol_unit}  额 {row.amount / 1e8:.2f} 亿   "
            f"MA5 {row.ma5:.2f}  MA20 {row.ma20:.2f}   "
            f"MACD {row.macd:+.3f}  K {row.k:.2f}  D {row.d:.2f}  J {row.j:.2f}"
        )

    def _startup(self):
        """启动时默认打开第一个有数据的「市场 / 日线」。"""
        for i in range(self.tree.topLevelItemCount()):
            mitem = self.tree.topLevelItem(i)
            for j in range(mitem.childCount()):
                ch = mitem.child(j)
                if ch.data(0, ROLE_KIND) == "dataset" and ch.data(0, ROLE_COUNT):
                    self.tree.setCurrentItem(ch)
                    self.open_dataset(Path(ch.data(0, ROLE_PATH)),
                                      ch.data(0, ROLE_EXT),
                                      ch.data(0, ROLE_FILTER) or "all")
                    return


def main():
    ap = argparse.ArgumentParser(description="通达信本地行情可视化")
    ap.add_argument("--vipdoc", default="", help="vipdoc 目录，默认 " + DEFAULT_VIPDOC)
    ap.add_argument("--symbol", default="", help="启动时打开，如 sh000001 / 600519")
    ap.add_argument("--screenshot", default="", help="渲染截图后退出（调试用）")
    args = ap.parse_args()

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    app = QApplication(sys.argv)
    win = MainWindow(args.vipdoc)
    win.show()

    if args.symbol:
        win.open_file(infer_path(win.vipdoc, args.symbol))

    if args.screenshot:
        def _grab():
            app.processEvents()
            win.grab().save(args.screenshot)
            app.quit()

        QTimer.singleShot(800, _grab)

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
