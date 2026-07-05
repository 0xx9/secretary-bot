from __future__ import annotations

import logging
import re

import config
from api.telegram import TelegramAPI
from bot.templates import get_template
from core.router import format_escalation_message, route_message
from db.store import Store

logger = logging.getLogger("secretary.handlers")

BIZ_CHAT_RE = re.compile(r"^/start\s+bizChat(-?\d+)", re.I)


class BotHandlers:
    def __init__(self, api: TelegramAPI, store: Store) -> None:
        self.api = api
        self.store = store

    async def handle_update(self, update: dict) -> None:
        if "business_connection" in update:
            await self._on_business_connection(update["business_connection"])
        elif "business_message" in update:
            await self._on_business_message(update["business_message"])
        elif "message" in update:
            await self._on_message(update["message"])
        elif "callback_query" in update:
            await self._on_callback(update["callback_query"])

    async def _on_business_connection(self, conn: dict) -> None:
        self.store.upsert_connection(conn)
        enabled = conn.get("is_enabled")
        user = conn.get("user", {})
        name = user.get("first_name", "User")
        chat_id = conn["user_chat_id"]

        if enabled:
            rights = conn.get("rights") or {}
            can_reply = rights.get("can_reply", False)
            text = (
                f"✅ <b>تعزيز — بوت الدعم متصل</b>\n\n"
                f"مرحباً {self.api.escape_html(name)}!\n"
                f"الرد التلقائي: {'✅' if can_reply else '❌'}\n"
                f"مجموعة المشرفين: <code>{config.ADMIN_CHAT_ID}</code>\n\n"
                f"/status — حالة البوت"
            )
        else:
            text = "❌ تم فصل البوت من حسابك."

        try:
            await self.api.send_message(chat_id, text)
        except Exception:
            logger.exception("failed to notify owner about connection change")

    async def _on_business_message(self, msg: dict) -> None:
        conn_id = msg.get("business_connection_id")
        if not conn_id:
            return

        conn = await self._ensure_connection(conn_id)
        if not conn:
            return

        if msg.get("from", {}).get("is_bot"):
            return

        chat_id = msg["chat"]["id"]
        from_user = msg.get("from", {})

        if self.store.is_paused(conn_id, chat_id):
            return

        text = (msg.get("text") or msg.get("caption") or "").strip()
        if not text:
            await self._reply_business(
                conn_id, chat_id, get_template(1), reply_to=msg.get("message_id")
            )
            return

        history = self.store.get_history(conn_id, chat_id, config.MAX_HISTORY)
        self.store.add_message(conn_id, chat_id, "user", text)

        try:
            await self.api.send_chat_action(chat_id, "typing", business_connection_id=conn_id)
            route = await route_message(
                text,
                history,
                from_user,
                has_pending_escalation=self.store.has_pending_escalation(conn_id, chat_id),
            )
        except Exception as exc:
            logger.exception("routing error for chat %s", chat_id)
            await self._reply_business(
                conn_id,
                chat_id,
                get_template(16),
                reply_to=msg.get("message_id"),
            )
            return

        if route.action == "escalate":
            await self._escalate_to_admin(
                conn=conn,
                conn_id=conn_id,
                chat_id=chat_id,
                from_user=from_user,
                customer_text=text,
                route=route,
                reply_to=msg.get("message_id"),
            )
            return

        reply = route.reply or get_template(1)
        await self._reply_business(conn_id, chat_id, reply, reply_to=msg.get("message_id"))
        self.store.add_message(conn_id, chat_id, "assistant", reply)

    async def _escalate_to_admin(
        self,
        *,
        conn: dict,
        conn_id: str,
        chat_id: int,
        from_user: dict,
        customer_text: str,
        route,
        reply_to: int | None,
    ) -> None:
        customer_reply = route.reply or get_template(15)
        await self._reply_business(conn_id, chat_id, customer_reply, reply_to=reply_to)
        self.store.add_message(conn_id, chat_id, "assistant", customer_reply)

        account = " | ".join(
            p for p in [
                from_user.get("first_name", ""),
                f"@{from_user['username']}" if from_user.get("username") else "",
                f"ID:{from_user.get('id')}",
            ] if p
        )

        esc_id = self.store.create_escalation(
            connection_id=conn_id,
            customer_chat_id=chat_id,
            customer_user_id=from_user.get("id"),
            order_id=route.order_id,
            problem=route.escalate_reason or customer_text,
            customer_account=account,
            resolve_template_id=route.resolve_template_id,
            reject_template_id=route.reject_template_id,
        )

        admin_text = format_escalation_message(
            customer_text=customer_text,
            from_user=from_user,
            chat_id=chat_id,
            order_id=route.order_id,
            reason=route.escalate_reason or customer_text,
            escape_html=self.api.escape_html,
        )

        kb = self.api.inline_keyboard([
            [
                self.api.btn("✅ تم الحل", self.api.escalation_callback("resolve", esc_id)),
                self.api.btn("❌ تم الرفض", self.api.escalation_callback("reject", esc_id)),
            ]
        ])

        targets = [config.ADMIN_CHAT_ID]
        owner_chat = conn.get("user_chat_id")
        if owner_chat and owner_chat not in targets:
            targets.append(owner_chat)

        sent = False
        for target_chat in targets:
            try:
                prefix = ""
                if target_chat != config.ADMIN_CHAT_ID:
                    prefix = (
                        "⚠️ <b>تعذّر الإرسال للمجموعة — أضف @t3zizAIBOT للمجموعة</b>\n"
                        f"<code>{config.ADMIN_CHAT_ID}</code>\n\n"
                    )
                admin_msg = await self.api.send_message(
                    target_chat,
                    prefix + admin_text,
                    reply_markup=kb,
                )
                self.store.set_escalation_admin_message(esc_id, admin_msg["message_id"])
                sent = True
                if target_chat == config.ADMIN_CHAT_ID:
                    break
            except Exception as exc:
                logger.error("failed to notify chat %s: %s", target_chat, exc)

        if not sent:
            logger.error(
                "escalation %s not delivered — add @t3zizAIBOT to group %s",
                esc_id,
                config.ADMIN_CHAT_ID,
            )

    async def _ensure_connection(self, conn_id: str) -> dict | None:
        conn = self.store.get_connection(conn_id)
        if conn and conn["is_enabled"] and conn["can_reply"]:
            return conn
        try:
            conn = await self.api.get_business_connection(conn_id)
            self.store.upsert_connection(conn)
            if not conn.get("is_enabled"):
                return None
            rights = conn.get("rights") or {}
            if not rights.get("can_reply"):
                return None
            return self.store.get_connection(conn_id)
        except Exception:
            logger.exception("could not fetch business connection %s", conn_id)
            return None

    async def _reply_business(
        self,
        conn_id: str,
        chat_id: int,
        text: str,
        *,
        reply_to: int | None = None,
    ) -> None:
        await self.api.send_message(
            chat_id,
            text,
            business_connection_id=conn_id,
            reply_to_message_id=reply_to,
        )

    async def _on_message(self, msg: dict) -> None:
        text = (msg.get("text") or "").strip()
        chat_id = msg["chat"]["id"]
        user_id = msg["from"]["id"]

        if text.startswith("/start"):
            await self._cmd_start(chat_id, text)
        elif text.startswith("/status"):
            await self._cmd_status(chat_id, user_id)
        elif text.startswith("/help"):
            await self._cmd_help(chat_id)

    async def _cmd_start(self, chat_id: int, text: str) -> None:
        await self.api.send_message(
            chat_id,
            (
                f"👋 <b>{config.BOT_NAME}</b>\n\n"
                "بوت دعم عملاء تعزيز — يرد على رسائل حسابك نيابةً عنك.\n\n"
                "• 20 رد جاهز محدد\n"
                "• أسئلة عامة → AI\n"
                "• طلبات تحتاج مراجعة → مجموعة المشرفين\n\n"
                "/status — حالة البوت"
            ),
        )

    async def _cmd_help(self, chat_id: int) -> None:
        await self.api.send_message(chat_id, "/status — حالة البوت")

    async def _find_owner_connection(self, user_id: int) -> dict | None:
        return self.store.get_connection_by_user(user_id)

    async def _cmd_status(self, chat_id: int, user_id: int) -> None:
        conn = await self._find_owner_connection(user_id)
        stats = self.store.stats()
        if not conn:
            await self.api.send_message(chat_id, "⚠️ لا يوجد حساب مربوط.")
            return

        await self.api.send_message(
            chat_id,
            (
                f"📊 <b>حالة بوت تعزيز</b>\n\n"
                f"الاتصال: {'✅' if conn['is_enabled'] else '❌'}\n"
                f"AI: <code>{config.AI_PROVIDER}/{config.ai_model()}</code>\n"
                f"مراجعة معلقة: {stats['pending_escalations']}\n"
                f"مجموعة المشرفين: <code>{config.ADMIN_CHAT_ID}</code>"
            ),
        )

    async def _on_callback(self, cb: dict) -> None:
        data = cb.get("data", "")

        esc_parsed = self.api.parse_escalation_callback(data)
        if esc_parsed:
            await self._handle_escalation_callback(cb, esc_parsed)
            return

        draft_parsed = self.api.parse_draft_callback(data)
        if draft_parsed:
            await self._handle_draft_callback(cb, draft_parsed)

    async def _handle_escalation_callback(self, cb: dict, parsed: tuple[str, str]) -> None:
        action, esc_id = parsed
        esc = self.store.get_escalation(esc_id)
        if not esc or esc["status"] != "pending":
            await self.api.answer_callback_query(cb["id"], "تمت المعالجة مسبقاً")
            return

        admin_user = cb["from"]
        status = "resolved" if action == "resolve" else "rejected"
        template_id = (
            esc["resolve_template_id"] if action == "resolve" else esc["reject_template_id"]
        )

        updated = self.store.resolve_escalation(esc_id, status, admin_user["id"])
        if not updated:
            await self.api.answer_callback_query(cb["id"], "تمت المعالجة مسبقاً")
            return

        reply_text = get_template(int(template_id))
        try:
            await self._reply_business(
                esc["connection_id"],
                esc["customer_chat_id"],
                reply_text,
            )
            self.store.add_message(
                esc["connection_id"],
                esc["customer_chat_id"],
                "assistant",
                reply_text,
            )
        except Exception as exc:
            logger.exception("failed to notify customer for escalation %s", esc_id)
            await self.api.answer_callback_query(cb["id"], f"فشل إرسال للعميل: {exc}", show_alert=True)
            return

        admin_name = admin_user.get("first_name", "مشرف")
        status_label = "✅ تم الحل" if action == "resolve" else "❌ تم الرفض"
        template_label = f"القالب #{template_id}"

        msg = cb.get("message", {})
        admin_chat = msg.get("chat", {}).get("id")
        msg_id = msg.get("message_id")
        original_text = msg.get("text") or msg.get("caption") or ""

        footer = (
            f"\n\n{'—' * 12}\n"
            f"{status_label} — {self.api.escape_html(admin_name)}\n"
            f"📤 رُسل للعميل: {template_label}"
        )

        await self.api.answer_callback_query(
            cb["id"],
            f"{status_label} — تم إبلاغ العميل",
        )

        if admin_chat and msg_id:
            try:
                await self.api.edit_message_text(
                    admin_chat,
                    msg_id,
                    original_text + footer,
                    reply_markup=None,
                )
            except Exception:
                logger.exception("failed to update admin message")

    async def _handle_draft_callback(self, cb: dict, parsed: tuple[str, str]) -> None:
        action, draft_id = parsed
        draft = self.store.get_draft(draft_id)
        if not draft or draft["status"] != "pending":
            await self.api.answer_callback_query(cb["id"], "المسودة غير متوفرة")
            return

        conn = self.store.get_connection(draft["connection_id"])
        if not conn or cb["from"]["id"] != conn["user_id"]:
            await self.api.answer_callback_query(cb["id"], "غير مصرح", show_alert=True)
            return

        msg = cb.get("message", {})
        owner_chat = msg.get("chat", {}).get("id")
        msg_id = msg.get("message_id")

        if action == "skip":
            self.store.set_draft_status(draft_id, "skipped")
            await self.api.answer_callback_query(cb["id"], "تم التجاهل")
            if owner_chat and msg_id:
                await self.api.edit_message_text(owner_chat, msg_id, "🚫 تم التجاهل", reply_markup=None)
            return

        try:
            await self._reply_business(
                draft["connection_id"],
                draft["target_chat_id"],
                draft["reply_text"],
                reply_to=draft.get("reply_to_message_id"),
            )
            self.store.set_draft_status(draft_id, "sent")
            await self.api.answer_callback_query(cb["id"], "تم الإرسال ✅")
            if owner_chat and msg_id:
                await self.api.edit_message_text(owner_chat, msg_id, "✅ تم الإرسال", reply_markup=None)
        except Exception as exc:
            await self.api.answer_callback_query(cb["id"], f"فشل: {exc}", show_alert=True)
