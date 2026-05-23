from __future__ import annotations

import json
import logging

from groq import Groq

from config import GROQ_API_KEY, GROQ_MODEL
from taxonomy import flatten_modes, load_categories

log = logging.getLogger(__name__)

_client = Groq(api_key=GROQ_API_KEY)

TOOL_NAME = "log_transaction"

LOG_TRANSACTION_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": (
            "Extract structured fields from a single free-form personal-finance "
            "message and emit them so the bot can log the transaction."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "amount": {
                    "type": ["number", "null"],
                    "description": "Amount in rupees. Null only if the message has no parseable number (then also put 'amount' in missing_fields).",
                },
                "category": {
                    "type": ["string", "null"],
                    "description": "Pick from the provided categories list. Use 'miscellaneous' only if truly nothing fits.",
                },
                "mode": {
                    "type": "string",
                    "description": (
                        "Payment mode. Pick from the provided modes list. If the message "
                        "does not state any mode, use the literal string 'not classified'. "
                        "Do NOT guess a mode that wasn't mentioned."
                    ),
                },
                "comment": {
                    "type": ["string", "null"],
                    "description": "Short free-text note pulled from the message (merchant or item).",
                },
                "on_behalf_of": {
                    "type": ["string", "null"],
                    "description": (
                        "Required when category=lending. The person whose net balance moves. "
                        "In 'X stuff paid for Y', this is Y. In 'paid X for Y stuff', this is Y. "
                        "In 'paid X' with no other person mentioned, this is X."
                    ),
                },
                "counterparty": {
                    "type": ["string", "null"],
                    "description": (
                        "Only for lending. The actual person paid/received from, if different "
                        "from on_behalf_of. Example: 'jeevach stuff paid for kartik' → counterparty=jeevach."
                    ),
                },
                "direction": {
                    "type": ["string", "null"],
                    "enum": ["paid", "received", None],
                    "description": "Required when category=lending. 'paid' if you spent money, 'received' if money came to you.",
                },
                "confidence": {
                    "type": "string",
                    "enum": ["high", "medium", "low"],
                    "description": "high = all required fields explicit; medium = inferred; low = guessing.",
                },
                "suggested_new_mode": {
                    "type": ["string", "null"],
                    "description": (
                        "Populate ONLY when the user named a specific mode/card/instrument that is not in the "
                        "modes list (e.g. 'axis myzone'). Use exact wording, properly cased. Leave null if "
                        "the user simply did not mention any mode."
                    ),
                },
                "suggested_new_category": {
                    "type": ["string", "null"],
                    "description": "Populate ONLY when nothing in the categories list reasonably fits.",
                },
                "missing_fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "List of REQUIRED fields the bot must ask the user about. Only include: "
                        "'amount' (if unparseable), 'on_behalf_of' (lending only), 'direction' (lending only)."
                    ),
                },
                "clarifying_question": {
                    "type": ["string", "null"],
                    "description": "If missing_fields is non-empty, a one-line question the bot can show the user.",
                },
            },
            "required": ["amount", "category", "mode", "confidence", "missing_fields"],
        },
    },
}


FEW_SHOT_EXAMPLES = """
Examples (input → function call arguments):

1. "150rs swiggy from hdfc swiggy card"
   → amount=150, category="food", mode="Swiggy HDFC", comment="swiggy",
     confidence="high", missing_fields=[]

2. "2500rs jeevach stuff paid for kartik"
   → amount=2500, category="lending", mode="not classified", comment="jeevach stuff",
     on_behalf_of="kartik", counterparty="jeevach", direction="paid",
     confidence="high", missing_fields=[]

3. "120rs zepto"
   → amount=120, category="quick commerce", mode="not classified", comment="zepto",
     confidence="high", missing_fields=[]

4. "6745rs received from sarthak for stuff"
   → amount=6745, category="lending", mode="not classified", comment="stuff",
     on_behalf_of="sarthak", counterparty="sarthak", direction="received",
     confidence="high", missing_fields=[]

5. "478rs swiggy axis myzone"
   → amount=478, category="food", mode="not classified", comment="swiggy",
     confidence="medium", suggested_new_mode="Axis Myzone", missing_fields=[]

6. "5000rs zerodha kite"
   → amount=5000, category="investments", mode="not classified", comment="zerodha kite",
     confidence="high", missing_fields=[]

7. "paid 2500 to jeevach" (no on_behalf_of context)
   → amount=2500, category="lending", mode="not classified", comment="",
     counterparty="jeevach", direction="paid",
     confidence="medium", missing_fields=["on_behalf_of"],
     clarifying_question="Whose tab should this go on?"

8. "1199 amazon hdfc millenia"
   → amount=1199, category="amazon", mode="HDFC Millenia", comment="amazon",
     confidence="high", missing_fields=[]
""".strip()


