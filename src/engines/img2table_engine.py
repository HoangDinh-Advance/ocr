"""
img2table + TesseractOCR extraction engine.

Specialised for table structure detection from PDFs and images.
Uses OpenCV-based table boundary detection combined with Tesseract OCR
for text recognition.  Strong on bordered/semi-bordered tables in
scanned bank statements.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from src.engines.base import ExtractionEngine
from src.models import RawTableResult
from src.utils import eprint


_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif"}


def _patch_polars_compat():
    """Patch polars API for img2table compatibility (dicts → data)."""
    try:
        import polars as pl
        _orig = pl.from_dicts

        def _compat(*args, **kwargs):
            if "dicts" in kwargs and "data" not in kwargs:
                kwargs["data"] = kwargs.pop("dicts")
            return _orig(*args, **kwargs)

        pl.from_dicts = _compat
    except Exception:
        pass


def _tesseract_available() -> bool:
    try:
        subprocess.run(
            ["tesseract", "--version"],
            capture_output=True, timeout=5,
        )
        return True
    except Exception:
        return False


class Img2TableEngine(ExtractionEngine):

    def __init__(self):
        self._tess_ok: Optional[bool] = None

    @property
    def name(self) -> str:
        return "img2table"

    def can_handle(self, file_path: Path) -> bool:
        suffix = file_path.suffix.lower()
        if suffix not in (".pdf", *_IMAGE_SUFFIXES):
            return False
        if self._tess_ok is None:
            self._tess_ok = _tesseract_available()
        if not self._tess_ok:
            return False
        if suffix == ".pdf":
            from src.utils import detect_text_layer
            return not detect_text_layer(file_path)
        return True

    def extract(self, file_path: Path, **kwargs) -> Optional[RawTableResult]:
        _patch_polars_compat()
        try:
            from img2table.document import PDF, Image
            from img2table.ocr import TesseractOCR
        except ImportError:
            eprint("[error] img2table is required. pip install img2table")
            return None

        suffix = file_path.suffix.lower()
        ocr = TesseractOCR(n_threads=1, lang="vie+eng")

        try:
            if suffix == ".pdf":
                doc = PDF(src=str(file_path), dpi=300)
            else:
                doc = Image(src=str(file_path), dpi=300)

            tables_by_page: Dict[int, list] = doc.extract_tables(
                ocr=ocr,
                implicit_rows=True,
                min_confidence=50,
            )
        except Exception as exc:
            eprint(f"[error] img2table extraction failed: {exc}")
            return None

        if not tables_by_page:
            return None

        all_tables = [
            t for page_tables in tables_by_page.values() for t in page_tables
        ]
        if not all_tables:
            return None

        best: Optional[RawTableResult] = None
        for table in all_tables:
            result = self._extracted_table_to_result(table)
            if result is None:
                continue
            if best is None or result.confidence > best.confidence:
                best = result

        if len(all_tables) > 1:
            merged = self._merge_same_schema_tables(all_tables)
            if merged is not None:
                if best is None or merged.num_rows > best.num_rows:
                    best = merged

        return best

    def _extracted_table_to_result(self, table) -> Optional[RawTableResult]:
        try:
            df = table.df
        except Exception:
            return None

        if df is None or df.empty or len(df.columns) < 2:
            return None

        headers = [self._clean_header(c) for c in df.iloc[0].values]
        rows: List[List[Optional[str]]] = []
        for idx in range(1, len(df)):
            rows.append([self._clean_cell(v) for v in df.iloc[idx].values])

        if not rows:
            return None

        from src.postprocessing.type_inference import HEADER_KEYWORD_GROUPS
        header_text = " ".join(headers).lower()
        kw_hits = sum(
            1 for group in HEADER_KEYWORD_GROUPS.values()
            if any(kw in header_text for kw in group)
        )

        if kw_hits < 2:
            headers = [f"Column_{i+1}" for i in range(len(df.columns))]
            rows_all: List[List[Optional[str]]] = []
            for idx in range(len(df)):
                rows_all.append([self._clean_cell(v) for v in df.iloc[idx].values])
            rows = rows_all

        result = RawTableResult(
            engine_name=self.name,
            headers=headers,
            rows=rows,
            page_range=(1, 1),
            metadata={"strategy": "img2table_tesseract"},
        )
        result.confidence = self._score(result)
        return result

    def _merge_same_schema_tables(self, tables: list) -> Optional[RawTableResult]:
        """Merge tables that share the same column count."""
        import pandas as pd

        dfs = []
        for t in tables:
            try:
                df = t.df
                if df is not None and not df.empty and len(df.columns) >= 2:
                    dfs.append(df)
            except Exception:
                continue

        if len(dfs) < 2:
            return None

        ref_ncols = dfs[0].shape[1]
        compatible = [df for df in dfs if df.shape[1] == ref_ncols]
        if len(compatible) < 2:
            return None

        merged_df = pd.concat(compatible, ignore_index=True)

        first_row = [self._clean_header(v) for v in merged_df.iloc[0].values]
        from src.postprocessing.type_inference import HEADER_KEYWORD_GROUPS
        header_text = " ".join(first_row).lower()
        kw_hits = sum(
            1 for group in HEADER_KEYWORD_GROUPS.values()
            if any(kw in header_text for kw in group)
        )

        if kw_hits >= 2:
            headers = first_row
            data_start = 1
        else:
            headers = [f"Column_{i+1}" for i in range(ref_ncols)]
            data_start = 0

        seen_headers = set()
        rows: List[List[Optional[str]]] = []
        for idx in range(data_start, len(merged_df)):
            row_vals = [self._clean_cell(v) for v in merged_df.iloc[idx].values]
            row_text = " ".join((c or "") for c in row_vals).lower().strip()

            if kw_hits >= 2:
                overlap = sum(1 for h in headers if h.lower() in row_text)
                if overlap > len(headers) * 0.5:
                    continue

            rows.append(row_vals)

        if not rows:
            return None

        result = RawTableResult(
            engine_name=self.name,
            headers=headers,
            rows=rows,
            page_range=(1, 1),
            metadata={"strategy": "img2table_merged"},
        )
        result.confidence = self._score(result)
        return result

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
