"""免费分钟 K 上游客户端：代码转换、HTTP/SDK 取数。不做内部口径换算。"""

from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime
from typing import Any

import httpx

logger = logging.getLogger(__name__)

SINA_KLINE_URL = (
    "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
)
TENCENT_MKLINE_URL = "https://ifzq.gtimg.cn/appstock/app/kline/mkline"
SINA_MAX_BARS = 1023
TENCENT_MAX_BARS = 800
HTTP_TIMEOUT_S = 15.0
_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://finance.sina.com.cn",
}
_TENCENT_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://finance.qq.com",
}

_BAOSTOCK_LOCK = threading.Lock()
_BAOSTOCK_LOGGED_IN = False

FREQ_TO_MINUTES = {
    "1m": 1,
    "1": 1,
    "5m": 5,
    "5": 5,
    "15m": 15,
    "15": 15,
    "30m": 30,
    "30": 30,
    "60m": 60,
    "60": 60,
}


class MinuteSourceError(RuntimeError):
    """上游请求或响应无法使用。"""


def parse_freq(freq: str | None) -> int:
    key = str(freq or "1m").strip().lower()
    minutes = FREQ_TO_MINUTES.get(key)
    if minutes is None:
        raise MinuteSourceError(f"不支持的分钟周期: {freq}")
    return minutes


def split_symbol(symbol: str) -> tuple[str, str]:
    text = str(symbol or "").strip().upper()
    if "." not in text:
        raise MinuteSourceError(f"标的代码缺少交易所后缀: {symbol}")
    code, exchange = text.split(".", 1)
    if exchange not in {"SH", "SZ", "BJ"} or not code:
        raise MinuteSourceError(f"不支持的标的代码: {symbol}")
    return code, exchange


def sina_symbol(symbol: str) -> str:
    code, exchange = split_symbol(symbol)
    return f"{exchange.lower()}{code}"


def tencent_symbol(symbol: str) -> str:
    return sina_symbol(symbol)


def baostock_symbol(symbol: str) -> str:
    code, exchange = split_symbol(symbol)
    return f"{exchange.lower()}.{code}"


def canonical_symbol(symbol: str) -> str:
    code, exchange = split_symbol(symbol)
    return f"{code}.{exchange}"


class FreeMinuteClient:
    """可注入的上游访问层，测试里替换为假客户端。"""

    def __init__(self, *, timeout: float = HTTP_TIMEOUT_S) -> None:
        self._timeout = timeout
        self._http = httpx.Client(timeout=timeout, follow_redirects=True)

    def close(self) -> None:
        self._http.close()
        logout_baostock()

    def fetch_sina(self, symbol: str, scale: int, datalen: int = SINA_MAX_BARS) -> list[dict]:
        params = {
            "symbol": sina_symbol(symbol),
            "scale": str(scale),
            "ma": "no",
            "datalen": str(min(max(int(datalen), 1), SINA_MAX_BARS)),
        }
        try:
            response = self._http.get(SINA_KLINE_URL, params=params, headers=_HEADERS)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise MinuteSourceError(f"新浪分钟K请求失败: {type(exc).__name__}") from exc
        payload = _decode_json(response)
        if payload is None:
            return []
        if not isinstance(payload, list):
            raise MinuteSourceError("新浪分钟K响应不是数组")
        return [row for row in payload if isinstance(row, dict)]

    def fetch_tencent(self, symbol: str, scale: int, count: int = TENCENT_MAX_BARS) -> list[list]:
        period = f"m{scale}"
        vendor = tencent_symbol(symbol)
        param = f"{vendor},{period},,{min(max(int(count), 1), TENCENT_MAX_BARS)}"
        try:
            response = self._http.get(
                TENCENT_MKLINE_URL, params={"param": param}, headers=_TENCENT_HEADERS,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise MinuteSourceError(f"腾讯分钟K请求失败: {type(exc).__name__}") from exc
        payload = _decode_json(response)
        if not isinstance(payload, dict):
            raise MinuteSourceError("腾讯分钟K响应不是对象")
        data = payload.get("data")
        if not isinstance(data, dict):
            return []
        node = data.get(vendor)
        if not isinstance(node, dict):
            return []
        rows = node.get(period)
        if rows is None:
            return []
        if not isinstance(rows, list):
            raise MinuteSourceError("腾讯分钟K bars 不是数组")
        return [row for row in rows if isinstance(row, list)]

    def fetch_baostock(
        self, symbol: str, scale: int, start: date, end: date,
    ) -> list[list[str]]:
        if scale not in {5, 15, 30, 60}:
            raise MinuteSourceError("BaoStock 分钟K仅支持 5/15/30/60")
        fields = "date,time,code,open,high,low,close,volume,amount,adjustflag"
        with _BAOSTOCK_LOCK:
            _ensure_baostock_login()
            import baostock as bs

            result = bs.query_history_k_data_plus(
                baostock_symbol(symbol),
                fields,
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                frequency=str(scale),
                adjustflag="3",
            )
            if result.error_code != "0":
                raise MinuteSourceError(
                    f"BaoStock 分钟K失败: {result.error_code} {result.error_msg}"
                )
            rows: list[list[str]] = []
            while result.next():
                rows.append(result.get_row_data())
            return rows


def _decode_json(response: httpx.Response) -> Any:
    raw = response.content
    for encoding in ("utf-8", "gbk"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            text = ""
    else:
        text = raw.decode("utf-8", "replace")
    text = text.strip()
    if not text or text in {"null", "None"}:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise MinuteSourceError("分钟K响应不是 JSON") from exc


def _ensure_baostock_login() -> None:
    global _BAOSTOCK_LOGGED_IN
    if _BAOSTOCK_LOGGED_IN:
        return
    import baostock as bs

    result = bs.login()
    if getattr(result, "error_code", "1") != "0":
        raise MinuteSourceError(f"BaoStock 登录失败: {getattr(result, 'error_msg', '')}")
    _BAOSTOCK_LOGGED_IN = True


def logout_baostock() -> None:
    global _BAOSTOCK_LOGGED_IN
    with _BAOSTOCK_LOCK:
        if not _BAOSTOCK_LOGGED_IN:
            return
        try:
            import baostock as bs

            bs.logout()
        except Exception as exc:  # noqa: BLE001
            logger.warning("BaoStock logout failed: %s", type(exc).__name__)
        _BAOSTOCK_LOGGED_IN = False


def parse_baostock_time(value: str) -> datetime | None:
    text = str(value or "").strip()
    if len(text) < 14 or not text[:14].isdigit():
        return None
    try:
        return datetime.strptime(text[:14], "%Y%m%d%H%M%S")
    except ValueError:
        return None
