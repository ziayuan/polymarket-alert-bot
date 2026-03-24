from typing import Any, Dict, List, Optional

import aiohttp


class TelegramClient:
    def __init__(self, session: aiohttp.ClientSession, bot_token: str) -> None:
        self.session = session
        self.base_url = "https://api.telegram.org/bot{0}".format(bot_token)

    async def get_updates(
        self,
        offset: Optional[int],
        timeout: int,
    ) -> List[Dict[str, Any]]:
        params = {
            "timeout": str(timeout),
        }
        if offset is not None:
            params["offset"] = str(offset)

        async with self.session.get(self.base_url + "/getUpdates", params=params) as response:
            response.raise_for_status()
            payload = await response.json()

        if not payload.get("ok"):
            raise RuntimeError("Telegram getUpdates failed: {0}".format(payload))
        return payload.get("result", [])

    async def send_message(self, chat_id: str, text: str) -> None:
        payload = {
            "chat_id": str(chat_id),
            "text": text,
            "disable_web_page_preview": True,
        }

        async with self.session.post(self.base_url + "/sendMessage", json=payload) as response:
            response.raise_for_status()
            data = await response.json()

        if not data.get("ok"):
            raise RuntimeError("Telegram sendMessage failed: {0}".format(data))
