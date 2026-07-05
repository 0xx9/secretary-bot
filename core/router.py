from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

import httpx

import config
from bot.templates import ADMIN_ONLY_TEMPLATES, DIRECT_TEMPLATES, TEMPLATE_DESCRIPTIONS, get_template
from core.ai import generate_reply

logger = logging.getLogger("secretary.router")

ORDER_RE = re.compile(r"(?:طلب|order|#)\s*[#:]?\s*(\d{4,})", re.I)
ORDER_NUM_RE = re.compile(r"\b(\d{5,})\b")

GREETING_RE = re.compile(
    r"^(?:السلام|سلام|مرحب|اهلا|أهلا|هلا|هاي|hi|hello|مساء|صباح)\b",
    re.I,
)

# Keywords → direct template (no AI needed)
KEYWORD_RULES: list[tuple[re.Pattern, int]] = [
    (re.compile(r"رابط.*(?:خط|غل|مش)", re.I), 12),
    (re.compile(r"(?:حساب|صفح).*(?:خاص|private)", re.I), 11),
    (re.compile(r"(?:رصيد|balance).*(?:ناق|قل|مو كاف|غير كاف)", re.I), 13),
    (re.compile(r"(?:خدم|service).*(?:متوق|مو شغ|وقف|stop)", re.I), 6),
    (re.compile(r"(?:شكر|ممتاز|تمام|انحل|حليت).*(?:مشك|problem)?", re.I), 19),
    (re.compile(r"(?:اقتراح|ملاحظ|feedback)", re.I), 17),
    (re.compile(r"(?:مع السلام|وداع|باي|bye|شكر.*تعزيز)", re.I), 20),
    (re.compile(r"(?:ايصال|إيصال|receipt|عملية.*دفع|حوال)", re.I), 14),
]


@dataclass
class RouteResult:
    action: str  # template | escalate | ai
    reply: str | None = None
    template_id: int | None = None
    order_id: str | None = None
    escalate_reason: str | None = None
    resolve_template_id: int = 18
    reject_template_id: int = 8


def extract_order_id(text: str) -> str | None:
    m = ORDER_RE.search(text)
    if m:
        return m.group(1)
    m = ORDER_NUM_RE.search(text)
    if m:
        return m.group(1)
    return None


def _format_user(from_user: dict) -> str:
    parts = []
    name = " ".join(
        p for p in [from_user.get("first_name"), from_user.get("last_name")] if p
    ).strip()
    if name:
        parts.append(name)
    if from_user.get("username"):
        parts.append(f"@{from_user['username']}")
    parts.append(f"ID:{from_user.get('id', '?')}")
    return " | ".join(parts)


async def _classify_with_ai(text: str, history: list[dict[str, str]]) -> dict:
    prompt = f"""أنت مصنّف رسائل دعم عملاء منصة تعزيز (t3ziz.com).
حلل رسالة العميل وأرجع JSON فقط بدون أي نص إضافي.

القوالب المتاحة:
{TEMPLATE_DESCRIPTIONS}

قواعد مهمة:
- action=template مع template_id: فقط للقوالب المباشرة (1,2,5,6,11,12,13,14,15,16,17,19,20)
- action=escalate: أي استفسار عن حالة طلب، refill، استرداد، إلغاء، تحقق دفع، نزاع، أو يحتاج مراجعة مشرف
- action=ai: أسئلة عامة عن المنصة (كيف أسجل، شنو الخدمات، طرق الدفع...) بدون حاجة لمراجعة
- لا تستخدم القوالب 3,4,7,8,9,10,18 مباشرة — هذه للمشرف فقط → escalate
- resolve_template_id: القالب المناسب عند الحل (3=قيد التنفيذ، 4=مكتمل، 7=refill مقبول، 9=استرداد، 18=حل عام)
- reject_template_id: القالب عند الرفض (8=refill مرفوض، 10=إلغاء مرفوض)

JSON:
{{"action":"template|escalate|ai","template_id":null,"order_id":null,"escalate_reason":"","resolve_template_id":18,"reject_template_id":8}}

رسالة العميل: {text}"""

    headers = {"x-goog-api-key": config.AI_API_KEY, "Content-Type": "application/json"}
    model = config.ai_model()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }

    async with httpx.AsyncClient(timeout=60.0) as client:
        for m in config.GEMINI_FALLBACK_MODELS:
            try:
                resp = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                    headers=headers,
                    json=body,
                )
                if resp.status_code == 429:
                    continue
                resp.raise_for_status()
                raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(raw)
            except Exception as exc:
                logger.warning("classify failed on %s: %s", m, exc)
                continue

    return {"action": "ai"}


