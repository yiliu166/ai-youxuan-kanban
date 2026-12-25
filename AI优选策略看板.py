"""AI优选策略看板：左边看共识和辉辉信号，右边看K线和持仓量，点按钮下单或按信号自动开平"""
# 使用截止日期（含当天）。过了这一天，看板还在，但开仓和平仓都不再发单。
# 改日期：改下面这一行。
EXPIRE_DATE = "2028-01-01"

import csv
import io
import json
import math
import os
import re
import shutil
import tempfile
import threading
import time
from datetime import date, datetime, timedelta, time as dt_time
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

import pandas as pd
import pyqtgraph as pg
from PyQt5.QtCore import QEvent, QObject, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QFont, QPalette
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from pythongo.base import BaseParams, BaseState, BaseStrategy, Field
from pythongo.classdef import OrderData, TickData, TradeData
from pythongo.core import MarketCenter
from pythongo.ui.drawer import KLineWidget
from pythongo.ui.widget import BaseStrategy as UiStrategy


def documents_dir() -> str:
    """当前用户的「文档」目录。文档被挪到其他盘时也能取到。"""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            return buf.value
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), "Documents")


def board_dir() -> str:
    return os.path.join(documents_dir(), "AI优选策略看板")


def strategy_dir() -> str:
    """策略 py 所在目录。保证金比例跟策略放在一起。"""
    return os.path.dirname(os.path.abspath(__file__))


RAW_DIR = os.path.join(documents_dir(), "AI优选原始数据")
MAP_CSV = os.path.join(board_dir(), "AI优选策略看板映射表.csv")
MAP_HEADER = ["名称", "合约", "手数", "开盘开仓", "夜盘收盘时间", "支撑位", "压力位", "止损位", "保证金比例", "止盈金额"]
MARGIN_RATIO_CSV = os.path.join(strategy_dir(), "保证金比例.csv")
PNL_CSV = os.path.join(board_dir(), "AI优选策略看板盈亏.csv")
_PNL_HEADER = [
    "交易日", "会话", "名称", "合约", "方向",
    "看多数量", "看空数量", "最大置信度", "手数",
    "开仓时间", "开仓价格", "平仓时间", "平仓价格",
    "盈亏跳数", "盈亏金额", "收益率(%)", "盈亏", "平仓来源",
]
_DOM_START = dt_time(15, 0)
_DOM_END = dt_time(16, 0)
_DOM_RETRY = 30.0

EXCHANGES = ("SHFE", "DCE", "CZCE", "INE", "GFEX", "CFFEX")
CFFEX_BOND = {"T", "TF", "TL", "TS"}
LABEL_MORNING = "晨间瞻势"
LABEL_NIGHT = "暮夜研判"
PRICES = ("最新价", "对手价", "排队价", "市价")
PERIODS = (
    ("1分钟", "M1", 80, 240),
    ("5分钟", "M5", 80, 240),
    ("15分钟", "M15", 100, 240),
    ("30分钟", "M30", 100, 240),
    ("60分钟", "H1", 80, 200),
    ("日线", "D1", 120, 200),
)
PERIOD_BY_LABEL = {label: (style, span, count) for label, style, span, count in PERIODS}
DONE_STATUS = {"全部成交", "已撤销", "部成部撤", "交易员驳回", "投资经理驳回"}
INK = "#E4E7EB"
MUTED = "#8E979F"
RED = "#E07A7A"
GREEN = "#3DAA72"
ORANGE = "#D7A15A"
ROW_BG = "#242930"
SELECT_BG = "#C6A15A"
SELECT_FG = "#1C1608"

_PRODUCT_LIST = {
    "SHFE": [
        "ad", "ag", "al", "ao", "au", "br", "bu", "cu", "fu", "hc",
        "ni", "pb", "rb", "ru", "sn", "sp", "ss", "wr", "zn",
    ],
    "DCE": [
        "a", "b", "bb", "c", "cs", "eb", "eg", "fb", "i", "jd", "j",
        "jm", "l", "lh", "lg", "m", "p", "pp", "pg", "rr", "v", "y", "bz",
    ],
    "CZCE": [
        "AP", "CF", "CJ", "CY", "FG", "JR", "LR", "MA", "OI", "PF",
        "PM", "PK", "PR", "PX", "RI", "RM", "RS", "SA", "SF", "SH",
        "SM", "SR", "TA", "UR", "WH", "ZC", "PL", "SO",
    ],
    "INE": ["bc", "ec", "lu", "nr", "sc"],
    "GFEX": ["lc", "si", "ps", "pd", "pt", "li"],
    "CFFEX": ["IF", "IH", "IC", "IM", "TF", "T", "TS", "TL"],
}
PRODUCT_CANON: dict[str, tuple[str, str]] = {}
for _exchange, _products in _PRODUCT_LIST.items():
    for _product in _products:
        PRODUCT_CANON[_product.upper()] = (_product, _exchange)

FILE_RE = re.compile(r"^(晨间瞻势|暮夜研判)(\d{8})(?:_(\d+))?\.csv$", re.IGNORECASE)

WINDOW_QSS = f"""
QWidget {{ background-color: #1A1E24; color: {INK}; font-family: "Microsoft YaHei"; font-size: 14px; }}
QLabel#hint {{ color: #A8B0B8; background-color: transparent; font-size: 13px; }}
QLabel#summary, QLabel#chartTitle, QLabel#reportTitle {{
    color: #A9C4DC; background-color: transparent; font-size: 14px; font-weight: bold;
}}
QLabel#warn {{ color: #E7A3A3; background-color: transparent; font-size: 13px; font-weight: bold; }}
QLineEdit, QSpinBox, QComboBox {{
    background-color: #2A3038; color: {INK}; border: 1px solid #4C5562; padding: 1px 4px; font-size: 14px;
}}
QComboBox QAbstractItemView {{
    background-color: #2A3038; color: {INK}; selection-background-color: {SELECT_BG}; selection-color: {SELECT_FG};
}}
QSpinBox::up-button, QSpinBox::down-button {{ width: 16px; }}
QCheckBox {{ background-color: transparent; color: {INK}; font-size: 14px; spacing: 6px; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border: 1px solid #6A7380; background-color: #2A3038; }}
QCheckBox::indicator:checked {{ background-color: {SELECT_BG}; border: 1px solid {SELECT_BG}; }}
QPushButton {{ background-color: #343B46; color: {INK}; border: 1px solid #5A6472; padding: 3px 8px; font-size: 14px; font-weight: bold; }}
QPushButton#openLong {{ background-color: #A84E4E; color: #F7EEEE; border: 1px solid #7A3838; }}
QPushButton#openShort {{ background-color: #2C7A52; color: #E7F6EE; border: 1px solid #1E5A3A; }}
QPushButton#flatLong {{ background-color: #4A3032; color: #F0C2C2; border: 1px solid #7A4E50; }}
QPushButton#flatShort {{ background-color: #24382C; color: #B7DCC4; border: 1px solid #3E6A4C; }}
QTextEdit {{
    background-color: #1E232A; color: {INK}; border: 1px solid #3A424C; font-size: 18px;
    selection-background-color: #3D4F66; selection-color: {INK};
}}
QSplitter::handle {{ background-color: #2A3038; }}
"""

TABLE_QSS = f"""
QTableWidget {{
    background-color: {ROW_BG}; color: {INK}; gridline-color: #3A424C;
    font-size: 14px; selection-background-color: {SELECT_BG}; selection-color: {SELECT_FG};
}}
QTableWidget::item {{ padding: 2px 4px; }}
QTableWidget::item:selected, QTableWidget::item:selected:active, QTableWidget::item:selected:!active {{
    background-color: {SELECT_BG}; color: {SELECT_FG};
}}
QHeaderView::section {{
    background-color: #2E3540; color: #D5D8DE; padding: 4px 6px; border: 1px solid #3A424C;
    font-size: 13px; font-weight: bold;
}}
QTableWidget QLineEdit {{
    background-color: #2A3038; color: {INK}; border: 1px solid #4C5562;
    padding: 0px 2px; font-size: 13px; min-height: 0px;
}}
QTableWidget QPushButton {{ padding: 0px 2px; font-size: 13px; min-height: 0px; }}
"""

_BRIDGE = None


def _digits(tick: float) -> int | None:
    if tick <= 0 or not math.isfinite(tick):
        return None
    raw = f"{tick:.10f}".rstrip("0").rstrip(".")
    if "." not in raw:
        return 0
    return min(8, len(raw.split(".")[1]))


def _fmt_price(price: float, digits: int | None) -> str:
    if price <= 0 or not math.isfinite(price):
        return "—"
    if digits is None:
        return f"{price:.6f}".rstrip("0").rstrip(".")
    return f"{price:.{int(digits)}f}"


def _fmt_signed(price: float, digits: int | None) -> str:
    if not math.isfinite(price):
        return "—"
    text = _fmt_price(abs(price), digits)
    if text == "—":
        text = "0"
    if price > 0:
        return "+" + text
    if price < 0:
        return "-" + text
    return text


def _parse_date(text) -> date | None:
    digits = "".join(ch for ch in str(text or "") if ch.isdigit())
    if len(digits) < 8:
        return None
    try:
        return datetime.strptime(digits[:8], "%Y%m%d").date()
    except ValueError:
        return None


def _align(price: float, tick: float) -> float:
    if tick <= 0:
        return price
    step = Decimal(str(tick))
    units = (Decimal(str(price)) / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return float(units * step)


def _clamp_price(raw: float, tick: float, lower: float, upper: float) -> float | None:
    price = _align(raw, tick) if tick > 0 else raw
    if upper > 0 and price > upper:
        price = _align(upper, tick) if tick > 0 else upper
        if tick > 0 and price > upper:
            price = _align(upper - tick, tick)
    if lower > 0 and price < lower:
        price = _align(lower, tick) if tick > 0 else lower
        if tick > 0 and price < lower:
            price = _align(lower + tick, tick)
    if price <= 0 or not math.isfinite(price):
        return None
    if upper > 0 and price > upper:
        return None
    if lower > 0 and price < lower:
        return None
    return price


def _as_time(value):
    if isinstance(value, datetime):
        moment = value.replace(tzinfo=None) if value.tzinfo else value
        return None if moment.year < 2010 else moment
    text = str(value)
    if not text or text.startswith("NaT") or text == "None":
        return None
    try:
        stamp = pd.Timestamp(value)
    except Exception:
        return None
    if pd.isna(stamp):
        return None
    try:
        moment = stamp.to_pydatetime()
    except Exception:
        return None
    if getattr(moment, "tzinfo", None) is not None:
        moment = moment.replace(tzinfo=None)
    if moment.year < 2010:
        return None
    return moment


def _add_seconds(base: dt_time, seconds: int) -> dt_time:
    return (datetime.combine(datetime.today().date(), base) + timedelta(seconds=int(seconds))).time()


def _in_range(now: dt_time, start: dt_time, end: dt_time) -> bool:
    if start <= end:
        return start <= now < end
    return now >= start or now < end


def _product_of(instrument_id: str) -> str:
    matched = re.match(r"[A-Za-z]+", instrument_id or "")
    return matched.group(0).upper() if matched else ""


def in_trading_time(exchange: str, instrument_id: str, now: datetime) -> bool:
    """商品含集合竞价和夜盘到 02:30。股指、国债没有夜盘，国债收到 15:15。"""
    weekday = now.weekday()
    clock = now.time()
    prod = _product_of(instrument_id)
    if (exchange or "").upper() == "CFFEX":
        if weekday >= 5:
            return False
        if prod in CFFEX_BOND:
            spans = ((dt_time(9, 25), dt_time(11, 30)), (dt_time(13, 0), dt_time(15, 15)))
        else:
            spans = ((dt_time(9, 25), dt_time(11, 30)), (dt_time(13, 0), dt_time(15, 0)))
        return any(start <= clock <= end for start, end in spans)
    if weekday == 5:
        return clock <= dt_time(2, 30)
    if weekday == 6:
        return clock >= dt_time(20, 55)
    spans = (
        (dt_time(8, 55), dt_time(10, 15)),
        (dt_time(10, 30), dt_time(11, 30)),
        (dt_time(13, 30), dt_time(15, 0)),
        (dt_time(20, 55), dt_time(23, 59, 59)),
        (dt_time(0, 0), dt_time(2, 30)),
    )
    return any(start <= clock <= end for start, end in spans)


def _session_key(now: datetime) -> str:
    """日盘 08:58 到 15:15。夜盘从 20:58 到次日 02:30，周日夜盘单独一天。"""
    clock = now.time()
    if now.weekday() < 5 and dt_time(8, 58) <= clock <= dt_time(15, 15):
        return now.strftime("%Y%m%d") + "-day"
    if clock <= dt_time(2, 30):
        anchor = now - timedelta(days=1)
    elif clock >= dt_time(20, 58):
        anchor = now
    else:
        return ""
    if anchor.weekday() == 5:
        return ""
    if anchor.weekday() == 6 or anchor.weekday() < 5:
        return anchor.strftime("%Y%m%d") + "-night"
    return ""


def _signal_day(now: datetime) -> tuple[datetime, str]:
    """05:00–17:00 读当天晨间，其余读暮夜。凌晨文件名用上一自然日。"""
    clock = now.time()
    if clock >= dt_time(17, 0):
        return now, LABEL_NIGHT
    if clock < dt_time(5, 0):
        return now - timedelta(days=1), LABEL_NIGHT
    return now, LABEL_MORNING


def _show_date(text: str) -> str:
    raw = (text or "").replace("-", "")
    if len(raw) == 8 and raw.isdigit():
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    return text or ""


def _compact_date(text: str) -> str:
    raw = (text or "").replace("-", "")
    return raw if len(raw) == 8 and raw.isdigit() else ""


def _is_night_clock(moment: datetime) -> bool:
    clock = moment.time()
    return clock >= dt_time(20, 0) or clock <= dt_time(3, 0)


def _night_anchor(now: datetime):
    """这场夜盘从哪一天晚上开始。凌晨算前一天晚上。"""
    if now.time() <= dt_time(3, 0):
        return (now - timedelta(days=1)).date()
    return now.date()


def _next_session_day(anchor):
    """夜盘归下一个交易日。周五夜盘、周六凌晨归下周一。节假日不识别。"""
    nxt = anchor + timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += timedelta(days=1)
    return nxt


def _daily_trading_day(official: str, now: datetime, exchange: str) -> str:
    """日线日期用交易日。郑商所夜盘的 trading_day 有时还停在上一个交易日，不能拿去改前一根。"""
    raw = _compact_date(official)
    if exchange != "CZCE" or not _is_night_clock(now):
        return raw or now.strftime("%Y%m%d")
    anchor = _night_anchor(now).strftime("%Y%m%d")
    guessed = _next_session_day(_night_anchor(now)).strftime("%Y%m%d")
    if raw and raw > anchor:
        return raw
    return guessed


def _czce_night_moment(moment: datetime, now: datetime, exchange: str) -> datetime:
    """郑商所夜盘 tick 的日期有时是前一个自然日，分钟线会盖住前一天同一时刻那根。"""
    if exchange != "CZCE" or not _is_night_clock(now) or not _is_night_clock(moment):
        return moment
    delta = (now.date() - moment.date()).days
    if not 0 < delta <= 3:
        return moment
    now_min = now.hour * 60 + now.minute
    mom_min = moment.hour * 60 + moment.minute
    gap = abs(now_min - mom_min)
    if gap > 720:
        gap = 1440 - gap
    if gap > 3:
        return moment
    return datetime.combine(now.date(), moment.time())


def _usable_px(value) -> float:
    """丢掉 0 和柜台用来占位的超大数。"""
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number) or number <= 0 or number >= 1e7:
        return 0.0
    return number


def _empty_book(name: str = "", exchange: str = "") -> dict[str, Any]:
    return {
        "long": 0,
        "short": 0,
        "long_avg": 0.0,
        "short_avg": 0.0,
        "name": name or "",
        "exchange": exchange or "",
    }


def _float_pnl(slot: dict, side: str, last: float, size: float) -> float | None:
    key = "long" if side == "多" else "short"
    lots = int(slot.get(key) or 0)
    avg = float(slot.get(key + "_avg") or 0)
    if lots <= 0 or avg <= 0 or last <= 0 or size <= 0:
        return None
    diff = (last - avg) if side == "多" else (avg - last)
    if not math.isfinite(diff):
        return None
    return diff * size * lots


def _pos_text(info: dict[str, int] | None) -> str:
    if not info:
        return "—"
    long_n = int(info.get("long") or 0)
    short_n = int(info.get("short") or 0)
    if long_n <= 0 and short_n <= 0:
        return "空仓"
    parts = []
    if long_n > 0:
        parts.append(f"多{long_n}" + ("" if int(info.get("long_avail") or 0) > 0 else "冻结"))
    if short_n > 0:
        parts.append(f"空{short_n}" + ("" if int(info.get("short_avail") or 0) > 0 else "冻结"))
    return " ".join(parts)


def _expired_now() -> bool:
    """截止日期当天还能下单，第二天起不能。日期写错就当成已经到期。"""
    try:
        end = datetime.strptime(EXPIRE_DATE, "%Y-%m-%d").date()
    except ValueError:
        return True
    return date.today() > end


def _side_color(text: str) -> str:
    has_long = "多" in (text or "") and "空仓" not in (text or "")
    has_short = "空" in (text or "") and "空仓" not in (text or "")
    if "多" in (text or "") and "空" not in (text or ""):
        return RED
    if has_short and not has_long:
        return GREEN
    if has_long and not has_short:
        return RED
    if has_long and has_short:
        return ORANGE
    return INK


def _hold_of(pos) -> dict[str, int]:
    long_side = getattr(pos, "long", None)
    short_side = getattr(pos, "short", None)
    return {
        "long": int(getattr(long_side, "position", 0) or 0),
        "short": int(getattr(short_side, "position", 0) or 0),
        "long_avail": int(getattr(long_side, "close_available", 0) or 0),
        "short_avail": int(getattr(short_side, "close_available", 0) or 0),
    }


def _no_menu(widget) -> None:
    widget.setContextMenuPolicy(Qt.NoContextMenu)
    line_edit = getattr(widget, "lineEdit", None)
    if callable(line_edit):
        inner = line_edit()
        if inner is not None:
            inner.setContextMenuPolicy(Qt.NoContextMenu)


def _qobject_alive(obj) -> bool:
    if obj is None:
        return False
    try:
        try:
            from PyQt5 import sip
        except ImportError:
            import sip
        if sip.isdeleted(obj):
            return False
    except Exception:
        pass
    try:
        obj.thread()
    except RuntimeError:
        return False
    return True


def _ensure_gui():
    for _ in range(50):
        support = UiStrategy.qt_gui_support
        if _qobject_alive(support):
            return support
        thread = UiStrategy.qt_thread
        if thread is not None and thread.is_alive():
            time.sleep(0.25)
            continue
        UiStrategy.qt_gui_support = None
        UiStrategy.qt_thread = None
        UiStrategy.start_qt_gui_support()
        time.sleep(0.25)
    return None


def _get_bridge():
    global _BRIDGE
    if _qobject_alive(_BRIDGE):
        return _BRIDGE
    _BRIDGE = None
    support = _ensure_gui()
    if support is None:
        return None
    bridge = _Bridge()
    bridge.moveToThread(support.thread())
    _BRIDGE = bridge
    return bridge


def _header_ok(header_row: list[Any]) -> bool:
    if not header_row:
        return False
    joined = "".join(str(cell or "") for cell in header_row)
    if "\x00" in joined:
        return False
    return any("\u4e00" <= ch <= "\u9fff" or (ch.isascii() and ch.isalnum()) for ch in joined)


def _read_csv_encoded(path: str) -> tuple[list[list[Any]], str]:
    """辉辉信号单元格里有换行，必须用 csv.reader。写回时用读到的编码。"""
    encodings = ["utf-8-sig", "gbk", "utf-8", "utf-16", "utf-16-le", "cp936"]
    last_error: Exception | None = None
    fallback: list[list[Any]] | None = None
    fallback_encoding = "utf-8-sig"
    for encoding in encodings:
        try:
            with open(path, newline="", encoding=encoding) as handle:
                rows = [list(row) for row in csv.reader(handle)]
            if not rows:
                continue
            if _header_ok(rows[0]):
                return rows, encoding
            if fallback is None:
                fallback = rows
                fallback_encoding = encoding
        except (UnicodeDecodeError, UnicodeError) as exc:
            last_error = exc
            continue
    if fallback is not None:
        return fallback, fallback_encoding
    if last_error:
        raise last_error
    return [], "utf-8-sig"


def _read_csv(path: str) -> list[list[Any]]:
    rows, _encoding = _read_csv_encoded(path)
    return rows


def _find_col(header: list[str], names: tuple[str, ...]) -> int | None:
    for index, title in enumerate(header):
        if title in names:
            return index
    for index, title in enumerate(header):
        if any(name in title for name in names):
            return index
    return None


def _cell(line: list[Any], col: int | None) -> str:
    if col is None or col >= len(line) or line[col] in (None, ""):
        return ""
    return str(line[col]).strip()


def _to_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _to_confidence(value: Any) -> float:
    try:
        conf = float(value)
    except (TypeError, ValueError):
        return 0.0
    if conf >= 1:
        conf *= 0.01
    return conf if math.isfinite(conf) and conf > 0 else 0.0


def _to_level(value: Any) -> float | None:
    text = str(value).strip() if value not in (None, "") else ""
    if not text:
        return None
    try:
        price = float(text)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(price) or price <= 0:
        return None
    return price


def _parse_direction(text: str) -> int | None:
    raw = (text or "").strip()
    if not raw:
        return None
    try:
        value = int(float(raw))
        if value >= 1:
            return 1
        if value <= -1:
            return -1
        return 0
    except (TypeError, ValueError):
        pass
    for word, value in (("偏多", 1), ("看多", 1), ("做多", 1), ("偏空", -1), ("看空", -1), ("做空", -1)):
        if word in raw:
            return value
    return None


def _parse_clock(value: Any) -> dt_time | None:
    text = str(value).strip().replace("：", ":") if value not in (None, "") else ""
    if not text:
        return None
    try:
        if ":" in text:
            parts = text.split(":")
            hour = int(parts[0])
            minute = int(parts[1]) if len(parts) > 1 else 0
            second = int(float(parts[2])) if len(parts) > 2 else 0
            if 0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59:
                return dt_time(hour, minute, second)
            return None
        digits = "".join(ch for ch in text if ch.isdigit())
        if len(digits) == 3:
            digits = "0" + digits
        if len(digits) == 4:
            hour, minute = int(digits[:2]), int(digits[2:])
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return dt_time(hour, minute)
        if len(digits) == 6:
            hour, minute, second = int(digits[:2]), int(digits[2:4]), int(digits[4:])
            if 0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59:
                return dt_time(hour, minute, second)
    except (TypeError, ValueError):
        return None
    return None


def _parse_margin(text: str) -> float:
    raw = (text or "").strip().replace("%", "").replace("％", "")
    if not raw:
        return 0.0
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value) or value <= 0:
        return 0.0
    return value / 100 if value > 1 else value


def _parse_money(text: str) -> float:
    raw = (text or "").strip().replace(",", "").replace("，", "").replace("元", "")
    if not raw:
        return 0.0
    mul = 1.0
    if raw.endswith("万"):
        mul = 10000.0
        raw = raw[:-1].strip()
    try:
        value = float(raw) * mul
    except ValueError:
        return 0.0
    return value if math.isfinite(value) and value > 0 else 0.0