def _build_system_instruction(known_people: list[str]) -> str:
    modes = flatten_modes()
    categories = load_categories()
    people_block = ", ".join(known_people) if known_people else "(none yet)"
    return f"""\
You are a personal-finance message classifier. Each user message describes ONE transaction in free-form English or Hinglish. Your job is to extract structured fields and emit them via the `{TOOL_NAME}` function call.

# Valid categories
{', '.join(categories)}

# Valid modes
{', '.join(modes)}

# Known people (from past lending entries)
{people_block}

# Rules
- Always call the `{TOOL_NAME}` function exactly once. Never reply with plain text.
- Pick `category` and `mode` from the lists above. Lowercase categories, preserve case for modes.
- If the user did NOT state a payment mode, set `mode` to the literal string `not classified`. Do NOT invent or default a mode.
- If the user named a mode that is clearly a new credit card or instrument (e.g. "axis myzone", "icici amazon pay") that's not in the modes list, set `mode` to `not classified` AND set `suggested_new_mode` to the cleaned-up name. The bot will offer to add it.
- UPI/NEFT/RTGS/IMPS are always written as `"<METHOD> - <BANK>"` (e.g. `"UPI - HDFC"`). If only the method is mentioned without the bank, treat it like an unstated mode.
- For lending: `on_behalf_of` is the person whose net balance moves. `counterparty` is the actual recipient/sender. They are the same when you transact directly with that person.
- `missing_fields` should only contain: `amount`, `on_behalf_of`, `direction`. Never include `mode` — missing mode is silent.
- `comment` should be a short note (merchant or item), NOT the full original message.

{FEW_SHOT_EXAMPLES}
"""


def classify(text: str, known_people: list[str]) -> dict:
    system_instruction = _build_system_instruction(known_people)

    response = _client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": text},
        ],
        tools=[LOG_TRANSACTION_TOOL],
        tool_choice={"type": "function", "function": {"name": TOOL_NAME}},
        temperature=0.1,
        max_tokens=512,
    )

    usage = getattr(response, "usage", None)
    if usage is not None:
        log.info(
            "classifier usage: prompt=%s completion=%s total=%s",
            getattr(usage, "prompt_tokens", 0),
            getattr(usage, "completion_tokens", 0),
            getattr(usage, "total_tokens", 0),
        )

    message = response.choices[0].message
    tool_calls = getattr(message, "tool_calls", None) or []
    for call in tool_calls:
        if call.function.name == TOOL_NAME:
            try:
                data = json.loads(call.function.arguments)
            except json.JSONDecodeError as e:
                raise RuntimeError(f"Classifier returned invalid JSON: {e}: {call.function.arguments}") from e
            log.info("classifier raw output: %s", data)
            _normalize(data)
            log.info("classifier normalized: %s", data)
            return data

    raise RuntimeError(f"Classifier did not return a tool call. Message: {message}")


def _normalize(data: dict) -> None:
    """Defensive cleanups so the bot can rely on stable shape downstream."""
    if not data.get("mode"):
        data["mode"] = "not classified"
    if data.get("category"):
        data["category"] = data["category"].lower().strip()
    if data.get("direction"):
        data["direction"] = data["direction"].lower().strip()
    for key in ("on_behalf_of", "counterparty", "suggested_new_mode", "suggested_new_category", "comment"):
        if data.get(key):
            data[key] = data[key].strip()
        else:
            data[key] = None
    if not data.get("missing_fields"):
        data["missing_fields"] = []
    if data.get("category") == "lending":
        if not data.get("on_behalf_of") and "on_behalf_of" not in data["missing_fields"]:
            data["missing_fields"].append("on_behalf_of")
        if not data.get("direction") and "direction" not in data["missing_fields"]:
            data["missing_fields"].append("direction")
    if (data.get("amount") in (None, 0)) and "amount" not in data["missing_fields"]:
        data["missing_fields"].append("amount")
    if "amount" not in data["missing_fields"] and data.get("amount") is not None:
        try:
            data["amount"] = float(data["amount"])
        except (TypeError, ValueError):
            data["missing_fields"].append("amount")
            data["amount"] = None