async def route_message(
    text: str,
    history: list[dict[str, str]],
    from_user: dict,
    *,
    has_pending_escalation: bool = False,
) -> RouteResult:
    order_id = extract_order_id(text)

    # First message / greeting
    if not history and GREETING_RE.search(text.strip()):
        return RouteResult(action="template", reply=get_template(1), template_id=1)

    if GREETING_RE.search(text.strip()) and len(text.strip()) < 30 and not order_id:
        return RouteResult(action="template", reply=get_template(1), template_id=1)

    # Keyword rules
    for pattern, tid in KEYWORD_RULES:
        if pattern.search(text) and tid in DIRECT_TEMPLATES:
            return RouteResult(action="template", reply=get_template(tid), template_id=tid, order_id=order_id)

    # Order number mentioned → always escalate for status check
    if order_id and re.search(
        r"(?:وين|حالة|status|متى|تأخر|delay|refill|تعويض|استرد|refund|الغ|cancel|مكتمل|complete)",
        text,
        re.I,
    ):
        return RouteResult(
            action="escalate",
            reply=get_template(15),
            order_id=order_id,
            escalate_reason=text,
            resolve_template_id=_guess_resolve_template(text),
            reject_template_id=_guess_reject_template(text),
        )

    # Has order number but unclear → escalate
    if order_id:
        return RouteResult(
            action="escalate",
            reply=get_template(15),
            order_id=order_id,
            escalate_reason=text,
        )

    # Ask for order number if they mention order issue without number
    if re.search(
        r"(?:طلب|order|refill|تعويض|استرد|الغ|cancel|تأخر|delay|حالة)",
        text,
        re.I,
    ):
        return RouteResult(action="template", reply=get_template(2), template_id=2)

    # AI classification
    try:
        result = await _classify_with_ai(text, history)
    except Exception:
        logger.exception("classification failed, falling back to ai")
        result = {"action": "ai"}

    action = result.get("action", "ai")
    ai_order = result.get("order_id") or order_id

    if action == "template":
        tid = int(result["template_id"])
        if tid in ADMIN_ONLY_TEMPLATES:
            action = "escalate"
        elif tid in DIRECT_TEMPLATES:
            return RouteResult(
                action="template",
                reply=get_template(tid),
                template_id=tid,
                order_id=ai_order,
            )

    if action == "escalate" or (action == "template" and int(result.get("template_id", 0)) in ADMIN_ONLY_TEMPLATES):
        return RouteResult(
            action="escalate",
            reply=get_template(15),
            order_id=ai_order,
            escalate_reason=result.get("escalate_reason") or text,
            resolve_template_id=int(result.get("resolve_template_id", 18)),
            reject_template_id=int(result.get("reject_template_id", 8)),
        )

    # Free AI reply
    ai_text = await generate_reply(history, text)
    return RouteResult(action="ai", reply=ai_text, order_id=ai_order)


def _guess_resolve_template(text: str) -> int:
    if re.search(r"refill|تعويض|تعبئة", text, re.I):
        return 7
    if re.search(r"استرد|refund|رصيد", text, re.I):
        return 9
    if re.search(r"مكتمل|complete|تم", text, re.I):
        return 4
    if re.search(r"تنفيذ|processing|progress", text, re.I):
        return 3
    return 18


def _guess_reject_template(text: str) -> int:
    if re.search(r"الغ|cancel", text, re.I):
        return 10
    if re.search(r"refill|تعويض", text, re.I):
        return 8
    return 8


def format_escalation_message(
    *,
    customer_text: str,
    from_user: dict,
    chat_id: int,
    order_id: str | None,
    reason: str,
    escape_html,
) -> str:
    order_line = order_id or "غير محدد"
    safe_text = escape_html(customer_text[:1500])
    return (
        "🔔 <b>طلب مراجعة — تعزيز</b>\n\n"
        f"👤 <b>العميل:</b> {escape_html(from_user.get('first_name', ''))} "
        f"{'@' + from_user['username'] if from_user.get('username') else ''}\n"
        f"🆔 <b>Telegram ID:</b> <code>{from_user.get('id')}</code>\n"
        f"💬 <b>المحادثة:</b> <code>{chat_id}</code>\n\n"
        f"📦 <b>رقم الطلب:</b> <code>{order_line}</code>\n"
        f"📝 <b>المشكلة:</b>\n{safe_text}\n\n"
        f"📋 <b>الحساب:</b> {escape_html(_format_user(from_user))}"
    )
