#!/usr/bin/env python3
import asyncio
import logging

import config
from api.telegram import TelegramAPI
from bot.handlers import BotHandlers
from db.store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("secretary")


async def _process_updates(api: TelegramAPI, handlers: BotHandlers, offset: int) -> int:
    updates = await api.get_updates(offset, timeout=0)
    for upd in updates:
        upd_id = upd["update_id"]
        try:
            await handlers.handle_update(upd)
            offset = upd_id + 1
            config.save_poll_offset(offset)
        except Exception:
            logger.exception("handler error update_id=%s", upd_id)
            return offset
    return offset


async def run_bot_polling(api: TelegramAPI, handlers: BotHandlers) -> None:
    if not config.TELEGRAM_BOT_TOKEN:
        raise SystemExit("ضع TELEGRAM_BOT_TOKEN في .env")

    me = await api.get_me()
    logger.info(
        "Bot online: @%s — %s | AI: %s/%s | mode: %s",
        me.get("username"),
        config.BOT_NAME,
        config.AI_PROVIDER,
        config.ai_model(),
        config.REPLY_MODE,
    )

    try:
        await api.set_my_commands([
            {"command": "start", "description": "بدء البوت"},
            {"command": "status", "description": "حالة البوت"},
            {"command": "mode", "description": "auto أو draft"},
            {"command": "help", "description": "المساعدة"},
        ])
    except Exception:
        logger.exception("setMyCommands failed")

    offset = config.load_poll_offset()
    start_offset = offset
    if offset:
        logger.info("Processing missed updates from offset %s…", offset)

    for attempt in range(10):
        try:
            while True:
                prev = offset
                offset = await _process_updates(api, handlers, offset)
                pending = await api.get_updates(offset, timeout=0)
                if not pending:
                    break
                if offset == prev:
                    break
            break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Startup catch-up attempt %d failed: %s", attempt + 1, exc)
            await asyncio.sleep(5)

    if offset > start_offset:
        logger.info("Answered missed updates up to offset %s", offset)

    while True:
        try:
            updates = await api.get_updates(offset, timeout=25)
            if not updates:
                continue
            for upd in updates:
                upd_id = upd["update_id"]
                try:
                    await handlers.handle_update(upd)
                    offset = upd_id + 1
                    config.save_poll_offset(offset)
                except Exception:
                    logger.exception("handler error update_id=%s", upd_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("polling error: %s — retrying in 5s", exc)
            await asyncio.sleep(5)


async def main() -> None:
    api = TelegramAPI()
    store = Store()
    handlers = BotHandlers(api, store)
    await api.start()
    try:
        await run_bot_polling(api, handlers)
    finally:
        await api.close()


if __name__ == "__main__":
    asyncio.run(main())
