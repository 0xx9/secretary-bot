import json
from typing import Any

import httpx

import config


class TelegramAPI:
    """Telegram Bot API client with Secretary / Business Connection support."""

    def __init__(self) -> None:
        self.base = config.telegram_api_base()
        self._client: httpx.AsyncClient | None = None

    async def start(self) -> None:
        timeout = httpx.Timeout(connect=30.0, read=600.0, write=600.0, pool=30.0)
        self._client = httpx.AsyncClient(timeout=timeout)

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    async def _request(
        self,
        method: str,
        *,
        json_data: dict | None = None,
        data: dict | None = None,
        files: dict | None = None,
    ) -> dict:
        assert self._client is not None
        url = f"{self.base}/{method}"
        resp = await self._client.post(url, json=json_data, data=data, files=files)
        payload = resp.json()
        if not payload.get("ok"):
            desc = payload.get("description", "unknown error")
            raise RuntimeError(f"Telegram API {method} failed: {desc}")
        return payload["result"]

    async def get_me(self) -> dict:
        return await self._request("getMe")

    async def set_my_commands(self, commands: list[dict]) -> bool:
        await self._request("setMyCommands", json_data={"commands": commands})
        return True

    async def get_updates(self, offset: int, timeout: int = 25, limit: int = 100) -> list[dict]:
        return await self._request(
            "getUpdates",
            json_data={
                "offset": offset,
                "timeout": timeout,
                "limit": limit,
                "allowed_updates": config.ALLOWED_UPDATES,
            },
        )

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        business_connection_id: str | None = None,
        reply_markup: dict | None = None,
        parse_mode: str = "HTML",
        reply_to_message_id: int | None = None,
    ) -> dict:
        body: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:4096],
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        if business_connection_id:
            body["business_connection_id"] = business_connection_id
        if reply_markup:
            body["reply_markup"] = reply_markup
        if reply_to_message_id:
            body["reply_to_message_id"] = reply_to_message_id
        return await self._request("sendMessage", json_data=body)

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        reply_markup: dict | None = None,
        parse_mode: str = "HTML",
    ) -> dict:
        body: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text[:4096],
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            body["reply_markup"] = reply_markup
        return await self._request("editMessageText", json_data=body)

    async def send_chat_action(
        self,
        chat_id: int,
        action: str,
        *,
        business_connection_id: str | None = None,
    ) -> bool:
        body: dict[str, Any] = {"chat_id": chat_id, "action": action}
        if business_connection_id:
            body["business_connection_id"] = business_connection_id
        await self._request("sendChatAction", json_data=body)
        return True

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: str = "",
        show_alert: bool = False,
    ) -> bool:
        await self._request(
            "answerCallbackQuery",
            json_data={
                "callback_query_id": callback_query_id,
                "text": text[:200],
                "show_alert": show_alert,
            },
        )
        return True

    async def get_business_connection(self, business_connection_id: str) -> dict:
        return await self._request(
            "getBusinessConnection",
            json_data={"business_connection_id": business_connection_id},
        )

    @staticmethod
    def inline_keyboard(rows: list[list[dict]]) -> dict:
        return {"inline_keyboard": rows}

    @staticmethod
    def btn(text: str, callback_data: str) -> dict:
        return {"text": text, "callback_data": callback_data[:64]}

    @staticmethod
    def escape_html(text: str) -> str:
        return (
            text.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

    @staticmethod
    def draft_callback(action: str, draft_id: str) -> str:
        return json.dumps({"a": action, "d": draft_id}, separators=(",", ":"))[:64]

    @staticmethod
    def parse_draft_callback(data: str) -> tuple[str, str] | None:
        try:
            payload = json.loads(data)
            action = payload.get("a")
            draft_id = payload.get("d")
            if action in ("send", "skip") and draft_id:
                return action, draft_id
        except (json.JSONDecodeError, TypeError):
            pass
        return None

    @staticmethod
    def escalation_callback(action: str, esc_id: str) -> str:
        return json.dumps({"t": "esc", "a": action, "e": esc_id}, separators=(",", ":"))[:64]

    @staticmethod
    def parse_escalation_callback(data: str) -> tuple[str, str] | None:
        try:
            payload = json.loads(data)
            if payload.get("t") != "esc":
                return None
            action = payload.get("a")
            esc_id = payload.get("e")
            if action in ("resolve", "reject") and esc_id:
                return action, esc_id
        except (json.JSONDecodeError, TypeError):
            pass
        return None
