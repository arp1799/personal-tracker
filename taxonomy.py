from __future__ import annotations

import time
from threading import Lock

import sheets

CACHE_TTL_SECONDS = 60

_BUCKET_CREDIT = "credit_card"
_BUCKET_BANK = "bank_account"
_BUCKET_METHOD = "transfer_method"
_BUCKET_STANDALONE = "standalone"

BANK_BOUND_METHODS = {"UPI", "NEFT", "RTGS", "IMPS"}

SEED_MODES: list[tuple[str, str]] = [
    ("Indus", _BUCKET_CREDIT),
    ("HDFC Millenia", _BUCKET_CREDIT),
    ("Swiggy HDFC", _BUCKET_CREDIT),
    ("Amex Travel", _BUCKET_CREDIT),
    ("OneCard", _BUCKET_CREDIT),
    ("IDFC Rupay", _BUCKET_CREDIT),
    ("HDFC", _BUCKET_BANK),
    ("Kotak", _BUCKET_BANK),
    ("IDFC", _BUCKET_BANK),
    ("UPI", _BUCKET_METHOD),
    ("NEFT", _BUCKET_METHOD),
    ("RTGS", _BUCKET_METHOD),
    ("IMPS", _BUCKET_METHOD),
    ("Cash", _BUCKET_STANDALONE),
]

SEED_CATEGORIES: list[str] = [
    "monthly regular expenses",
    "investments",
    "food",
    "amazon",
    "quick commerce",
    "lending",
    "miscellaneous",
]


_lock = Lock()
_cache = {
    "modes": None,         # list[dict{"label", "bucket"}] | None
    "categories": None,    # list[str] | None
    "fetched_at": 0.0,
}


def _cache_fresh() -> bool:
    return (time.time() - _cache["fetched_at"]) < CACHE_TTL_SECONDS


def invalidate_cache() -> None:
    with _lock:
        _cache["modes"] = None
        _cache["categories"] = None
        _cache["fetched_at"] = 0.0


def _refresh() -> None:
    with _lock:
        if _cache["modes"] is not None and _cache_fresh():
            return
        rows = sheets.list_rows(sheets.MODES_TAB)
        modes = []
        for r in rows:
            label = (r[0] if len(r) > 0 else "").strip()
            bucket = (r[1] if len(r) > 1 else "").strip().lower() or _BUCKET_STANDALONE
            if label:
                modes.append({"label": label, "bucket": bucket})
        cats = [c.lower() for c in sheets.list_column(sheets.CATEGORIES_TAB, col=1)]
        _cache["modes"] = modes
        _cache["categories"] = cats
        _cache["fetched_at"] = time.time()


def load_modes() -> list[dict]:
    if _cache["modes"] is None or not _cache_fresh():
        _refresh()
    return list(_cache["modes"])


def load_categories() -> list[str]:
    if _cache["categories"] is None or not _cache_fresh():
        _refresh()
    return list(_cache["categories"])


def flatten_modes() -> list[str]:
    """Turn the bucketed modes into the flat label list the classifier sees.

    Credit cards: as-is.
    Bank accounts × bank-bound methods (UPI/NEFT/RTGS/IMPS): "METHOD - BANK".
    Standalone (Cash, etc.): as-is.
    Plus the literal "not classified" sentinel.
    """
    modes = load_modes()
    cards = [m["label"] for m in modes if m["bucket"] == _BUCKET_CREDIT]
    banks = [m["label"] for m in modes if m["bucket"] == _BUCKET_BANK]
    methods = [m["label"] for m in modes if m["bucket"] == _BUCKET_METHOD]
    standalone = [m["label"] for m in modes if m["bucket"] == _BUCKET_STANDALONE]

    out: list[str] = []
    out.extend(cards)
    for method in methods:
        if method.upper() in BANK_BOUND_METHODS:
            for bank in banks:
                out.append(f"{method} - {bank}")
        else:
            out.append(method)
    out.extend(standalone)
    out.append("not classified")

    seen: set[str] = set()
    deduped: list[str] = []
    for label in out:
        if label not in seen:
            seen.add(label)
            deduped.append(label)
    return deduped


def add_mode(label: str, bucket: str = _BUCKET_CREDIT) -> None:
    label = label.strip()
    if not label:
        return
    bucket = (bucket or _BUCKET_CREDIT).strip().lower()
    existing = {m["label"].lower() for m in load_modes()}
    if label.lower() in existing:
        return
    sheets.append_to_tab(sheets.MODES_TAB, [label, bucket])
    invalidate_cache()


def add_category(name: str) -> None:
    name = name.strip().lower()
    if not name:
        return
    existing = {c.lower() for c in load_categories()}
    if name in existing:
        return
    sheets.append_to_tab(sheets.CATEGORIES_TAB, [name])
    invalidate_cache()


def seed_if_empty() -> None:
    """Called once from sheets.ensure_structure() on first run."""
    existing_modes = sheets.list_rows(sheets.MODES_TAB)
    if not existing_modes:
        for label, bucket in SEED_MODES:
            sheets.append_to_tab(sheets.MODES_TAB, [label, bucket])

    existing_cats = sheets.list_column(sheets.CATEGORIES_TAB, col=1)
    if not existing_cats:
        for name in SEED_CATEGORIES:
            sheets.append_to_tab(sheets.CATEGORIES_TAB, [name])

    invalidate_cache()
