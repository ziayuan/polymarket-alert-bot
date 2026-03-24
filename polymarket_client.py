from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

import aiohttp


API_URL = "https://data-api.polymarket.com/activity"


@dataclass
class TradeRecord:
    key: str
    timestamp: str
    timestamp_dt: datetime
    side: str
    outcome: str
    size: str
    price: str
    usdc_size: str
    market_title: str
    transaction_hash: str
    raw: Dict[str, Any]


class PolymarketClient:
    def __init__(self, session: aiohttp.ClientSession, default_limit: int) -> None:
        self.session = session
        self.default_limit = default_limit

    async def fetch_trades(self, address: str, limit: Optional[int] = None) -> List[TradeRecord]:
        params = {
            "user": address.lower(),
            "type": "TRADE",
            "limit": str(limit or self.default_limit),
            "sortDirection": "DESC",
        }
        async with self.session.get(API_URL, params=params) as response:
            response.raise_for_status()
            payload = await response.json()

        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            items = payload.get("data") or payload.get("items") or []
        else:
            items = []
        trades = []
        for item in items:
            normalized = self._normalize_trade(item)
            if normalized is not None:
                trades.append(normalized)
        return trades

    def _normalize_trade(self, item: Dict[str, Any]) -> Optional[TradeRecord]:
        if not isinstance(item, dict):
            return None

        timestamp_dt = _parse_timestamp(
            item.get("timestamp")
            or item.get("createdAt")
            or item.get("time")
            or item.get("created_at")
        )
        if timestamp_dt is None:
            return None

        timestamp = timestamp_dt.isoformat()
        transaction_hash = str(
            item.get("transactionHash")
            or item.get("txHash")
            or item.get("transaction_hash")
            or ""
        )
        side = str(item.get("side") or item.get("actSide") or "UNKNOWN")
        outcome = str(item.get("outcome") or item.get("outcomeName") or "UNKNOWN")
        size_value = item.get("size") or item.get("shares") or item.get("amount")
        price_value = item.get("price")
        usdc_value = item.get("usdcSize") or item.get("notional") or item.get("amount")
        market_title = _extract_market_title(item)
        key = _build_trade_key(item, transaction_hash, timestamp, outcome, size_value, price_value)

        return TradeRecord(
            key=key,
            timestamp=timestamp,
            timestamp_dt=timestamp_dt,
            side=side,
            outcome=outcome,
            size=_format_value(size_value),
            price=_format_value(price_value),
            usdc_size=_format_value(usdc_value),
            market_title=market_title,
            transaction_hash=transaction_hash,
            raw=item,
        )


def _extract_market_title(item: Dict[str, Any]) -> str:
    market = item.get("market")
    if isinstance(market, dict):
        for key in ("question", "title", "slug"):
            value = market.get(key)
            if value:
                return str(value)
    for key in ("marketTitle", "title", "question", "marketSlug"):
        value = item.get(key)
        if value:
            return str(value)
    return "Unknown market"


def _build_trade_key(
    item: Dict[str, Any],
    transaction_hash: str,
    timestamp: str,
    outcome: Any,
    size_value: Any,
    price_value: Any,
) -> str:
    for key in ("id", "eventId", "activityId", "orderId"):
        value = item.get(key)
        if value not in (None, ""):
            return str(value)

    return "|".join(
        [
            transaction_hash or "no-tx",
            timestamp,
            str(outcome or ""),
            _format_value(size_value),
            _format_value(price_value),
        ]
    )


def _parse_timestamp(value: Any) -> Optional[datetime]:
    if value in (None, ""):
        return None

    if isinstance(value, (int, float)):
        seconds = float(value)
        if seconds > 10 ** 12:
            seconds = seconds / 1000.0
        return datetime.fromtimestamp(seconds, tz=timezone.utc)

    raw = str(value).strip()
    if not raw:
        return None

    if raw.isdigit():
        return _parse_timestamp(int(raw))

    candidate = raw.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _format_value(value: Any) -> str:
    if value in (None, ""):
        return "N/A"

    if isinstance(value, bool):
        return str(value)

    try:
        decimal_value = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return str(value)

    normalized = format(decimal_value.normalize(), "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return normalized or "0"
