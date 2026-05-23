from __future__ import annotations

import logging
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import sheets
import taxonomy
from classifier import classify
from config import ALLOWED_USER_IDS, TELEGRAM_BOT_TOKEN

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("bot")

MODES_PER_PAGE = 12
PEOPLE_PER_PAGE = 12

HELP_TEXT = (
    "👋 Just type a transaction in plain English. Examples:\n\n"
    "• `150rs swiggy from hdfc swiggy card`\n"
    "• `120rs zepto`\n"
    "• `2500rs jeevach stuff paid for kartik`\n"
    "• `6745rs received from sarthak`\n"
    "• `1199 amazon hdfc millenia`\n\n"
    "Every row gets a TID like `#42` shown in my reply.\n\n"
    "Commands:\n"
    "`/undo` — delete the last row I wrote in this session\n"
    "`/undo 42` — delete the row with TID 42 (any tab)\n"
    "`/edit 42` — open the editor for the row with TID 42\n"
    "`/cancel` — abort any in-progress prompt\n"
    "`/help` — show this message"
)


def _parse_tid_arg(args: list[str]) -> int | None:
    """Accept '/undo 42', '/undo #42', '/undo tid:42', '/undo tid: 42'. Returns int or None."""
    if not args:
        return None
    joined = " ".join(args).lower().replace("tid:", "").replace("#", "").strip()
    try:
        return int(joined)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _summary(parsed: dict, tid: int | None = None) -> str:
    cat = (parsed.get("category") or "?").title()
    amt = parsed.get("amount")
    mode = parsed.get("mode") or "not classified"
    comment = parsed.get("comment") or ""
    tid_part = f"#{tid} · " if tid else ""

    if parsed.get("category") == "lending":
        direction = (parsed.get("direction") or "?").title()
        on_behalf = parsed.get("on_behalf_of") or "?"
        counterparty = parsed.get("counterparty") or on_behalf
        cp_part = f" (via {counterparty})" if counterparty and counterparty.lower() != on_behalf.lower() else ""
        line = f"✓ {tid_part}Lending · {direction} · ₹{amt} · {on_behalf}{cp_part} · {mode}"
    else:
        line = f"✓ {tid_part}{cat} · ₹{amt} · {mode}"

    if comment:
        line += f' · "{comment}"'
    return line


def _edit_undo_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✏️ Edit", callback_data="edit"),
            InlineKeyboardButton("↩️ Undo", callback_data="undo"),
        ]
    ])


def _modes_keyboard(page: int = 0) -> InlineKeyboardMarkup:
    modes = [m for m in taxonomy.flatten_modes() if m != "not classified"]
    total_pages = max(1, (len(modes) + MODES_PER_PAGE - 1) // MODES_PER_PAGE)
    page = page % total_pages
    chunk = modes[page * MODES_PER_PAGE : (page + 1) * MODES_PER_PAGE]
    rows: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(chunk), 2):
        row = [InlineKeyboardButton(chunk[i], callback_data=f"pick_mode:{chunk[i]}")]
        if i + 1 < len(chunk):
            row.append(InlineKeyboardButton(chunk[i + 1], callback_data=f"pick_mode:{chunk[i+1]}"))
        rows.append(row)
    nav: list[InlineKeyboardButton] = []
    if total_pages > 1:
        nav.append(InlineKeyboardButton("◀️", callback_data=f"mode_page:{page-1}"))
        nav.append(InlineKeyboardButton(f"{page+1}/{total_pages}", callback_data="noop"))
        nav.append(InlineKeyboardButton("▶️", callback_data=f"mode_page:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("Skip — use 'not classified'", callback_data="skip_mode")])
    return InlineKeyboardMarkup(rows)


def _categories_keyboard() -> InlineKeyboardMarkup:
    cats = taxonomy.load_categories()
    rows: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(cats), 2):
        row = [InlineKeyboardButton(cats[i].title(), callback_data=f"pick_cat:{cats[i]}")]
        if i + 1 < len(cats):
            row.append(InlineKeyboardButton(cats[i + 1].title(), callback_data=f"pick_cat:{cats[i+1]}"))
        rows.append(row)
    return InlineKeyboardMarkup(rows)


def _people_keyboard(extra_self_label: str | None = None) -> InlineKeyboardMarkup:
    people = sheets.list_people()
    rows: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(people), 3):
        rows.append(
            [
                InlineKeyboardButton(p, callback_data=f"pick_person:{p}")
                for p in people[i : i + 3]
            ]
        )
    if extra_self_label:
        rows.append([
            InlineKeyboardButton(
                f"{extra_self_label} (same)", callback_data=f"pick_person:{extra_self_label}"
            )
        ])
    rows.append([InlineKeyboardButton("➕ New person", callback_data="new_person")])
    return InlineKeyboardMarkup(rows)


