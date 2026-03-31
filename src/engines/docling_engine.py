"""
Docling-based table extraction engine (IBM open-source).

Handles scanned PDFs and images using TableFormer for table structure
detection with built-in OCR fallback.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple

from src.engines.base import ExtractionEngine
from src.models import RawTableResult
from src.utils import eprint

_HEADER_NOISE_RE = re.compile(
    r"^([\d.,]+[.:]\s*|"
    r"số dư (đầu|cuối) kỳ[.:]*\s*|"
    r"opening balance[.:]*\s*|"
    r"closing balance[.:]*\s*)",
    re.IGNORECASE,
)

_MONEY_RE = re.compile(
    r"^\d{1,3}(,\d{3})+(\.\d+)?$"   # 1,000  490,000,000.00
    r"|^\d{4,}(\.\d+)?$"             # 10000  3000000
)

_DATE_LIKE_RE = re.compile(r"\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}")

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif"}


class DoclingEngine(ExtractionEngine):

    @property
    def name(self) -> str:
        return "docling"

    def can_handle(self, file_path: Path) -> bool:
        suffix = file_path.suffix.lower()
        if suffix in _IMAGE_SUFFIXES:
            return True
        if suffix == ".pdf":
            from src.utils import detect_text_layer
            return not detect_text_layer(file_path)
        return False

    def extract(self, file_path: Path, **kwargs) -> Optional[RawTableResult]:
        try:
            from docling.document_converter import DocumentConverter
        except ImportError:
            eprint("[error] docling is required. pip install docling")
            return None

        try:
            converter = DocumentConverter()
            conv_result = converter.convert(str(file_path))
        except Exception as exc:
            eprint(f"[error] docling conversion failed: {exc}")
            return None

        doc = conv_result.document

        if not doc.tables:
            return None

        best: Optional[RawTableResult] = None

        for table_item in doc.tables:
            result = self._table_to_result(table_item, doc, file_path)
            if result is None:
                continue
            if best is None or result.confidence > best.confidence:
                best = result

        if len(doc.tables) > 1:
            merged = self._merge_all_tables(doc, file_path)
            if merged is not None and (best is None or merged.num_rows > best.num_rows):
                best = merged

        return best

    # ------------------------------------------------------------------
    # Header cleaning
    # ------------------------------------------------------------------

    def _clean_docling_header(self, raw: str) -> str:
        """Strip metadata prefixes that docling merges into headers."""
        h = self._clean_header(raw)
        h = _HEADER_NOISE_RE.sub("", h).strip()
        h = re.sub(r"^[.:]+\s*", "", h).strip()
        return h

    # ------------------------------------------------------------------
    # Single table → RawTableResult
    # ------------------------------------------------------------------

    def _table_to_result(self, table_item, doc, file_path: Path) -> Optional[RawTableResult]:
        try:
            df = table_item.export_to_dataframe(doc)
        except Exception as exc:
            eprint(f"[warn] docling table export failed: {exc}")
            return None

        if df is None or df.empty or len(df.columns) < 2:
            return None

        headers = [self._clean_docling_header(c) for c in df.columns]
        rows: List[List[Optional[str]]] = []
        for _, row in df.iterrows():
            rows.append([self._clean_cell(v) for v in row.values])

        if not rows:
            return None

        result = RawTableResult(
            engine_name=self.name,
            headers=headers,
            rows=rows,
            page_range=(1, 1),
            metadata={"strategy": "docling_tableformer"},
        )
        result.confidence = self._score(result)
        return result

    # ------------------------------------------------------------------
    # Merge all tables across pages
    # ------------------------------------------------------------------

    def _merge_all_tables(self, doc, file_path: Path) -> Optional[RawTableResult]:
        """
        Merge tables from all pages. When column counts differ across pages,
        the cleanest header set is chosen as reference and tables with extra
        columns are reduced by merging adjacent text columns.
        """
        from src.postprocessing.type_inference import HEADER_KEYWORD_GROUPS

        tables: List[Tuple[List[str], List[List[Optional[str]]]]] = []
        for table_item in doc.tables:
            try:
                df = table_item.export_to_dataframe(doc)
                if df is None or df.empty or len(df.columns) < 2:
                    continue
                hdrs = [self._clean_docling_header(c) for c in df.columns]
                rows = [
                    [self._clean_cell(v) for v in row.values]
                    for _, row in df.iterrows()
                ]
                tables.append((hdrs, rows))
            except Exception:
                continue

        if len(tables) < 2:
            return None

        # Pick reference: most keyword hits, fewest empty headers,
        # shortest average header length (less noise), most rows
        def _ref_score(item):
            hdrs, rows = item
            h_text = " ".join(hdrs).lower()
            kw_hits = sum(
                1 for g in HEADER_KEYWORD_GROUPS.values()
                if any(kw in h_text for kw in g)
            )
            noise = sum(1 for h in hdrs if not h.strip())
            avg_len = sum(len(h) for h in hdrs) / max(len(hdrs), 1)
            return (kw_hits, -noise, -avg_len, len(rows))

        ref_hdrs, _ = max(tables, key=_ref_score)
        ref_ncols = len(ref_hdrs)

        all_rows: List[List[Optional[str]]] = []
        for hdrs, rows in tables:
            ncols = len(hdrs)
            if ncols == ref_ncols:
                all_rows.extend(rows)
            elif ncols > ref_ncols:
                _, aligned = self._reduce_columns(rows, ncols, ref_ncols)
                all_rows.extend(aligned)
            else:
                for row in rows:
                    all_rows.append(row + [None] * (ref_ncols - ncols))

        if not all_rows:
            return None

        result = RawTableResult(
            engine_name=self.name,
            headers=ref_hdrs,
            rows=all_rows,
            page_range=(1, len(tables)),
            metadata={"strategy": "docling_merged"},
        )
        result.confidence = self._score(result)
        return result

    # ------------------------------------------------------------------
    # Column reduction: merge adjacent text columns
    # ------------------------------------------------------------------

    def _reduce_columns(
        self,
        rows: List[List[Optional[str]]],
        ncols: int,
        target: int,
    ) -> Tuple[int, List[List[Optional[str]]]]:
        """
        Reduce *ncols* → *target* by repeatedly merging the best pair of
        adjacent text (non-money) columns.  Returns (final_ncols, new_rows).
        """
        while ncols > target:
            best_pair = self._best_merge_pair(rows, ncols)
            if best_pair is None:
                break
            rows = self._apply_column_merge(rows, best_pair)
            ncols -= 1
        return ncols, rows

    @staticmethod
    def _best_merge_pair(
        rows: List[List[Optional[str]]],
        ncols: int,
    ) -> Optional[int]:
        """
        Score each pair of adjacent columns and return the index of the
        best pair to merge.  Prefers adjacent text columns; avoids merging
        money or date columns.
        """
        best_idx: Optional[int] = None
        best_score = -999

        for i in range(ncols - 1):
            score = 0
            for row in rows:
                a = (row[i] if i < len(row) else "") or ""
                b = (row[i + 1] if i + 1 < len(row) else "") or ""
                a, b = a.strip(), b.strip()
                a_money = bool(a and _MONEY_RE.match(a))
                b_money = bool(b and _MONEY_RE.match(b))
                a_date = bool(a and _DATE_LIKE_RE.search(a))
                b_date = bool(b and _DATE_LIKE_RE.search(b))

                if a_date or b_date:
                    score -= 3
                elif a_money and b_money:
                    score -= 5
                elif a_money or b_money:
                    score -= 2
                elif a and b:
                    score += 2
                elif a or b:
                    score += 1

            if score > best_score:
                best_score = score
                best_idx = i

        return best_idx

    @staticmethod
    def _apply_column_merge(
        rows: List[List[Optional[str]]],
        idx: int,
    ) -> List[List[Optional[str]]]:
        """Merge column *idx* and *idx+1* by concatenating cell text."""
        new_rows = []
        for row in rows:
            a = (row[idx] if idx < len(row) else "") or ""
            b = (row[idx + 1] if idx + 1 < len(row) else "") or ""
            merged_cell = f"{a.strip()} {b.strip()}".strip() or None
            new_row = row[:idx] + [merged_cell] + row[idx + 2:]
            new_rows.append(new_row)
        return new_rows

    # ------------------------------------------------------------------
    # Scoring
    # ------------------------------------------------------------------

    def _score(self, result: RawTableResult) -> float:
        from src.postprocessing.type_inference import HEADER_KEYWORD_GROUPS

        score = 0.0
        col_score = min(result.num_columns / 5.0, 1.0) if result.num_columns >= 3 else 0.3
        score += col_score * 0.25

        row_score = min(result.num_rows / 10.0, 1.0)
        score += row_score * 0.25

        score += result.non_empty_ratio * 0.3

        header_text = " ".join(result.headers).lower()
        keyword_hits = sum(
            1 for group in HEADER_KEYWORD_GROUPS.values()
            if any(kw in header_text for kw in group)
        )
        score += min(keyword_hits / 4.0, 1.0) * 0.2

        return round(score, 4)
