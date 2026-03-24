import asyncio
from datetime import datetime
import logging
import re
from typing import Dict, List, Optional, Tuple

import aiohttp

from config import Config
from polymarket_client import PolymarketClient, TradeRecord
from state_store import StateStore
from telegram_client import TelegramClient


ADDRESS_RE = re.compile(r"^0x[a-fA-F0-9]{40}$")
RECENT_KEYS_LIMIT = 50


HELP_TEXT = """Polymarket 地址成交监控 Bot

/new <0xaddress> [label]
新增监控地址，并以当前最新成交作为 baseline，不回补历史成交。

/list
查看当前 chat 下的监控地址。

/recent <0xaddress|index>
查看当前 chat 下某个监控地址最近 3 笔成交。

/remove <0xaddress|index>
删除监控地址。

/start
/help
查看帮助。
"""


class MonitorApp:
    def __init__(
        self,
        config: Config,
        state_store: StateStore,
        polymarket_client: PolymarketClient,
        telegram_client: TelegramClient,
    ) -> None:
        self.config = config
        self.state_store = state_store
        self.polymarket_client = polymarket_client
        self.telegram_client = telegram_client
        self.logger = logging.getLogger("polymarket_alert_bot")

    async def run(self) -> None:
        await self.state_store.load()
        await self._log_startup_state()
        await self._send_startup_notifications()

        telegram_task = asyncio.create_task(self._telegram_loop())
        monitor_task = asyncio.create_task(self._monitor_loop())
        try:
            await asyncio.gather(telegram_task, monitor_task)
        finally:
            telegram_task.cancel()
            monitor_task.cancel()
            await asyncio.gather(telegram_task, monitor_task, return_exceptions=True)

    async def _telegram_loop(self) -> None:
        self.logger.info(
            "Telegram polling started with timeout=%ss",
            self.config.telegram_poll_timeout,
        )
        while True:
            try:
                last_update_id = await self.state_store.get_last_update_id()
                updates = await self.telegram_client.get_updates(
                    offset=(last_update_id + 1) if last_update_id is not None else None,
                    timeout=self.config.telegram_poll_timeout,
                )
                for update in updates:
                    await self._handle_update(update)
                    update_id = update.get("update_id")
                    if update_id is not None:
                        await self.state_store.set_last_update_id(int(update_id))
            except asyncio.CancelledError:
                raise
            except Exception:
                self.logger.exception("Telegram polling failed")
                await asyncio.sleep(2)

    async def _monitor_loop(self) -> None:
        self.logger.info(
            "Polymarket polling started with interval=%ss limit=%s",
            self.config.polymarket_poll_interval_seconds,
            self.config.polymarket_activity_limit,
        )
        while True:
            try:
                await self._poll_trades_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                self.logger.exception("Trade polling failed")
            await asyncio.sleep(self.config.polymarket_poll_interval_seconds)

    async def _handle_update(self, update: Dict) -> None:
        message = update.get("message") or update.get("edited_message")
        if not isinstance(message, dict):
            return

        chat = message.get("chat", {})
        chat_id = chat.get("id")
        text = (message.get("text") or "").strip()
        if chat_id is None or not text.startswith("/"):
            return

        command, args = _parse_command(text)
        if command in ("/start", "/help"):
            await self.telegram_client.send_message(str(chat_id), HELP_TEXT)
            return

        if command == "/new":
            await self._handle_new(str(chat_id), args)
            return

        if command == "/list":
            await self._handle_list(str(chat_id))
            return

        if command == "/recent":
            await self._handle_recent(str(chat_id), args)
            return

        if command == "/remove":
            await self._handle_remove(str(chat_id), args)
            return

        await self.telegram_client.send_message(str(chat_id), "不支持的命令，发送 /help 查看用法。")

    async def _handle_new(self, chat_id: str, args: str) -> None:
        parts = args.split(None, 1)
        if not parts:
            await self.telegram_client.send_message(chat_id, "用法: /new <0xaddress> [label]")
            return

        address = parts[0].lower()
        label = parts[1].strip() if len(parts) > 1 else ""

        if not ADDRESS_RE.match(address):
            await self.telegram_client.send_message(chat_id, "地址格式无效，请输入 0x 开头的 EVM 地址。")
            return

        if await self.state_store.address_exists(chat_id, address):
            await self.telegram_client.send_message(chat_id, "这个地址已经在当前 chat 的监控列表里。")
            return

        try:
            trades = await self.polymarket_client.fetch_trades(address)
        except Exception:
            self.logger.exception("Failed to establish baseline for %s", address)
            await self.telegram_client.send_message(chat_id, "建立 baseline 失败，地址未添加，请稍后重试。")
            return

        last_seen_timestamp = trades[0].timestamp if trades else None
        recent_trade_keys = _recent_keys_for_timestamp(trades, last_seen_timestamp)
        await self.state_store.add_address(
            chat_id=chat_id,
            address=address,
            label=label,
            last_seen_timestamp=last_seen_timestamp,
            recent_trade_keys=recent_trade_keys,
        )
        self.logger.info(
            "Added address chat_id=%s address=%s label=%s baseline=%s",
            chat_id,
            address,
            label or "-",
            last_seen_timestamp or "none",
        )

        display_name = label or address
        if last_seen_timestamp:
            message = (
                "已新增监控: {0}\n"
                "baseline: {1}\n"
                "只会推送这之后的新成交。"
            ).format(display_name, last_seen_timestamp)
        else:
            message = "已新增监控: {0}\n当前未发现历史成交，将从现在开始等待新成交。".format(display_name)
        await self.telegram_client.send_message(chat_id, message)

    async def _handle_list(self, chat_id: str) -> None:
        addresses = await self.state_store.list_addresses(chat_id)
        if not addresses:
            await self.telegram_client.send_message(chat_id, "当前 chat 没有监控地址。")
            return

        lines = ["当前监控地址:"]
        for index, item in enumerate(addresses, start=1):
            name = item["label"] or item["address"]
            baseline = item.get("last_seen_timestamp") or "none"
            lines.append(
                "{0}. {1}\n{2}\nbaseline: {3}".format(
                    index,
                    name,
                    item["address"],
                    baseline,
                )
            )
        await self.telegram_client.send_message(chat_id, "\n\n".join(lines))

    async def _handle_remove(self, chat_id: str, args: str) -> None:
        target = args.strip()
        if not target:
            await self.telegram_client.send_message(chat_id, "用法: /remove <0xaddress|index>")
            return

        address_to_remove = await self._resolve_remove_target(chat_id, target)
        if not address_to_remove:
            await self.telegram_client.send_message(chat_id, "未找到对应地址。")
            return

        removed = await self.state_store.remove_address(chat_id, address_to_remove)
        if not removed:
            await self.telegram_client.send_message(chat_id, "未找到对应地址。")
            return

        self.logger.info("Removed address chat_id=%s address=%s", chat_id, address_to_remove)
        await self.telegram_client.send_message(chat_id, "已移除监控地址: {0}".format(address_to_remove))

    async def _handle_recent(self, chat_id: str, args: str) -> None:
        target = args.strip()
        if not target:
            await self.telegram_client.send_message(chat_id, "用法: /recent <0xaddress|index>")
            return

        address = await self._resolve_existing_address_target(chat_id, target)
        if not address:
            await self.telegram_client.send_message(chat_id, "未找到对应地址。")
            return

        addresses = await self.state_store.list_addresses(chat_id)
        label = ""
        for item in addresses:
            if item["address"] == address:
                label = item["label"]
                break

        try:
            trades = await self.polymarket_client.fetch_trades(address, limit=3)
        except Exception:
            self.logger.exception("Failed to fetch recent trades for %s", address)
            await self.telegram_client.send_message(chat_id, "查询最近成交失败，请稍后重试。")
            return

        if not trades:
            await self.telegram_client.send_message(chat_id, "这个地址最近没有查到成交。")
            return

        header = "最近 3 笔成交: {0}".format(label or address)
        blocks = [header]
        for index, trade in enumerate(trades[:3], start=1):
            blocks.append(
                "#{0}\n{1}".format(index, format_trade_message(address, label, trade))
            )
        await self.telegram_client.send_message(chat_id, "\n\n".join(blocks))

    async def _resolve_remove_target(self, chat_id: str, target: str) -> Optional[str]:
        addresses = await self.state_store.list_addresses(chat_id)
        if ADDRESS_RE.match(target):
            return target.lower()

        try:
            index = int(target)
        except ValueError:
            return None

        if index < 1 or index > len(addresses):
            return None
        return addresses[index - 1]["address"]

    async def _resolve_existing_address_target(self, chat_id: str, target: str) -> Optional[str]:
        address = await self._resolve_remove_target(chat_id, target)
        if not address:
            return None
        if not await self.state_store.address_exists(chat_id, address):
            return None
        return address

    async def _poll_trades_once(self) -> None:
        snapshot = await self.state_store.get_snapshot()
        chats = snapshot.get("chats", {})
        if not chats:
            return

        unique_addresses = []
        seen_addresses = set()
        for chat in chats.values():
            addresses = chat.get("addresses", {})
            for address in addresses.keys():
                if address not in seen_addresses:
                    unique_addresses.append(address)
                    seen_addresses.add(address)

        fetched: Dict[str, List[TradeRecord]] = {}
        for address in unique_addresses:
            try:
                fetched[address] = await self.polymarket_client.fetch_trades(address)
            except Exception:
                self.logger.exception("Failed to fetch Polymarket trades for %s", address)

        for chat_id, chat in chats.items():
            addresses = chat.get("addresses", {})
            for address, state in addresses.items():
                trades = fetched.get(address)
                if trades is None:
                    continue

                new_trades, new_timestamp, new_recent_keys = detect_new_trades(
                    trades=trades,
                    last_seen_timestamp=state.get("last_seen_timestamp"),
                    recent_trade_keys=state.get("recent_trade_keys", []),
                )
                if not new_trades:
                    continue

                label = state.get("label", "")
                all_sent = True
                for trade in reversed(new_trades):
                    try:
                        await self.telegram_client.send_message(
                            chat_id,
                            format_trade_message(address, label, trade),
                        )
                    except Exception:
                        all_sent = False
                        self.logger.exception(
                            "Failed to send trade notification for chat %s address %s",
                            chat_id,
                            address,
                        )
                        break

                if all_sent:
                    self.logger.info(
                        "Sent %s new trade notifications chat_id=%s address=%s",
                        len(new_trades),
                        chat_id,
                        address,
                    )
                    await self.state_store.update_address_cursor(
                        chat_id=chat_id,
                        address=address,
                        last_seen_timestamp=new_timestamp,
                        recent_trade_keys=new_recent_keys,
                    )

    async def _log_startup_state(self) -> None:
        snapshot = await self.state_store.get_snapshot()
        chats = snapshot.get("chats", {})
        address_count = sum(len(chat.get("addresses", {})) for chat in chats.values())
        self.logger.info("Bot starting")
        self.logger.info("State file: %s", self.config.state_file)
        self.logger.info("Loaded %s chat(s), %s address(es)", len(chats), address_count)

    async def _send_startup_notifications(self) -> None:
        snapshot = await self.state_store.get_snapshot()
        chats = snapshot.get("chats", {})
        if not chats:
            self.logger.info("No known chats for startup notification")
            return

        for chat_id, chat in chats.items():
            address_count = len(chat.get("addresses", {}))
            text = (
                "Polymarket 监控 Bot 已启动。\n"
                "当前 chat 已加载 {0} 个监控地址。"
            ).format(address_count)
            try:
                await self.telegram_client.send_message(chat_id, text)
            except Exception:
                self.logger.exception(
                    "Failed to send startup notification to chat %s",
                    chat_id,
                )
            else:
                self.logger.info(
                    "Sent startup notification to chat_id=%s",
                    chat_id,
                )