def _direction_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Paid", callback_data="pick_direction:paid"),
            InlineKeyboardButton("Received", callback_data="pick_direction:received"),
        ]
    ])


def _edit_field_keyboard(parsed: dict) -> InlineKeyboardMarkup:
    is_lending = parsed.get("category") == "lending"
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(f"Amount: ₹{parsed.get('amount')}", callback_data="edit_field:amount"),
            InlineKeyboardButton(f"Mode: {parsed.get('mode')}", callback_data="edit_field:mode"),
        ],
        [
            InlineKeyboardButton(
                f"Category: {(parsed.get('category') or '?').title()}",
                callback_data="edit_field:category",
            ),
            InlineKeyboardButton(
                f"Comment: {parsed.get('comment') or '—'}", callback_data="edit_field:comment"
            ),
        ],
    ]
    if is_lending:
        rows.append([
            InlineKeyboardButton(
                f"On Behalf Of: {parsed.get('on_behalf_of') or '?'}",
                callback_data="edit_field:on_behalf_of",
            ),
            InlineKeyboardButton(
                f"Counterparty: {parsed.get('counterparty') or '?'}",
                callback_data="edit_field:counterparty",
            ),
        ])
        rows.append([
            InlineKeyboardButton(
                f"Direction: {(parsed.get('direction') or '?').title()}",
                callback_data="edit_field:direction",
            ),
        ])
    rows.append([InlineKeyboardButton("✅ Done", callback_data="done_edit")])
    return InlineKeyboardMarkup(rows)


# ---------------------------------------------------------------------------
# Write / re-write
# ---------------------------------------------------------------------------

def _write_row(user_data: dict, parsed: dict, raw: str) -> str:
    if parsed.get("category") == "lending":
        row_num, tid = sheets.append_lending(
            on_behalf_of=parsed["on_behalf_of"],
            counterparty=parsed.get("counterparty") or parsed["on_behalf_of"],
            direction=parsed["direction"],
            amount=parsed["amount"],
            mode=parsed.get("mode") or "not classified",
            comment=parsed.get("comment") or "",
            raw=raw,
        )
        user_data["last_write"] = {
            "tab": sheets.LENDING_TAB,
            "row": row_num,
            "headers": sheets.LENDING_HEADERS,
            "parsed": parsed,
            "raw": raw,
            "tid": tid,
        }
    else:
        row_num, tid = sheets.append_transaction(
            category=parsed.get("category") or "miscellaneous",
            amount=parsed["amount"],
            mode=parsed.get("mode") or "not classified",
            comment=parsed.get("comment") or "",
            raw=raw,
        )
        user_data["last_write"] = {
            "tab": sheets.TRANSACTIONS_TAB,
            "row": row_num,
            "headers": sheets.TRANSACTIONS_HEADERS,
            "parsed": parsed,
            "raw": raw,
            "tid": tid,
        }
    return _summary(parsed, tid=tid)


def _rewrite_last(user_data: dict) -> None:
    """After an edit, overwrite the last_write row in place (preserves TID)."""
    info = user_data["last_write"]
    parsed = info["parsed"]
    tid = info.get("tid", "")
    if info["tab"] == sheets.LENDING_TAB:
        values = {
            "Date (IST)": sheets._now_iso(),
            "On Behalf Of": parsed.get("on_behalf_of") or "",
            "Counterparty": parsed.get("counterparty") or parsed.get("on_behalf_of") or "",
            "Direction": (parsed.get("direction") or "").capitalize(),
            "Amount (₹)": parsed.get("amount"),
            "Mode": parsed.get("mode") or "not classified",
            "Comment": parsed.get("comment") or "",
            "Raw Message": info["raw"],
            "TID": tid,
        }
    else:
        values = {
            "Date (IST)": sheets._now_iso(),
            "Category": parsed.get("category") or "miscellaneous",
            "Amount (₹)": parsed.get("amount"),
            "Mode": parsed.get("mode") or "not classified",
            "Comment": parsed.get("comment") or "",
            "Raw Message": info["raw"],
            "TID": tid,
        }
    sheets.update_row(info["tab"], info["row"], info["headers"], values)


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(HELP_TEXT, parse_mode=ParseMode.MARKDOWN)


