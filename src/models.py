"""
Data models for the bank statement extraction pipeline.

All extraction engines return a standardized RawTableResult.
Post-processing enriches this into ParsedTable with typed columns.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class DataType(str, Enum):
    """Inferred data type for a table column."""
    DATE = "date"
    TIME = "time"
    MONEY = "money"
    ID = "id"
    TEXT = "text"
    UNKNOWN = "unknown"


class SemanticHint(str, Enum):
    """Optional semantic meaning of a column (for downstream use)."""
    DATE = "date"
    DEBIT = "debit"
    CREDIT = "credit"
    BALANCE = "balance"
    DESCRIPTION = "description"
    TRANSACTION_ID = "transaction_id"
    REFERENCE = "reference"
    NONE = ""


@dataclass
class ColumnMeta:
    """Metadata about a single table column — discovered dynamically."""
    name: str                              # Original name from document header
    index: int                             # Column position (0-based)
    data_type: DataType = DataType.UNKNOWN  # Inferred type
    semantic_hint: SemanticHint = SemanticHint.NONE  # Optional semantic hint


@dataclass
class RawTableResult:
    """
    Standardized output from any extraction engine.
    Contains raw string data before type parsing.
    """
    engine_name: str                       # "pdfplumber" | "docling" | "img2table" | "pandas"
    headers: List[str]                     # Column names from the document
    rows: List[List[Optional[str]]]        # Raw cell values (strings or None)
    confidence: float = 0.0                # Quality score 0.0 - 1.0
    page_range: Tuple[int, int] = (1, 1)   # (start_page, end_page)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def num_columns(self) -> int:
        return len(self.headers)

    @property
    def num_rows(self) -> int:
        return len(self.rows)

    @property
    def non_empty_ratio(self) -> float:
        total = self.num_columns * self.num_rows
        if total == 0:
            return 0.0
        non_empty = sum(
            1 for row in self.rows for cell in row
            if cell is not None and str(cell).strip()
        )
        return non_empty / total


@dataclass
class ParsedTable:
    """
    Enriched table with typed columns and parsed values.
    This is the final output before formatting.
    """
    source_path: str
    engine_used: str
    columns: List[ColumnMeta]
    rows: List[Dict[str, Any]]             # Column name -> parsed value
    raw_rows: List[List[Optional[str]]]     # Original raw data for reference
    validation_issues: List[ValidationIssue] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def num_rows(self) -> int:
        return len(self.rows)


@dataclass
class ValidationIssue:
    """A quality/validation issue found in the extracted data."""
    row_index: int
    column_name: Optional[str]
    issue_type: str                        # "balance_mismatch" | "date_order" | "suspicious_amount"
    message: str
    severity: str = "warning"              # "warning" | "error"
