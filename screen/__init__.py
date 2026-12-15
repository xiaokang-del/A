"""全市场均线筛选（参数在 ``screen.screen_ma`` 顶部宏定义区）。

用法::

    python screen/screen_ma.py        # 或 python -m screen.screen_ma

    from screen import evaluate, screen
    result = screen()                 # 返回英文列名的 DataFrame
"""
from .screen_ma import evaluate, screen, write_outputs

__all__ = ["evaluate", "screen", "write_outputs"]