def detect_new_trades(
    trades: List[TradeRecord],
    last_seen_timestamp: Optional[str],
    recent_trade_keys: List[str],
) -> Tuple[List[TradeRecord], Optional[str], List[str]]:
    if not trades:
        return [], last_seen_timestamp, list(recent_trade_keys)

    latest_timestamp = trades[0].timestamp
    latest_recent_keys = _recent_keys_for_timestamp(trades, latest_timestamp)

    if not last_seen_timestamp:
        return trades, latest_timestamp, latest_recent_keys

    last_seen_dt = _parse_stored_timestamp(last_seen_timestamp)
    if last_seen_dt is None:
        return trades, latest_timestamp, latest_recent_keys

    previous_keys = set(recent_trade_keys or [])
    new_trades = []
    for trade in trades:
        if trade.timestamp_dt > last_seen_dt:
            new_trades.append(trade)
            continue
        if trade.timestamp == last_seen_timestamp and trade.key not in previous_keys:
            new_trades.append(trade)
            continue
        if trade.timestamp_dt < last_seen_dt:
            break

    return new_trades, latest_timestamp, latest_recent_keys


def format_trade_message(address: str, label: str, trade: TradeRecord) -> str:
    name = label or address
    lines = [
        "{0}".format(name),
        "Address: {0}".format(address),
        "Side: {0}".format(trade.side),
        "Outcome: {0}".format(trade.outcome),
        "Size: {0}".format(trade.size),
        "Price: {0}".format(trade.price),
        "USDC: {0}".format(trade.usdc_size),
        "Market: {0}".format(trade.market_title),
        "Time: {0}".format(trade.timestamp),
    ]
    if trade.transaction_hash:
        lines.append(
            "Tx: https://polygonscan.com/tx/{0}".format(trade.transaction_hash)
        )
    return "\n".join(lines)


def _recent_keys_for_timestamp(trades: List[TradeRecord], timestamp: Optional[str]) -> List[str]:
    if not timestamp:
        return []

    keys = []
    for trade in trades:
        if trade.timestamp != timestamp:
            break
        keys.append(trade.key)
        if len(keys) >= RECENT_KEYS_LIMIT:
            break
    return keys


def _parse_command(text: str) -> Tuple[str, str]:
    parts = text.split(None, 1)
    command = parts[0].split("@", 1)[0].lower()
    args = parts[1].strip() if len(parts) > 1 else ""
    return command, args


def _parse_stored_timestamp(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    config = Config.from_env()
    timeout = aiohttp.ClientTimeout(total=max(config.telegram_poll_timeout + 10, 30))

    async with aiohttp.ClientSession(timeout=timeout) as session:
        state_store = StateStore(config.state_file)
        app = MonitorApp(
            config=config,
            state_store=state_store,
            polymarket_client=PolymarketClient(
                session=session,
                default_limit=config.polymarket_activity_limit,
            ),
            telegram_client=TelegramClient(
                session=session,
                bot_token=config.telegram_bot_token,
            ),
        )
        await app.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
