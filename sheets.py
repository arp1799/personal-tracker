from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import gspread
from google.oauth2.service_account import Credentials
from gspread.exceptions import WorksheetNotFound

from config import GOOGLE_SERVICE_ACCOUNT_INFO, GOOGLE_SHEET_ID

IST = ZoneInfo("Asia/Kolkata")

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

TRANSACTIONS_TAB = "Transactions"
LENDING_TAB = "Lending"
NET_BALANCES_TAB = "Net Balances"
MODES_TAB = "Modes"
CATEGORIES_TAB = "Categories"
INBOX_TAB = "Inbox"

TRANSACTIONS_HEADERS = ["Date (IST)", "Category", "Amount (₹)", "Mode", "Comment", "Raw Message", "TID"]
LENDING_HEADERS = [
    "Date (IST)",
    "On Behalf Of",
    "Counterparty",
    "Direction",
    "Amount (₹)",
    "Mode",
    "Comment",
    "Raw Message",
    "TID",
]
NET_BALANCES_HEADERS = ["Person", "Total Paid", "Total Received", "Net (Received − Paid)"]
MODES_HEADERS = ["Label", "Bucket"]
CATEGORIES_HEADERS = ["Name"]
INBOX_HEADERS = ["Date (IST)", "Raw Message", "Error"]


_client = None
_spreadsheet = None


def get_client() -> gspread.Client:
    global _client
    if _client is None:
        creds = Credentials.from_service_account_info(GOOGLE_SERVICE_ACCOUNT_INFO, scopes=SCOPES)
        _client = gspread.authorize(creds)
    return _client


def get_spreadsheet() -> gspread.Spreadsheet:
    global _spreadsheet
    if _spreadsheet is None:
        _spreadsheet = get_client().open_by_key(GOOGLE_SHEET_ID)
    return _spreadsheet


def _ensure_tab(title: str, headers: list[str]) -> gspread.Worksheet:
    ss = get_spreadsheet()
    try:
        ws = ss.worksheet(title)
    except WorksheetNotFound:
        ws = ss.add_worksheet(title=title, rows=1000, cols=max(len(headers), 8))
        ws.append_row(headers, value_input_option="USER_ENTERED")
        ws.format("A1:Z1", {"textFormat": {"bold": True}})
        return ws

    first_row = ws.row_values(1)
    if first_row != headers:
        ws.update("A1", [headers], value_input_option="USER_ENTERED")
        ws.format("A1:Z1", {"textFormat": {"bold": True}})
    return ws


def ensure_structure() -> None:
    _ensure_tab(TRANSACTIONS_TAB, TRANSACTIONS_HEADERS)
    _ensure_tab(LENDING_TAB, LENDING_HEADERS)
    _ensure_tab(MODES_TAB, MODES_HEADERS)
    _ensure_tab(CATEGORIES_TAB, CATEGORIES_HEADERS)
    _ensure_tab(INBOX_TAB, INBOX_HEADERS)

    ss = get_spreadsheet()
    try:
        ws = ss.worksheet(NET_BALANCES_TAB)
        existing = ws.acell("A2").value
    except WorksheetNotFound:
        ws = ss.add_worksheet(title=NET_BALANCES_TAB, rows=200, cols=6)
        existing = None

    ws.update("A1", [NET_BALANCES_HEADERS], value_input_option="USER_ENTERED")
    ws.format("A1:D1", {"textFormat": {"bold": True}})

    if existing != "=UNIQUE(FILTER(Lending!B2:B, Lending!B2:B<>\"\"))":
        ws.update(
            "A2",
            [["=UNIQUE(FILTER(Lending!B2:B, Lending!B2:B<>\"\"))"]],
            value_input_option="USER_ENTERED",
        )
        sumifs_rows = []
        for row in range(2, 201):
            sumifs_rows.append(
                [
                    f'=IF(A{row}="","",SUMIFS(Lending!E:E, Lending!B:B, A{row}, Lending!D:D, "Paid"))',
                    f'=IF(A{row}="","",SUMIFS(Lending!E:E, Lending!B:B, A{row}, Lending!D:D, "Received"))',
                    f'=IF(A{row}="","",C{row}-B{row})',
                ]
            )
        ws.update("B2:D200", sumifs_rows, value_input_option="USER_ENTERED")

    # Seed taxonomy tabs with defaults if empty. Lazy import to avoid a cycle.
    import taxonomy
    taxonomy.seed_if_empty()


# ---------- Generic tab helpers (used by taxonomy.py) ----------

