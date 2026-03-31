"""
Noise row filtering for bank statement tables.

Removes:
- Summary/total rows
- Page markers
- Bank disclaimers and footers
- Empty rows
- Header repeats within data
"""

from __future__ import annotations

import re
from typing import List, Optional


# ------------------------------------------------------------------ #
#  Noise patterns
# ------------------------------------------------------------------ #
SUMMARY_PATTERNS = [
    re.compile(r"tổng\s+(tiền|cộng|phát\s+sinh)", re.IGNORECASE),
    re.compile(r"tong\s+(tien|cong|phat\s+sinh)", re.IGNORECASE),
    re.compile(r"total", re.IGNORECASE),
    re.compile(r"closing\s+balance", re.IGNORECASE),
    re.compile(r"opening\s+balance", re.IGNORECASE),
    re.compile(r"số\s+dư\s+(đầu|cuối)", re.IGNORECASE),
    re.compile(r"so\s+du\s+(dau|cuoi)", re.IGNORECASE),
]

PAGE_MARKER_PATTERNS = [
    re.compile(r"^\s*\d+\s*/\s*\d+\s*$"),            # "1 / 5"
    re.compile(r"^\s*page\s+\d+", re.IGNORECASE),     # "Page 2"
    re.compile(r"^\s*trang\s+\d+", re.IGNORECASE),    # "Trang 2"
    re.compile(r"page\s+\d+\s+of\s+\d+", re.IGNORECASE),  # "Page 1 of 5"
]

DISCLAIMER_PATTERNS = [
    re.compile(r"chứng\s+từ\s+này", re.IGNORECASE),
    re.compile(r"chung\s+tu\s+nay", re.IGNORECASE),
    re.compile(r"phiếu\s+này", re.IGNORECASE),
    re.compile(r"phieu\s+nay", re.IGNORECASE),
    re.compile(r"this\s+(document|paper)\s+is", re.IGNORECASE),
    re.compile(r"automatically\s+exported", re.IGNORECASE),
    re.compile(r"printed\s+by", re.IGNORECASE),
    re.compile(r"in\s+từ\s+hệ\s+thống", re.IGNORECASE),
    re.compile(r"customer\s+service", re.IGNORECASE),
    re.compile(r"hotline", re.IGNORECASE),
    re.compile(r"statement\s+period", re.IGNORECASE),
    re.compile(r"ngân\s+hàng\s+TMCP", re.IGNORECASE),
    re.compile(r"ngan\s+hang\s+TMCP", re.IGNORECASE),
    re.compile(r"authorized\s+signature", re.IGNORECASE),
    re.compile(r"chữ\s+ký", re.IGNORECASE),
    re.compile(r"continued", re.IGNORECASE),
    re.compile(r"electronic\s+banking", re.IGNORECASE),
]

# Pattern for page markers embedded in text (e.g., "... content 1 / 5")
INLINE_PAGE_MARKER = re.compile(r"\s+\d+\s*/\s*\d+\s*$")

# Page break artifacts: page numbers followed by repeated header text
PAGE_BREAK_ARTIFACT = re.compile(
    r"\s*\d+\s*/\s*\d+\s*"
    r"(Chi tiết|chi tiet|Transaction|Ngày|ngay|Số|balance|details|giao dịch|giao dich).*$",
    re.IGNORECASE,
)

# Page header fragments leaking into cells
PAGE_HEADER_LEAK = re.compile(
    r"(SAO\s+KÊ|KÊ\s+TÀI|ACCOUNT\s+STATEMENT)",
    re.IGNORECASE,
)


# ------------------------------------------------------------------ #
#  Main filter functions
# ------------------------------------------------------------------ #
def filter_noise_rows(rows: List[List[Optional[str]]]) -> List[List[Optional[str]]]:
    """
    Remove noise rows from extracted table data.
    Returns filtered list of rows.
    """
    filtered = []

    ncols = max((len(r) for r in rows), default=0)

    for row in rows:
        if _is_empty_row(row):
            continue
        if _is_summary_row(row):
            continue
        if _is_page_marker_row(row):
            continue
        if _is_disclaimer_row(row):
            continue
        if _is_sparse_row(row, ncols):
            continue
        filtered.append(row)

    return filtered


def clean_cell_noise(value: Optional[str]) -> Optional[str]:
    """Remove inline noise from a single cell value."""
    if value is None:
        return None

    text = value.strip()
    if not text:
        return None

    # Remove page break artifacts (e.g., "... 1 / 3 Chi tiết giao dịch...")
    text = PAGE_BREAK_ARTIFACT.sub("", text).strip()

    # Remove trailing page markers (e.g., "content 1 / 5")
    text = INLINE_PAGE_MARKER.sub("", text).strip()

    # Remove page header leaks
    text = PAGE_HEADER_LEAK.sub("", text).strip()

    return text if text else None


def clean_row_noise(row: List[Optional[str]]) -> List[Optional[str]]:
    """Clean noise from all cells in a row."""
    return [clean_cell_noise(cell) for cell in row]


# ------------------------------------------------------------------ #
#  Row classification helpers
# ------------------------------------------------------------------ #
def _is_empty_row(row: List[Optional[str]]) -> bool:
    """Check if all cells are empty/None."""
    return all(
        cell is None or not str(cell).strip()
        for cell in row
    )


def _is_summary_row(row: List[Optional[str]]) -> bool:
    """Check if the row is a summary/total row."""
    row_text = " ".join(str(c) for c in row if c).strip()
    return any(p.search(row_text) for p in SUMMARY_PATTERNS)


def _is_page_marker_row(row: List[Optional[str]]) -> bool:
    """Check if the row is just a page marker."""
    non_empty = [str(c).strip() for c in row if c and str(c).strip()]
    if not non_empty:
        return False
    # If the row only has 1-2 non-empty cells and they match page patterns
    if len(non_empty) <= 2:
        row_text = " ".join(non_empty)
        return any(p.search(row_text) for p in PAGE_MARKER_PATTERNS)
    return False


def _is_disclaimer_row(row: List[Optional[str]]) -> bool:
    """Check if the row contains bank disclaimer text."""
    row_text = " ".join(str(c) for c in row if c).strip()
    return any(p.search(row_text) for p in DISCLAIMER_PATTERNS)


def _is_sparse_row(row: List[Optional[str]], ncols: int) -> bool:
    """
    Reject rows that have very few populated cells relative to the table width.
    A single date or short string in an otherwise empty row is noise.
    """
    if ncols < 4:
        return False
    non_empty = [str(c).strip() for c in row if c and str(c).strip()]
    return len(non_empty) <= 1
