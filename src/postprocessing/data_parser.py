"""
Type-aware data parser.

Parses raw string cell values into appropriate Python types
based on the column's inferred data type.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from src.models import ColumnMeta, DataType


# ------------------------------------------------------------------ #
#  Cell value parsers
# ------------------------------------------------------------------ #
def parse_cell(value: Optional[str], column: ColumnMeta) -> Any:
    """
    Parse a raw cell value based on the column's data type.

    Returns:
    - None for empty/null values
    - float for money columns
    - str for date, time, text, id columns
    """
    if value is None or not str(value).strip():
        return None

    text = str(value).strip()

    if column.data_type == DataType.MONEY:
        # Pass a hint if it's the balance column
        is_balance = "dư" in column.name.lower() or "balance" in column.name.lower()
        return parse_money(text, is_balance=is_balance)
    elif column.data_type == DataType.DATE:
        return parse_date(text)
    elif column.data_type == DataType.TIME:
        return text
    elif column.data_type == DataType.ID:
        return text
    else:
        return text


def parse_row(
    raw_row: List[Optional[str]],
    columns: List[ColumnMeta],
) -> Dict[str, Any]:
    """Parse a raw row into a typed dictionary keyed by column name."""
    result: Dict[str, Any] = {}
    for col in columns:
        raw_value = raw_row[col.index] if col.index < len(raw_row) else None
        result[col.name] = parse_cell(raw_value, col)
    return result


# ------------------------------------------------------------------ #
#  Money parsing
# ------------------------------------------------------------------ #
def parse_money(text: str, is_balance: bool = False) -> Optional[float]:
    """
    Parse a monetary string value into a float.
    If multiple numeric groups are present (e.g., merged columns):
    - is_balance=True: take the LAST group.
    - is_balance=False: take the FIRST group.
    """
    if not text or not text.strip():
        return None

    # Identify all numeric/money-like tokens
    # e.g. "8.000.000 301.761.861" -> ["8.000.000", "301.761.861"]
    tokens = re.findall(r"[\d\.,]{3,}", text)
    if not tokens:
        tokens = text.strip().split()
    
    if len(tokens) > 1:
        # For ACB, Row 1 case: Credit '8.000.000' and Balance '301.761.861' might be merged
        text = tokens[-1] if is_balance else tokens[0]
    elif tokens:
        text = tokens[0]
    
    token = text.strip().replace(" ", "")

    # Handle parenthesized negatives: (1,234) → -1,234
    if token.startswith("(") and token.endswith(")"):
        token = "-" + token[1:-1]

    # Remove currency symbols/text
    token = re.sub(r"(VNĐ|VND|USD|EUR|\$|₫)", "", token, flags=re.IGNORECASE).strip()

    # Remove CR/DR indicators
    token = re.sub(r"\b(CR|DR)\b", "", token, flags=re.IGNORECASE).strip()

    if not token:
        return None

    # Determine format based on separator usage
    has_dot = "." in token
    has_comma = "," in token

    if has_dot and has_comma:
        # Both separators present — determine which is decimal
        last_dot = token.rfind(".")
        last_comma = token.rfind(",")

        if last_comma > last_dot:
            # European/VN style: 1.234.567,89 → comma is decimal
            token = token.replace(".", "").replace(",", ".")
        else:
            # US style: 1,234,567.89 → dot is decimal
            token = token.replace(",", "")
    elif has_dot:
        # Only dots
        parts = token.split(".")
        if len(parts) > 2:
            # Multiple dots = thousand separator (VND): 1.234.567
            token = token.replace(".", "")
        elif len(parts) == 2 and len(parts[-1]) == 2:
            # Single dot with 2 decimal places: 1234.56
            pass  # Keep as-is
        elif len(parts) == 2 and len(parts[-1]) == 3:
            # Single dot, 3 digits after = thousand separator: 1.234
            token = token.replace(".", "")
        # else keep as-is
    elif has_comma:
        # Only commas
        parts = token.split(",")
        if len(parts) > 2:
            # Multiple commas = thousand separator: 1,234,567
            token = token.replace(",", "")
        elif len(parts) == 2 and len(parts[-1]) == 2:
            # Single comma with 2 decimal places: 1234,56
            token = token.replace(",", ".")
        elif len(parts) == 2 and len(parts[-1]) == 3:
            # Single comma, 3 digits after = thousand separator: 1,234
            token = token.replace(",", "")
        else:
            token = token.replace(",", "")

    try:
        return float(token)
    except ValueError:
        return None


def format_money(value: Optional[float]) -> str:
    """Format a money value for display."""
    if value is None:
        return ""
    if abs(value - round(value)) < 1e-9:
        return f"{value:,.0f}"
    return f"{value:,.2f}"


# ------------------------------------------------------------------ #
#  Date parsing
# ------------------------------------------------------------------ #
def parse_date(text: str) -> Optional[str]:
    """
    Normalize a date string.
    Currently returns the date as-is (preserving original format).
    Future: could normalize to ISO format.
    """
    if not text or not text.strip():
        return None

    text = text.strip()

    # Basic cleanup: remove extra whitespace
    text = re.sub(r"\s+", " ", text)

    # Check if it contains a recognizable date (longer patterns first)
    date_patterns = [
        re.compile(r"\d{4}[/-]\d{2}[/-]\d{2}"),
        re.compile(r"\d{2}[/-]\d{2}[/-]\d{2,4}"),
        re.compile(r"\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4}"),
    ]

    for p in date_patterns:
        m = p.search(text)
        if m:
            return m.group(0)

    return text