def list_rows(tab: str, skip_header: bool = True) -> list[list[str]]:
    """Return all non-empty rows from a tab (excluding header by default)."""
    try:
        ws = get_spreadsheet().worksheet(tab)
    except WorksheetNotFound:
        return []
    rows = ws.get_all_values()
    if skip_header and rows:
        rows = rows[1:]
    return [r for r in rows if any(cell.strip() for cell in r)]


def list_column(tab: str, col: int = 1, skip_header: bool = True) -> list[str]:
    """Return non-empty values from one column (1-indexed)."""
    try:
        ws = get_spreadsheet().worksheet(tab)
    except WorksheetNotFound:
        return []
    values = ws.col_values(col)
    if skip_header and values:
        values = values[1:]
    return [v.strip() for v in values if v.strip()]


def append_to_tab(tab: str, row: list) -> None:
    ws = get_spreadsheet().worksheet(tab)
    ws.append_row(row, value_input_option="USER_ENTERED")


# ---------- Transaction writes ----------

def _now_iso() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


def _next_tid() -> int:
    """Monotonic counter shared across Transactions + Lending. Returns max(existing) + 1."""
    max_tid = 0
    for tab in (TRANSACTIONS_TAB, LENDING_TAB):
        try:
            ws = get_spreadsheet().worksheet(tab)
        except WorksheetNotFound:
            continue
        headers = ws.row_values(1)
        if "TID" not in headers:
            continue
        col_idx = headers.index("TID") + 1  # 1-indexed
        values = ws.col_values(col_idx)[1:]  # skip header
        for v in values:
            try:
                max_tid = max(max_tid, int(v))
            except (ValueError, TypeError):
                pass
    return max_tid + 1


def append_transaction(category: str, amount: float, mode: str, comment: str, raw: str) -> tuple[int, int]:
    """Returns (row_number, tid)."""
    ws = _ensure_tab(TRANSACTIONS_TAB, TRANSACTIONS_HEADERS)
    tid = _next_tid()
    row = [_now_iso(), category, amount, mode, comment or "", raw, tid]
    ws.append_row(row, value_input_option="USER_ENTERED")
    return len(ws.col_values(1)), tid


def append_lending(
    on_behalf_of: str,
    counterparty: str,
    direction: str,
    amount: float,
    mode: str,
    comment: str,
    raw: str,
) -> tuple[int, int]:
    """Returns (row_number, tid)."""
    ws = _ensure_tab(LENDING_TAB, LENDING_HEADERS)
    tid = _next_tid()
    row = [
        _now_iso(),
        on_behalf_of,
        counterparty or on_behalf_of,
        direction.capitalize(),
        amount,
        mode,
        comment or "",
        raw,
        tid,
    ]
    ws.append_row(row, value_input_option="USER_ENTERED")
    return len(ws.col_values(1)), tid


def find_by_tid(tid: int) -> tuple[str, int, list[str], list[str]] | None:
    """Find a row by TID across Transactions + Lending. Returns (tab, row_number, headers, values) or None."""
    for tab in (TRANSACTIONS_TAB, LENDING_TAB):
        try:
            ws = get_spreadsheet().worksheet(tab)
        except WorksheetNotFound:
            continue
        headers = ws.row_values(1)
        if "TID" not in headers:
            continue
        tid_col = headers.index("TID") + 1
        values = ws.col_values(tid_col)
        for row_idx, v in enumerate(values[1:], start=2):  # skip header, 1-indexed
            try:
                if int(v) == tid:
                    return tab, row_idx, headers, ws.row_values(row_idx)
            except (ValueError, TypeError):
                continue
    return None


def append_inbox(raw: str, error: str) -> int:
    """Capture an unclassified message so the user never loses input. Returns row #."""
    ws = _ensure_tab(INBOX_TAB, INBOX_HEADERS)
    ws.append_row([_now_iso(), raw, error[:500]], value_input_option="USER_ENTERED")
    return len(ws.col_values(1))


def list_people() -> list[str]:
    """Unique On Behalf Of names from the Lending tab."""
    try:
        ws = get_spreadsheet().worksheet(LENDING_TAB)
    except WorksheetNotFound:
        return []
    col = ws.col_values(2)[1:]
    seen: set[str] = set()
    out: list[str] = []
    for name in col:
        name = name.strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return sorted(out, key=str.lower)


def delete_row(tab: str, row_number: int) -> list[str] | None:
    ws = get_spreadsheet().worksheet(tab)
    values = ws.row_values(row_number)
    if not values:
        return None
    ws.delete_rows(row_number)
    return values


def update_row(tab: str, row_number: int, headers: list[str], values: dict) -> None:
    ws = get_spreadsheet().worksheet(tab)
    row = [values.get(h, "") for h in headers]
    ws.update(f"A{row_number}", [row], value_input_option="USER_ENTERED")