def _row_to_parsed(tab: str, headers: list[str], values: list[str]) -> dict:
    """Reconstruct a parsed-dict shape from a sheet row, so the edit flow can operate on it."""
    row = dict(zip(headers, values + [""] * (len(headers) - len(values))))
    try:
        amount = float(row.get("Amount (₹)", "")) if row.get("Amount (₹)", "") else None
    except (ValueError, TypeError):
        amount = None
    parsed = {
        "amount": amount,
        "mode": row.get("Mode") or "not classified",
        "comment": row.get("Comment") or "",
        "missing_fields": [],
    }
    if tab == sheets.LENDING_TAB:
        parsed["category"] = "lending"
        parsed["on_behalf_of"] = row.get("On Behalf Of") or ""
        parsed["counterparty"] = row.get("Counterparty") or ""
        parsed["direction"] = (row.get("Direction") or "").lower()
    else:
        parsed["category"] = (row.get("Category") or "miscellaneous").lower()
    return parsed


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    had_state = bool(
        context.user_data.get("awaiting")
        or context.user_data.get("pending")
        or context.user_data.get("editing_field")
    )
    _reset_conversation(context.user_data)
    if had_state:
        await update.message.reply_text("Cancelled. Send a fresh transaction whenever.")
    else:
        await update.message.reply_text("Nothing in progress.")


