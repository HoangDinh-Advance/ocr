"""
Dynamic column type inference.

Determines data types (date, money, text, ID) and semantic hints
(debit, credit, balance, description) for each column based on:
1. Header name keyword matching (primary signal)
2. Cell content pattern analysis (secondary signal)
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from src.models import ColumnMeta, DataType, SemanticHint

# ------------------------------------------------------------------ #
#  Keyword groups for header matching
# ------------------------------------------------------------------ #
HEADER_KEYWORD_GROUPS: Dict[str, List[str]] = {
    "date": [
        "ngày", "ngay", "date", "posting date", "transaction date",
        "value date", "ngày gd", "ngay gd", "ngày hiệu lực", "ngay hieu luc",
        "ngày giao dịch", "ngay giao dich",
    ],
    "time": [
        "giờ", "gio", "time", "giờ gd", "gio gd",
    ],
    "description": [
        "nội dung", "noi dung", "description", "details",
        "nội dung giao dịch", "noi dung giao dich",
        "diễn giải", "dien giai", "mô tả", "mo ta",
        "transaction details", "chi tiết", "chi tiet",
    ],
    "transaction_id": [
        "số gd", "so gd", "mã gd", "ma gd", "mã giao dịch", "ma giao dich",
        "transaction id", "txn id", "reference", "ref no",
        "số tham chiếu", "so tham chieu", "mã tham chiếu", "ma tham chieu",
        "số bút toán", "so but toan",
    ],
    "stt": [
        "stt", "stk", "no.", "#", "số thứ tự", "so thu tu",
    ],
    "debit": [
        "số tiền rút ra", "so tien rut ra", "rút ra", "rut ra",
        "ghi nợ", "ghi no", "debit", "withdrawal", "withdraw",
        "phát sinh nợ", "phat sinh no", "nợ",
    ],
    "credit": [
        "số tiền gửi vào", "so tien gui vao", "gửi vào", "gui vao",
        "ghi có", "ghi co", "credit", "deposit", "received",
        "phát sinh có", "phat sinh co", "có",
    ],
    "balance": [
        "số dư", "so du", "balance", "available balance",
        "running balance", "số dư cuối", "so du cuoi",
    ],
    "amount": [
        "số tiền", "so tien", "amount", "total",
    ],
}

# ------------------------------------------------------------------ #
#  Regex patterns for cell content classification
# ------------------------------------------------------------------ #
DATE_PATTERNS = [
    re.compile(r"\b\d{2}[/-]\d{2}[/-]\d{2,4}\b"),
    re.compile(r"\b\d{4}[/-]\d{2}[/-]\d{2}\b"),
    re.compile(r"\b\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4}\b"),
]

TIME_PATTERN = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")

MONEY_PATTERN = re.compile(
    r"^[(-]?\s*\d{1,3}([.,]\d{3})*([.,]\d{2})?\s*[)]?$"
)

# VND-specific: large integers with dot/comma separators, no decimals
VND_MONEY_PATTERN = re.compile(
    r"^-?\d{1,3}([.,]\d{3})+$"
)

INTEGER_ID_PATTERN = re.compile(r"^\d{1,10}$")

SEQUENTIAL_THRESHOLD = 0.7  # 70% of values must be sequential for STT detection


# ------------------------------------------------------------------ #
#  Main inference function
# ------------------------------------------------------------------ #
def infer_column_types(
    headers: List[str],
    rows: List[List[Optional[str]]],
) -> List[ColumnMeta]:
    """
    Infer the data type and semantic hint for each column.

    Strategy:
    1. Match header name against keyword groups (strong signal)
    2. Sample cell values to confirm/override type (secondary signal)
    """
    columns: List[ColumnMeta] = []

    for col_idx, header in enumerate(headers):
        # Step 1: Header-based inference
        data_type, semantic = _infer_from_header(header)

        # Step 2: Content-based confirmation/override
        col_values = [
            row[col_idx] if col_idx < len(row) else None
            for row in rows
        ]
        content_type = _infer_from_content(col_values)

        # Merge: header signal is primary, content overrides only for UNKNOWN
        if data_type == DataType.UNKNOWN and content_type != DataType.UNKNOWN:
            data_type = content_type

        # Special case: if header says "money" but content looks like IDs, trust content
        if data_type == DataType.MONEY and content_type == DataType.ID:
            if _is_sequential(col_values):
                data_type = DataType.ID
                semantic = SemanticHint.NONE

        columns.append(ColumnMeta(
            name=header,
            index=col_idx,
            data_type=data_type,
            semantic_hint=semantic,
        ))

    return columns


def _infer_from_header(header: str) -> Tuple[DataType, SemanticHint]:
    """Infer type and semantic from header name using keyword matching."""
    h = header.lower().strip()

    # Check each keyword group (order matters — check specific before generic)
    for group, keywords in HEADER_KEYWORD_GROUPS.items():
        for kw in keywords:
            if kw in h:
                return _group_to_type(group)

    return DataType.UNKNOWN, SemanticHint.NONE


def _group_to_type(group: str) -> Tuple[DataType, SemanticHint]:
    """Map keyword group to DataType + SemanticHint."""
    mapping = {
        "date":           (DataType.DATE,  SemanticHint.DATE),
        "time":           (DataType.TIME,  SemanticHint.NONE),
        "description":    (DataType.TEXT,  SemanticHint.DESCRIPTION),
        "debit":          (DataType.MONEY, SemanticHint.DEBIT),
        "credit":         (DataType.MONEY, SemanticHint.CREDIT),
        "balance":        (DataType.MONEY, SemanticHint.BALANCE),
        "amount":         (DataType.MONEY, SemanticHint.NONE),
        "transaction_id": (DataType.ID,    SemanticHint.TRANSACTION_ID),
        "stt":            (DataType.ID,    SemanticHint.NONE),
    }
    return mapping.get(group, (DataType.UNKNOWN, SemanticHint.NONE))


def _infer_from_content(values: List[Optional[str]]) -> DataType:
    """Infer column type by sampling cell values."""
    non_empty = [v.strip() for v in values if v and v.strip()]
    if not non_empty:
        return DataType.UNKNOWN

    sample = non_empty[:50]  # Sample first 50 non-empty values
    total = len(sample)

    # Count pattern matches
    date_count = sum(1 for v in sample if any(p.search(v) for p in DATE_PATTERNS))
    time_count = sum(1 for v in sample if TIME_PATTERN.match(v))
    money_count = sum(1 for v in sample if _looks_like_money(v))
    id_count = sum(1 for v in sample if INTEGER_ID_PATTERN.match(v))

    # Threshold: >50% of values match a pattern
    if date_count / total > 0.5:
        return DataType.DATE
    if time_count / total > 0.5:
        return DataType.TIME
    if money_count / total > 0.5:
        return DataType.MONEY
    if id_count / total > 0.5:
        return DataType.ID

    return DataType.UNKNOWN


def _looks_like_money(text: str) -> bool:
    """Check if a string looks like a monetary value."""
    t = text.strip().replace(" ", "")
    if not t:
        return False
    # Match standard money patterns
    if MONEY_PATTERN.match(t):
        return True
    if VND_MONEY_PATTERN.match(t):
        return True
    # Match zero
    if t in ("0", "0.00", "0,00"):
        return True
    return False


def _is_sequential(values: List[Optional[str]]) -> bool:
    """Check if values form a sequential integer series (1, 2, 3...)."""
    non_empty = [v.strip() for v in values if v and v.strip()]
    if len(non_empty) < 3:
        return False

    try:
        nums = [int(v) for v in non_empty]
    except ValueError:
        return False

    sequential_count = sum(
        1 for i in range(1, len(nums))
        if nums[i] == nums[i - 1] + 1
    )
    return sequential_count / max(len(nums) - 1, 1) >= SEQUENTIAL_THRESHOLD
