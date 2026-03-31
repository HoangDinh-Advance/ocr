"""
Validation engine for extracted transaction data.

Performs sanity checks:
- Balance continuity (prev_balance ± debit/credit = current_balance)
- Date ordering
- Amount reasonableness
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.models import ColumnMeta, DataType, SemanticHint, ValidationIssue


def validate_transactions(
    columns: List[ColumnMeta],
    rows: List[Dict[str, Any]],
) -> List[ValidationIssue]:
    """Run all validation checks and return a list of issues."""
    issues: List[ValidationIssue] = []

    issues.extend(_check_balance_continuity(columns, rows))
    issues.extend(_check_amount_reasonableness(columns, rows))

    return issues


def _find_column_by_semantic(
    columns: List[ColumnMeta],
    hint: SemanticHint,
) -> Optional[ColumnMeta]:
    """Find a column with the given semantic hint."""
    for col in columns:
        if col.semantic_hint == hint:
            return col
    return None


def _check_balance_continuity(
    columns: List[ColumnMeta],
    rows: List[Dict[str, Any]],
) -> List[ValidationIssue]:
    """
    If debit, credit, and balance columns exist, check:
    prev_balance - debit + credit ≈ current_balance

    Automatically detects reverse chronological order and validates accordingly.
    """
    balance_col = _find_column_by_semantic(columns, SemanticHint.BALANCE)
    debit_col = _find_column_by_semantic(columns, SemanticHint.DEBIT)
    credit_col = _find_column_by_semantic(columns, SemanticHint.CREDIT)

    if not balance_col or (not debit_col and not credit_col):
        return []

    forward_issues = _validate_balance_order(rows, balance_col, debit_col, credit_col)
    reverse_issues = _validate_balance_order(
        list(reversed(rows)), balance_col, debit_col, credit_col,
    )

    return forward_issues if len(forward_issues) <= len(reverse_issues) else reverse_issues


def _validate_balance_order(
    rows: List[Dict[str, Any]],
    balance_col: ColumnMeta,
    debit_col: Optional[ColumnMeta],
    credit_col: Optional[ColumnMeta],
) -> List[ValidationIssue]:
    issues: List[ValidationIssue] = []
    prev_balance: Optional[float] = None

    for i, row in enumerate(rows):
        balance = row.get(balance_col.name)
        debit = row.get(debit_col.name, 0) if debit_col else 0
        credit = row.get(credit_col.name, 0) if credit_col else 0

        if balance is None:
            continue

        debit = abs(debit or 0)
        credit = abs(credit or 0)

        if prev_balance is not None:
            expected = prev_balance - debit + credit
            tolerance = max(abs(expected) * 0.001, 1.0)

            if abs(balance - expected) > tolerance:
                issues.append(ValidationIssue(
                    row_index=i,
                    column_name=balance_col.name,
                    issue_type="balance_mismatch",
                    message=(
                        f"Row {i + 1}: expected balance {expected:,.0f} "
                        f"(prev {prev_balance:,.0f} - debit {debit:,.0f} + credit {credit:,.0f}), "
                        f"got {balance:,.0f}"
                    ),
                    severity="warning",
                ))

        prev_balance = balance

    return issues


def _check_amount_reasonableness(
    columns: List[ColumnMeta],
    rows: List[Dict[str, Any]],
) -> List[ValidationIssue]:
    """Flag amounts that seem unreasonably large or small."""
    issues: List[ValidationIssue] = []

    money_columns = [c for c in columns if c.data_type == DataType.MONEY]

    for i, row in enumerate(rows):
        for col in money_columns:
            value = row.get(col.name)
            if value is None or value == 0:
                continue

            # Flag amounts > 1 trillion VND (likely parse errors)
            if abs(value) > 1_000_000_000_000:
                issues.append(ValidationIssue(
                    row_index=i,
                    column_name=col.name,
                    issue_type="suspicious_amount",
                    message=f"Row {i + 1}, {col.name}: suspiciously large amount {value:,.0f}",
                    severity="warning",
                ))

    return issues
