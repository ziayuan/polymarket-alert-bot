import asyncio
import copy
import json
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_STATE = {
    "telegram": {
        "last_update_id": None,
    },
    "chats": {},
}


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = asyncio.Lock()
        self._data = copy.deepcopy(DEFAULT_STATE)

    async def load(self) -> None:
        async with self._lock:
            if self.path.exists():
                with self.path.open("r", encoding="utf-8") as file:
                    loaded = json.load(file)
                self._data = self._normalize_state(loaded)
            else:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._data = copy.deepcopy(DEFAULT_STATE)
                self._save_locked()

    async def get_last_update_id(self) -> Optional[int]:
        async with self._lock:
            value = self._data["telegram"].get("last_update_id")
            return int(value) if value is not None else None

    async def set_last_update_id(self, update_id: int) -> None:
        async with self._lock:
            self._data["telegram"]["last_update_id"] = int(update_id)
            self._save_locked()

    async def list_addresses(self, chat_id: str) -> List[Dict[str, Any]]:
        async with self._lock:
            chat = self._data["chats"].get(str(chat_id), {})
            addresses = chat.get("addresses", {})
            result = []
            for address, entry in addresses.items():
                raw_recent_trade_keys = entry.get("recent_trade_keys", [])
                if not isinstance(raw_recent_trade_keys, list):
                    raw_recent_trade_keys = []
                result.append(
                    {
                        "address": address,
                        "label": entry.get("label", ""),
                        "last_seen_timestamp": entry.get("last_seen_timestamp"),
                        "recent_trade_keys": list(raw_recent_trade_keys),
                    }
                )
            return result

    async def add_address(
        self,
        chat_id: str,
        address: str,
        label: str,
        last_seen_timestamp: Optional[str],
        recent_trade_keys: List[str],
    ) -> None:
        async with self._lock:
            chat = self._data["chats"].setdefault(str(chat_id), {"addresses": {}})
            addresses = chat.setdefault("addresses", {})
            addresses[address.lower()] = {
                "label": label,
                "last_seen_timestamp": last_seen_timestamp,
                "recent_trade_keys": list(recent_trade_keys),
            }
            self._save_locked()

    async def remove_address(self, chat_id: str, address: str) -> bool:
        async with self._lock:
            chat = self._data["chats"].get(str(chat_id))
            if not chat:
                return False

            addresses = chat.get("addresses", {})
            existed = addresses.pop(address.lower(), None) is not None
            if existed:
                if not addresses:
                    self._data["chats"].pop(str(chat_id), None)
                self._save_locked()
            return existed

    async def address_exists(self, chat_id: str, address: str) -> bool:
        async with self._lock:
            chat = self._data["chats"].get(str(chat_id), {})
            return address.lower() in chat.get("addresses", {})

    async def update_address_cursor(
        self,
        chat_id: str,
        address: str,
        last_seen_timestamp: Optional[str],
        recent_trade_keys: List[str],
    ) -> bool:
        async with self._lock:
            chat = self._data["chats"].get(str(chat_id))
            if not chat:
                return False

            addresses = chat.get("addresses", {})
            entry = addresses.get(address.lower())
            if entry is None:
                return False

            entry["last_seen_timestamp"] = last_seen_timestamp
            entry["recent_trade_keys"] = list(recent_trade_keys)
            self._save_locked()
            return True

    async def get_snapshot(self) -> Dict[str, Any]:
        async with self._lock:
            return copy.deepcopy(self._data)

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        with temp_path.open("w", encoding="utf-8") as file:
            json.dump(self._data, file, ensure_ascii=False, indent=2, sort_keys=True)
        temp_path.replace(self.path)

    def _normalize_state(self, loaded: Dict[str, Any]) -> Dict[str, Any]:
        state = copy.deepcopy(DEFAULT_STATE)
        if not isinstance(loaded, dict):
            return state

        telegram = loaded.get("telegram", {})
        if isinstance(telegram, dict):
            last_update_id = telegram.get("last_update_id")
            state["telegram"]["last_update_id"] = (
                int(last_update_id) if last_update_id is not None else None
            )

        chats = loaded.get("chats", {})
        if not isinstance(chats, dict):
            return state

        for chat_id, chat_value in chats.items():
            if not isinstance(chat_value, dict):
                continue
            raw_addresses = chat_value.get("addresses", {})
            if not isinstance(raw_addresses, dict):
                continue

            normalized_addresses = {}
            for address, address_value in raw_addresses.items():
                if not isinstance(address_value, dict):
                    continue
                raw_recent_trade_keys = address_value.get("recent_trade_keys", [])
                if not isinstance(raw_recent_trade_keys, list):
                    raw_recent_trade_keys = []
                normalized_addresses[str(address).lower()] = {
                    "label": str(address_value.get("label", "")),
                    "last_seen_timestamp": address_value.get("last_seen_timestamp"),
                    "recent_trade_keys": [str(item) for item in raw_recent_trade_keys],
                }

            state["chats"][str(chat_id)] = {"addresses": normalized_addresses}

        return state