async def cmd_undo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    tid = _parse_tid_arg(context.args or [])
    if tid is not None:
        result = sheets.find_by_tid(tid)
        if not result:
            await update.message.reply_text(f"No row with TID {tid}.")
            return
        tab, row, _, values = result
        sheets.delete_row(tab, row)
        # Clear last_write if it was the same row, otherwise the user could re-undo a stale ref.
        last = context.user_data.get("last_write")
        if last and last.get("tid") == tid:
            context.user_data.pop("last_write", None)
        await update.message.reply_text(
            f"↩️ Deleted TID #{tid} from {tab}: {' · '.join(str(x) for x in values)}"
        )
        return

    info = context.user_data.get("last_write")
    if not info:
        await update.message.reply_text(
            "Nothing to undo in this session. Use `/undo 42` to delete a specific TID.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    deleted = sheets.delete_row(info["tab"], info["row"])
    context.user_data.pop("last_write", None)
    if deleted:
        await update.message.reply_text(f"↩️ Deleted: {' · '.join(str(x) for x in deleted)}")
    else:
        await update.message.reply_text("Row already gone.")


async def cmd_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    tid = _parse_tid_arg(context.args or [])
    if tid is None:
        await update.message.reply_text(
            "Usage: `/edit 42` (the TID I showed when I logged the row).",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    result = sheets.find_by_tid(tid)
    if not result:
        await update.message.reply_text(f"No row with TID {tid}.")
        return
    tab, row, headers, values = result
    parsed = _row_to_parsed(tab, headers, values)
    raw_msg = ""
    if "Raw Message" in headers:
        idx = headers.index("Raw Message")
        raw_msg = values[idx] if idx < len(values) else ""
    context.user_data["last_write"] = {
        "tab": tab,
        "row": row,
        "headers": headers,
        "parsed": parsed,
        "raw": raw_msg,
        "tid": tid,
    }
    await update.message.reply_text(
        f"Editing TID #{tid}.\n{_summary(parsed, tid=tid)}",
        reply_markup=_edit_field_keyboard(parsed),
    )


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (update.message.text or "").strip()
    if not text:
        return

    # Hi / hello → help.
    if text.lower() in {"hi", "hello", "hey", "start"}:
        await update.message.reply_text(HELP_TEXT, parse_mode=ParseMode.MARKDOWN)
        return

    # Are we waiting for a free-form follow-up (edit field, new person name, etc.)?
    awaiting = context.user_data.get("awaiting")
    if awaiting:
        await _handle_awaited_text(update, context, awaiting, text)
        return

    await _classify_and_route(update, context, text)


def _looks_like_number(text: str) -> bool:
    """Heuristic: 'just a number' replies for the amount prompt."""
    cleaned = text.lower().replace(",", "").replace("rs", "").replace("₹", "").strip()
    try:
        float(cleaned)
        return True
    except ValueError:
        return False


def _reset_conversation(user_data: dict) -> None:
    for key in ("awaiting", "pending", "pending_raw", "editing_field"):
        user_data.pop(key, None)


async def _classify_and_route(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    """Classify a fresh user message and route to confirmation or auto-write."""
    try:
        known_people = sheets.list_people()
        parsed = classify(text, known_people)
    except Exception as e:
        log.exception("classify failed")
        try:
            row = sheets.append_inbox(text, f"{type(e).__name__}: {e}")
            await update.message.reply_text(
                f"⚠️ Couldn't classify (`{type(e).__name__}`). "
                f"Saved your message to the *Inbox* tab (row {row}) so it's not lost.",
                parse_mode=ParseMode.MARKDOWN,
            )
        except Exception:
            log.exception("inbox fallback also failed")
            await update.message.reply_text("⚠️ Classifier failed and I couldn't even save to Inbox. Check logs.")
        return

    context.user_data["pending"] = parsed
    context.user_data["pending_raw"] = text
    await _act_on_parsed(update, context)


async def _act_on_parsed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Decide whether to auto-write or ask a confirmation question."""
    parsed: dict = context.user_data["pending"]
    raw: str = context.user_data["pending_raw"]
    reply = update.effective_message.reply_text

    missing = parsed.get("missing_fields") or []

    if "amount" in missing:
        await reply("I couldn't read the amount. Reply with just the number (e.g. `2500`).")
        context.user_data["awaiting"] = "amount"
        return

    if parsed.get("category") == "lending" and "on_behalf_of" in missing:
        await reply(
            f"Lending entry detected (₹{parsed.get('amount')}). Whose tab should this go on?",
            reply_markup=_people_keyboard(extra_self_label=parsed.get("counterparty")),
        )
        return

    if parsed.get("category") == "lending" and "direction" in missing:
        await reply("Was this paid or received?", reply_markup=_direction_keyboard())
        return

    if parsed.get("suggested_new_mode"):
        suggested = parsed["suggested_new_mode"]
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"✓ Yes, add '{suggested}' & log", callback_data=f"add_mode:{suggested}")],
            [InlineKeyboardButton("Pick from list", callback_data="pick_mode_menu")],
            [InlineKeyboardButton("Skip — use 'not classified'", callback_data="skip_mode")],
            [InlineKeyboardButton("Review all fields", callback_data="edit_pending")],
        ])
        cat = (parsed.get("category") or "?").title()
        await reply(
            f"Parsed: {cat} · ₹{parsed.get('amount')} · \"{parsed.get('comment') or ''}\"\n"
            f"Mode \"{suggested}\" isn't in your list yet.",
            reply_markup=kb,
        )
        return

    if parsed.get("suggested_new_category"):
        suggested = parsed["suggested_new_category"]
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"✓ Yes, add '{suggested}' & log", callback_data=f"add_cat:{suggested}")],
            [InlineKeyboardButton("Pick from list", callback_data="pick_cat_menu")],
            [InlineKeyboardButton("Review all fields", callback_data="edit_pending")],
        ])
        await reply(
            f"Category \"{suggested}\" isn't in your list yet.",
            reply_markup=kb,
        )
        return

    # Happy path — auto-write.
    summary = _write_row(context.user_data, parsed, raw)
    context.user_data.pop("pending", None)
    context.user_data.pop("pending_raw", None)
    await reply(summary, reply_markup=_edit_undo_keyboard())


async def _handle_awaited_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE, awaiting: str, text: str
) -> None:
    """Free-form text in response to a prior prompt (edit field, new person, etc.)."""
    pending = context.user_data.get("pending")

    if awaiting == "amount":
        if not _looks_like_number(text):
            # User moved on to a fresh transaction instead of answering. Reset and re-classify.
            _reset_conversation(context.user_data)
            await _classify_and_route(update, context, text)
            return
        amt = float(text.lower().replace(",", "").replace("rs", "").replace("₹", "").strip())
        if pending:
            pending["amount"] = amt
            pending["missing_fields"] = [f for f in pending["missing_fields"] if f != "amount"]
        context.user_data.pop("awaiting", None)
        await _act_on_parsed(update, context)
        return

    if awaiting == "new_person":
        if pending:
            pending["on_behalf_of"] = text
            pending["missing_fields"] = [f for f in pending["missing_fields"] if f != "on_behalf_of"]
        context.user_data.pop("awaiting", None)
        await _act_on_parsed(update, context)
        return

    if awaiting.startswith("edit_field:"):
        field = awaiting.split(":", 1)[1]
        last = context.user_data.get("last_write")
        if not last:
            await update.message.reply_text("No row to edit.")
            context.user_data.pop("awaiting", None)
            return
        parsed = last["parsed"]
        if field == "amount":
            if not _looks_like_number(text):
                await update.message.reply_text("Need a number. Try again or /cancel to abort.")
                return
            parsed["amount"] = float(text.lower().replace(",", "").replace("rs", "").replace("₹", "").strip())
        else:
            parsed[field] = text.strip()
        _rewrite_last(context.user_data)
        context.user_data.pop("awaiting", None)
        await update.message.reply_text(
            "Updated.\n" + _summary(parsed, tid=context.user_data["last_write"].get("tid")),
            reply_markup=_edit_field_keyboard(parsed),
        )
        return

    context.user_data.pop("awaiting", None)


# ---------------------------------------------------------------------------
# Callback handlers (button taps)
# ---------------------------------------------------------------------------

async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    pending = context.user_data.get("pending")
    last = context.user_data.get("last_write")

    if data == "noop":
        return

    # ---- pending-flow buttons ----
    if data.startswith("add_mode:") and pending:
        mode_name = data.split(":", 1)[1]
        taxonomy.add_mode(mode_name)
        pending["mode"] = mode_name
        pending["suggested_new_mode"] = None
        await query.edit_message_text(f"Added '{mode_name}' to your modes. Logging…")
        await _act_on_parsed(update, context)
        return

    if data == "pick_mode_menu" and pending:
        await query.edit_message_text("Pick a mode:", reply_markup=_modes_keyboard(0))
        return

    if data.startswith("mode_page:") and pending:
        page = int(data.split(":", 1)[1])
        await query.edit_message_reply_markup(reply_markup=_modes_keyboard(page))
        return

    if data.startswith("pick_mode:") and pending:
        mode = data.split(":", 1)[1]
        pending["mode"] = mode
        pending["suggested_new_mode"] = None
        await query.edit_message_text(f"Mode set to {mode}. Logging…")
        await _act_on_parsed(update, context)
        return

    if data == "skip_mode" and pending:
        pending["mode"] = "not classified"
        pending["suggested_new_mode"] = None
        await query.edit_message_text("Skipped mode. Logging…")
        await _act_on_parsed(update, context)
        return

    if data.startswith("add_cat:") and pending:
        cat = data.split(":", 1)[1]
        taxonomy.add_category(cat)
        pending["category"] = cat.lower()
        pending["suggested_new_category"] = None
        await query.edit_message_text(f"Added '{cat}' to your categories. Logging…")
        await _act_on_parsed(update, context)
        return

    if data == "pick_cat_menu" and pending:
        await query.edit_message_text("Pick a category:", reply_markup=_categories_keyboard())
        return

    if data.startswith("pick_cat:") and pending:
        cat = data.split(":", 1)[1]
        pending["category"] = cat.lower()
        pending["suggested_new_category"] = None
        await query.edit_message_text(f"Category set to {cat}. Logging…")
        await _act_on_parsed(update, context)
        return

    if data.startswith("pick_person:") and pending:
        person = data.split(":", 1)[1]
        pending["on_behalf_of"] = person
        pending["missing_fields"] = [f for f in pending["missing_fields"] if f != "on_behalf_of"]
        await query.edit_message_text(f"On behalf of: {person}. Continuing…")
        await _act_on_parsed(update, context)
        return

    if data == "new_person" and pending:
        context.user_data["awaiting"] = "new_person"
        await query.edit_message_text("Type the person's name:")
        return

    if data.startswith("pick_direction:") and pending:
        direction = data.split(":", 1)[1]
        pending["direction"] = direction
        pending["missing_fields"] = [f for f in pending["missing_fields"] if f != "direction"]
        await query.edit_message_text(f"Direction: {direction}. Continuing…")
        await _act_on_parsed(update, context)
        return

    if data == "edit_pending" and pending:
        # Commit the row with current values, then let the user edit via the
        # standard post-write Edit flow (which operates on last_write). Only
        # reachable when missing_fields is already satisfied, so this is safe.
        pending["mode"] = pending.get("mode") or "not classified"
        pending["suggested_new_mode"] = None
        pending["suggested_new_category"] = None
        raw = context.user_data.get("pending_raw", "")
        summary = _write_row(context.user_data, pending, raw)
        context.user_data.pop("pending", None)
        context.user_data.pop("pending_raw", None)
        await query.edit_message_text(
            summary + "\n\nTap a field to edit:",
            reply_markup=_edit_field_keyboard(pending),
        )
        return

    # ---- post-write buttons (Edit / Undo on the success message) ----
    if data == "edit" and last:
        await query.edit_message_text(
            f"Editing last row.\n{_summary(last['parsed'], tid=last.get('tid'))}",
            reply_markup=_edit_field_keyboard(last["parsed"]),
        )
        return

    if data == "undo" and last:
        deleted = sheets.delete_row(last["tab"], last["row"])
        context.user_data.pop("last_write", None)
        if deleted:
            await query.edit_message_text(f"↩️ Deleted: {' · '.join(str(x) for x in deleted)}")
        else:
            await query.edit_message_text("Row already gone.")
        return

    if data.startswith("edit_field:") and last:
        field = data.split(":", 1)[1]
        if field in {"category", "mode", "direction"}:
            # Use a picker for these.
            if field == "category":
                await query.edit_message_text("Pick category:", reply_markup=_categories_keyboard())
                context.user_data["awaiting"] = None  # handled by callbacks below
                context.user_data["editing_field"] = "category"
            elif field == "mode":
                await query.edit_message_text("Pick mode:", reply_markup=_modes_keyboard(0))
                context.user_data["editing_field"] = "mode"
            else:
                await query.edit_message_text("Pick direction:", reply_markup=_direction_keyboard())
                context.user_data["editing_field"] = "direction"
            return
        # Free-text fields.
        context.user_data["awaiting"] = f"edit_field:{field}"
        await query.edit_message_text(f"Reply with the new value for {field}:")
        return

    if data == "done_edit":
        await query.edit_message_text("Saved.")
        return

    # ---- in-place edit pickers when the user is editing a field of last_write ----
    editing_field = context.user_data.get("editing_field")
    if editing_field and last:
        parsed = last["parsed"]
        if editing_field == "category" and data.startswith("pick_cat:"):
            parsed["category"] = data.split(":", 1)[1].lower()
        elif editing_field == "mode" and data.startswith("pick_mode:"):
            parsed["mode"] = data.split(":", 1)[1]
        elif editing_field == "mode" and data == "skip_mode":
            parsed["mode"] = "not classified"
        elif editing_field == "mode" and data.startswith("mode_page:"):
            page = int(data.split(":", 1)[1])
            await query.edit_message_reply_markup(reply_markup=_modes_keyboard(page))
            return
        elif editing_field == "direction" and data.startswith("pick_direction:"):
            parsed["direction"] = data.split(":", 1)[1]
        else:
            return
        _rewrite_last(context.user_data)
        context.user_data.pop("editing_field", None)
        await query.edit_message_text(
            "Updated.\n" + _summary(parsed, tid=last.get("tid")),
            reply_markup=_edit_field_keyboard(parsed),
        )
        return


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    log.info("Ensuring Google Sheet structure…")
    sheets.ensure_structure()
    log.info("Sheet ready. Starting Telegram bot.")

    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    user_filter = filters.User(ALLOWED_USER_IDS)

    app.add_handler(CommandHandler("start", cmd_start, filters=user_filter))
    app.add_handler(CommandHandler("help", cmd_start, filters=user_filter))
    app.add_handler(CommandHandler("undo", cmd_undo, filters=user_filter))
    app.add_handler(CommandHandler("edit", cmd_edit, filters=user_filter))
    app.add_handler(CommandHandler("cancel", cmd_cancel, filters=user_filter))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & user_filter, on_message))
    app.add_handler(CallbackQueryHandler(on_callback))

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