def _allows_auction(text: str) -> bool:
    return str(text or "").strip() not in ("否", "0", "不", "n", "N", "no", "NO", "false", "False")


def _instrument_fields(contract: str) -> tuple[str, str] | None:
    matched = re.match(r"^([A-Za-z]+)(\d+)$", (contract or "").strip())
    if not matched:
        return None
    return matched.group(1), matched.group(2)


def _bar_day(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        stamp = float(value)
        if stamp > 10**11:
            stamp = stamp / 1000
        if stamp > 10**9:
            return datetime.fromtimestamp(stamp).date()
        return None
    text = str(value or "").replace("T", " ")[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def _bar_activity(row: Any) -> tuple[date | None, float, float]:
    if isinstance(row, dict):
        day = _bar_day(row.get("datetime"))
        vol = row.get("volume")
        oi = row.get("open_interest")
        if oi in (None, ""):
            oi = row.get("openInterest", row.get("OpenInterest"))
    else:
        day = _bar_day(getattr(row, "datetime", None))
        vol = getattr(row, "volume", None)
        oi = getattr(row, "open_interest", None)
    try:
        vol_f = float(vol or 0)
    except (TypeError, ValueError):
        vol_f = 0.0
    try:
        oi_f = float(oi or 0)
    except (TypeError, ValueError):
        oi_f = 0.0
    if not math.isfinite(vol_f) or vol_f < 0:
        vol_f = 0.0
    if not math.isfinite(oi_f) or oi_f < 0:
        oi_f = 0.0
    return day, vol_f, oi_f


def _qty_text(value: float) -> str:
    return str(int(round(value)))


def _style_contract(old_text: str, new_id: str, month_only: bool) -> str:
    """字母大小写沿用原来的格子。只写月份的格子仍然只写月份。"""
    new_id = (new_id or "").strip()
    matched = re.match(r"^([A-Za-z]+)(\d+)$", new_id)
    if not matched:
        return new_id
    digits = matched.group(2)
    old = (old_text or "").strip()
    old_full = re.match(r"^([A-Za-z]+)(\d+)$", old)
    if month_only or old.isdigit():
        return digits
    if old_full:
        return old_full.group(1) + digits
    return matched.group(1) + digits


def _file_sig(path: str) -> tuple[int, int] | None:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return int(stat.st_mtime_ns), int(stat.st_size)


def _default_risk() -> dict[str, Any]:
    return {"time_offset": 10, "room_check": True, "room_pct": 3.0}


def _clean_risk(raw: Any) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    try:
        offset = int(float(src.get("time_offset", 10)))
    except (TypeError, ValueError):
        offset = 10
    try:
        room = float(src.get("room_pct", 3.0))
    except (TypeError, ValueError):
        room = 3.0
    flag = src.get("room_check", True)
    if isinstance(flag, str):
        enabled = flag.strip() not in ("0", "否", "false", "False", "off", "关")
    else:
        enabled = bool(flag)
    if not math.isfinite(room):
        room = 3.0
    return {
        "time_offset": min(300, max(0, offset)),
        "room_check": enabled,
        "room_pct": min(50.0, max(0.0, room)),
    }


def _pick(row: Any, *names: str):
    if isinstance(row, dict):
        for name in names:
            if name in row and row[name] not in (None, ""):
                return row[name]
        folded = {str(key).lower(): value for key, value in row.items()}
        for name in names:
            value = folded.get(name.lower())
            if value not in (None, ""):
                return value
        return None
    for name in names:
        if hasattr(row, name):
            value = getattr(row, name)
            if value not in (None, ""):
                return value
    return None


def _bars(raw) -> dict[str, list] | None:
    parsed = []
    for row in raw or []:
        moment = _as_time(_pick(row, "datetime", "Datetime", "time"))
        try:
            op = float(_pick(row, "open", "Open") or 0)
            high = float(_pick(row, "high", "High") or 0)
            low = float(_pick(row, "low", "Low") or 0)
            close = float(_pick(row, "close", "Close") or 0)
            volume = float(_pick(row, "volume", "Volume") or 0)
            oi = _pick(row, "open_interest", "openInterest", "OpenInterest", "position", "Position")
            interest = float(oi or 0)
        except (TypeError, ValueError):
            continue
        if moment is None or min(op, high, low, close) <= 0:
            continue
        if not all(math.isfinite(item) for item in (op, high, low, close, volume, interest)):
            continue
        if high < low:
            high, low = low, high
        parsed.append((moment, op, high, low, close, max(0.0, volume), max(0.0, interest)))
    if not parsed:
        return None
    dedup = {item[0]: item for item in parsed}
    ordered = [dedup[key] for key in sorted(dedup)]
    return {
        "datetime": [item[0] for item in ordered],
        "open": [item[1] for item in ordered],
        "high": [item[2] for item in ordered],
        "low": [item[3] for item in ordered],
        "close": [item[4] for item in ordered],
        "volume": [item[5] for item in ordered],
        "open_interest": [item[6] for item in ordered],
    }


def _snap_trade(trade: TradeData) -> dict[str, Any]:
    return {
        "order_id": int(trade.order_id),
        "trade_id": str(trade.trade_id),
        "instrument_id": str(trade.instrument_id or ""),
        "price": float(trade.price or 0),
        "volume": int(trade.volume or 0),
        "direction": str(trade.direction),
        "offset": str(trade.offset),
    }


def _fmt_level(value: Any) -> str:
    if value is None:
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(number) or number <= 0:
        return ""
    return f"{number:g}"


def _fmt_margin(value: Any) -> str:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(number) or number <= 0:
        return ""
    return f"{number * 100:g}%"


def _fmt_money(value: Any) -> str:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(number) or number <= 0:
        return ""
    if abs(number - round(number)) < 1e-6:
        return str(int(round(number)))
    return f"{number:g}"


def _write_csv(path: str, rows: list[list[Any]]) -> None:
    folder = os.path.dirname(path) or board_dir()
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".board_", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as handle:
            csv.writer(handle).writerows(rows)
        os.replace(tmp, path)
    except Exception:
        if os.path.isfile(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def _write_json(path: str, data: dict) -> None:
    folder = os.path.dirname(path) or board_dir()
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".board_", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        try:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
        finally:
            if os.path.isfile(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass


def _read_json(path: str) -> dict:
    if not os.path.isfile(path):
        return {}
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    return data if isinstance(data, dict) else {}


class _Bridge(QObject):
    """把打开和关闭窗口转到界面线程。"""

    open_sig = pyqtSignal(object)
    close_sig = pyqtSignal(object)
    notice_sig = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self.open_sig.connect(self._open)
        self.close_sig.connect(self._close)
        self.notice_sig.connect(self._notice)

    @pyqtSlot(str)
    def _notice(self, text: str) -> None:
        QMessageBox.warning(None, "AI优选策略看板", text)

    @pyqtSlot(object)
    def _open(self, host: "AI优选策略看板") -> None:
        app = QApplication.instance()
        if app is not None:
            app.setQuitOnLastWindowClosed(False)
        try:
            host.build_window()
        except Exception as exc:
            host.output(f"打开界面失败: {exc}")

    @pyqtSlot(object)
    def _close(self, host: "AI优选策略看板") -> None:
        host.close_window()


class BoardWindow(QWidget):
    """左上合约表，左下辉辉报告，右边 K 线、成交量和持仓量。"""

    def __init__(self, host: "AI优选策略看板") -> None:
        super().__init__(None)
        self.host = host
        self._building = False
        self._filter_on = False
        self._names: list[str] = []
        self._selected = ""
        self._last_view: dict = {}
        self._chart_key = None
        self._drawn = None
        self._mark_items: list = []
        self._levels: tuple[float | None, float | None] = (None, None)
        self._follow_tail = True
        self._span: float | None = None
        self._applied: tuple[float, float] | None = None
        self._keep_view = False
        self._range_hold = 0
        self._x_hooked = False
        self._last_rows: dict | None = None
        self._default_span = 120
        self._title = ""
        self.setWindowTitle("AI优选策略看板")
        self.resize(1860, 960)
        self.setMinimumSize(1280, 680)
        self.setStyleSheet(WINDOW_QSS)
        self.setAttribute(Qt.WA_DeleteOnClose, True)

        self.summary = QLabel("正在读取信号")
        self.summary.setObjectName("summary")
        self.summary.setWordWrap(True)
        self.warn = QLabel("")
        self.warn.setObjectName("warn")
        self.warn.setWordWrap(True)
        self.hint = QLabel(
            "点一行，左下是辉辉信号，右边是K线。上面的做多、做空、平多、平空交易当前选中的合约，手数用报价旁边的。"
            "合约后面的手数是自动开仓手数，改完立刻生效。改成 0 或清空，这个品种就不显示。"
            "每个合约自己点开盘开仓，自己填支撑位、压力位、止损位，改完这一笔就按新的来。"
            "开盘开仓是「是」走竞价和补开；改成「否」就只等价位，三个价都空着就只手动。"
        )
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("报价"))
        self.price_box = QComboBox()
        self.price_box.addItems(list(PRICES))
        self.price_box.setFixedWidth(110)
        _no_menu(self.price_box)
        self.price_box.currentTextChanged.connect(self._on_price)
        bar.addWidget(self.price_box)
        bar.addWidget(QLabel("手数"))
        self.manual_lots = QSpinBox()
        self.manual_lots.setRange(1, 999)
        self.manual_lots.setValue(1)
        self.manual_lots.setFixedWidth(72)
        self.manual_lots.setAlignment(Qt.AlignCenter)
        self.manual_lots.setKeyboardTracking(False)
        _no_menu(self.manual_lots)
        self.manual_lots.valueChanged.connect(self._on_manual_lots)
        bar.addWidget(self.manual_lots)
        for text, object_name, side, kind in (
            ("做多", "openLong", "多", "open"),
            ("做空", "openShort", "空", "open"),
            ("平多", "flatLong", "多", "close"),
            ("平空", "flatShort", "空", "close"),
        ):
            button = QPushButton(text)
            button.setObjectName(object_name)
            button.setFixedWidth(72)
            button.setFocusPolicy(Qt.NoFocus)
            _no_menu(button)
            button.clicked.connect(
                lambda _checked=False, which=side, how=kind: self._trade_selected(which, how)
            )
            bar.addWidget(button)
        self.only_box = QCheckBox("只看信号和持仓")
        _no_menu(self.only_box)
        self.only_box.stateChanged.connect(self._on_only)
        bar.addWidget(self.only_box)
        self.search = QLineEdit()
        self.search.setPlaceholderText("筛选名称或合约")
        self.search.setFixedWidth(180)
        _no_menu(self.search)
        self.search.textChanged.connect(lambda _text: self._render_from_last())
        bar.addWidget(self.search)
        cancel_btn = QPushButton("撤销未成交")
        _no_menu(cancel_btn)
        cancel_btn.clicked.connect(self.host.cancel_working)
        bar.addWidget(cancel_btn)
        bar.addStretch(1)

        self.table = QTableWidget(0, 13)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.verticalHeader().setMinimumSectionSize(34)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setStyleSheet(TABLE_QSS)
        self.table.setFont(QFont("Microsoft YaHei", 11))
        header_font = QFont("Microsoft YaHei", 11)
        header_font.setBold(True)
        self.table.horizontalHeader().setFont(header_font)
        self.table.horizontalHeader().setStretchLastSection(True)
        palette = self.table.palette()
        palette.setColor(QPalette.Highlight, QColor(SELECT_BG))
        palette.setColor(QPalette.HighlightedText, QColor(SELECT_FG))
        self.table.setPalette(palette)
        _no_menu(self.table)
        self.table.currentCellChanged.connect(self._on_current)

        self.report_title = QLabel("点上面一行，这里显示辉辉信号")
        self.report_title.setObjectName("reportTitle")
        self.report_title.setWordWrap(True)
        report_bar = QHBoxLayout()
        report_bar.addWidget(QLabel("报告"))
        self.date_box = QComboBox()
        self.date_box.setFixedWidth(140)
        _no_menu(self.date_box)
        self.session_box = QComboBox()
        self.session_box.addItems([LABEL_MORNING, LABEL_NIGHT])
        self.session_box.setFixedWidth(120)
        _no_menu(self.session_box)
        self.date_box.currentTextChanged.connect(self._pin_report)
        self.session_box.currentTextChanged.connect(self._pin_report)
        latest_btn = QPushButton("最新")
        _no_menu(latest_btn)
        latest_btn.clicked.connect(self.host.unpin_report)
        report_bar.addWidget(self.date_box)
        report_bar.addWidget(self.session_box)
        report_bar.addWidget(latest_btn)
        report_bar.addStretch(1)
        self.report = QTextEdit()
        self.report.setReadOnly(True)
        self.report.setFont(QFont("Microsoft YaHei", 12))
        _no_menu(self.report)

        report_box = QWidget()
        report_layout = QVBoxLayout(report_box)
        report_layout.setContentsMargins(0, 0, 0, 0)
        report_layout.addLayout(report_bar)
        report_layout.addWidget(self.report_title)
        report_layout.addWidget(self.report, 1)

        self.chart_title = QLabel("点一行，右边显示这个合约的K线")
        self.chart_title.setObjectName("chartTitle")
        self.chart_title.setWordWrap(True)
        period_bar = QHBoxLayout()
        period_bar.addWidget(QLabel("周期"))
        self.period_box = QComboBox()
        self.period_box.addItems([item[0] for item in PERIODS])
        self.period_box.setCurrentText("日线")
        self.period_box.setFixedWidth(110)
        _no_menu(self.period_box)
        self.period_box.currentTextChanged.connect(self._on_period)
        period_bar.addWidget(self.period_box)
        period_bar.addWidget(self.chart_title, 1)

        self.chart = KLineWidget(self)
        self.chart.setStyleSheet("background-color: #161A1F;")
        self.chart.kline_count = 120
        try:
            self.chart.kline_plot_item.setMinimumHeight(160)
            self.chart.vol_plot_item.setMinimumHeight(72)
            self.chart.vol_plot_item.setMaximumHeight(140)
            self.chart.bottom_chart.setMinimumHeight(72)
            self.chart.bottom_chart.setMaximumHeight(150)
            self.chart.vol_plot_item.setTitle("成交量", color="#C8CDD4", size="9pt")
            self.chart.bottom_chart.setTitle("持仓量", color="#C8CDD4", size="9pt")
            grid = self.chart.kline_layout.layout
            grid.setRowStretchFactor(1, 6)
            grid.setRowStretchFactor(2, 2)
            grid.setRowStretchFactor(3, 2)
        except Exception:
            pass

        left_top = QWidget()
        left_top_box = QVBoxLayout(left_top)
        left_top_box.setContentsMargins(0, 0, 0, 0)
        left_top_box.addWidget(self.table)
        left_split = QSplitter(Qt.Vertical)
        left_split.addWidget(left_top)
        left_split.addWidget(report_box)
        left_split.setStretchFactor(0, 3)
        left_split.setStretchFactor(1, 2)
        left_split.setSizes([520, 320])

        right = QWidget()
        right_box = QVBoxLayout(right)
        right_box.setContentsMargins(0, 0, 0, 0)
        right_box.addLayout(period_bar)
        right_box.addWidget(self.chart, 1)
        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(left_split)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([980, 680])

        self.banner = QLabel("")
        self.banner.hide()

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(3)
        root.addWidget(self.banner)
        root.addWidget(self.summary)
        root.addWidget(self.warn)
        root.addLayout(bar)
        root.addWidget(self.hint)
        root.addWidget(splitter, 1)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(400)
        self._refresh()

    def showEvent(self, event) -> None:
        app = QApplication.instance()
        if app is not None and not self._filter_on:
            app.installEventFilter(self)
            self._filter_on = True
            app.setQuitOnLastWindowClosed(False)
        super().showEvent(event)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.ContextMenu:
            owner = obj.window() if isinstance(obj, QWidget) else None
            if owner is self:
                return True
        return False

    def closeEvent(self, event) -> None:
        self._timer.stop()
        event.accept()
        if self.host._window is self:
            self.host._window = None
        if not self.host._closing:
            self.host.output("界面已关闭。停止策略后再运行，会重新打开")

    def _refresh(self) -> None:
        try:
            view = self.host.board_view()
        except Exception:
            return
        self._last_view = view
        self._banner(bool(view.get("expired")))
        title = str(view.get("title") or "AI优选策略看板")
        if title != self._title:
            self._title = title
            self.setWindowTitle(title)
        summary = str(view.get("summary") or "")
        if self.summary.text() != summary:
            self.summary.setText(summary)
        warn = str(view.get("warn") or "")
        if self.warn.text() != warn:
            self.warn.setText(warn)
            self.warn.setVisible(bool(warn))
        self._nudge(self.price_box, str(view.get("price") or "对手价"))
        self._nudge_spin(self.manual_lots, int(view.get("manual_lots") or 1))
        self._nudge(self.period_box, str(view.get("period") or "日线"))
        if not self.only_box.hasFocus() and self.only_box.isChecked() != bool(view.get("only")):
            self._building = True
            self.only_box.setChecked(bool(view.get("only")))
            self._building = False
        self._fill_combo(self.date_box, list(view.get("dates") or []), str(view.get("report_date") or ""))
        self._nudge(self.session_box, str(view.get("report_session") or LABEL_MORNING))
        self._render_from_last()
        self._show_report(view)
        self._refresh_chart()

    def _banner(self, expired: bool) -> None:
        if not expired:
            if not self.banner.isHidden():
                self.banner.hide()
            return
        text = "已到期，不能开仓、不能平仓"
        style = "color:#F6EEEE; background:#8C3E3E; font-weight:bold; padding:3px 8px;"
        if self.banner.text() != text:
            self.banner.setText(text)
        if self.banner.styleSheet() != style:
            self.banner.setStyleSheet(style)
        if self.banner.isHidden():
            self.banner.show()

    def _render_from_last(self) -> None:
        view = self._last_view or {}
        rows = self._filter(list(view.get("rows") or []))
        names = [str(row.get("name") or "") for row in rows]
        if names != self._names:
            self._build(rows)
            return
        self._paint(rows)

    def _filter(self, rows: list[dict]) -> list[dict]:
        text = self.search.text().strip().lower()
        only = self.only_box.isChecked()
        picked = []
        for row in rows:
            if only and not row.get("keep"):
                continue
            blob = f"{row.get('name') or ''}{row.get('contract') or ''}".lower()
            if text and text not in blob:
                continue
            picked.append(row)
        return picked

    def _fill_combo(self, box: QComboBox, items: list[str], current: str) -> None:
        labels = [box.itemText(index) for index in range(box.count())]
        if labels != items:
            box.blockSignals(True)
            box.clear()
            box.addItems(items)
            box.blockSignals(False)
        self._nudge(box, current)

    def _nudge_spin(self, box: QSpinBox, value: int) -> None:
        if self._spin_busy(box) or box.value() == value:
            return
        box.blockSignals(True)
        box.setValue(value)
        box.blockSignals(False)

    def _spin_busy(self, box: QSpinBox) -> bool:
        if box.hasFocus():
            return True
        inner = box.lineEdit()
        return inner is not None and inner.hasFocus()

    def _nudge(self, box: QComboBox, text: str) -> None:
        if not text or box.hasFocus() or box.currentText() == text:
            return
        index = box.findText(text)
        if index < 0:
            return
        box.blockSignals(True)
        box.setCurrentIndex(index)
        box.blockSignals(False)

    def _show_report(self, view: dict) -> None:
        title = str(view.get("report_title") or "")
        body = str(view.get("report_body") or "")
        if self.report_title.text() != title:
            self.report_title.setText(title)
        if self.report.toPlainText() != body:
            self.report.setPlainText(body)

    def _on_price(self, text: str) -> None:
        if self._building or not text:
            return
        self.host.set_price_mode(text)

    def _on_manual_lots(self, value: int) -> None:
        if self._building:
            return
        self.host.set_manual_lots(int(value))

    def _on_period(self, text: str) -> None:
        if self._building or not text:
            return
        self._reset_view()
        self._drawn = None
        self.host.set_period(text)

    def _on_only(self) -> None:
        if self._building:
            return
        self.host.set_only(self.only_box.isChecked())
        self._render_from_last()

    def _pin_report(self) -> None:
        if self._building:
            return
        self.host.pin_report(self.date_box.currentText(), self.session_box.currentText())

    def _trade_selected(self, side: str, kind: str) -> None:
        name = self._selected
        if not name and self._names:
            name = self._names[0]
        if not name:
            return
        if kind == "open":
            self.host.manual_open(name, side)
        else:
            self.host.manual_close(name, side)

    def _build(self, rows: list[dict]) -> None:
        self._building = True
        try:
            headers = [
                "名称", "合约", "手数", "信号", "开盘开仓", "持仓", "最新价", "涨跌",
                "共识", "支撑位", "压力位", "止损位", "状态",
            ]
            self.table.setColumnCount(len(headers))
            self.table.setHorizontalHeaderLabels(headers)
            self.table.setRowCount(len(rows))
            for index in range(len(rows)):
                self.table.setRowHeight(index, 38)
            self._names = []
            for index, row in enumerate(rows):
                name = str(row.get("name") or "")
                self._names.append(name)
                self._put_lots(index, name, int(row.get("lots") or 0))
                self._put_auction(index, name, bool(row.get("open_auction", True)))
                self._put_price(index, 9, name, "support", str(row.get("support") or ""))
                self._put_price(index, 10, name, "resist", str(row.get("resist") or ""))
                self._put_price(index, 11, name, "stop", str(row.get("stop") or ""))
            widths = [90, 110, 76, 56, 88, 110, 90, 148, 150, 96, 96, 96, 220]
            for index, width in enumerate(widths):
                self.table.setColumnWidth(index, width)
            if self._selected in self._names:
                self.table.setCurrentCell(self._names.index(self._selected), 0)
            elif self._names:
                self._selected = self._names[0]
                self.table.setCurrentCell(0, 0)
                self.host.set_selected(self._selected)
        finally:
            self._building = False
        self._paint(rows)
        self._refresh_chart()

    def _put_auction(self, row_index: int, name: str, on: bool) -> None:
        button = QPushButton("是" if on else "否")
        button.setFocusPolicy(Qt.NoFocus)
        button.setFixedHeight(30)
        self._style_auction(button, on)
        _no_menu(button)
        button.clicked.connect(lambda _checked=False, nm=name, btn=button: self._toggle_auction(nm, btn))
        self.table.setCellWidget(row_index, 4, button)

    def _style_auction(self, button: QPushButton, on: bool) -> None:
        if on:
            button.setStyleSheet(
                "background-color:#A84E4E;color:#F7EEEE;border:1px solid #7A3838;"
                "font-weight:bold;padding:0px 4px;font-size:14px;"
            )
        else:
            button.setStyleSheet(
                "background-color:#343B46;color:#C5CAD1;border:1px solid #5A6472;"
                "font-weight:bold;padding:0px 4px;font-size:14px;"
            )

    def _toggle_auction(self, name: str, button: QPushButton) -> None:
        if self._building:
            return
        on = self.host.toggle_auction(name)
        button.setText("是" if on else "否")
        self._style_auction(button, on)

    def _put_price(self, row_index: int, column: int, name: str, field: str, text: str) -> None:
        edit = QLineEdit(text)
        edit.setPlaceholderText("空")
        edit.setAlignment(Qt.AlignCenter)
        edit.setFixedHeight(30)
        _no_menu(edit)
        edit.editingFinished.connect(
            lambda nm=name, fd=field, box=edit: self._commit_price(nm, fd, box)
        )
        self.table.setCellWidget(row_index, column, edit)

    def _put_lots(self, row_index: int, name: str, lots: int) -> None:
        edit = QLineEdit("" if int(lots) <= 0 else str(int(lots)))
        edit.setPlaceholderText("空")
        edit.setAlignment(Qt.AlignCenter)
        edit.setFixedHeight(30)
        _no_menu(edit)
        edit.editingFinished.connect(lambda nm=name, box=edit: self._commit_lots(nm, box))
        self.table.setCellWidget(row_index, 2, edit)

    def _commit_lots(self, name: str, box: QLineEdit) -> None:
        if self._building:
            return
        raw = box.text().strip()
        if raw == "":
            self.host.set_lots(name, 0)
            return
        if raw.isdigit():
            self.host.set_lots(name, int(raw))
            return
        self.host.output(f"{name} 手数不是有效数字，未保存")

    def _commit_price(self, name: str, field: str, box: QLineEdit) -> None:
        if self._building:
            return
        self.host.set_level(name, field, box.text())

    def _paint(self, rows: list[dict]) -> None:
        columns = (
            (0, "name", "name_color"),
            (1, "contract", "contract_color"),
            (3, "signal", "signal_color"),
            (5, "pos", "pos_color"),
            (6, "last", "last_color"),
            (7, "chg", "chg_color"),
            (8, "consensus", "consensus_color"),
            (12, "state", "state_color"),
        )
        for row_index, row in enumerate(rows):
            if row_index >= self.table.rowCount():
                return
            lots_box = self.table.cellWidget(row_index, 2)
            if isinstance(lots_box, QLineEdit) and not lots_box.hasFocus():
                lots = int(row.get("lots") or 0)
                text = "" if lots <= 0 else str(lots)
                if lots_box.text() != text:
                    self._building = True
                    lots_box.setText(text)
                    self._building = False
            button = self.table.cellWidget(row_index, 4)
            if isinstance(button, QPushButton):
                on = bool(row.get("open_auction", True))
                text = "是" if on else "否"
                if button.text() != text:
                    button.setText(text)
                    self._style_auction(button, on)
            for column, key in ((9, "support"), (10, "resist"), (11, "stop")):
                edit = self.table.cellWidget(row_index, column)
                if isinstance(edit, QLineEdit) and not edit.hasFocus():
                    text = str(row.get(key) or "")
                    if edit.text() != text:
                        self._building = True
                        edit.setText(text)
                        self._building = False
            for column, key, color_key in columns:
                self._set_item(
                    row_index,
                    column,
                    str(row.get(key) or "—"),
                    str(row.get(color_key) or INK),
                )

    def _set_item(self, row_index: int, column: int, text: str, color: str) -> None:
        item = self.table.item(row_index, column)
        selected = row_index == self.table.currentRow()
        show = SELECT_FG if selected else color
        mark = f"{text}|{show}|{1 if selected else 0}"
        if item is None:
            item = QTableWidgetItem()
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            item.setTextAlignment(Qt.AlignCenter)
            item.setFont(QFont("Microsoft YaHei", 11))
            self.table.setItem(row_index, column, item)
        if item.data(Qt.UserRole) == mark:
            return
        item.setText(text)
        item.setForeground(QColor(show))
        item.setBackground(QColor(SELECT_BG if selected else ROW_BG))
        item.setData(Qt.UserRole, mark)

    def _on_current(self, row: int, _column: int, prev_row: int, _prev_col: int) -> None:
        if self._building or row == prev_row:
            return
        if 0 <= row < len(self._names):
            name = self._names[row]
            if name != self._selected:
                self._selected = name
                self._reset_view()
                self._drawn = None
                self.host.set_selected(name)
        if self._last_view:
            self._paint(self._filter(list(self._last_view.get("rows") or [])))
        self._refresh_chart()

    def _refresh_chart(self) -> None:
        try:
            payload = self.host.chart_view()
        except Exception:
            return
        title = str(payload.get("title") or "点一行，右边显示这个合约的K线")
        if self.chart_title.text() != title:
            self.chart_title.setText(title)
        key = payload.get("key")
        if key != self._chart_key:
            self._chart_key = key
            self._reset_view()
            self._drawn = None
            self._default_span = int(payload.get("span") or 120)
        rows = payload.get("rows")
        if not rows:
            if self._drawn != ("empty", key, payload.get("error")):
                self._drawn = ("empty", key, payload.get("error"))
                self._blank_chart()
            return
        last = rows["datetime"][-1]
        mark = (
            key,
            len(rows["close"]),
            str(last),
            rows["close"][-1],
            rows["volume"][-1],
            rows["open_interest"][-1],
            payload.get("support"),
            payload.get("resist"),
            payload.get("side"),
        )
        if mark == self._drawn:
            return
        if self._show_bars(rows, title, payload.get("support"), payload.get("resist"), str(payload.get("side") or "")):
            self._drawn = mark

    def _blank_chart(self) -> None:
        self._clear_marks()
        try:
            self.chart.candle.pictures = []
            self.chart.volume.pictures = []
            self.chart.candle.update()
            self.chart.volume.update()
            self.chart.bottom_chart_plot.setData([], pen="#C8CDD4")
        except Exception:
            pass

    def _clear_marks(self) -> None:
        for item in self._mark_items:
            try:
                self.chart.kline_plot_item.removeItem(item)
            except Exception:
                pass
        self._mark_items = []

    def _draw_marks(self, rows: dict, support, resist, side: str) -> None:
        try:
            self._clear_marks()
            self._levels = (
                float(support) if support else None,
                float(resist) if resist else None,
            )
            if support:
                self._add_line(float(support), (126, 176, 214))
            if resist:
                self._add_line(float(resist), (214, 164, 96))
            if side in ("多", "空") and rows.get("low") and rows.get("high"):
                font = QFont("Arial", 14)
                font.setBold(True)
                index = len(rows["low"]) - 1
                if side == "多":
                    self._add_text(index, float(rows["low"][-1]), "多", (224, 122, 122), font, (0.5, 0.0))
                else:
                    self._add_text(index, float(rows["high"][-1]), "空", (90, 186, 130), font, (0.5, 1.0))
        except Exception as exc:
            self.host._log_once("marks", f"图上标记失败: {exc}")

    def _add_line(self, price: float, color: tuple[int, int, int]) -> None:
        line = pg.InfiniteLine(
            pos=price,
            angle=0,
            pen=pg.mkPen(color=color, width=1, style=Qt.DashLine),
            movable=False,
        )
        line.setZValue(8)
        try:
            line.dataBounds = lambda *_args, **_kwargs: None
        except Exception:
            pass
        self.chart.kline_plot_item.addItem(line)
        self._mark_items.append(line)

    def _add_text(self, index: int, price: float, text: str, color, font: QFont, anchor) -> None:
        item = pg.TextItem(text=text, color=color, anchor=anchor)
        item.setFont(font)
        item.setZValue(20)
        item.setPos(index, price)
        item.dataBounds = lambda *_args, **_kwargs: None
        self.chart.kline_plot_item.addItem(item)
        self._mark_items.append(item)

    def _reset_view(self) -> None:
        self._follow_tail = True
        self._span = None
        self._applied = None
        self._keep_view = False

    def _hook_xrange(self) -> None:
        if self._x_hooked:
            return
        try:
            self.chart.kline_plot_item.getViewBox().sigXRangeChanged.connect(self._on_user_xrange)
            self._x_hooked = True
        except Exception:
            pass

    def _on_user_xrange(self, *_args) -> None:
        if self._range_hold:
            return
        try:
            x0, x1 = self.chart.kline_plot_item.getViewBox().viewRange()[0]
            width = float(x1) - float(x0)
            count = len(self.chart.datas)
        except Exception:
            return
        if width < 3:
            return
        self._span = width
        self._follow_tail = count <= 1 or float(x1) >= count - 0.8
        self._applied = (float(x0), float(x1))
        self._keep_view = True
        if self._last_rows:
            self._fit_price(self._last_rows)

    def _drop_auto_y(self) -> None:
        events = getattr(self.chart, "xrange_events", None) or {}
        pairs = (
            (self.chart.kline_plot_item, events.get("kline")),
            (self.chart.vol_plot_item, events.get("volume")),
            (self.chart.bottom_chart, events.get("bottom")),
        )
        for plot, slot in pairs:
            if slot is None:
                continue
            try:
                plot.getViewBox().sigXRangeChanged.disconnect(slot)
            except Exception:
                pass

    def _drop_kline_y(self) -> None:
        try:
            self.chart.kline_plot_item.getViewBox().sigXRangeChanged.disconnect(
                self.chart.xrange_events["kline"]
            )
        except Exception:
            pass

    def _fit_price(self, rows: dict) -> None:
        highs = rows.get("high") or []
        lows = rows.get("low") or []
        count = min(len(highs), len(lows))
        if count <= 0:
            return
        view = self.chart.kline_plot_item.getViewBox()
        try:
            x0, x1 = view.viewRange()[0]
            left = min(count - 1, max(0, int(float(x0))))
            right = min(count, max(left + 1, int(float(x1)) + 1))
            if self._follow_tail:
                right = count
            high = max(float(item) for item in highs[left:right])
            low = min(float(item) for item in lows[left:right])
            span = high - low
            if span <= 0:
                span = abs(high) * 0.01 or 1.0
            for level in self._levels:
                if level and low - span * 0.8 <= float(level) <= high + span * 0.8:
                    high = max(high, float(level))
                    low = min(low, float(level))
            pad = max(high - low, span) * 0.12
            self._range_hold += 1
            try:
                view.setYRange(low - pad, high + pad, padding=0)
                view.disableAutoRange(axis=pg.ViewBox.YAxis)
            finally:
                self._range_hold -= 1
        except Exception:
            pass

    def _remember_view(self, old_len: int, x0: float, x1: float) -> None:
        if not self._keep_view or old_len <= 1:
            self._follow_tail = True
            self._span = None
            return
        applied = self._applied
        if applied is not None and abs(x0 - applied[0]) < 0.8 and abs(x1 - applied[1]) < 0.8:
            return
        width = x1 - x0
        if width < 3:
            return
        self._span = width
        self._follow_tail = x1 >= old_len - 0.8

    def _apply_x(self, count: int, old_len: int, old_x0: float, old_x1: float) -> None:
        """贴着最新K线时只保留缩放宽度；看历史时整段窗口跟着新K线平移。右边界就是最后一根，再往右留会把这根裁掉。"""
        if count <= 0:
            return
        span = self._span if self._span and self._span >= 3 else min(float(count), float(self._default_span))
        span = min(max(span, 3.0), float(count))
        if self._follow_tail or old_len <= 1:
            right = float(count)
            left = max(0.0, right - span)
        else:
            delta = float(count - old_len)
            left = max(0.0, float(old_x0) + delta)
            right = max(left + 3.0, float(old_x1) + delta)
            if right > count:
                right = float(count)
                left = max(0.0, right - max(3.0, float(old_x1) - float(old_x0)))
        self._keep_view = True
        self._range_hold += 1
        try:
            for plot in (self.chart.kline_plot_item, self.chart.vol_plot_item, self.chart.bottom_chart):
                plot.setXRange(left, right, padding=0)
                plot.getViewBox().disableAutoRange()
            try:
                seen0, seen1 = self.chart.kline_plot_item.getViewBox().viewRange()[0]
                self._applied = (float(seen0), float(seen1))
            except Exception:
                self._applied = (left, right)
        finally:
            self._range_hold -= 1

    def _show_bars(self, rows: dict, title: str, support, resist, side: str) -> bool:
        try:
            frame = pd.DataFrame({
                "datetime": rows["datetime"],
                "open": rows["open"],
                "close": rows["close"],
                "low": rows["low"],
                "high": rows["high"],
                "volume": rows["volume"],
                "open_interest": rows["open_interest"],
            }).set_index("datetime")
            frame.index.name = "datetime"
            try:
                old_len = len(self.chart.datas)
            except Exception:
                old_len = 0
            try:
                x0, x1 = self.chart.kline_plot_item.getViewBox().viewRange()[0]
                x0, x1 = float(x0), float(x1)
            except Exception:
                x0, x1 = 0.0, float(old_len)
            self._remember_view(old_len, x0, x1)
            self._range_hold += 1
            try:
                self._drop_auto_y()
                self.chart.load_data(frame)
                self._drop_kline_y()
                self.chart.set_title(title)
                self.chart.plot_all()
                self._apply_x(len(frame), old_len, x0, x1)
                self._last_rows = rows
                self._levels = (
                    float(support) if support else None,
                    float(resist) if resist else None,
                )
                self._fit_price(rows)
                self._draw_marks(rows, support, resist, side)
            finally:
                self._range_hold = max(0, self._range_hold - 1)
            self._hook_xrange()
            return True
        except Exception as exc:
            self._range_hold = 0
            self.host._log_once("chart", f"K线图刷新失败: {exc}")
            return False


class Params(BaseParams):
    """开仓条件和风控在参数里改。报价、周期、开盘开仓和价位仍在窗口里。"""

    long_count: int = Field(default=4, title="开多数量")
    short_count: int = Field(default=4, title="开空数量")
    confidence: float = Field(default=0.0, title="置信度")
    night_on: bool = Field(default=True, title="暮夜")
    day_on: bool = Field(default=True, title="晨间")
    time_offset: int = Field(default=3, title="开仓偏移(秒)")
    room_check: bool = Field(default=True, title="检查距涨跌停")
    room_pct: float = Field(default=3.0, title="距涨跌停(%)")


class State(BaseState):
    """状态映射模型"""

    status: str = Field(default="等待启动", title="运行状态")
    expire_on: str = Field(default="", title="可用至")
    session_file: str = Field(default="", title="信号文件")
    qualified: str = Field(default="无", title="达到条件")
    holding: str = Field(default="空仓", title="本策略持仓")


class AI优选策略看板(BaseStrategy):
    """
    左边表格是当前时段的 AI 优选。点一行，左下看辉辉信号，右边看这个合约的 K 线。
    每个合约自己控制开盘开仓。支撑位、压力位、止损位在表格里改，写进本策略自己的映射表，马上生效。
    开盘开仓是「是」或空着：竞价、补开。改成「否」：只在填了这一侧开仓价时按价位开，没填就只手动。
    方向在进入时段时锁定。合约后面的手数改完马上按新手数，改成 0 或清空就不显示这个品种。已经挂出的委托不改。
    报价旁边的手数只给手动做多、做空、平多、平空。价位和开盘开仓不等下一时段。
    开多、开空、置信度、暮夜、晨间，以及开仓偏移和距涨跌停，都在策略参数里改，改完约 2 秒生效。
    自动单用涨跌停价，只平本策略记下的仓。点平多、平空会平账户上的投机仓，并且这一时段不再自动开回。
    映射表和盈亏记录在文档里的 AI优选策略看板 文件夹。保证金比例.csv 和策略 py 放在同一个目录。
    每天 15:00-16:00 按当日日K的成交量+持仓量换主力。当前合约已经最大，或和最大的并列，不改。
    这个品种还有本策略持仓或未完成委托时先不换，保证金比例可以先改。16:00 仍有仓就不换合约。
    保证金比例.csv 在策略文件同目录，按品种代码匹配。数值一样不改格子。
    本策略自己的开平仓平完后，往文档里的 AI优选策略看板 文件夹追加一行盈亏。窗口不展示。
    """

    def __init__(self) -> None:
        super().__init__()
        self.params_map = Params()
        self.state_map = State()
        self._lock = threading.RLock()
        self._api_lock = threading.RLock()
        self._keep_running = False
        self._closing = False
        self._window = None
        self._timer: threading.Timer | None = None
        self._investor = ""
        self._price_mode = "对手价"
        self._manual_lots = 1
        self._period = "日线"
        self._only = False
        self._selected = ""
        self._pin: tuple[str, str] | None = None
        self._want_report = ""
        self._files: list[dict[str, Any]] = []
        self._parsed: dict[str, dict[str, Any]] = {}
        self._map: dict[str, dict[str, Any]] = {}
        self._pools: list[dict[str, Any]] = []
        self._risk = _default_risk()
        self._rule_key: tuple | None = None
        self._sigs: dict[str, Any] = {}
        self._live: dict[str, Any] | None = None
        self._signal_session = "day"
        self._table: list[dict[str, Any]] = []
        self._by_iid: dict[str, dict[str, Any]] = {}
        self._quotes: dict[str, dict[str, Any]] = {}
        self._meta: dict[str, dict[str, Any]] = {}
        self._hold: dict[str, dict[str, int]] = {}
        self._book: dict[str, dict[str, Any]] = {}
        self._lock_key = ""
        self._locked: dict[str, dict[str, Any]] = {}
        self._dead: dict[str, str] = {}
        self._auction_used: set[str] = set()
        self._session_flat: set[str] = set()
        self._was_window: set[str] = set()
        self._orders: dict[int, dict[str, Any]] = {}
        self._working: set[int] = set()
        self._inflight: dict[str, dict[str, Any]] = {}
        self._early: dict[int, list[dict[str, Any]]] = {}
        self._seen: set[tuple[int, str]] = set()
        self._subs: set[tuple[str, str]] = set()
        self._watched: set[str] = set()
        self._sub_retry: dict[tuple[str, str], float] = {}
        self._ex_cache: dict[str, str] = {}
        self._busy: dict[str, float] = {}
        self._click: dict[tuple[str, str], float] = {}
        self._flat_hits: dict[tuple[str, str], int] = {}
        self._fill_at: dict[str, float] = {}
        self._zero_hits: dict[str, int] = {}
        self._zero_fund = 0
        self._logs: dict[str, float] = {}
        self._missing_logged: set[str] = set()
        self._file_at = 0.0
        self._pos_at = 0.0
        self._status_at = 0.0
        self._book_save_needed = False
        self._book_saved_at = 0.0
        self._night_cleared = False
        self._chart_force = False
        self._live_iid = ""
        self._live_style = ""
        self._live_bar: dict[str, Any] | None = None
        self._chart_cache: dict[str, Any] = {}
        self._chart_payload: dict[str, Any] = {
            "title": "点一行，右边显示这个合约的K线",
            "rows": None,
            "key": None,
            "support": None,
            "resist": None,
            "side": "",
            "error": "",
            "span": 120,
        }
        self._settings_path = ""
        self._book_path = ""
        self._notice_done = False
        self._notice_wait = 0
        self._dom_day = ""
        self._dom_done: set[str] = set()
        self._dom_wait: dict[str, float] = {}
        self._dom_reason: dict[str, str] = {}
        self._dom_replaced: list[str] = []
        self._dom_margin: list[str] = []
        self._dom_skipped: list[str] = []
        self._dom_retry_logged: set[str] = set()
        self._dom_summary = False
        self._dom_backup_day = ""
        self._margin_ref_day = ""
        self._margin_ref_cache: dict[str, str] | None = None
        self._pnl: dict[str, dict[str, Any]] = {}
        self._pnl_ready: list[tuple[str, str, list[Any], str]] = []
        self._pnl_lock = threading.Lock()

    def on_init(self) -> None:
        super().on_init()

    def on_start(self) -> None:
        self._keep_running = True
        self._closing = False
        try:
            self._investor = self.get_investor_data(1).investor_id
        except Exception as exc:
            self._investor = ""
            self.output(f"读取资金账号失败: {exc}")
        os.makedirs(board_dir(), exist_ok=True)
        self._ensure_config()
        self._settings_path = self._named_file("界面")
        self._book_path = self._named_file("持仓")
        self._load_settings()
        self._load_book()
        super().on_start()
        self._notice_done = False
        self._notice_wait = 0
        self.output(f"AI优选策略看板启动 报价{self._price_mode} 周期{self._period} 可用至{EXPIRE_DATE}")
        if _expired_now():
            self.output(f"已经超过使用日期 {EXPIRE_DATE}，开仓和平仓不会发单")
        self.output(f"映射表 {MAP_CSV}")
        self.output(f"盈亏记录 {PNL_CSV}")
        self.output(f"界面和持仓记录 {board_dir()}")
        with self._pnl_lock:
            self._repair_pnl_csv()
        self._queue_finished_pnl()
        self.output("每个合约单独看开盘开仓、支撑位、压力位、止损位。改完马上生效。合约后面的手数也马上按新的，已经挂出的委托不改。")
        self.output("每天 15:00-16:00 按当日成交量+持仓量换主力合约，并按保证金比例.csv 改保证金。本策略还有仓或未完成委托的品种先不换。")
        self._apply_params()
        self._fill_state()
        try:
            self.update_status_bar()
        except Exception:
            pass
        self._loop()
        bridge = _get_bridge()
        if bridge is None:
            self.output("界面线程没有启动，窗口打不开。自动开平仍会在后台跑")
            return
        bridge.open_sig.emit(self)

    def on_stop(self) -> None:
        self._keep_running = False
        self._closing = True
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._save_book()
        bridge = _BRIDGE if _qobject_alive(_BRIDGE) else None
        if bridge is not None:
            try:
                bridge.close_sig.emit(self)
            except RuntimeError:
                pass
        for exchange, instrument_id in list(self._subs):
            try:
                self.unsub_market_data(exchange, instrument_id)
            except Exception:
                pass
        self._subs.clear()
        super().on_stop()
        self.output("策略已停止。未成交委托还留在账户里")

    def on_tick(self, tick: TickData) -> None:
        super().on_tick(tick)
        if not self._keep_running:
            return
        instrument_id = str(tick.instrument_id or "")
        try:
            with self._lock:
                if instrument_id not in self._watched:
                    return
                old = self._quotes.get(instrument_id) or {}
                clock = datetime.now().time()
                night = clock >= dt_time(20, 0) or clock <= dt_time(3, 0)
                upper = self._keep_px(getattr(tick, "upper_limit_price", 0), old.get("upper"))
                lower = self._keep_px(getattr(tick, "lower_limit_price", 0), old.get("lower"))
                pre = _usable_px(getattr(tick, "pre_settlement_price", 0))
                if pre <= 0:
                    pre = _usable_px(getattr(tick, "pre_close_price", 0))
                if pre <= 0:
                    pre = _usable_px(old.get("pre"))
                self._quotes[instrument_id] = {
                    "last": self._keep_px(getattr(tick, "last_price", 0), old.get("last")),
                    "bid": self._keep_px(getattr(tick, "bid_price1", 0), old.get("bid")),
                    "ask": self._keep_px(getattr(tick, "ask_price1", 0), old.get("ask")),
                    "upper": upper,
                    "lower": lower,
                    "pre": pre,
                    "ts": time.time(),
                    "night": True if night else bool(old.get("night")),
                }
                meta = self._meta.setdefault(instrument_id, {})
                if upper > 0:
                    meta["upper"] = upper
                if lower > 0:
                    meta["lower"] = lower
                self._feed_live(instrument_id, tick)
        except Exception as exc:
            if self._keep_running:
                self.trading = True
            self._log_once("tick", f"行情处理异常，策略继续运行: {exc}")

    def _feed_live(self, iid: str, tick: TickData) -> None:
        """K 线接口只给已收盘的 K 线，正在走的这一根用 tick 自己拼。只拼当前选中的合约。"""
        if iid != self._live_iid or not self._live_style:
            return
        last = _usable_px(getattr(tick, "last_price", 0))
        if last <= 0:
            return
        oi = float(getattr(tick, "open_interest", 0) or 0)
        exchange = str(getattr(tick, "exchange", "") or "").upper()
        if not exchange:
            exchange = str(self._ex_cache.get(iid) or (self._by_iid.get(iid) or {}).get("exchange") or "").upper()
        now = datetime.now()
        if self._live_style == "D1":
            official = str(getattr(tick, "trading_day", "") or "")
            day = _daily_trading_day(official, now, exchange)
            # 郑商所夜盘交易日还停在上一交易日时，今开、最高、最低、总成交量仍是上一交易日的
            stale = exchange == "CZCE" and day != _compact_date(official)
            if stale:
                step = float(getattr(tick, "last_volume", 0) or 0)
                bar = self._live_bar
                if not bar or _compact_date(str(bar.get("day") or "")) != day:
                    self._live_bar = {
                        "day": day,
                        "open": last,
                        "high": last,
                        "low": last,
                        "close": last,
                        "volume": max(0.0, step),
                        "oi": oi,
                    }
                    return
                bar["high"] = max(float(bar["high"]), last)
                bar["low"] = min(float(bar["low"]), last)
                bar["close"] = last
                bar["volume"] = float(bar.get("volume") or 0) + max(0.0, step)
                if oi > 0:
                    bar["oi"] = oi
                return
            day_open = _usable_px(getattr(tick, "open_price", 0)) or last
            day_high = _usable_px(getattr(tick, "high_price", 0))
            day_low = _usable_px(getattr(tick, "low_price", 0))
            self._live_bar = {
                "day": day,
                "open": day_open,
                "high": max(day_high or last, last, day_open),
                "low": min(day_low or last, last, day_open),
                "close": last,
                "volume": float(getattr(tick, "volume", 0) or 0),
                "oi": oi,
            }
            return
        minutes = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60}.get(self._live_style)
        if not minutes:
            return
        moment = _as_time(getattr(tick, "datetime", None)) or now
        moment = _czce_night_moment(moment, now, exchange)
        if exchange and not in_trading_time(exchange, iid, moment):
            return
        if moment.second == 0 and moment.microsecond < 500000:
            moment -= timedelta(seconds=1)
        base = moment.replace(second=0, microsecond=0)
        total = base.hour * 60 + base.minute
        end = base.replace(hour=0, minute=0) + timedelta(minutes=(total // minutes + 1) * minutes)
        bar = self._live_bar
        step = float(getattr(tick, "last_volume", 0) or 0)
        if not bar or bar.get("end") != end:
            self._live_bar = {
                "end": end,
                "open": last,
                "high": last,
                "low": last,
                "close": last,
                "volume": max(0.0, step),
                "oi": oi,
            }
            return
        bar["high"] = max(bar["high"], last)
        bar["low"] = min(bar["low"], last)
        bar["close"] = last
        bar["volume"] += max(0.0, step)
        if oi > 0:
            bar["oi"] = oi

    def _merge_live(self, rows: dict | None, key) -> dict | None:
        bar = self._live_bar
        if not rows or not bar or not key or key[1] != self._live_iid or key[2] != self._live_style:
            return rows
        merged = {name: list(values) for name, values in rows.items()}
        last_time = merged["datetime"][-1]
        if self._live_style == "D1":
            day = _compact_date(bar.get("day") or "") or datetime.now().strftime("%Y%m%d")
            try:
                stamp = datetime.strptime(day, "%Y%m%d")
            except ValueError:
                return rows
            last_day = last_time.date() if isinstance(last_time, datetime) else None
            if last_day is not None and last_day > stamp.date():
                return rows
            replace = last_day == stamp.date()
        else:
            stamp = bar["end"]
            if isinstance(last_time, datetime) and last_time > stamp:
                return rows
            replace = isinstance(last_time, datetime) and last_time == stamp
        values = {
            "datetime": stamp,
            "open": bar["open"],
            "high": bar["high"],
            "low": bar["low"],
            "close": bar["close"],
            "volume": bar["volume"],
            "open_interest": bar["oi"] or merged["open_interest"][-1],
        }
        for name, value in values.items():
            if replace:
                if name == "open":
                    continue
                if name == "high":
                    value = max(value, merged["high"][-1])
                elif name == "low":
                    value = min(value, merged["low"][-1])
                elif name == "volume":
                    value = max(value, merged["volume"][-1])
                merged[name][-1] = value
            else:
                merged[name].append(value)
        return merged

    def on_order(self, order: OrderData) -> None:
        super().on_order(order)
        try:
            oid = int(order.order_id)
            with self._lock:
                info = self._orders.get(oid)
                if info is None:
                    return
                info["status"] = str(order.status or "")
                info["traded"] = max(int(info.get("traded") or 0), int(order.traded_volume or 0))
                if order.status in DONE_STATUS:
                    self._working.discard(oid)
                else:
                    self._working.add(oid)
        except Exception as exc:
            self._log_once("order", f"委托回报处理异常，策略继续运行: {exc}")

    def on_order_cancel(self, order: OrderData) -> None:
        super().on_order_cancel(order)
        try:
            oid = int(order.order_id)
            with self._lock:
                info = self._orders.get(oid)
                if info is None:
                    return
                self._working.discard(oid)
                traded = int(order.traded_volume or 0)
                if (
                    info.get("kind") == "open"
                    and info.get("auto")
                    and traded <= 0
                    and info.get("reason") in ("竞价", "补开")
                    and self._open_phase(datetime.now(), str(info.get("exchange") or ""))
                ):
                    self._auction_used.discard(str(info.get("iid") or ""))
                self._book_save_needed = True
        except Exception as exc:
            self._log_once("cancel", f"撤单回报处理异常，策略继续运行: {exc}")

    def on_trade(self, trade: TradeData) -> None:
        super().on_trade(trade)
        try:
            snap = _snap_trade(trade)
        except Exception as exc:
            self._log_once("trade", f"成交回报处理异常，策略继续运行: {exc}")
            return
        data = None
        with self._lock:
            self._take_trade(snap)
            if self._book_save_needed:
                data = self._book_dump()
                self._book_save_needed = False
                self._book_saved_at = time.time()
        self._flush_pnl()
        if data is not None:
            try:
                _write_json(self._book_path, data)
            except Exception as exc:
                self._log_once("save", f"持仓记录写入失败: {exc}")
                with self._lock:
                    self._book_save_needed = True

    def on_error(self, error: dict[str, str]) -> None:
        code = str((error or {}).get("errCode", ""))
        msg = str((error or {}).get("errMsg", "") or error)
        if self._keep_running:
            self.trading = True
        self._log_once(f"err{code}{msg[:40]}", f"报单错误，策略继续运行: {code} {msg}", 10)

    def build_window(self) -> None:
        self._window = BoardWindow(self)
        self._window.show()
        self._window.raise_()
        self._window.activateWindow()

    def close_window(self) -> None:
        self._closing = True
        win = self._window
        self._window = None
        if win is None:
            return
        try:
            win.close()
        except RuntimeError:
            pass

    def set_price_mode(self, mode: str) -> None:
        if mode not in PRICES:
            return
        with self._lock:
            self._price_mode = mode
            settings = self._settings_dump()
        self._write_settings(settings)

    def set_period(self, period: str) -> None:
        if period not in PERIOD_BY_LABEL:
            return
        with self._lock:
            if period == self._period:
                return
            self._period = period
            self._chart_force = True
            settings = self._settings_dump()
        self._write_settings(settings)

    def set_only(self, enabled: bool) -> None:
        with self._lock:
            self._only = bool(enabled)
            settings = self._settings_dump()
        self._write_settings(settings)

    def set_manual_lots(self, value: int) -> None:
        lots = min(999, max(1, int(value)))
        with self._lock:
            if lots == self._manual_lots:
                return
            self._manual_lots = lots
            settings = self._settings_dump()
        self._write_settings(settings)

    def set_lots(self, name: str, value: int) -> None:
        lots = min(999, max(0, int(value)))
        missing = False
        changed = False
        with self._lock:
            info = self._map.get(name)
            if info is None:
                missing = True
            elif int(info.get("lots") or 0) != lots:
                info["lots"] = lots
                iid = ""
                for row in self._table:
                    if row.get("name") == name:
                        row["map_lots"] = lots
                        iid = str(row.get("instrument_id") or "")
                locked = self._locked.get(iid) if iid else None
                if locked is not None:
                    locked["lots"] = lots
                    self._book_save_needed = True
                changed = True
        if missing:
            self.output(f"{name} 不在映射表里，手数没保存")
            return
        if not changed:
            return
        self._write_map()
        if lots <= 0:
            self.output(f"{name} 手数改为空，看板上不再显示。已经挂出的委托不改")
        else:
            self.output(f"{name} 手数改为{lots}，这一时段按新手数。已经挂出的委托不改")

    def toggle_auction(self, name: str) -> bool:
        cancel: list[int] = []
        with self._lock:
            info = self._map.get(name)
            row = next((item for item in self._table if item.get("name") == name), None)
            if info is None or row is None:
                self.output(f"{name} 不在映射表里，开盘开仓没改")
                return bool((row or {}).get("open_auction", True))
            on = not bool(info.get("open_auction", True))
            info["open_auction"] = on
            row["open_auction"] = on
            iid = str(row.get("instrument_id") or "")
            locked = self._locked.get(iid) or {}
            side = str(locked.get("side") or row.get("live_side") or "")
            if iid and not on:
                cancel = self._mark_cancel_auction(iid)
            elif iid and on and not self._uses_level(row, side) and self._in_open_span(
                datetime.now(), str(row.get("exchange") or "")
            ):
                self._auction_used.discard(iid)
        self._write_map()
        self._flush_cancels(cancel)
        self.output(f"{name} 开盘开仓改为{'是' if on else '否'}")
        if cancel:
            self.output(f"{name} 已撤销未成交的竞价和补开")
        return on

    def set_level(self, name: str, field: str, text: str) -> None:
        titles = {"support": "支撑位", "resist": "压力位", "stop": "止损位"}
        if field not in titles:
            return
        raw = str(text or "").strip()
        value = _to_level(raw)
        if raw and value is None:
            self.output(f"{name} {titles[field]}不是有效价格，未保存")
            return
        cancel: list[int] = []
        with self._lock:
            info = self._map.get(name)
            row = next((item for item in self._table if item.get("name") == name), None)
            if info is None or row is None:
                self.output(f"{name} 不在映射表里，{titles[field]}没保存")
                return
            if info.get(field) == value:
                return
            info[field] = value
            row[field] = value
            iid = str(row.get("instrument_id") or "")
            locked = self._locked.get(iid) or {}
            side = str(locked.get("side") or row.get("live_side") or "")
            opens_here = (field == "support" and side == "多") or (field == "resist" and side == "空")
            if iid and opens_here and value is not None:
                cancel = self._mark_cancel_auction(iid)
            elif iid and opens_here and row.get("open_auction", True) and self._in_open_span(
                datetime.now(), str(row.get("exchange") or "")
            ):
                self._auction_used.discard(iid)
        self._write_map()
        self._flush_cancels(cancel)
        self.output(f"{name} {titles[field]}改为{_fmt_level(value) or '空'}")
        if cancel:
            self.output(f"{name} 已改用价位开仓，撤销未成交的竞价和补开")

    def set_selected(self, name: str) -> None:
        with self._lock:
            if name == self._selected:
                return
            self._selected = name
            self._chart_force = True

    def pin_report(self, date_text: str, session: str) -> None:
        date = _compact_date(date_text)
        if not date or session not in (LABEL_MORNING, LABEL_NIGHT):
            return
        with self._lock:
            self._pin = (date, session)

    def unpin_report(self) -> None:
        with self._lock:
            self._pin = None

    def cancel_working(self) -> None:
        with self._lock:
            oids = self._mark_cancel(auto_open_only=False)
        if not oids:
            self.output("没有未成交委托")
            return
        self._flush_cancels(oids)
        self.output(f"撤销 {len(oids)} 笔未成交委托")

    def manual_open(self, name: str, side: str) -> None:
        try:
            self._manual(name, side, "open")
        except Exception as exc:
            if self._keep_running:
                self.trading = True
            self.output(f"开仓失败，策略继续运行: {exc}")

    def manual_close(self, name: str, side: str) -> None:
        try:
            self._manual(name, side, "close")
        except Exception as exc:
            if self._keep_running:
                self.trading = True
            self.output(f"平仓失败，策略继续运行: {exc}")

    def _row_visible(self, row: dict) -> bool:
        return int(row.get("map_lots") or 0) > 0

    def board_view(self) -> dict[str, Any]:
        with self._lock:
            shown = [row for row in self._table if self._row_visible(row)]
            rows = [self._view_row(row) for row in shown]
            rows.sort(key=lambda item: (
                -int(item.get("pos_lots") or 0),
                item["rank"],
                -float(item["conf"]),
                item["name"],
            ))
            long_n = sum(1 for row in shown if row.get("live_side") == "多")
            short_n = sum(1 for row in shown if row.get("live_side") == "空")
            live = self._live or {}
            if live:
                file_text = f"{live.get('session')} {_show_date(str(live.get('date') or ''))}"
            else:
                file_text = "无信号文件"
            report_date, report_session, report_title, report_body, historical = self._report_locked()
            dates = []
            seen = set()
            for item in sorted(self._files, key=lambda one: one["date"], reverse=True):
                shown = _show_date(item["date"])
                if shown not in seen:
                    seen.add(shown)
                    dates.append(shown)
            return {
                "expired": _expired_now(),
                "title": f"AI优选策略看板 {self.strategy_name or ''}".strip(),
                "summary": (
                    f"表格 {file_text} · 达到条件 多{long_n} 空{short_n} · "
                    f"报价{self._price_mode} · 账面 {self._book_text() or '空仓'}"
                ),
                "warn": self._warn_text(long_n + short_n),
                "price": self._price_mode,
                "manual_lots": self._manual_lots,
                "period": self._period,
                "only": self._only,
                "rows": rows,
                "dates": dates,
                "report_date": _show_date(report_date),
                "report_session": report_session,
                "report_title": report_title + ("  （不是当前交易用的那份）" if historical else ""),
                "report_body": report_body,
            }

    def chart_view(self) -> dict[str, Any]:
        with self._lock:
            payload = dict(self._chart_payload)
            payload["rows"] = self._merge_live(payload.get("rows"), payload.get("key"))
        return payload

    def _loop(self) -> None:
        if not self._keep_running:
            return
        try:
            self._beat()
        except Exception as exc:
            if self._keep_running:
                self.trading = True
            self._log_once("beat", f"循环异常，策略继续运行: {exc}")
        if self._keep_running:
            self._timer = threading.Timer(0.5, self._loop)
            self._timer.daemon = True
            self._timer.start()

    def _beat(self) -> None:
        now = time.time()
        if now - self._file_at >= 2:
            self._file_at = now
            self._reload_files()
        self._parse_wanted_report()
        self._clear_night_flag()
        self._calibrate_dominant(datetime.now().time())
        self._sync_subs()
        if now - self._pos_at >= 1:
            self._pos_at = now
            self._read_positions()
            self._reconcile_book()
        self._maybe_lock()
        self._auto_round()
        self._flush_pnl()
        self._pull_chart()
        if self._book_save_needed and now - self._book_saved_at >= 1:
            self._save_book()
        if now - self._status_at >= 1:
            self._status_at = now
            self._fill_state()
            try:
                if self.trading or self._keep_running:
                    self.update_status_bar()
            except Exception as exc:
                self._log_once("status", f"状态栏更新失败: {exc}")
        self._maybe_notice()

    def _maybe_notice(self) -> None:
        """每次启动提示一次：使用日期已过，或映射合约距离到期不足 5 天。"""
        if self._notice_done or not self._keep_running:
            return
        with self._lock:
            map_ready = "map" in self._sigs
        if not map_ready:
            self._notice_wait += 1
            if self._notice_wait < 6 and not _expired_now():
                return
        self._notice_done = True
        lines: list[str] = []
        if _expired_now():
            lines.append(f"已过使用日期 {EXPIRE_DATE}，不能开仓、不能平仓。")
        try:
            soon = self._expire_lines()
        except Exception as exc:
            soon = []
            self.output(f"检查合约到期日失败: {exc}")
        if soon:
            lines.append("以下合约距离到期不足 5 天：")
            lines.extend(soon[:30])
            if len(soon) > 30:
                lines.append(f"还有 {len(soon) - 30} 个")
        if not lines:
            return
        text = "\n".join(lines)
        self.output(text.replace("\n", " | "))
        bridge = _get_bridge()
        if bridge is None:
            return
        try:
            bridge.notice_sig.emit(text)
        except RuntimeError:
            pass

    def _expire_lines(self) -> list[str]:
        with self._lock:
            pairs: list[tuple[str, str, str]] = []
            seen: set[str] = set()
            for name, info in self._map.items():
                product = str(info.get("product") or "")
                month = str(info.get("month") or "")
                iid = f"{product}{month}" if product and month else ""
                canon = PRODUCT_CANON.get(product.upper()) if product else None
                exchange = canon[1] if canon else ""
                if not iid or not exchange or iid in seen:
                    continue
                seen.add(iid)
                pairs.append((str(name), exchange, iid))
            for iid, slot in self._book.items():
                if iid in seen:
                    continue
                if int(slot.get("long") or 0) <= 0 and int(slot.get("short") or 0) <= 0:
                    continue
                exchange = str(slot.get("exchange") or "") or str(self._ex_cache.get(iid) or "")
                if not exchange:
                    continue
                seen.add(iid)
                pairs.append((str(slot.get("name") or iid), exchange, iid))
        today = date.today()
        lines: list[str] = []
        for name, exchange, iid in pairs:
            try:
                with self._api_lock:
                    inst = self.get_instrument_data(exchange, iid)
            except Exception:
                continue
            expire = _parse_date(getattr(inst, "expire_date", "") if inst else "")
            if expire is None:
                continue
            days = (expire - today).days
            if days >= 5:
                continue
            label = f"{name} {iid}"
            if days < 0:
                lines.append(f"{label} 已过到期日 {abs(days)} 天")
            elif days == 0:
                lines.append(f"{label} 今天到期")
            else:
                lines.append(f"{label} 还有 {days} 天到期")
        return lines

    def _reload_files(self) -> None:
        changed = self._scan_files()
        if self._load_map():
            changed = True
        if self._apply_params():
            changed = True
        if self._load_live():
            changed = True
        if changed:
            self._compose()

    def _parse_wanted_report(self) -> None:
        with self._lock:
            path = str(self._want_report or "")
            live_path = (self._live or {}).get("path") or ""
        if not path or path == live_path:
            return
        self._refresh_parse(path)

    def _scan_files(self) -> bool:
        found: dict[tuple[str, str], dict[str, Any]] = {}
        changed = False
        try:
            names = os.listdir(RAW_DIR)
        except OSError:
            names = []
        for name in names:
            matched = FILE_RE.match(name)
            if not matched:
                continue
            path = os.path.join(RAW_DIR, name)
            sig = _file_sig(path)
            if sig is None:
                continue
            item = {
                "date": matched.group(2),
                "session": matched.group(1),
                "path": path,
                "mtime": sig[0],
            }
            key = (item["date"], item["session"])
            old = found.get(key)
            if old is None or item["mtime"] >= old["mtime"]:
                found[key] = item
        files = sorted(found.values(), key=lambda one: (one["date"], one["mtime"]))
        if [item["path"] for item in files] != [item["path"] for item in self._files]:
            changed = True
        self._files = files
        return changed

    def _refresh_parse(self, path: str) -> bool:
        if not path:
            return False
        sig = _file_sig(path)
        cached = self._parsed.get(path)
        if cached and cached.get("sig") == sig:
            return False
        try:
            names = self._parse_signal(path)
        except Exception as exc:
            self._log_once(path, f"读取{os.path.basename(path)}失败: {exc}")
            return False
        self._parsed[path] = {"sig": sig, "names": names}
        return True

    def _parse_signal(self, path: str) -> dict[str, dict[str, Any]]:
        raw = _read_csv(path)
        if not raw:
            return {}
        header = [str(cell).strip() if cell is not None else "" for cell in raw[0]]
        col_name = _find_col(header, ("名称", "品种", "品名"))
        col_sector = _find_col(header, ("板块",))
        col_dir = _find_col(header, ("方向",))
        col_conf = _find_col(header, ("置信度", "最大置信度"))
        col_model = _find_col(header, ("模型",))
        col_hit = _find_col(header, ("历史命中率", "命中率"))
        col_hui = _find_col(header, ("辉辉信号",))
        if col_name is None or col_dir is None or col_conf is None:
            raise ValueError(f"表头无法识别: {header}")
        grouped: dict[str, dict[str, Any]] = {}
        for line in raw[1:]:
            name = _cell(line, col_name)
            if not name:
                continue
            slot = grouped.setdefault(name, {
                "sector": "",
                "models": [],
                "scored": [],
                "huihui": "",
            })
            sector = _cell(line, col_sector)
            if sector and not slot["sector"]:
                slot["sector"] = sector
            direction = _parse_direction(_cell(line, col_dir))
            conf_text = _cell(line, col_conf)
            conf = _to_confidence(conf_text) if conf_text else 0.0
            model = _cell(line, col_model) or "模型"
            hit = _to_confidence(_cell(line, col_hit)) if _cell(line, col_hit) else 0.0
            slot["models"].append({
                "model": model,
                "direction": direction,
                "conf": conf,
                "hit": hit,
            })
            if direction is not None and conf_text:
                slot["scored"].append((direction, conf))
            hui = _cell(line, col_hui).strip()
            if hui and ("锦策" in model or not slot["huihui"]):
                slot["huihui"] = hui
        result = {}
        for name, slot in grouped.items():
            scored = slot["scored"]
            result[name] = {
                "sector": slot["sector"],
                "long": sum(1 for direction, _conf in scored if direction >= 1),
                "short": sum(1 for direction, _conf in scored if direction <= -1),
                "conf": max((conf for _direction, conf in scored), default=0.0),
                "model_n": len(scored),
                "models": slot["models"],
                "huihui": slot["huihui"].strip(),
            }
        return result

    def _load_map(self) -> bool:
        sig = _file_sig(MAP_CSV)
        if "map" in self._sigs and self._sigs["map"] == sig:
            return False
        self._sigs["map"] = sig
        if sig is None:
            if "map-missing" not in self._missing_logged:
                self._missing_logged.add("map-missing")
                self.output(f"映射表不存在: {MAP_CSV}")
            self._map = {}
            return True
        try:
            raw = _read_csv(MAP_CSV)
        except Exception as exc:
            self._log_once("map", f"映射表读取失败，沿用上一次: {exc}")
            return False
        parsed = self._parse_map(raw)
        if parsed is None:
            return False
        self._map = parsed
        return True

    def _parse_map(self, raw: list[list[Any]]) -> dict[str, dict[str, Any]] | None:
        if not raw or not _header_ok(raw[0]):
            self.output("映射表表头无法识别，沿用上一次")
            return None
        header = [str(cell).strip().replace("\x00", "") if cell is not None else "" for cell in raw[0]]
        col_name = _find_col(header, ("名称", "品种", "品名"))
        col_contract = _find_col(header, ("合约", "月份", "合约月份"))
        col_lots = _find_col(header, ("手数", "开仓手数"))
        col_night = _find_col(header, ("夜盘收盘时间", "夜盘收盘", "夜盘时间", "夜盘结束"))
        col_open = _find_col(header, ("开盘开仓",))
        col_support = _find_col(header, ("支撑位", "支撑"))
        col_resist = _find_col(header, ("压力位", "压力"))
        col_margin = _find_col(header, ("保证金比例", "保证金率"))
        col_stop = _find_col(header, ("止损位", "止损价", "止损价格"))
        col_tp = None
        for index, title in enumerate(header):
            if title == "止盈金额":
                col_tp = index
        if col_name is None or col_contract is None or col_lots is None:
            self.output(f"映射表缺少名称、合约或手数: {header[:8]}")
            return None
        result: dict[str, dict[str, Any]] = {}
        for line in raw[1:]:
            name = _cell(line, col_name)
            if not name:
                continue
            fields = _instrument_fields(_cell(line, col_contract))
            if fields is None:
                continue
            product, month = fields
            result[name] = {
                "product": product,
                "month": month,
                "lots": max(0, _to_int(_cell(line, col_lots))),
                "night_t": _parse_clock(_cell(line, col_night)),
                "night_text": _cell(line, col_night),
                "open_auction": _allows_auction(_cell(line, col_open)),
                "support": _to_level(_cell(line, col_support)),
                "resist": _to_level(_cell(line, col_resist)),
                "stop": _to_level(_cell(line, col_stop)),
                "margin": _parse_margin(_cell(line, col_margin)),
                "tp": _parse_money(_cell(line, col_tp)),
            }
        return result

    def _ensure_config(self) -> None:
        os.makedirs(board_dir(), exist_ok=True)
        try:
            if not os.path.isfile(MAP_CSV):
                _write_csv(MAP_CSV, [MAP_HEADER])
                self.output(f"映射表不存在，已在文档目录新建空表: {MAP_CSV}")
        except Exception as exc:
            self.output(f"新建映射表失败: {exc}")

    def _write_map(self) -> None:
        with self._lock:
            rows = [list(MAP_HEADER)]
            for name, info in self._map.items():
                rows.append([
                    name,
                    f"{info.get('product') or ''}{info.get('month') or ''}",
                    "" if int(info.get("lots") or 0) <= 0 else int(info.get("lots") or 0),
                    "是" if info.get("open_auction", True) else "否",
                    info.get("night_text") or "",
                    _fmt_level(info.get("support")),
                    _fmt_level(info.get("resist")),
                    _fmt_level(info.get("stop")),
                    _fmt_margin(info.get("margin")),
                    _fmt_money(info.get("tp")),
                ])
            error = ""
            try:
                _write_csv(MAP_CSV, rows)
            except Exception as exc:
                error = str(exc)
            else:
                self._sigs["map"] = _file_sig(MAP_CSV)
        if error:
            self._log_once("mapwrite", f"映射表写入失败: {error}")

    # ==================== 15:00 主力合约换月 ====================

    def _calibrate_dominant(self, now: dt_time) -> None:
        """15:00-16:00 每个品种查一次当日成交量+持仓量，不是最大就写回映射表。"""
        if self._weekend_idle_now(now):
            return
        today = date.today().isoformat()
        if now >= _DOM_END:
            if self._dom_day == today and not self._dom_summary:
                self._finish_dominant()
            return
        if now < _DOM_START:
            return
        if self._dom_day != today:
            self._dom_day = today
            self._dom_done = set()
            self._dom_wait = {}
            self._dom_reason = {}
            self._dom_replaced = []
            self._dom_margin = []
            self._dom_skipped = []
            self._dom_retry_logged = set()
            self._dom_summary = False
            self._margin_ref_day = ""
            self._margin_ref_cache = None
        if self._dom_summary:
            return
        if now <= dt_time(15, 15) and (self._book_has_position() or self._any_close_working()):
            return
        targets = self._dominant_targets()
        if not targets:
            return
        pending = [item for item in targets if item[0] not in self._dom_done]
        if not pending:
            self._finish_dominant()
            return
        now_ts = datetime.now().timestamp()
        chosen = next((item for item in pending if now_ts >= float(self._dom_wait.get(item[0]) or 0)), None)
        if chosen is None:
            return
        key, product, names = chosen
        try:
            self._calibrate_one_product(now, key, product, names)
        except Exception as exc:
            label = "、".join(names)
            self._dom_wait[key] = now_ts + _DOM_RETRY
            self._dom_note(key, "异常", f"{label} 主力合约校准失败，稍后重试: {exc}")

    def _finish_dominant(self) -> None:
        if self._dom_summary:
            return
        self._dom_summary = True
        targets = self._dominant_targets()
        if not targets and not self._dom_done:
            return
        left: list[str] = []
        for key, _product, names in targets:
            if key in self._dom_done:
                continue
            label = "、".join(names)
            left.append(f"{label} {self._dom_reason.get(key) or '未完成'}")
        checked = len(self._dom_done)
        replaced = len(self._dom_replaced)
        margin_n = len(self._dom_margin)
        if replaced and margin_n:
            self.output(f"主力合约校准结束，检查{checked}个品种，替换{replaced}个，保证金比例改了{margin_n}个")
        elif replaced:
            self.output(f"主力合约校准结束，检查{checked}个品种，替换{replaced}个")
        elif margin_n:
            self.output(f"主力合约校准结束，检查{checked}个品种，合约不用换，保证金比例改了{margin_n}个")
        else:
            self.output(f"主力合约校准结束，检查{checked}个品种，映射表合约已是当日成交量+持仓量最大")
        if self._dom_skipped:
            self.output("主力合约校准跳过：" + "；".join(self._dom_skipped))
        if left:
            self.output("主力合约校准未完成：" + "；".join(left))

    def _dom_note(self, key: str, reason: str, text: str) -> None:
        self._dom_reason[key] = reason
        token = f"{key}|{reason}"
        if token in self._dom_retry_logged:
            return
        self._dom_retry_logged.add(token)
        self.output(text)

    def _dominant_targets(self) -> list[tuple[str, str, list[str]]]:
        grouped: dict[str, tuple[str, list[str]]] = {}
        with self._lock:
            items = list(self._map.items())
        for name, info in items:
            product = str(info.get("product") or "")
            month = str(info.get("month") or "")
            if not product or not month:
                continue
            key = product.upper()
            slot = grouped.get(key)
            if slot is None:
                grouped[key] = (product, [str(name)])
            else:
                slot[1].append(str(name))
        return [(key, product, names) for key, (product, names) in grouped.items()]

    def _product_instruments(self, product: str) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        key = product.upper()
        with self._lock:
            infos = list(self._map.values())
        for info in infos:
            if str(info.get("product") or "").upper() != key:
                continue
            month = str(info.get("month") or "")
            prod = str(info.get("product") or "")
            if not prod or not month:
                continue
            iid = f"{prod}{month}"
            if iid.upper() in seen:
                continue
            seen.add(iid.upper())
            result.append(iid)
        return result

    def _book_has_position(self) -> bool:
        with self._lock:
            for slot in self._book.values():
                if int(slot.get("long") or 0) > 0 or int(slot.get("short") or 0) > 0:
                    return True
        return False

    def _still_holding(self, iid: str) -> bool:
        want = iid.upper()
        with self._lock:
            for held, slot in self._book.items():
                if str(held).upper() != want:
                    continue
                if int(slot.get("long") or 0) > 0 or int(slot.get("short") or 0) > 0:
                    return True
        return False

    def _orders_working(self, iid: str) -> bool:
        want = iid.upper()
        with self._lock:
            working = set(self._working)
            books = list(self._orders.items())
            inflight = list(self._inflight.values())
        for oid, info in books:
            if str(info.get("iid") or "").upper() == want and oid in working:
                return True
        for info in inflight:
            if str(info.get("iid") or "").upper() == want:
                return True
        return False

    def _any_close_working(self) -> bool:
        with self._lock:
            for oid, info in self._orders.items():
                if oid in self._working and info.get("kind") == "close":
                    return True
            for info in self._inflight.values():
                if info.get("kind") == "close":
                    return True
        return False

    def _product_busy(self, product: str) -> bool:
        for iid in self._product_instruments(product):
            if self._still_holding(iid) or self._orders_working(iid):
                return True
        return False

    @staticmethod
    def _weekend_idle_now(now: dt_time) -> bool:
        weekday = datetime.now().weekday()
        if weekday == 6:
            return True
        return weekday == 5 and now > dt_time(2, 30)

    def _list_futures(self, exchange: str, product: str) -> list[str]:
        seen: list[str] = []
        seen_up: set[str] = set()
        pattern = re.compile(rf"^{re.escape(product)}\d{{3,4}}$", re.IGNORECASE)
        for pid in (product, product.lower(), product.upper()):
            try:
                with self._api_lock:
                    data = self.get_instruments_by_product(exchange, pid, False)
            except Exception:
                continue
            group: list[Any] = []
            if isinstance(data, dict):
                if "1" in data or 1 in data:
                    group = list(data.get("1") or data.get(1) or [])
                else:
                    for value in data.values():
                        if isinstance(value, list):
                            group.extend(value)
            found = False
            for item in group:
                text = item.strip() if isinstance(item, str) else str(getattr(item, "instrument_id", "") or "")
                text = text.strip()
                if not text or not pattern.fullmatch(text) or text.upper() in seen_up:
                    continue
                seen_up.add(text.upper())
                seen.append(text)
                found = True
            if found:
                break
        return seen

    def _today_activity(self, exchange: str, iid: str) -> tuple[float, float] | None:
        with self._api_lock:
            rows = MarketCenter().get_kline_data(
                exchange=exchange,
                instrument_id=iid,
                style="D1",
                count=-5,
                simply=True,
            )
        today = date.today()
        found: tuple[float, float] | None = None
        for row in rows or []:
            day, vol, oi = _bar_activity(row)
            if day == today:
                found = (vol, oi)
        return found

    def _calibrate_one_product(self, now: dt_time, key: str, product: str, names: list[str]) -> None:
        label = "、".join(names)
        canon = PRODUCT_CANON.get(product.upper())
        exchange = canon[1] if canon else ""
        if not exchange:
            if not self._hold_margin(key, product, names, label):
                return
            self._dom_done.add(key)
            self._dom_skipped.append(f"{label} 找不到交易所")
            self.output(f"{label} 找不到交易所，跳过主力校准")
            return
        contracts = self._list_futures(exchange, product)
        if not contracts:
            if not self._hold_margin(key, product, names, label):
                return
            self._dom_done.add(key)
            self._dom_skipped.append(f"{label} 没有期货合约")
            self.output(f"{label} 没有查到期货合约，跳过主力校准")
            return
        currents = self._product_instruments(product)
        if self._product_busy(product):
            if not self._hold_margin(key, product, names, label):
                return
            self._dom_wait[key] = datetime.now().timestamp() + _DOM_RETRY
            shown = "/".join(currents) or product
            self._dom_note(key, "有持仓", f"{label} {shown} 还有持仓或未完成委托，稍后重试")
            return
        scored: list[tuple[str, float, float]] = []
        last_error = ""
        for iid in contracts:
            try:
                activity = self._today_activity(exchange, iid)
            except Exception as exc:
                last_error = str(exc)
                continue
            if activity is None:
                continue
            scored.append((iid, activity[0], activity[1]))
        late = now >= dt_time(15, 50)
        current_listed = {
            cur.upper() for cur in currents if any(iid.upper() == cur.upper() for iid in contracts)
        }
        scored_ids = {iid.upper() for iid, _vol, _oi in scored}
        if not scored and last_error:
            self._hold_margin(key, product, names, label)
            self._dom_wait[key] = datetime.now().timestamp() + _DOM_RETRY
            self._dom_note(key, "读取日K失败", f"{label} 读取当日日K失败，稍后重试: {last_error}")
            return
        if not scored or (not late and len(scored) * 2 < len(contracts)):
            self._hold_margin(key, product, names, label)
            self._dom_wait[key] = datetime.now().timestamp() + _DOM_RETRY
            self._dom_note(key, "日K未齐", f"{label} 当日日K还没齐，稍后重试")
            return
        if current_listed and not current_listed <= scored_ids and not late:
            self._hold_margin(key, product, names, label)
            self._dom_wait[key] = datetime.now().timestamp() + _DOM_RETRY
            self._dom_note(key, "当前合约日K未就绪", f"{label} 当前合约的当日日K还没有，稍后重试")
            return
        best = max(scored, key=lambda item: (item[1] + item[2], item[1], item[2]))
        best_iid = best[0]
        best_score = best[1] + best[2]
        if best_score <= 0:
            self._hold_margin(key, product, names, label)
            self._dom_wait[key] = datetime.now().timestamp() + _DOM_RETRY
            self._dom_note(key, "成交量和持仓量为0", f"{label} 当日成交量和持仓量都是0，稍后重试")
            return
        current_score: float | None = None
        for iid, vol, oi in scored:
            if any(iid.upper() == cur.upper() for cur in currents):
                score = vol + oi
                current_score = score if current_score is None else max(current_score, score)
        current_is_best = bool(currents) and all(
            any(iid.upper() == cur.upper() and vol + oi >= best_score for iid, vol, oi in scored)
            for cur in currents
        )
        margin_text = self._pending_margin_text(product, names)
        margin_shift = self._margin_shift_text(product, margin_text) if margin_text else ""
        keep_contract = current_is_best or (currents and all(cur.upper() == best_iid.upper() for cur in currents))
        if keep_contract:
            if margin_text and not self._commit_margin(key, product, label, margin_text):
                return
            self._dom_done.add(key)
            return
        reason_before = self._dom_reason.get(key)
        status = self._write_map_calibration(product, best_iid, margin_text or None)
        if status == "fail":
            self._dom_wait[key] = datetime.now().timestamp() + _DOM_RETRY
            if self._dom_reason.get(key) == reason_before:
                self._dom_note(key, "写入失败", f"{label} 映射表写入失败，稍后重试")
            return
        self._dom_done.add(key)
        if status != "changed":
            return
        old_txt = "/".join(currents) or "空"
        old_score = _qty_text(current_score) if current_score is not None else "无"
        shown = _style_contract(old_txt.split("/")[0], best_iid, False)
        msg = f"{label} {old_txt}→{shown}（成交量+持仓 {old_score}→{_qty_text(best_score)}）"
        if margin_text:
            msg += f"，保证金 {margin_shift}"
            self._dom_margin.append(f"{label} 保证金 {margin_shift}")
        self._dom_replaced.append(msg)
        self.output(f"主力合约校准 {msg}")
        self._compose()
        with self._lock:
            if self._selected in names:
                self._chart_force = True

    def _margin_ref(self) -> dict[str, str]:
        """策略目录里的保证金比例.csv。键是品种代码大写，或 name:名称。值是文件里的原文。"""
        today = date.today().isoformat()
        if self._margin_ref_cache is not None and self._margin_ref_day == today:
            return self._margin_ref_cache
        self._margin_ref_day = today
        table: dict[str, str] = {}
        path = MARGIN_RATIO_CSV
        if not os.path.isfile(path):
            self._dom_note("margin-file", "没有文件", f"未找到{path}，本次不校准保证金比例")
            self._margin_ref_cache = table
            return table
        try:
            rows, _encoding = _read_csv_encoded(path)
        except Exception as exc:
            self._dom_note("margin-file", "读取失败", f"读取保证金比例文件失败: {exc}")
            self._margin_ref_cache = table
            return table
        if not rows:
            self._margin_ref_cache = table
            return table
        header = [str(x).strip().replace("\x00", "") if x is not None else "" for x in rows[0]]
        col_name = _find_col(header, ("名称", "品种", "品名"))
        col_contract = _find_col(header, ("合约", "合约代码", "品种代码"))
        col_margin = _find_col(header, ("保证金比例", "保证金率"))
        if col_margin is None:
            self._dom_note("margin-file", "无列", f"{os.path.basename(path)} 没有保证金比例列，本次不校准保证金比例")
            self._margin_ref_cache = table
            return table
        for line in rows[1:]:
            text = _cell(line, col_margin)
            if _parse_margin(text) <= 0:
                continue
            name = _cell(line, col_name)
            contract = _cell(line, col_contract)
            product = ""
            if re.fullmatch(r"[A-Za-z]+", contract):
                product = contract
            elif contract:
                parsed = _instrument_fields(contract)
                if parsed:
                    product = parsed[0]
                else:
                    matched = re.match(r"^([A-Za-z]+)", contract)
                    product = matched.group(1) if matched else ""
            if product:
                table[product.upper()] = text
            if name:
                table[f"name:{name}"] = text
        self._margin_ref_cache = table
        return table

    def _lookup_margin_text(self, product: str, names: list[str]) -> str:
        ref = self._margin_ref()
        found = ref.get(product.upper())
        if found:
            return found
        for name in names:
            found = ref.get(f"name:{name}")
            if found:
                return found
        return ""

    def _map_ratios(self, product: str) -> list[float]:
        key = product.upper()
        ratios: list[float] = []
        with self._lock:
            infos = list(self._map.values())
        for info in infos:
            if str(info.get("product") or "").upper() != key:
                continue
            try:
                ratios.append(float(info.get("margin") or 0))
            except (TypeError, ValueError):
                ratios.append(0.0)
        return ratios

    def _pending_margin_text(self, product: str, names: list[str]) -> str:
        """映射表和保证金文件数值不同时，返回文件里的原文。"""
        file_text = self._lookup_margin_text(product, names)
        file_ratio = _parse_margin(file_text)
        if file_ratio <= 0:
            return ""
        ratios = self._map_ratios(product)
        if ratios and all(abs(ratio - file_ratio) <= 1e-6 for ratio in ratios):
            return ""
        return file_text

    def _margin_shift_text(self, product: str, margin_text: str) -> str:
        shown: list[str] = []
        for ratio in self._map_ratios(product):
            text = _fmt_margin(ratio) or "未填"
            if text not in shown:
                shown.append(text)
        old = "/".join(shown) if shown else "未填"
        return f"{old}→{margin_text.strip()}"

    def _hold_margin(self, key: str, product: str, names: list[str], label: str) -> bool:
        """合约还不能换时，保证金不一致就先改。写失败返回 False。"""
        margin_text = self._pending_margin_text(product, names)
        if not margin_text:
            return True
        return self._commit_margin(key, product, label, margin_text)

    def _commit_margin(self, key: str, product: str, label: str, margin_text: str) -> bool:
        shift = self._margin_shift_text(product, margin_text)
        reason_before = self._dom_reason.get(key)
        status = self._write_map_calibration(product, None, margin_text)
        if status == "fail":
            self._dom_wait[key] = datetime.now().timestamp() + _DOM_RETRY
            if self._dom_reason.get(key) == reason_before:
                self._dom_note(key, "保证金写入失败", f"{label} 保证金比例写入失败，稍后重试")
            return False
        if status == "changed":
            msg = f"{label} 保证金 {shift}"
            self._dom_margin.append(msg)
            self.output(f"主力合约校准 {msg}")
            self._compose()
        return True

    def _write_map_calibration(self, product: str, new_id: str | None, margin_text: str | None) -> str:
        path = MAP_CSV
        notes: list[str] = []
        status = "fail"
        with self._lock:
            try:
                rows, encoding = _read_csv_encoded(path)
            except Exception as exc:
                self._dom_keep(notes, product.upper(), "读取失败", f"读取映射表失败，未能替换合约: {exc}")
                rows = []
                encoding = "utf-8-sig"
            if rows:
                status, save_error = self._rewrite_map_rows(path, rows, encoding, product, new_id, margin_text, notes)
            else:
                save_error = ""
                if status == "fail" and not notes:
                    status = "fail"
        for text in notes:
            self.output(text)
        if save_error:
            self.output(save_error)
        return status

    def _rewrite_map_rows(
        self,
        path: str,
        rows: list[list[Any]],
        encoding: str,
        product: str,
        new_id: str | None,
        margin_text: str | None,
        notes: list[str],
    ) -> tuple[str, str]:
        header = [str(x).strip().replace("\x00", "") if x is not None else "" for x in rows[0]]
        col_product = _find_col(header, ("合约代码", "品种代码"))
        col_contract = _find_col(header, ("合约", "月份", "合约月份"))
        if new_id and col_contract is None and col_product is None:
            self._dom_keep(notes, product.upper(), "无合约列", "映射表没有合约列，无法校准")
            return "fail", ""
        col_margin = _find_col(header, ("保证金比例", "保证金率"))
        if margin_text and col_margin is None:
            self._dom_keep(notes, "margin-col", "无保证金列", "映射表没有保证金比例列，无法校准保证金")
            margin_text = None
            if not new_id:
                return "fail", ""
        key = product.upper()
        changed = False
        matched = False
        for index in range(1, len(rows)):
            line = list(rows[index])
            parsed = self._line_product_month(header, line)
            if parsed is None or parsed[0].upper() != key:
                continue
            matched = True
            if new_id:
                product_text = _cell(line, col_product) if col_product is not None else ""
                contract_text = _cell(line, col_contract) if col_contract is not None else ""
                both = bool(product_text) and bool(contract_text) and col_product is not None
                month_only = bool(contract_text) and contract_text.isdigit()
                if both and re.fullmatch(r"[A-Za-z]+", product_text) and re.fullmatch(r"[A-Za-z]+\d+", contract_text):
                    month_only = True
                old_cell = contract_text if col_contract is not None else product_text
                new_cell = _style_contract(old_cell or f"{parsed[0]}{parsed[1]}", new_id, month_only)
                target_col = col_contract if col_contract is not None else col_product
                if target_col is not None and old_cell.upper() != new_cell.upper():
                    while len(line) <= target_col:
                        line.append("")
                    line[target_col] = new_cell
                    changed = True
            if margin_text and col_margin is not None:
                old_margin = _cell(line, col_margin)
                if abs(_parse_margin(old_margin) - _parse_margin(margin_text)) > 1e-6:
                    while len(line) <= col_margin:
                        line.append("")
                    line[col_margin] = margin_text.strip()
                    changed = True
            rows[index] = line
        if not matched:
            self._dom_keep(notes, key, "表里没有这个品种", f"{product} 映射表里没有可替换的合约行")
            return "fail", ""
        if not changed:
            return "same", ""
        saved, save_error = self._save_calibrated_csv(path, rows, encoding)
        if not saved:
            return "fail", save_error
        self._patch_map_memory(product, new_id, margin_text)
        self._sigs["map"] = _file_sig(MAP_CSV)
        return "changed", ""

    def _dom_keep(self, notes: list[str], key: str, reason: str, text: str) -> None:
        self._dom_reason[key] = reason
        token = f"{key}|{reason}"
        if token in self._dom_retry_logged:
            return
        self._dom_retry_logged.add(token)
        notes.append(text)

    def _patch_map_memory(self, product: str, new_id: str | None, margin_text: str | None) -> None:
        key = product.upper()
        new_month = ""
        if new_id:
            parsed = _instrument_fields(new_id)
            if parsed:
                new_month = parsed[1]
        ratio = _parse_margin(margin_text or "")
        for info in self._map.values():
            if str(info.get("product") or "").upper() != key:
                continue
            if new_month:
                info["month"] = new_month
            if margin_text and ratio > 0:
                info["margin"] = ratio

    def _line_product_month(self, header: list[str], line: list[Any]) -> tuple[str, str] | None:
        col_product = _find_col(header, ("合约代码", "品种代码"))
        col_contract = _find_col(header, ("合约", "月份", "合约月份"))
        product = _cell(line, col_product) if col_product is not None else ""
        contract = _cell(line, col_contract) if col_contract is not None else ""
        if product and contract:
            parsed: tuple[str, str] | None = (product, contract)
        elif contract:
            parsed = _instrument_fields(contract)
        else:
            return None
        if parsed is None:
            return None
        prod, month = parsed
        if re.fullmatch(r"[A-Za-z]+\d+", str(month)):
            inner = _instrument_fields(str(month))
            if inner:
                prod, month = inner
        if not re.fullmatch(r"[A-Za-z]+", str(prod)) or not re.fullmatch(r"\d{3,4}", str(month)):
            return None
        return str(prod), str(month)

    def _save_calibrated_csv(self, path: str, rows: list[list[Any]], encoding: str) -> tuple[bool, str]:
        folder = os.path.dirname(path) or board_dir()
        day = date.today().strftime("%Y%m%d")
        backup = os.path.join(folder, f"AI优选策略看板映射表_校准前_{day}.csv")
        if self._dom_backup_day != day:
            try:
                if not os.path.isfile(backup):
                    shutil.copy2(path, backup)
                self._dom_backup_day = day
            except OSError as exc:
                return False, f"映射表校准备份失败: {exc}"
        last_exc: Exception | None = None
        for attempt in range(5):
            tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.{attempt}.tmp"
            try:
                with open(tmp, "w", newline="", encoding=encoding) as handle:
                    csv.writer(handle).writerows(rows)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp, path)
                return True, ""
            except OSError as exc:
                last_exc = exc
                winerror = getattr(exc, "winerror", None)
                busy = isinstance(exc, PermissionError) or winerror in (5, 32) or exc.errno in (13, 32)
                if attempt < 4 and busy:
                    threading.Event().wait(0.05 * (attempt + 1))
                    continue
                break
            finally:
                if os.path.isfile(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
        return False, f"写回映射表失败: {last_exc}"

    def _rules(self) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            long_n = int(self.params_map.long_count)
        except (TypeError, ValueError):
            long_n = 0
        try:
            short_n = int(self.params_map.short_count)
        except (TypeError, ValueError):
            short_n = 0
        pool = {
            "long": max(0, long_n),
            "short": max(0, short_n),
            "conf": _to_confidence(self.params_map.confidence),
            "night": bool(self.params_map.night_on),
            "day": bool(self.params_map.day_on),
        }
        risk = _clean_risk({
            "time_offset": self.params_map.time_offset,
            "room_check": self.params_map.room_check,
            "room_pct": self.params_map.room_pct,
        })
        return pool, risk

    def _apply_params(self) -> bool:
        """参数变了就换开仓条件和风控。已经锁定的方向和手数不在这里解开。"""
        pool, risk = self._rules()
        sign = (
            pool["long"],
            pool["short"],
            round(float(pool["conf"]), 4),
            pool["night"],
            pool["day"],
            risk["time_offset"],
            bool(risk["room_check"]),
            round(float(risk["room_pct"]), 4),
        )
        if sign == self._rule_key:
            return False
        first = self._rule_key is None
        prev = dict(self._risk)
        self._rule_key = sign
        self._pools = [pool]
        self._risk = risk
        if not first and prev != risk:
            with self._lock:
                for iid, reason in list(self._dead.items()):
                    if reason == "距涨跌停太近":
                        self._dead.pop(iid, None)
        room = (
            f"距涨跌停不足{risk['room_pct']:g}%不开"
            if risk["room_check"] and risk["room_pct"] > 0
            else "不检查距涨跌停"
        )
        self.output(
            f"条件 开多{pool['long']} 开空{pool['short']} "
            f"置信{pool['conf']:.2f} 暮夜{'开' if pool['night'] else '关'} "
            f"晨间{'开' if pool['day'] else '关'}；风控偏移{risk['time_offset']}秒，{room}"
        )
        return True

    def _load_live(self) -> bool:
        moment, label = _signal_day(datetime.now())
        date = moment.strftime("%Y%m%d")
        self._signal_session = "night" if label == LABEL_NIGHT else "day"
        choices = [item for item in self._files if item["date"] == date and item["session"] == label]
        live = max(choices, key=lambda item: item["mtime"]) if choices else None
        old = (self._live or {}).get("path")
        new = (live or {}).get("path")
        self._live = live
        if live is None and f"nofile{date}{label}" not in self._missing_logged:
            self._missing_logged.add(f"nofile{date}{label}")
            self.output(f"没有找到 {label}{date}.csv")
        if self._live and self._refresh_parse(self._live["path"]):
            return True
        return old != new

    def _compose(self) -> None:
        with self._lock:
            book = {iid: dict(slot) for iid, slot in self._book.items()}
            map_rows = dict(self._map)
            live_path = (self._live or {}).get("path")
            parsed = dict((self._parsed.get(live_path) or {}).get("names") or {}) if live_path else {}
        source: dict[str, dict[str, Any]]
        if parsed:
            source = parsed
        else:
            source = {
                name: {"sector": "", "long": 0, "short": 0, "conf": 0.0, "model_n": 0}
                for name in map_rows
            }
        rows = []
        seen = set()
        for name, sig in source.items():
            rows.append(self._make_row(name, map_rows.get(name) or {}, sig))
            seen.add(name)
        for iid, slot in book.items():
            if any(row["instrument_id"] == iid for row in rows):
                continue
            if int(slot.get("long") or 0) <= 0 and int(slot.get("short") or 0) <= 0:
                continue
            name = str(slot.get("name") or iid)
            if name in seen:
                continue
            row = self._make_row(name, map_rows.get(name) or {}, {
                "sector": "", "long": 0, "short": 0, "conf": 0.0, "model_n": 0,
            })
            if not row["instrument_id"]:
                row["instrument_id"] = iid
                row["exchange"] = str(slot.get("exchange") or "")
            rows.append(row)
        table = rows
        by_iid = {row["instrument_id"]: row for row in rows if row.get("instrument_id")}
        with self._lock:
            self._table = table
            self._by_iid = by_iid

    def _make_row(self, name: str, info: dict[str, Any], sig: dict[str, Any]) -> dict[str, Any]:
        product = str(info.get("product") or "")
        month = str(info.get("month") or "")
        instrument_id = f"{product}{month}" if product and month else ""
        exchange = ""
        if instrument_id:
            found = PRODUCT_CANON.get(product.upper())
            exchange = found[1] if found else self._exchange_of(instrument_id)
        session = self._signal_session
        pool = self._match_pool(session)
        long_n = int(sig.get("long") or 0)
        short_n = int(sig.get("short") or 0)
        conf = float(sig.get("conf") or 0)
        side = self._qualify(long_n, short_n, conf, pool)
        return {
            "name": name,
            "sector": str(sig.get("sector") or ""),
            "exchange": exchange,
            "instrument_id": instrument_id,
            "map_lots": int(info.get("lots") or 0),
            "support": info.get("support"),
            "resist": info.get("resist"),
            "stop": info.get("stop"),
            "tp": float(info.get("tp") or 0),
            "night_t": info.get("night_t"),
            "open_auction": bool(info.get("open_auction", True)),
            "margin": float(info.get("margin") or 0),
            "long": long_n,
            "short": short_n,
            "conf": conf,
            "model_n": int(sig.get("model_n") or 0),
            "live_side": side,
            "note": self._qualify_note(long_n, short_n, conf, pool, side),
        }

    def _exchange_of(self, instrument_id: str) -> str:
        cached = self._ex_cache.get(instrument_id)
        if cached is not None:
            return cached
        for exchange in EXCHANGES:
            try:
                with self._api_lock:
                    inst = self.get_instrument_data(exchange, instrument_id)
                if inst and getattr(inst, "instrument_id", ""):
                    self._ex_cache[instrument_id] = exchange
                    return exchange
            except Exception:
                continue
        self._ex_cache[instrument_id] = ""
        return ""

    def _match_pool(self, session: str) -> dict[str, Any] | None:
        for pool in self._pools:
            if session == "night" and not pool.get("night"):
                continue
            if session == "day" and not pool.get("day"):
                continue
            return pool
        return None

    @staticmethod
    def _qualify(long_n: int, short_n: int, conf: float, pool: dict | None) -> str:
        if pool is None:
            return ""
        long_ok = long_n >= int(pool["long"]) and conf >= float(pool["conf"])
        short_ok = short_n >= int(pool["short"]) and conf >= float(pool["conf"])
        if long_ok and short_ok:
            if long_n > short_n:
                return "多"
            if short_n > long_n:
                return "空"
            return ""
        if long_ok:
            return "多"
        if short_ok:
            return "空"
        return ""

    @staticmethod
    def _qualify_note(long_n: int, short_n: int, conf: float, pool: dict | None, side: str) -> str:
        if side:
            return ""
        if pool is None:
            return "这个时段参数设为不开"
        bits = []
        if long_n < int(pool["long"]):
            bits.append(f"多{long_n}个，要{int(pool['long'])}")
        if short_n < int(pool["short"]):
            bits.append(f"空{short_n}个，要{int(pool['short'])}")
        if conf < float(pool["conf"]) and (long_n >= int(pool["long"]) or short_n >= int(pool["short"])):
            bits.append(f"置信{conf:.2f}，要{float(pool['conf']):.2f}")
        if not bits:
            return "多空数量一样，不开"
        return "；".join(bits)

    def _sync_subs(self) -> None:
        with self._lock:
            want = []
            seen = set()
            for row in self._table:
                if row.get("exchange") and row.get("instrument_id"):
                    key = (row["exchange"], row["instrument_id"])
                    if key not in seen:
                        seen.add(key)
                        want.append(key)
            for iid, slot in self._book.items():
                exchange = str(slot.get("exchange") or "")
                if exchange and iid:
                    key = (exchange, iid)
                    if key not in seen:
                        seen.add(key)
                        want.append(key)
            extra = [key for key in self._subs if key not in seen]
        for key in want:
            if key not in self._subs:
                self._subscribe(key)
        for key in extra:
            self._unsubscribe(key)

    def _subscribe(self, key: tuple[str, str]) -> None:
        if time.time() < self._sub_retry.get(key, 0):
            return
        exchange, instrument_id = key
        try:
            with self._api_lock:
                inst = self.get_instrument_data(exchange, instrument_id)
            tick = float(getattr(inst, "price_tick", 0) or 0) if inst else 0
            if tick <= 0:
                self._sub_retry[key] = time.time() + 20
                self._log_once(str(key), f"{exchange}.{instrument_id} 合约信息无效，20秒后再订")
                return
            with self._api_lock:
                self.sub_market_data(exchange, instrument_id)
        except Exception as exc:
            self._sub_retry[key] = time.time() + 20
            self._log_once(str(key), f"订阅{exchange}.{instrument_id}失败: {exc}")
            return
        size = float(getattr(inst, "size", 0) or 0) if inst else 0
        upper = float(getattr(inst, "upper_limit_price", 0) or 0) if inst else 0
        lower = float(getattr(inst, "lower_limit_price", 0) or 0) if inst else 0
        with self._lock:
            self._subs.add(key)
            self._watched.add(instrument_id)
            meta = self._meta.setdefault(instrument_id, {})
            meta.update({
                "tick": tick,
                "size": size,
                "digits": _digits(tick),
                "exchange": exchange,
            })
            if upper > 0:
                meta["upper"] = upper
            if lower > 0:
                meta["lower"] = lower

    def _unsubscribe(self, key: tuple[str, str]) -> None:
        exchange, instrument_id = key
        try:
            with self._api_lock:
                self.unsub_market_data(exchange, instrument_id)
        except Exception as exc:
            self._log_once(f"unsub{key}", f"退订{exchange}.{instrument_id}失败: {exc}")
        with self._lock:
            self._subs.discard(key)
            self._watched.discard(instrument_id)

    def _read_positions(self) -> None:
        with self._lock:
            instruments = [row["instrument_id"] for row in self._table if row.get("instrument_id")]
            for iid in self._book:
                if iid not in instruments:
                    instruments.append(iid)
        if not instruments:
            return
        try:
            with self._api_lock:
                book = self.get_all_position(simple=True)
                investor = self._investor or self.get_investor_data(1).investor_id
        except Exception as exc:
            self._log_once("pos", f"读取持仓失败，策略继续运行: {exc}")
            return
        if not isinstance(book, dict) or not book:
            self._log_once("pos-empty", "持仓查询是空的，这轮不改持仓")
            return
        if investor not in book and len(book) == 1:
            investor = next(iter(book))
        slot = book.get(investor, {})
        if not isinstance(slot, dict):
            return
        folded = {str(name).upper(): name for name in slot}
        with self._lock:
            previous = {name: dict(info) for name, info in self._hold.items()}
        found = {}
        for instrument_id in instruments:
            group = slot.get(instrument_id)
            if group is None:
                group = slot.get(folded.get(instrument_id.upper(), ""), {})
            if not isinstance(group, dict):
                group = {}
            pos = group.get("1") or group.get(1)
            info = _hold_of(pos) if pos else {"long": 0, "short": 0, "long_avail": 0, "short_avail": 0}
            old = previous.get(instrument_id) or {}
            was_open = int(old.get("long") or 0) > 0 or int(old.get("short") or 0) > 0
            now_flat = info["long"] <= 0 and info["short"] <= 0
            if was_open and now_flat:
                hits = self._zero_hits.get(instrument_id, 0) + 1
                self._zero_hits[instrument_id] = hits
                if hits < 2:
                    found[instrument_id] = old
                    continue
            self._zero_hits[instrument_id] = 0
            found[instrument_id] = info
        with self._lock:
            self._hold.update(found)
            if investor:
                self._investor = investor

    def _reconcile_book(self) -> None:
        with self._lock:
            now = time.time()
            for iid, slot in self._book.items():
                if now - self._fill_at.get(iid, 0) < 5:
                    continue
                info = self._hold.get(iid)
                if not info:
                    continue
                for side, key in (("多", "long"), ("空", "short")):
                    if int(slot.get(key) or 0) <= 0:
                        self._flat_hits[(iid, side)] = 0
                        continue
                    if int(info.get(key) or 0) > 0:
                        self._flat_hits[(iid, side)] = 0
                        continue
                    hits = self._flat_hits.get((iid, side), 0) + 1
                    self._flat_hits[(iid, side)] = hits
                    if hits < 2:
                        continue
                    slot[key] = 0
                    slot[key + "_avg"] = 0.0
                    self._book_save_needed = True
                    self._pnl_drop_open(iid, side)
                    self.output(f"{iid} 账户已无{side}仓，账面清掉")

    def _maybe_lock(self) -> None:
        now = datetime.now()
        key = _session_key(now)
        with self._lock:
            if not key or key == self._lock_key:
                return
            self._lock_key = key
            self._locked = {}
            self._dead = {}
            self._auction_used = set()
            self._session_flat = set()
            self._was_window = set()
            for row in self._table:
                side = row.get("live_side") or ""
                iid = row.get("instrument_id") or ""
                map_lots = int(row.get("map_lots") or 0)
                if not side or not iid or map_lots <= 0 or not row.get("exchange"):
                    continue
                lots = int(row.get("map_lots") or 0)
                self._locked[iid] = {"side": side, "lots": lots, "name": row["name"]}
            text = "、".join(
                f"{info['name']}{info['side']}{info['lots']}手" for info in self._locked.values()
            )
            self._book_save_needed = True
        self.output(f"锁定 {key} {text or '没有达到条件的合约'}")

    def _auto_round(self) -> None:
        if _expired_now():
            self._log_once("expired", f"已超过使用日期 {EXPIRE_DATE}，自动开平不会发单", 86400)
            return
        now = datetime.now()
        with self._lock:
            if not self._keep_running:
                return
            key = _session_key(now)
            if not key or key != self._lock_key:
                return
            iids = []
            seen = set()
            for iid in list(self._locked) + list(self._book):
                if iid in seen:
                    continue
                seen.add(iid)
                iids.append(iid)
            actions = []
            for iid in iids:
                actions.extend(self._actions_for(now, iid))
        for action in actions:
            try:
                self._execute(action)
            except Exception as exc:
                if self._keep_running:
                    self.trading = True
                self._log_once(str(action.get("iid")), f"委托失败，策略继续运行: {exc}")

    def _actions_for(self, now: datetime, iid: str) -> list[dict[str, Any]]:
        row = self._by_iid.get(iid) or {}
        slot = self._book.get(iid) or _empty_book()
        exchange = str(row.get("exchange") or slot.get("exchange") or "")
        name = str(row.get("name") or slot.get("name") or iid)
        if iid in self._inflight:
            return []
        if time.time() < self._busy.get(iid, 0):
            return []
        actions = []
        for side, key in (("多", "long"), ("空", "short")):
            if int(slot.get(key) or 0) <= 0:
                continue
            if self._has_working(iid, "close"):
                continue
            reason = self._close_reason(now, iid, row, side, slot)
            if not reason:
                continue
            if not in_trading_time(exchange, iid, now):
                continue
            actions.append({
                "type": "close",
                "iid": iid,
                "exchange": exchange,
                "name": name,
                "side": side,
                "lots": int(slot.get(key) or 0),
                "reason": reason,
                "auto": True,
            })
        if actions:
            oids = self._open_oids(iid)
            if oids:
                return [{"type": "cancel", "oids": oids}]
            return actions
        if int(slot.get("long") or 0) or int(slot.get("short") or 0):
            return []
        return self._open_actions(now, iid, row, exchange, name)

    def _open_actions(self, now: datetime, iid: str, row: dict, exchange: str, name: str) -> list[dict]:
        if not row or not exchange:
            return []
        if iid in self._dead or iid in self._session_flat:
            return []
        info = self._locked.get(iid)
        if not info:
            return []
        side = str(info.get("side") or "")
        lots = int(info.get("lots") or 0)
        if side not in ("多", "空") or lots <= 0:
            return []
        if self._has_working(iid):
            return []
        level = self._uses_level(row, side)
        if level:
            if self._afternoon(now) or not in_trading_time(exchange, iid, now):
                return []
            quote = self._quotes.get(iid) or {}
            last = float(quote.get("last") or 0)
            if last <= 0 or time.time() - float(quote.get("ts") or 0) > 180:
                return []
            if side == "多" and row.get("support") and last <= float(row["support"]):
                reason = "支撑位"
            elif side == "空" and row.get("resist") and last >= float(row["resist"]):
                reason = "压力位"
            else:
                return []
            return [self._open_action(iid, exchange, name, side, lots, reason)]
        if not row.get("open_auction", True):
            return []
        if self._in_open_span(now, exchange):
            self._was_window.add(iid)
        elif iid in self._was_window:
            self._was_window.discard(iid)
            self._auction_used.add(iid)
        phase = self._open_phase(now, exchange)
        if not phase or iid in self._auction_used:
            return []
        if phase == "auction" and exchange == "CZCE" and now.time() < dt_time(16, 0):
            return []
        quote = self._quotes.get(iid) or {}
        if self._night_clock(now) and not quote.get("night"):
            return []
        meta = self._meta.get(iid) or {}
        if float(meta.get("upper") or 0) <= 0 or float(meta.get("lower") or 0) <= 0:
            return []
        if self._room_blocks(iid, quote, meta):
            return []
        reason = "竞价" if phase == "auction" else "补开"
        return [self._open_action(iid, exchange, name, side, lots, reason)]

    @staticmethod
    def _open_action(iid: str, exchange: str, name: str, side: str, lots: int, reason: str) -> dict:
        return {
            "type": "open",
            "iid": iid,
            "exchange": exchange,
            "name": name,
            "side": side,
            "lots": lots,
            "reason": reason,
            "auto": True,
        }

    def _close_reason(self, now: datetime, iid: str, row: dict, side: str, slot: dict) -> str:
        quote = self._quotes.get(iid) or {}
        last = float(quote.get("last") or 0)
        fresh = last > 0 and time.time() - float(quote.get("ts") or 0) <= 180
        stop = row.get("stop") if row else None
        if fresh and stop:
            if side == "多" and last <= float(stop):
                return "止损价"
            if side == "空" and last >= float(stop):
                return "止损价"
        target = float(row.get("tp") or 0) if row else 0
        size = float((self._meta.get(iid) or {}).get("size") or 0)
        pnl = _float_pnl(slot, side, last, size) if fresh else None
        if target > 0 and pnl is not None and pnl >= target:
            return "止盈"
        if fresh and row:
            if side == "多" and row.get("resist") and last >= float(row["resist"]):
                return "压力位"
            if side == "空" and row.get("support") and last <= float(row["support"]):
                return "支撑位"
        return self._timed_reason(now, row)

    def _timed_reason(self, now: datetime, row: dict | None) -> str:
        clock = now.time()
        offset = int(self._risk.get("time_offset") or 0)
        close_at = _add_seconds(dt_time(15, 0), -offset)
        if now.weekday() < 5 and close_at <= clock <= dt_time(15, 0, 2):
            return "日盘收盘"
        night_t = (row or {}).get("night_t")
        exchange = str((row or {}).get("exchange") or "")
        if not isinstance(night_t, dt_time) or exchange == "CFFEX" or not self._night_clock(now):
            return ""
        if self._passed_night(clock, _add_seconds(night_t, -offset)):
            return "夜盘收盘"
        return ""

    @staticmethod
    def _night_clock(now: datetime) -> bool:
        clock = now.time()
        return clock >= dt_time(20, 0) or clock <= dt_time(3, 0)

    @staticmethod
    def _passed_night(clock: dt_time, start: dt_time) -> bool:
        if clock >= dt_time(20, 0):
            return start >= dt_time(20, 0) and clock >= start
        if clock <= dt_time(3, 0):
            if start <= dt_time(3, 0):
                return clock >= start
            return True
        return False

    @staticmethod
    def _afternoon(now: datetime) -> bool:
        clock = now.time()
        return dt_time(13, 0) <= clock < dt_time(15, 0)

    def _uses_level(self, row: dict, side: str) -> bool:
        if side == "多":
            return row.get("support") is not None
        if side == "空":
            return row.get("resist") is not None
        return False

    def _open_phase(self, now: datetime, exchange: str) -> str:
        clock = now.time()
        offset = int(self._risk.get("time_offset") or 0)
        if exchange == "CFFEX":
            if dt_time(9, 25) <= clock < dt_time(9, 29):
                return "auction"
            start = _add_seconds(dt_time(9, 30), offset)
            if _in_range(clock, start, _add_seconds(start, 120)):
                return "fill"
            return ""
        if dt_time(8, 58, 50) <= clock < dt_time(8, 59):
            return "auction"
        day_fill = _add_seconds(dt_time(9, 0), offset)
        if _in_range(clock, day_fill, _add_seconds(day_fill, 120)):
            return "fill"
        if dt_time(20, 58, 50) <= clock < dt_time(20, 59):
            return "auction"
        night_fill = _add_seconds(dt_time(21, 0), offset)
        if _in_range(clock, night_fill, _add_seconds(night_fill, 120)):
            return "fill"
        return ""

    def _in_open_span(self, now: datetime, exchange: str) -> bool:
        clock = now.time()
        offset = int(self._risk.get("time_offset") or 0)
        if exchange == "CFFEX":
            end = _add_seconds(_add_seconds(dt_time(9, 30), offset), 120)
            return dt_time(9, 25) <= clock < end
        day_end = _add_seconds(_add_seconds(dt_time(9, 0), offset), 120)
        if dt_time(8, 58, 50) <= clock < day_end:
            return True
        night_end = _add_seconds(_add_seconds(dt_time(21, 0), offset), 120)
        return dt_time(20, 58, 50) <= clock < night_end

    def _before_open_span(self, now: datetime, exchange: str) -> bool:
        key = _session_key(now)
        clock = now.time()
        if key.endswith("-day"):
            if exchange == "CFFEX":
                return clock < dt_time(9, 25)
            return clock < dt_time(8, 58, 50)
        if key.endswith("-night") and clock >= dt_time(15, 0):
            return clock < dt_time(20, 58, 50)
        if now.weekday() < 5 and dt_time(5, 0) <= clock < dt_time(8, 58):
            return True
        if now.weekday() < 5 and dt_time(15, 15) <= clock < dt_time(20, 58):
            return True
        if now.weekday() == 6 and clock < dt_time(20, 58):
            return True
        return False

    def _room_blocks(self, iid: str, quote: dict, meta: dict) -> bool:
        if not self._risk.get("room_check"):
            return False
        pct = float(self._risk.get("room_pct") or 0)
        if pct <= 0:
            return False
        last = float(quote.get("last") or 0)
        upper = float(meta.get("upper") or quote.get("upper") or 0)
        lower = float(meta.get("lower") or quote.get("lower") or 0)
        if last <= 0:
            self._log_once(f"nolast{iid}", f"{iid} 没有最新价，按涨跌停价委托")
            return False
        if upper <= 0 or lower <= 0:
            return True
        room = pct / 100
        up_room = (upper - last) / last
        down_room = (last - lower) / last
        if up_room > room and down_room > room:
            return False
        self._dead[iid] = "距涨跌停太近"
        self._book_save_needed = True
        self.output(
            f"{iid} 最新价{last:g} 距涨停{up_room * 100:.2f}% 距跌停{down_room * 100:.2f}%，"
            f"不足{pct:g}%，本时段不开"
        )
        return True

    def _execute(self, action: dict) -> None:
        if action.get("type") in ("open", "close") and _expired_now():
            self._log_once("expired", f"已超过使用日期 {EXPIRE_DATE}，开仓和平仓不会发单")
            return
        if action.get("type") == "cancel":
            with self._lock:
                oids = []
                for oid in action.get("oids") or []:
                    info = self._orders.get(int(oid))
                    if info and not info.get("cancel_sent"):
                        info["cancel_sent"] = True
                        oids.append(int(oid))
            self._flush_cancels(oids)
            return
        iid = str(action.get("iid") or "")
        with self._lock:
            if time.time() < self._busy.get(iid, 0) or iid in self._inflight:
                return
            if action["type"] == "open" and (self._has_working(iid) or iid in self._dead):
                return
            self._busy[iid] = time.time() + 2
        if action["type"] == "open" and action.get("auto"):
            if not self._fund_ok(action):
                return
        if action["type"] == "close":
            self._send_close(action)
            return
        self._send_open(action)

    def _fund_ok(self, action: dict) -> bool:
        investor = self._investor
        if not investor:
            return True
        iid = action["iid"]
        try:
            with self._api_lock:
                account = self.get_account_fund_data(investor)
            avail = float(getattr(account, "available", 0) or 0)
        except Exception:
            return True
        if avail <= 0:
            self._zero_fund += 1
            if self._zero_fund < 3:
                return False
        else:
            self._zero_fund = 0
        with self._lock:
            quote = dict(self._quotes.get(iid) or {})
            meta = dict(self._meta.get(iid) or {})
            row = self._by_iid.get(iid) or {}
        price = float(quote.get("last") or 0) or float(meta.get("upper") or 0)
        size = float(meta.get("size") or 0)
        ratio = float(row.get("margin") or 0) or 0.1
        lots = int(action.get("lots") or 0)
        if price <= 0 or size <= 0 or lots <= 0:
            return True
        need = price * size * ratio * lots
        if avail + 1e-6 >= need:
            return True
        with self._lock:
            self._dead[iid] = "可用资金不足"
            self._book_save_needed = True
        self.output(f"{iid} 可用资金{avail:.0f} 不足预估保证金{need:.0f}，本时段不开")
        return False

    def _send_open(self, action: dict) -> None:
        direction = "buy" if action["side"] == "多" else "sell"
        with self._lock:
            quote = dict(self._quotes.get(action["iid"]) or {})
            meta = dict(self._meta.get(action["iid"]) or {})
            price_mode = "涨跌停" if action.get("auto") else self._price_mode
        made = self._make_price(price_mode, direction, quote, meta)
        if made is None:
            self.output(f"{action['exchange']}.{action['iid']} 还没有行情，不开{action['side']}")
            return
        price, market, order_type = made
        info = self._order_info(action, "open")
        self.output(
            f"{'自动' if action.get('auto') else '手动'}开{action['side']} "
            f"{action['exchange']}.{action['iid']} {action['lots']}手 "
            f"{price_mode} {_fmt_price(price, meta.get('digits'))} {action.get('reason') or ''}"
        )
        ok = self._transmit(info, action, price, market, order_type, "0", direction)
        if not ok and action.get("reason") in ("支撑位", "压力位"):
            with self._lock:
                self._busy[action["iid"]] = time.time() + 15

    def _send_close(self, action: dict) -> None:
        direction = "sell" if action["side"] == "多" else "buy"
        parts, err = self._close_slices(action)
        if err:
            self._log_once(f"close{action['iid']}{action['side']}", f"{action['iid']} {err}")
            return
        with self._lock:
            quote = dict(self._quotes.get(action["iid"]) or {})
            meta = dict(self._meta.get(action["iid"]) or {})
            price_mode = "涨跌停" if action.get("auto") else self._price_mode
        made = self._make_price(price_mode, direction, quote, meta)
        if made is None:
            self.output(f"{action['exchange']}.{action['iid']} 还没有行情，不平{action['side']}")
            return
        price, market, order_type = made
        self.output(
            f"{'自动' if action.get('auto') else '手动'}平{action['side']} "
            f"{action['exchange']}.{action['iid']} {sum(item[0] for item in parts)}手 "
            f"{price_mode} {_fmt_price(price, meta.get('digits'))} {action.get('reason') or ''}"
        )
        sent = False
        for volume, offset in parts:
            info = self._order_info(action, "close")
            info["volume"] = int(volume)
            if self._transmit(info, action, price, market, order_type, offset, direction):
                sent = True
        with self._lock:
            if sent and action.get("auto") and action.get("reason") in ("止损价", "止盈"):
                self._dead[action["iid"]] = str(action["reason"])
            if sent and action.get("auto") and action.get("reason") in ("日盘收盘", "夜盘收盘"):
                self._session_flat.add(action["iid"])
            if sent and not action.get("auto"):
                self._session_flat.add(action["iid"])
            if not sent:
                self._busy[action["iid"]] = time.time() + 8
            self._book_save_needed = True

    def _close_slices(self, action: dict) -> tuple[list[tuple[int, str]] | None, str]:
        try:
            with self._api_lock:
                pos = self.get_position(action["iid"], investor=self._investor or None)
        except Exception as exc:
            return None, f"读取持仓失败: {exc}"
        side = pos.long if action["side"] == "多" else pos.short
        held = int(getattr(side, "position", 0) or 0)
        avail = int(getattr(side, "close_available", 0) or 0)
        if held <= 0:
            return None, f"没有{action['side']}单"
        if avail <= 0:
            return None, f"{action['side']}单平仓冻结中"
        volume = min(int(action["lots"]), avail)
        if volume <= 0:
            return None, "可平数量不足"
        if action["exchange"] in ("SHFE", "INE"):
            td = min(volume, int(getattr(side, "td_close_available", 0) or 0))
            yd = min(volume - td, int(getattr(side, "yd_close_available", 0) or 0))
            parts = [(qty, offset) for qty, offset in ((td, "3"), (yd, "1")) if qty > 0]
            covered = sum(qty for qty, _offset in parts)
            if covered < volume:
                parts.append((volume - covered, "1"))
        else:
            parts = [(volume, "1")]
        return parts, ""

    def _order_info(self, action: dict, kind: str) -> dict[str, Any]:
        return {
            "iid": action["iid"],
            "exchange": action.get("exchange") or "",
            "kind": kind,
            "side": action["side"],
            "volume": int(action["lots"]),
            "filled": 0,
            "traded": 0,
            "name": action.get("name") or "",
            "reason": action.get("reason") or "",
            "auto": bool(action.get("auto")),
            "cancel_sent": False,
        }

    def _transmit(
        self,
        info: dict,
        action: dict,
        price: float,
        market: bool,
        order_type: str,
        offset: str,
        direction: str,
    ) -> bool:
        iid = info["iid"]
        with self._lock:
            self._inflight[iid] = info
        if self._keep_running:
            self.trading = True
        oid = None
        try:
            with self._api_lock:
                if offset == "0":
                    oid = self.send_order(
                        exchange=action["exchange"],
                        instrument_id=iid,
                        volume=int(info["volume"]),
                        price=price,
                        order_direction=direction,
                        order_type=order_type,
                        investor=self._investor or "",
                        market=market,
                        memo=info["reason"] or kind_memo(info),
                    )
                else:
                    oid = self.make_order_req(
                        exchange=action["exchange"],
                        instrument_id=iid,
                        volume=int(info["volume"]),
                        price=price,
                        order_direction=direction,
                        offset=offset,
                        order_type=order_type,
                        investor=self._investor or "",
                        hedgeflag="1",
                        market=market,
                        memo=info["reason"] or kind_memo(info),
                    )
        except Exception as exc:
            self.output(f"{action['exchange']}.{iid} 委托异常: {exc}")
            oid = None
        with self._lock:
            if oid is not None:
                self._orders.setdefault(int(oid), info)
                self._working.add(int(oid))
                self._inflight.pop(iid, None)
                queued = self._early.pop(int(oid), [])
                for snap in queued:
                    self._apply_fill(info, snap)
                if action.get("type") == "open" and action.get("auto") and info["reason"] in ("竞价", "补开"):
                    self._auction_used.add(iid)
                self._book_save_needed = True
                return True
            if self._inflight.get(iid) is info:
                self._inflight.pop(iid, None)
                self.output(f"{action['exchange']}.{iid} 委托没有发出")
                return False
            if action.get("type") == "open" and action.get("auto") and info["reason"] in ("竞价", "补开"):
                self._auction_used.add(iid)
            return True

    def _make_price(self, mode: str, direction: str, quote: dict, meta: dict):
        tick = float(meta.get("tick") or 0)
        upper = float(quote.get("upper") or meta.get("upper") or 0)
        lower = float(quote.get("lower") or meta.get("lower") or 0)
        last = float(quote.get("last") or 0)
        bid = float(quote.get("bid") or 0)
        ask = float(quote.get("ask") or 0)
        over = 0
        step = tick if tick > 0 else 0
        market = False
        order_type = "FAK"
        if mode == "涨跌停":
            raw = upper if direction == "buy" else lower
            order_type = "GFD"
            over = 0
        elif mode == "最新价":
            raw = last + (over * step if direction == "buy" else -over * step)
        elif mode == "排队价":
            raw = bid if direction == "buy" else ask
            if raw <= 0:
                raw = last
            order_type = "GFD"
        elif mode == "市价":
            raw = ask if direction == "buy" else bid
            if raw <= 0:
                raw = last
            market = True
        else:
            base = ask if direction == "buy" else bid
            if base <= 0:
                base = last
            raw = base + (over * step if direction == "buy" else -over * step)
        if raw <= 0:
            return None
        price = _clamp_price(raw, tick, lower, upper)
        if price is None:
            return None
        return price, market, order_type

    def _manual(self, name: str, side: str, kind: str) -> None:
        if side not in ("多", "空") or kind not in ("open", "close"):
            return
        if not self._keep_running:
            self.output("策略已停止，不能下单")
            return
        if _expired_now():
            self.output(f"已超过使用日期 {EXPIRE_DATE}，不能{'开' if kind == 'open' else '平'}仓")
            return
        if not self._throttle(kind + side, name):
            return
        with self._lock:
            row = next((item for item in self._table if item["name"] == name), None)
            if row is None:
                self.output(f"没有找到 {name}")
                return
            exchange = row.get("exchange") or ""
            iid = row.get("instrument_id") or ""
            lots = max(1, int(self._manual_lots or 1))
            action = {
                "type": kind,
                "iid": iid,
                "exchange": exchange,
                "name": name,
                "side": side,
                "lots": max(1, lots),
                "reason": f"手动{'开' if kind == 'open' else '平'}{side}",
                "auto": False,
            }
        if not iid or not exchange:
            self.output(f"{name} 映射表没有合约，不能下单")
            return
        now = datetime.now()
        if not in_trading_time(exchange, iid, now):
            self.output(f"{exchange}.{iid} 现在不在交易时间")
            return
        self._execute(action)

    def _take_trade(self, snap: dict) -> None:
        oid = int(snap["order_id"])
        trade_id = str(snap["trade_id"])
        if (oid, trade_id) in self._seen:
            return
        info = self._orders.get(oid)
        if info is None:
            iid = snap["instrument_id"]
            pending = self._inflight.get(iid)
            if pending is None:
                bucket = self._early.setdefault(oid, [])
                if len(bucket) < 20:
                    bucket.append(snap)
                return
            info = pending
            self._orders[oid] = info
            self._working.add(oid)
            self._inflight.pop(iid, None)
        self._apply_fill(info, snap)

    def _apply_fill(self, info: dict, snap: dict) -> None:
        key = (int(snap["order_id"]), str(snap["trade_id"]))
        if key in self._seen:
            return
        volume = int(snap.get("volume") or 0)
        if volume <= 0:
            return
        self._seen.add(key)
        info["filled"] = int(info.get("filled") or 0) + volume
        if info["filled"] >= int(info.get("volume") or 0):
            self._working.discard(int(snap["order_id"]))
        iid = str(info.get("iid") or snap.get("instrument_id") or "")
        side = str(info.get("side") or "")
        price = float(snap.get("price") or 0)
        if info.get("kind") == "open":
            self._add_lots(iid, side, volume, price, info)
            self._pnl_open(iid, side, volume, price, info)
        else:
            key = "long" if side == "多" else "short"
            had = int((self._book.get(iid) or {}).get(key) or 0)
            self._cut_lots(iid, side, volume)
            used = min(volume, had)
            if used > 0:
                self._pnl_close(iid, side, used, price, info)
        self._fill_at[iid] = time.time()
        self._book_save_needed = True

    def _add_lots(self, iid: str, side: str, volume: int, price: float, info: dict) -> None:
        slot = self._book.setdefault(iid, _empty_book(str(info.get("name") or ""), str(info.get("exchange") or "")))
        key = "long" if side == "多" else "short"
        old = int(slot.get(key) or 0)
        avg = float(slot.get(key + "_avg") or 0)
        new = old + volume
        if price > 0 and new > 0:
            slot[key + "_avg"] = (avg * old + price * volume) / new
        slot[key] = new
        if info.get("name"):
            slot["name"] = info["name"]
        if info.get("exchange"):
            slot["exchange"] = info["exchange"]

    def _cut_lots(self, iid: str, side: str, volume: int) -> None:
        slot = self._book.get(iid)
        if not slot:
            return
        key = "long" if side == "多" else "short"
        slot[key] = max(0, int(slot.get(key) or 0) - volume)
        if slot[key] <= 0:
            slot[key + "_avg"] = 0.0

    def _pull_chart(self) -> None:
        with self._lock:
            name = self._selected
            period = self._period if self._period in PERIOD_BY_LABEL else "日线"
            row = next((item for item in self._table if item["name"] == name), None)
            force = self._chart_force
            self._chart_force = False
            side = self._show_side(row) if row else ""
            support = row.get("support") if row else None
            resist = row.get("resist") if row else None
            exchange = str(row.get("exchange") or "") if row else ""
            iid = str(row.get("instrument_id") or "") if row else ""
            title = self._chart_title(row, period, side)
        style, span, count = PERIOD_BY_LABEL[period]
        key = (exchange, iid, style)
        with self._lock:
            if self._live_iid != iid or self._live_style != style:
                self._live_iid = iid
                self._live_style = style
                self._live_bar = None
        if not exchange or not iid:
            self._set_payload(title, None, key, support, resist, side, "映射表没有这个品种，K线无法显示", span)
            return
        now = time.time()
        with self._lock:
            cache = dict(self._chart_cache)
        same = cache.get("key") == key and cache.get("rows")
        if same and not force and now - float(cache.get("at") or 0) < 12:
            self._set_payload(title, cache.get("rows"), key, support, resist, side, "", span)
            return
        try:
            raw = self._fetch_kline(exchange, iid, style, count)
            rows = _bars(raw)
        except Exception as exc:
            self._log_once(f"k{key}", f"{exchange}.{iid} {period}K线读取失败: {exc}")
            self._set_payload(
                title,
                cache.get("rows") if cache.get("key") == key else None,
                key,
                support,
                resist,
                side,
                "K线读取失败，稍后重试",
                span,
            )
            return
        with self._lock:
            self._chart_cache = {"key": key, "rows": rows, "at": time.time()}
        self._set_payload(title, rows, key, support, resist, side, "" if rows else "没有K线", span)

    def _fetch_kline(self, exchange: str, instrument_id: str, style: str, count: int):
        last_error: Exception | None = None
        for simply in (False, True):
            try:
                with self._api_lock:
                    rows = MarketCenter().get_kline_data(
                        exchange=exchange,
                        instrument_id=instrument_id,
                        style=style,
                        count=-abs(int(count)),
                        simply=simply,
                    )
                return rows or []
            except TypeError:
                continue
            except Exception as exc:
                last_error = exc
                break
        if last_error:
            raise last_error
        with self._api_lock:
            return MarketCenter().get_kline_data(
                exchange=exchange,
                instrument_id=instrument_id,
                style=style,
                count=-abs(int(count)),
            ) or []

    def _set_payload(self, title, rows, key, support, resist, side, error, span) -> None:
        with self._lock:
            self._chart_payload = {
                "title": title,
                "rows": rows,
                "key": key,
                "support": support,
                "resist": resist,
                "side": side,
                "error": error,
                "span": span,
            }

    def _chart_title(self, row: dict | None, period: str, side: str) -> str:
        if not row:
            return "点一行，右边显示这个合约的K线"
        iid = row.get("instrument_id") or "未映射"
        bits = [str(row.get("name") or ""), str(iid), period]
        if row.get("support"):
            bits.append(f"支撑{float(row['support']):g}")
        if row.get("resist"):
            bits.append(f"压力{float(row['resist']):g}")
        if side:
            bits.append(f"信号{side}")
        return "  ".join(bit for bit in bits if bit)

    def _show_side(self, row: dict | None) -> str:
        if not row:
            return ""
        return str(row.get("live_side") or "")

    def _view_row(self, row: dict) -> dict[str, Any]:
        iid = row.get("instrument_id") or ""
        quote = self._quotes.get(iid) or {}
        meta = self._meta.get(iid) or {}
        last = float(quote.get("last") or 0)
        pre = float(quote.get("pre") or 0)
        hold = self._hold.get(iid)
        slot = self._book.get(iid) or _empty_book()
        side = self._show_side(row)
        lots = int(row.get("map_lots") or 0)
        if last > 0 and pre > 0:
            delta = last - pre
            pct = delta / pre * 100
            chg_text = f"{_fmt_signed(delta, meta.get('digits'))}  {pct:+.2f}%"
            chg_color = RED if delta > 0 else GREEN if delta < 0 else INK
        else:
            chg_text = "—"
            chg_color = MUTED
        if row["long"] > row["short"]:
            consensus_color = RED
        elif row["short"] > row["long"]:
            consensus_color = GREEN
        else:
            consensus_color = INK
        state = self._state_text(row, slot, side)
        hold_lots = int((hold or {}).get("long") or 0) + int((hold or {}).get("short") or 0)
        book_lots = int(slot.get("long") or 0) + int(slot.get("short") or 0)
        pos_lots = max(hold_lots, book_lots)
        keep = bool(side or pos_lots > 0)
        rank = 0 if side == "多" else 1 if side == "空" else 2 if keep else 3
        return {
            "name": row["name"],
            "name_color": INK,
            "lots": lots,
            "pos_lots": pos_lots,
            "open_auction": bool(row.get("open_auction", True)),
            "support": _fmt_level(row.get("support")),
            "resist": _fmt_level(row.get("resist")),
            "stop": _fmt_level(row.get("stop")),
            "conf": row.get("conf") or 0,
            "rank": rank,
            "keep": keep,
            "consensus": f"多{row['long']} 空{row['short']}  {float(row['conf']):.2f}",
            "consensus_color": consensus_color,
            "contract": iid or "未映射",
            "contract_color": INK if iid else MUTED,
            "last": _fmt_price(last, meta.get("digits")),
            "last_color": INK,
            "chg": chg_text,
            "chg_color": chg_color,
            "signal": side or "—",
            "signal_color": RED if side == "多" else GREEN if side == "空" else MUTED,
            "pos": _pos_text(hold),
            "pos_color": _side_color(_pos_text(hold)),
            "state": state,
            "state_color": self._state_color(state),
        }

    def _state_text(self, row: dict, slot: dict, side: str) -> str:
        iid = row.get("instrument_id") or ""
        parts = []
        if int(slot.get("long") or 0) > 0:
            parts.append(f"账面多{int(slot['long'])}")
        if int(slot.get("short") or 0) > 0:
            parts.append(f"账面空{int(slot['short'])}")
        if not iid:
            parts.append("未映射")
        elif side and int(row.get("map_lots") or 0) <= 0:
            parts.append("手数未填")
        locked_side = str((self._locked.get(iid) or {}).get("side") or "") if iid else ""
        trade_side = locked_side or side
        if locked_side and locked_side != (row.get("live_side") or ""):
            parts.append(f"锁定{locked_side}")
        if iid and trade_side and int(row.get("map_lots") or 0) > 0:
            if iid in self._dead:
                parts.append(self._dead[iid])
            elif not slot.get("long") and not slot.get("short"):
                now = datetime.now()
                exchange = row.get("exchange") or ""
                if self._uses_level(row, trade_side):
                    if self._afternoon(now):
                        parts.append("下午不按价位开")
                    else:
                        price = row.get("support") if trade_side == "多" else row.get("resist")
                        parts.append(f"等价位{float(price):g}" if price else "等价位")
                elif not row.get("open_auction", True):
                    parts.append("不开盘开仓")
                elif iid in self._session_flat:
                    parts.append("本时段已平")
                elif iid in self._auction_used or (
                    not self._in_open_span(now, exchange) and not self._before_open_span(now, exchange)
                ):
                    parts.append("开仓时段已过")
                else:
                    parts.append("等到开仓")
        working = self._working_text(iid)
        if working:
            parts.append(working)
        if not parts:
            parts.append(row.get("note") or "观望")
        return " ".join(parts)

    @staticmethod
    def _state_color(text: str) -> str:
        if "账面多" in text and "账面空" not in text:
            return RED
        if "账面空" in text and "账面多" not in text:
            return GREEN
        if "待确认" in text:
            return ORANGE
        return INK

    def _working_text(self, iid: str) -> str:
        kinds = set()
        for oid, info in self._orders.items():
            if info.get("iid") == iid and oid in self._working:
                kinds.add("开仓中" if info.get("kind") == "open" else "平仓中")
        return " ".join(sorted(kinds))

    def _warn_text(self, _qualified: int) -> str:
        counts = [int(row.get("model_n") or 0) for row in self._table]
        have = max(counts) if counts else 0
        needs = []
        for pool in self._pools:
            if self._signal_session == "night" and not pool.get("night"):
                continue
            if self._signal_session == "day" and not pool.get("day"):
                continue
            needs.append(int(pool["long"]))
            needs.append(int(pool["short"]))
        need = min(needs) if needs else 0
        parts = []
        if have and need > have:
            parts.append(f"参数要至少{need}个模型同向，这份最多{have}个，自动开不出来。")
        if not self._live:
            parts.append("没有找到当前时段的信号文件。")
        return "".join(parts)

    def _report_locked(self) -> tuple[str, str, str, str, bool]:
        chosen = self._chosen_file()
        live_path = (self._live or {}).get("path")
        name = self._selected
        if chosen is None:
            return "", LABEL_MORNING, "还没有辉辉信号文件", "文档\\AI优选原始数据 里还没有晨间或暮夜 CSV。", False
        historical = bool(live_path and chosen.get("path") and chosen["path"] != live_path)
        if not chosen.get("path"):
            title = f"{chosen['session']} {_show_date(chosen['date'])}"
            return chosen["date"], chosen["session"], title, f"这一天没有{chosen['session']}。", True
        self._want_report = chosen["path"]
        if chosen["path"] not in self._parsed:
            title = f"{chosen['session']} {_show_date(chosen['date'])}"
            return chosen["date"], chosen["session"], title, "正在读取这份报告。", historical
        parsed = (self._parsed.get(chosen["path"]) or {}).get("names") or {}
        if not name:
            body = "点上面一行，这里显示该品种的模型和辉辉信号。"
            title = f"{chosen['session']} {_show_date(chosen['date'])}"
            return chosen["date"], chosen["session"], title, body, historical
        item = parsed.get(name)
        title = f"{name}  {chosen['session']} {_show_date(chosen['date'])}"
        if item is None:
            return chosen["date"], chosen["session"], title, f"这份里没有{name}。", historical
        title += f"  多{item['long']} 空{item['short']}  置信{float(item['conf']):.2f}"
        lines = ["模型"]
        for model in item.get("models") or []:
            direction = model.get("direction")
            side = "多" if direction is not None and direction >= 1 else "空" if direction is not None and direction <= -1 else "—"
            conf = f"{float(model['conf']):.2f}" if model.get("conf") else "—"
            hit = f"{float(model['hit']):.2f}" if model.get("hit") else "—"
            lines.append(f"{model.get('model') or '模型'}  {side}  置信{conf}  命中{hit}")
        lines.append("")
        lines.append("辉辉信号")
        lines.append(item.get("huihui") or "这份没有辉辉信号正文。")
        return chosen["date"], chosen["session"], title, "\n".join(lines), historical

    def _chosen_file(self) -> dict | None:
        if not self._files:
            return None
        if self._pin:
            date, session = self._pin
            for item in self._files:
                if item["date"] == date and item["session"] == session:
                    return item
            return {"date": date, "session": session, "path": "", "mtime": 0}
        return max(self._files, key=lambda item: (item["date"], item["mtime"]))

    def _book_text(self) -> str:
        parts = []
        for iid, slot in self._book.items():
            name = slot.get("name") or iid
            if int(slot.get("long") or 0) > 0:
                parts.append(f"{name}多{int(slot['long'])}")
            if int(slot.get("short") or 0) > 0:
                parts.append(f"{name}空{int(slot['short'])}")
        return " ".join(parts)

    def _has_working(self, iid: str, kind: str = "") -> bool:
        for oid, info in self._orders.items():
            if info.get("iid") != iid or oid not in self._working:
                continue
            if kind and info.get("kind") != kind:
                continue
            return True
        return False

    def _open_oids(self, iid: str) -> list[int]:
        oids = []
        for oid, info in self._orders.items():
            if info.get("iid") == iid and info.get("kind") == "open" and oid in self._working and not info.get("cancel_sent"):
                oids.append(oid)
        return oids

    def _mark_cancel(self, auto_open_only: bool) -> list[int]:
        oids = []
        for oid, info in self._orders.items():
            if oid not in self._working or info.get("cancel_sent"):
                continue
            if auto_open_only and not (info.get("auto") and info.get("kind") == "open"):
                continue
            info["cancel_sent"] = True
            oids.append(oid)
        return oids

    def _mark_cancel_auction(self, iid: str) -> list[int]:
        oids = []
        for oid, info in self._orders.items():
            if oid not in self._working or info.get("cancel_sent"):
                continue
            if info.get("iid") != iid or info.get("kind") != "open" or not info.get("auto"):
                continue
            if info.get("reason") not in ("竞价", "补开"):
                continue
            info["cancel_sent"] = True
            oids.append(oid)
        return oids

    def _flush_cancels(self, oids: list[int]) -> None:
        if not oids:
            return
        if self._keep_running:
            self.trading = True
        for oid in oids:
            try:
                with self._api_lock:
                    self.cancel_order(int(oid))
            except Exception as exc:
                self.output(f"撤单{oid}失败: {exc}")

    def _clear_night_flag(self) -> None:
        clock = datetime.now().time()
        if dt_time(16, 0) <= clock < dt_time(20, 0):
            if self._night_cleared:
                return
            with self._lock:
                for quote in self._quotes.values():
                    quote["night"] = False
            self._night_cleared = True
            return
        self._night_cleared = False

    def _throttle(self, action: str, name: str) -> bool:
        now = time.time()
        if now - self._click.get((action, name), 0) < 0.6:
            return False
        self._click[(action, name)] = now
        return True

    @staticmethod
    def _keep_px(value, old) -> float:
        try:
            number = float(value or 0)
        except (TypeError, ValueError):
            number = 0.0
        if number > 0 and math.isfinite(number):
            return number
        try:
            previous = float(old or 0)
        except (TypeError, ValueError):
            return 0.0
        return previous if previous > 0 and math.isfinite(previous) else 0.0

    def _fill_state(self) -> None:
        with self._lock:
            long_n = sum(1 for row in self._table if row.get("live_side") == "多")
            short_n = sum(1 for row in self._table if row.get("live_side") == "空")
            live = self._live or {}
            expired = _expired_now()
            self.state_map.status = "已到期" if expired else "运行中"
            self.state_map.expire_on = EXPIRE_DATE if not expired else f"{EXPIRE_DATE} 已到期"
            self.state_map.session_file = os.path.basename(live["path"]) if live else "无"
            self.state_map.qualified = f"多{long_n} 空{short_n}"
            self.state_map.holding = self._book_text() or "空仓"

    def _log_once(self, key: str, text: str, seconds: float = 30) -> None:
        now = time.time()
        with self._lock:
            if now - self._logs.get(key, 0) < seconds:
                return
            self._logs[key] = now
        self.output(text)

    def _named_file(self, kind: str) -> str:
        name = self.strategy_name or "default"
        safe = re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "default"
        return os.path.join(board_dir(), f"AI优选策略看板_{kind}_{safe}.json")

    def _load_settings(self) -> None:
        try:
            data = _read_json(self._settings_path)
        except Exception as exc:
            self.output(f"界面设置读失败，用默认: {exc}")
            return
        price = str(data.get("price") or "对手价")
        period = str(data.get("period") or "日线")
        self._price_mode = price if price in PRICES else "对手价"
        try:
            self._manual_lots = min(999, max(1, int(data.get("manual_lots") or 1)))
        except (TypeError, ValueError):
            self._manual_lots = 1
        self._period = period if period in PERIOD_BY_LABEL else "日线"
        self._only = bool(data.get("only"))

    def _settings_dump(self) -> dict:
        return {
            "price": self._price_mode,
            "manual_lots": self._manual_lots,
            "period": self._period,
            "only": self._only,
        }

    def _write_settings(self, data: dict) -> None:
        try:
            _write_json(self._settings_path, data)
        except Exception as exc:
            self._log_once("settings", f"界面设置写入失败: {exc}")

    def _load_book(self) -> None:
        try:
            data = _read_json(self._book_path)
        except Exception as exc:
            self.output(f"持仓记录读失败，从空仓开始: {exc}")
            return
        book = {}
        for iid, slot in (data.get("book") or {}).items():
            if not isinstance(slot, dict):
                continue
            try:
                book[str(iid)] = {
                    "long": max(0, int(slot.get("long") or 0)),
                    "short": max(0, int(slot.get("short") or 0)),
                    "long_avg": float(slot.get("long_avg") or 0),
                    "short_avg": float(slot.get("short_avg") or 0),
                    "name": str(slot.get("name") or ""),
                    "exchange": str(slot.get("exchange") or ""),
                }
            except (TypeError, ValueError):
                continue
        self._book = book
        key = _session_key(datetime.now())
        if data.get("lock_key") == key and key:
            self._lock_key = key
            locked = {}
            for iid, info in (data.get("locked") or {}).items():
                if not isinstance(info, dict):
                    continue
                side = str(info.get("side") or "")
                if side not in ("多", "空"):
                    continue
                locked[str(iid)] = {
                    "side": side,
                    "lots": max(0, int(info.get("lots") or 0)),
                    "name": str(info.get("name") or ""),
                }
            self._locked = locked
            self._dead = {str(iid): str(reason) for iid, reason in (data.get("dead") or {}).items()}
            self._auction_used = {str(iid) for iid in (data.get("auction_used") or [])}
            self._session_flat = {str(iid) for iid in (data.get("session_flat") or [])}
        self._pnl = {}
        for key, row in (data.get("pnl") or {}).items():
            loaded = self._pnl_from_saved(str(key), row)
            if loaded is not None:
                self._pnl[str(key)] = loaded

    def _book_dump(self) -> dict:
        return {
            "lock_key": self._lock_key,
            "locked": self._locked,
            "dead": self._dead,
            "auction_used": sorted(self._auction_used),
            "session_flat": sorted(self._session_flat),
            "book": self._book,
            "pnl": {key: self._pnl_to_saved(row) for key, row in self._pnl.items()},
        }

    def _save_book(self) -> None:
        with self._lock:
            data = self._book_dump()
            self._book_save_needed = False
            self._book_saved_at = time.time()
        try:
            _write_json(self._book_path, data)
        except Exception as exc:
            self._log_once("save", f"持仓记录写入失败: {exc}")
            with self._lock:
                self._book_save_needed = True

    def _pnl_blank(self, iid: str, side: str, info: dict) -> dict[str, Any]:
        slot = self._book.get(iid) or {}
        return {
            "side": side,
            "name": str(info.get("name") or slot.get("name") or ""),
            "open_vol": 0,
            "open_amt": 0.0,
            "open_time": "",
            "close_vol": 0,
            "close_amt": 0.0,
            "close_time": "",
            "close_why": "",
            "long_n": 0,
            "short_n": 0,
            "conf": 0.0,
            "snap": False,
            "queued": False,
            "token": "",
        }

    def _pnl_fill_meta(self, iid: str, row: dict[str, Any], info: dict) -> None:
        if not row.get("name"):
            slot = self._book.get(iid) or {}
            row["name"] = str(info.get("name") or slot.get("name") or "")
        if row.get("snap"):
            return
        sig = self._by_iid.get(iid) or {}
        row["long_n"] = int(sig.get("long") or 0)
        row["short_n"] = int(sig.get("short") or 0)
        row["conf"] = float(sig.get("conf") or 0)
        row["snap"] = True

    def _pnl_open(self, iid: str, side: str, volume: int, price: float, info: dict) -> None:
        if side not in ("多", "空") or volume <= 0 or not iid:
            return
        key = f"{iid}|{side}"
        row = self._pnl.get(key)
        if row and int(row.get("open_vol") or 0) > 0 and int(row.get("close_vol") or 0) >= int(row["open_vol"]):
            self._queue_pnl_row(key, row)
            row = None
        if row is None:
            row = self._pnl_blank(iid, side, info)
            self._pnl[key] = row
        row["open_vol"] = int(row.get("open_vol") or 0) + volume
        if price > 0:
            row["open_amt"] = float(row.get("open_amt") or 0) + price * volume
        if not str(row.get("open_time") or "").strip():
            row["open_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._pnl_fill_meta(iid, row, info)
        self._book_save_needed = True

    def _pnl_close(self, iid: str, side: str, volume: int, price: float, info: dict) -> None:
        if side not in ("多", "空") or volume <= 0 or price <= 0 or not iid:
            return
        key = f"{iid}|{side}"
        row = self._pnl.get(key)
        if not row or row.get("queued"):
            return
        room = int(row.get("open_vol") or 0) - int(row.get("close_vol") or 0)
        take = min(volume, room)
        if take <= 0:
            return
        row["close_vol"] = int(row.get("close_vol") or 0) + take
        row["close_amt"] = float(row.get("close_amt") or 0) + price * take
        row["close_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        why = str(info.get("reason") or "").strip()
        parts = [part for part in str(row.get("close_why") or "").split("；") if part]
        if why and why not in parts:
            parts.append(why)
        row["close_why"] = "；".join(parts)
        self._book_save_needed = True
        if int(row["close_vol"]) >= int(row.get("open_vol") or 0):
            self._queue_pnl_row(key, row)

    def _pnl_drop_open(self, iid: str, side: str) -> None:
        key = f"{iid}|{side}"
        row = self._pnl.get(key)
        if not row or row.get("queued"):
            return
        if int(row.get("open_vol") or 0) <= int(row.get("close_vol") or 0):
            return
        self._pnl.pop(key, None)
        self._book_save_needed = True
        self.output(f"{iid} 没有记全策略平仓成交，盈亏未写入")

    def _queue_pnl_row(self, key: str, row: dict[str, Any]) -> None:
        if row.get("queued"):
            return
        open_vol = int(row.get("open_vol") or 0)
        close_vol = int(row.get("close_vol") or 0)
        if open_vol <= 0 or close_vol < open_vol:
            return
        open_px = float(row.get("open_amt") or 0) / open_vol
        close_px = float(row.get("close_amt") or 0) / close_vol
        if open_px <= 0 or close_px <= 0:
            return
        iid, side = key.split("|", 1)
        meta = self._meta.get(iid) or {}
        tick = float(meta.get("tick") or 0)
        size = float(meta.get("size") or 0)
        diff = (open_px - close_px) if side == "空" else (close_px - open_px)
        ticks = diff / tick if tick > 0 else 0.0
        amount = diff * size * open_vol if size > 0 else 0.0
        notional = open_px * size * open_vol if size > 0 else 0.0
        ret = amount / notional * 100.0 if notional else 0.0
        if size <= 0:
            self._log_once(f"pnlsize{iid}", f"{iid} 还没有合约乘数，这一笔盈亏金额记 0")
        if amount > 0:
            win = "盈"
        elif amount < 0:
            win = "亏"
        else:
            win = "平"
        open_time = str(row.get("open_time") or "")
        close_time = str(row.get("close_time") or "")
        token = f"{key}|{open_time}|{close_time}|{open_vol}"
        row["queued"] = True
        row["token"] = token
        name = str(row.get("name") or iid)
        values = [
            self._pnl_date(open_time),
            self._pnl_session(open_time),
            name,
            iid,
            side,
            int(row.get("long_n") or 0),
            int(row.get("short_n") or 0),
            f"{float(row.get('conf') or 0):.2f}",
            open_vol,
            open_time,
            f"{open_px:g}",
            close_time,
            f"{close_px:g}",
            f"{ticks:.2f}",
            f"{amount:.2f}",
            f"{ret:.2f}",
            win,
            str(row.get("close_why") or ""),
        ]
        self._pnl_ready.append((key, token, values, f"盈亏 {name} {iid} {side}{open_vol}手 {win} {amount:.2f}"))

    def _queue_finished_pnl(self) -> None:
        with self._lock:
            for key, row in list(self._pnl.items()):
                if int(row.get("close_vol") or 0) >= int(row.get("open_vol") or 0) > 0:
                    row["queued"] = False
                    self._queue_pnl_row(key, row)
        self._flush_pnl()

    def _flush_pnl(self) -> None:
        with self._lock:
            batch = list(self._pnl_ready)
            self._pnl_ready.clear()
        if not batch:
            return
        failed: list[tuple[str, str, list[Any], str]] = []
        for key, token, values, log in batch:
            try:
                self._append_pnl_csv(values)
            except Exception as exc:
                failed.append((key, token, values, log))
                self.output(f"写入盈亏CSV失败: {exc}")
                continue
            with self._lock:
                row = self._pnl.get(key)
                if row and row.get("token") == token:
                    self._pnl.pop(key, None)
                    self._book_save_needed = True
            self.output(log)
        if failed:
            with self._lock:
                for key, token, _values, _log in failed:
                    row = self._pnl.get(key)
                    if row and row.get("token") == token:
                        row["queued"] = False
                self._pnl_ready = failed + self._pnl_ready

    def _append_pnl_csv(self, values: list[Any]) -> None:
        folder = os.path.dirname(PNL_CSV)
        if folder:
            os.makedirs(folder, exist_ok=True)
        payload = self._pnl_csv_line(values).encode("utf-8")
        header = self._pnl_csv_line(_PNL_HEADER).encode("utf-8")
        with self._pnl_lock:
            self._repair_pnl_csv()
            self._rotate_pnl_header(PNL_CSV)
            self._pnl_write_line(PNL_CSV, payload, header)

    @staticmethod
    def _pnl_csv_line(values: list[Any]) -> str:
        buf = io.StringIO(newline="")
        csv.writer(buf, lineterminator="\r\n").writerow(list(values))
        return buf.getvalue()

    @staticmethod
    def _pnl_line_ok(text: str) -> bool:
        text = text.strip().lstrip("\ufeff")
        if not text or text.startswith("交易日"):
            return text.startswith("交易日")
        if len(text) < 10 or not (text[:4].isdigit() and text[4:5] == "-" and text[7:8] == "-"):
            return False
        return text.count(",") >= 14

    def _repair_pnl_csv(self) -> None:
        """去掉解不开或不成行的残行。调用方要已持有 _pnl_lock。"""
        path = PNL_CSV
        if not os.path.isfile(path):
            return
        try:
            raw = open(path, "rb").read()
        except OSError as exc:
            self.output(f"读取盈亏CSV失败: {exc}")
            return
        body = raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw
        kept: list[str] = []
        dropped = 0
        for line in body.split(b"\n"):
            line = line.rstrip(b"\r")
            if not line.strip():
                continue
            try:
                text = line.decode("utf-8").strip().lstrip("\ufeff")
            except UnicodeDecodeError:
                dropped += 1
                continue
            if self._pnl_line_ok(text):
                kept.append(text)
            else:
                dropped += 1
        if dropped <= 0:
            return
        folder = os.path.dirname(path) or "."
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = os.path.join(folder, f"AI优选策略看板盈亏_残行备份_{stamp}.csv")
        content = ("\r\n".join(kept) + "\r\n").encode("utf-8")
        fd, tmp = tempfile.mkstemp(prefix=".ai_board_pnl_", suffix=".tmp", dir=folder)
        copied = False
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(b"\xef\xbb\xbf" + content)
            try:
                shutil.copy2(path, backup)
                copied = True
            except OSError as exc:
                self.output(f"盈亏残行备份失败: {exc}")
            os.replace(tmp, path)
        except OSError as exc:
            self.output(f"清理盈亏残行失败: {exc}")
            if os.path.isfile(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            return
        message = f"盈亏CSV去掉 {dropped} 行残缺记录"
        if copied:
            message += f"，原文件备份为 {os.path.basename(backup)}"
        self.output(message)

    def _rotate_pnl_header(self, path: str) -> None:
        """表头和现在不一致时，把旧文件另存。调用方要已持有 _pnl_lock。"""
        if not os.path.isfile(path) or os.path.getsize(path) <= 0:
            return
        try:
            with open(path, newline="", encoding="utf-8-sig") as handle:
                old_header = next(csv.reader(handle), [])
        except Exception:
            return
        if not old_header or old_header == _PNL_HEADER:
            return
        root, ext = os.path.splitext(path)
        bak = f"{root}_旧格式{ext or '.csv'}"
        if os.path.isfile(bak):
            return
        try:
            os.replace(path, bak)
            self.output(f"盈亏CSV表头已更新，旧文件另存为 {bak}")
        except OSError as exc:
            self.output(f"备份旧盈亏CSV失败: {exc}")

    @staticmethod
    def _pnl_write_line(path: str, payload: bytes, header: bytes) -> None:
        need_break = False
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            with open(path, "rb") as existing:
                existing.seek(-1, os.SEEK_END)
                need_break = existing.read(1) not in (b"\n", b"\r")
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        fd = os.open(path, flags)
        try:
            chunks = []
            if os.fstat(fd).st_size == 0:
                chunks.append(b"\xef\xbb\xbf" + header)
            elif need_break:
                chunks.append(b"\r\n")
            chunks.append(payload)
            view = memoryview(b"".join(chunks))
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise OSError("写入盈亏CSV没有进展")
                view = view[written:]
        finally:
            os.close(fd)

    @staticmethod
    def _pnl_date(text: str) -> str:
        raw = str(text or "").strip()
        if len(raw) >= 10 and raw[4:5] == "-" and raw[7:8] == "-":
            return raw[:10]
        return datetime.now().strftime("%Y-%m-%d")

    @staticmethod
    def _pnl_session(text: str) -> str:
        raw = str(text or "")
        hour = -1
        if len(raw) >= 13 and raw[10:11] == " " and raw[11:13].isdigit():
            hour = int(raw[11:13])
        if hour < 0:
            hour = datetime.now().hour
        return "日盘" if 8 <= hour <= 15 else "夜盘"

    def _pnl_to_saved(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "side": row.get("side") or "",
            "name": row.get("name") or "",
            "open_vol": int(row.get("open_vol") or 0),
            "open_amt": float(row.get("open_amt") or 0),
            "open_time": row.get("open_time") or "",
            "close_vol": int(row.get("close_vol") or 0),
            "close_amt": float(row.get("close_amt") or 0),
            "close_time": row.get("close_time") or "",
            "close_why": row.get("close_why") or "",
            "long_n": int(row.get("long_n") or 0),
            "short_n": int(row.get("short_n") or 0),
            "conf": float(row.get("conf") or 0),
            "snap": bool(row.get("snap")),
        }

    def _pnl_from_saved(self, key: str, row: Any) -> dict[str, Any] | None:
        if not isinstance(row, dict) or "|" not in key:
            return None
        try:
            side = str(row.get("side") or key.split("|", 1)[1])
            if side not in ("多", "空"):
                return None
            open_vol = int(row.get("open_vol") or 0)
            if open_vol <= 0:
                return None
            return {
                "side": side,
                "name": str(row.get("name") or ""),
                "open_vol": open_vol,
                "open_amt": float(row.get("open_amt") or 0),
                "open_time": str(row.get("open_time") or ""),
                "close_vol": max(0, int(row.get("close_vol") or 0)),
                "close_amt": float(row.get("close_amt") or 0),
                "close_time": str(row.get("close_time") or ""),
                "close_why": str(row.get("close_why") or ""),
                "long_n": int(row.get("long_n") or 0),
                "short_n": int(row.get("short_n") or 0),
                "conf": float(row.get("conf") or 0),
                "snap": bool(row.get("snap")),
                "queued": False,
                "token": "",
            }
        except (TypeError, ValueError):
            return None


def kind_memo(info: dict) -> str:
    verb = "开" if info.get("kind") == "open" else "平"
    return f"{verb}{info.get('side') or ''}"
