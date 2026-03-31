"""
Orchestrator: manages the extraction pipeline.

Responsibilities:
1. Detect file type
2. Select and run extraction engines (cascade)
3. Score results and pick the best
4. Run post-processing pipeline
5. Return final ParsedTable
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from src.models import ColumnMeta, ParsedTable, RawTableResult
from src.utils import detect_text_layer, eprint, get_supported_extensions


class Orchestrator:
    """
    Main pipeline orchestrator.
    Automatically selects the best extraction strategy for the given input file.
    """

    def __init__(self, debug: bool = False):
        self.debug = debug
        self._engines = self._init_engines()

    def _init_engines(self) -> list:
        """Initialize available extraction engines."""
        engines = []

        # PdfplumberEngine (always available if pdfplumber is installed)
        try:
            from src.engines.pdfplumber_engine import PdfplumberEngine
            engines.append(PdfplumberEngine())
        except ImportError:
            eprint("[warn] PdfplumberEngine not available")

        # PandasEngine (always available if pandas is installed)
        try:
            from src.engines.pandas_engine import PandasEngine
            engines.append(PandasEngine())
        except ImportError:
            eprint("[warn] PandasEngine not available")

        try:
            from src.engines.docling_engine import DoclingEngine
            engines.append(DoclingEngine())
        except ImportError:
            eprint("[warn] DoclingEngine not available (pip install docling)")

        try:
            from src.engines.img2table_engine import Img2TableEngine
            engines.append(Img2TableEngine())
        except ImportError:
            eprint("[warn] Img2TableEngine not available (pip install img2table)")

        return engines

    def process(self, file_path: Path, **kwargs) -> ParsedTable:
        """
        Main entry point: extract, post-process, and return structured data.

        Args:
            file_path: Path to the input file (PDF, image, Excel, CSV)
            **kwargs: Additional options (e.g., sheet_name for Excel)

        Returns:
            ParsedTable with typed columns and parsed rows
        """
        file_path = file_path.expanduser().resolve()

        if not file_path.exists():
            raise FileNotFoundError(f"Input file not found: {file_path}")

        suffix = file_path.suffix.lower()
        extensions = get_supported_extensions()
        if suffix not in extensions:
            raise ValueError(f"Unsupported file type: {suffix}")

        # Step 1: Run extraction engines
        raw_results = self._run_engines(file_path, **kwargs)
        
        if not raw_results:
            raise RuntimeError(
                f"No extraction engine produced results for: {file_path}\n"
                "Ensure the file contains a recognizable table."
            )

        # Step 2: Select best result
        best = self._select_best(raw_results)

        if self.debug:
            eprint(f"[debug] Selected engine: {best.engine_name} "
                   f"(confidence: {best.confidence:.4f}, "
                   f"cols: {best.num_columns}, rows: {best.num_rows})")

        # Step 3: Post-process
        parsed = self._post_process(best, str(file_path))

        return parsed

    def _run_engines(self, file_path: Path, **kwargs) -> List[RawTableResult]:
        """Run all applicable engines and collect results."""
        results: List[RawTableResult] = []

        for engine in self._engines:
            if not engine.can_handle(file_path):
                if self.debug:
                    eprint(f"[debug] {engine.name}: cannot handle {file_path.suffix}")
                continue

            if self.debug:
                eprint(f"[debug] Running engine: {engine.name}")

            try:
                result = engine.extract(file_path, **kwargs)
                if result is not None and result.num_rows > 0:
                    results.append(result)
                    if self.debug:
                        eprint(
                            f"[debug] {engine.name}: "
                            f"{result.num_columns} cols, {result.num_rows} rows, "
                            f"confidence={result.confidence:.4f}"
                        )
                else:
                    if self.debug:
                        eprint(f"[debug] {engine.name}: no results")
            except Exception as exc:
                eprint(f"[warn] {engine.name} failed: {exc}")
                if self.debug:
                    import traceback
                    traceback.print_exc()

        return results

    def _select_best(self, results: List[RawTableResult]) -> RawTableResult:
        """Select the best extraction result based on quality score."""
        return max(results, key=lambda r: r.confidence)

    def _post_process(self, raw: RawTableResult, source_path: str) -> ParsedTable:
        """Run post-processing pipeline on raw extraction result."""
        from src.postprocessing.noise_filter import clean_row_noise, filter_noise_rows
        from src.postprocessing.type_inference import infer_column_types
        from src.postprocessing.data_parser import parse_row
        from src.postprocessing.validator import validate_transactions

        # Step 1: Filter noise rows
        clean_rows = filter_noise_rows(raw.rows)

        # Step 2: Clean inline noise from cells
        clean_rows = [clean_row_noise(row) for row in clean_rows]

        # Step 3: Remove fully empty rows after cleaning
        clean_rows = [
            row for row in clean_rows
            if any(cell is not None for cell in row)
        ]

        # Step 4: Infer column types
        columns = infer_column_types(raw.headers, clean_rows)

        # Step 5: Parse cell values
        parsed_rows = [parse_row(row, columns) for row in clean_rows]

        # Step 6: Validate
        issues = validate_transactions(columns, parsed_rows)

        # Build metadata
        metadata: Dict[str, Any] = {
            **raw.metadata,
            "raw_row_count": raw.num_rows,
            "filtered_row_count": len(clean_rows),
            "noise_rows_removed": raw.num_rows - len(clean_rows),
        }

        return ParsedTable(
            source_path=source_path,
            engine_used=raw.engine_name,
            columns=columns,
            rows=parsed_rows,
            raw_rows=clean_rows,
            validation_issues=issues,
            metadata=metadata,
        )
