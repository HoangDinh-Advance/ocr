"""
pandas-based extraction engine for Excel and CSV files.

Trivial extraction — no OCR needed. Reads the file directly into a DataFrame.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from src.engines.base import ExtractionEngine
from src.models import RawTableResult
from src.utils import eprint


class PandasEngine(ExtractionEngine):

    @property
    def name(self) -> str:
        return "pandas"

    def can_handle(self, file_path: Path) -> bool:
        return file_path.suffix.lower() in {".xlsx", ".xls", ".csv"}

    def extract(self, file_path: Path, **kwargs) -> Optional[RawTableResult]:
        try:
            import pandas as pd
        except ImportError:
            eprint("[error] pandas is required. pip install pandas openpyxl")
            return None

        suffix = file_path.suffix.lower()

        try:
            if suffix == ".csv":
                df = self._read_csv(file_path, pd)
            elif suffix in {".xlsx", ".xls"}:
                df = self._read_excel(file_path, pd, **kwargs)
            else:
                return None
        except Exception as exc:
            eprint(f"[error] pandas read failed: {exc}")
            return None

        if df is None or df.empty:
            return None

        # Clean up DataFrame
        df = self._clean_dataframe(df)

        if df.empty or len(df.columns) < 2:
            return None

        headers = [self._clean_header(c) for c in df.columns]
        rows: List[List[Optional[str]]] = []

        for _, row in df.iterrows():
            cleaned_row = [self._clean_cell(v) for v in row.values]
            rows.append(cleaned_row)

        result = RawTableResult(
            engine_name=self.name,
            headers=headers,
            rows=rows,
            confidence=0.95,  # Direct read = high confidence
            page_range=(1, 1),
            metadata={"source_type": suffix},
        )
        return result

    def _read_csv(self, file_path: Path, pd) -> Optional:
        """Try reading CSV with common encodings and separators."""
        # Try common encodings
        for encoding in ["utf-8", "utf-8-sig", "latin-1", "cp1252"]:
            for sep in [",", ";", "\t", "|"]:
                try:
                    df = pd.read_csv(
                        str(file_path),
                        encoding=encoding,
                        sep=sep,
                        dtype=str,  # Read everything as strings initially
                        na_values=[""],
                        keep_default_na=False,
                    )
                    if len(df.columns) >= 2 and len(df) >= 1:
                        return df
                except Exception:
                    continue
        return None

    def _read_excel(self, file_path: Path, pd, **kwargs) -> Optional:
        """Read Excel file, auto-detecting the real header row."""
        sheet_name = kwargs.get("sheet_name", 0)

        try:
            df = pd.read_excel(
                str(file_path),
                sheet_name=sheet_name,
                dtype=str,
                header=None,
                na_values=[""],
                keep_default_na=False,
            )
            return self._promote_header_row(df)
        except Exception as exc:
            eprint(f"[warn] Excel read error for sheet {sheet_name}: {exc}")
            return None

    def _promote_header_row(self, df) -> object:
        """
        Find the real header row in a DataFrame that may have bank
        metadata rows at the top (common in Vietnamese bank exports).
        """
        from src.postprocessing.type_inference import HEADER_KEYWORD_GROUPS

        best_idx = None
        best_score = 0

        scan_limit = min(30, len(df))
        for i in range(scan_limit):
            row_vals = df.iloc[i].values
            non_empty = [str(v).strip() for v in row_vals
                         if v is not None and str(v).strip()
                         and str(v).strip().lower() not in ("nan", "none")]
            if len(non_empty) < 3:
                continue

            row_text = " ".join(non_empty).lower()
            score = sum(
                1 for group in HEADER_KEYWORD_GROUPS.values()
                if any(kw in row_text for kw in group)
            )
            if score > best_score and score >= 2:
                best_score = score
                best_idx = i

        if best_idx is not None:
            headers = [self._clean_header(v) for v in df.iloc[best_idx].values]
            df = df.iloc[best_idx + 1:].reset_index(drop=True)
            df.columns = headers
        else:
            headers = [self._clean_header(v) for v in df.iloc[0].values]
            non_empty_h = [h for h in headers if h and h.lower() not in ("nan", "none")]
            if len(non_empty_h) >= 3:
                df = df.iloc[1:].reset_index(drop=True)
                df.columns = headers

        return df

    def _clean_dataframe(self, df) -> object:
        """Remove fully empty rows and columns."""
        import pandas as pd

        df = df.replace({"nan": None, "None": None, "NaN": None, "": None})
        df = df.dropna(how="all")
        df = df.dropna(axis=1, how="all")

        # Clean up column names that are still empty
        new_cols = []
        for i, c in enumerate(df.columns):
            name = str(c).strip() if c is not None else ""
            if not name or name.lower() in ("nan", "none"):
                name = f"Column_{i + 1}"
            new_cols.append(name)
        df.columns = new_cols

        return df
