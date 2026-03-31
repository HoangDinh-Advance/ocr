"""
pdfplumber-based table extraction engine.

Best for text-based PDFs (not scanned).
Handles a common pattern in Vietnamese bank statement PDFs where each transaction
is wrapped in its own bordered cell, resulting in many mini-tables.

Strategy:
1. Merge mini-tables — collect all bordered tables with same column count
2. Text strategy — for borderless tables
3. Word-bbox — fallback with header-driven column discovery
"""

from __future__ import annotations

import re
import statistics
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.engines.base import ExtractionEngine
from src.models import RawTableResult
from src.utils import detect_text_layer, eprint, normalize_spaces
from src.postprocessing.type_inference import HEADER_KEYWORD_GROUPS

DATE_RE = re.compile(r"\d{2}[/-]\d{2}[/-]\d{2,4}")


class PdfplumberEngine(ExtractionEngine):

    @property
    def name(self) -> str:
        return "pdfplumber"

    def can_handle(self, file_path: Path) -> bool:
        return file_path.suffix.lower() == ".pdf" and detect_text_layer(file_path)

    def extract(self, file_path: Path, **kwargs) -> Optional[RawTableResult]:
        try:
            import pdfplumber
        except ImportError:
            eprint("[error] pdfplumber is required. pip install pdfplumber")
            return None

        try:
            with pdfplumber.open(str(file_path)) as pdf:
                candidates: List[RawTableResult] = []

                r1 = self._strategy_merge_mini_tables(pdf)
                if r1 is not None and r1.num_rows >= 3:
                    candidates.append(r1)

                r2 = self._strategy_word_bbox(pdf)
                if r2 is not None and r2.num_rows >= 3:
                    candidates.append(r2)

                if not candidates:
                    return None
                return max(candidates, key=lambda r: r.confidence)
        except Exception as exc:
            eprint(f"[error] pdfplumber extraction failed: {exc}")
            import traceback
            traceback.print_exc()
            return None

    # ------------------------------------------------------------------ #
    #  Strategy 1: Merge mini-tables
    # ------------------------------------------------------------------ #
    def _strategy_merge_mini_tables(self, pdf) -> Optional[RawTableResult]:
        """
        Many Vietnamese bank PDFs wrap each transaction in its own bordered cell.
        pdfplumber finds many separate 1-row tables. We merge all tables with
        the same column count into one big table.
        """
        tables_by_ncols: Dict[int, List[List]] = {}
        best_header_cleaned: Optional[List[str]] = None
        max_header_hits = 0
        num_pages = len(pdf.pages)

        for page in pdf.pages:
            page_tables = self._get_lines_tables(page)

            for t in page_tables:
                if not t or not t[0]:
                    continue
                ncols = len(t[0])

                # Search for best header row across all tables
                header_info = self._find_header_in_table(t)
                if header_info:
                    cleaned, hits, h_ncols = header_info
                    if hits > max_header_hits:
                        max_header_hits = hits
                        best_header_cleaned = cleaned

                if ncols not in tables_by_ncols:
                    tables_by_ncols[ncols] = []
                tables_by_ncols[ncols].extend(t)

        if not tables_by_ncols:
            return None

        # Find the dominant column count (most rows — this is the transaction data)
        dominant_ncols = max(tables_by_ncols, key=lambda k: len(tables_by_ncols[k]))
        data_rows = tables_by_ncols[dominant_ncols]

        # Use best header found, align to dominant column count
        if best_header_cleaned:
            header_row = self._align_header(best_header_cleaned, dominant_ncols)
        else:
            header_row = [f"Column_{i+1}" for i in range(dominant_ncols)]

        # Clean data rows
        cleaned_rows: List[List[Optional[str]]] = []
        for row in data_rows:
            # Skip header-like rows
            row_text = " ".join(str(c or "") for c in row).lower()
            if "ngày" in row_text and "giao dịch" in row_text and "nội dung" in row_text:
                continue

            cleaned = []
            for cell in row[:dominant_ncols]:
                if cell is None:
                    cleaned.append(None)
                else:
                    text = str(cell).replace("\n", " ").strip()
                    cleaned.append(text if text else None)
            while len(cleaned) < dominant_ncols:
                cleaned.append(None)
            cleaned_rows.append(cleaned)

        # Remove empty rows
        cleaned_rows = [r for r in cleaned_rows if any(c for c in r)]

        if not cleaned_rows:
            return None

        # Try to supplement with word-bbox to find missing rows
        supplemented = self._supplement_missing_rows(pdf, header_row, cleaned_rows, dominant_ncols)
        if supplemented is not None and len(supplemented) > len(cleaned_rows):
            cleaned_rows = supplemented

        result = RawTableResult(
            engine_name=self.name,
            headers=header_row,
            rows=cleaned_rows,
            page_range=(1, num_pages),
            metadata={"strategy": "merged_mini_tables"},
        )
        result.confidence = self._score(result)
        return result

    def _get_lines_tables(self, page) -> List[List[List]]:
        """Extract tables using lines strategy."""
        # Check if page has line-based edges
        edges = page.edges or []
        if len(edges) < 4:
            return []

        for snap in [4, 6]:
            try:
                tables = page.extract_tables(table_settings={
                    "vertical_strategy": "lines",
                    "horizontal_strategy": "lines",
                    "snap_tolerance": snap,
                    "join_tolerance": snap,
                })
                if tables:
                    return tables
            except Exception:
                continue
        return []

    def _find_header_in_table(self, table: List[List]) -> Optional[Tuple[List[str], int, int]]:
        """
        Find a header row within a table by checking for banking keywords.
        Returns (cleaned_header, hits, ncols) or None.
        """
        best_row = None
        max_hits = 0

        for row in table:
            non_empty = [c for c in row if c is not None and str(c).strip()]
            if len(non_empty) < 3:
                continue

            row_text = " ".join(str(c or "") for c in row).lower()
            hits = sum(
                1 for group in HEADER_KEYWORD_GROUPS.values()
                if any(kw in row_text for kw in group)
            )

            if hits > max_hits and hits >= 3:
                max_hits = hits
                # Found a potential header — clean it (skip None cells)
                cleaned = []
                for cell in row:
                    if cell is None:
                        continue
                    text = str(cell).replace("\n", " ").strip()
                    if text:
                        cleaned.append(text)
                best_row = (cleaned, hits, len(row))

        return best_row

    def _align_header(self, header: List[str], target_ncols: int) -> List[str]:
        """Align header to match the target column count."""
        if len(header) == target_ncols:
            return header
        if len(header) > target_ncols:
            return header[:target_ncols]
        return header + [f"Column_{i+1}" for i in range(len(header), target_ncols)]

    def _supplement_missing_rows(
        self,
        pdf,
        header_row: List[str],
        existing_rows: List[List[Optional[str]]],
        ncols: int,
    ) -> Optional[List[List[Optional[str]]]]:
        """
        Use word-bbox approach to find ALL transactions.
        """
        try:
            # 1. Collect all words (standard extraction is safer for tables)
            all_words: List[Dict] = []
            for p_idx, page in enumerate(pdf.pages, start=1):
                words = page.extract_words()
                for w in words:
                    all_words.append({
                        "page": p_idx,
                        "text": normalize_spaces(w.get("text", "")),
                        "x0": float(w["x0"]),
                        "top": float(w["top"]),
                        "x1": float(w["x1"]),
                        "bottom": float(w["bottom"]),
                    })

            if not all_words:
                return None

            # 2. Build column zones from vertical edges (most reliable)
            col_zones = self._get_edge_zones(pdf, ncols)

            # Fallback: header-based zones
            if col_zones is None:
                lines = self._group_into_lines(all_words)
                header_idx, header_window, header_cols_info = self._find_header_line(lines)
                if header_idx is None or len(header_cols_info) < ncols:
                    return None
                col_ranges = [(c["x0"], c["x1"]) for c in header_cols_info[:ncols]]
                col_zones = self._build_zones(col_ranges)
            else:
                lines = self._group_into_lines(all_words)
                header_idx, header_window, _ = self._find_header_line(lines)

            # 3. Process data lines after header
            data_start = (header_idx + header_window) if header_idx is not None else 0
            data_lines = lines[data_start:]
            raw_rows: List[List[Optional[str]]] = []
            for line in data_lines:
                row = self._words_to_columns(line, col_zones)
                if row and any(c for c in row):
                    raw_rows.append(row)

            raw_rows = self._filter_header_like_rows(raw_rows)
            merged = self._merge_multiline_rows(raw_rows)

            # Check if we found more transactions (ACB cases go 37 -> 74)
            if len(merged) < len(existing_rows) + 5:
                return None

            # Quality check
            date_count = sum(1 for r in merged if (len(r) > 0 and r[0] and DATE_RE.search(r[0])) or (len(r) > 1 and r[1] and DATE_RE.search(r[1])))
            if date_count < len(merged) * 0.5:
                return None

            return merged

        except Exception as exc:
            eprint(f"[debug] supplement failed: {exc}")
            return None

    # ------------------------------------------------------------------ #
    #  Strategy 2: Word-bbox reconstruction
    # ------------------------------------------------------------------ #
    def _strategy_word_bbox(self, pdf) -> Optional[RawTableResult]:
        """Word-bbox extraction with edge-based column auto-detection."""
        all_words: List[Dict] = []
        num_pages = len(pdf.pages)

        for page_idx, page in enumerate(pdf.pages, start=1):
            words = page.extract_words(use_text_flow=True, keep_blank_chars=False)
            for w in words:
                all_words.append({
                    "page": page_idx,
                    "text": normalize_spaces(w.get("text", "")),
                    "x0": float(w["x0"]),
                    "top": float(w["top"]),
                    "x1": float(w["x1"]),
                    "bottom": float(w["bottom"]),
                })

        if not all_words:
            return None

        lines = self._group_into_lines(all_words)
        header_idx, header_window, header_columns = self._find_header_line(lines)

        if header_idx is None:
            return None

        # Try edge-based column auto-detection first
        auto_zones = self._auto_detect_edge_zones(pdf)

        if auto_zones and len(auto_zones) >= 3:
            zones = auto_zones
            # Derive header names by mapping header words into zones
            header_words: List[Dict] = []
            for w_idx in range(header_window):
                if header_idx + w_idx < len(lines):
                    header_words.extend(lines[header_idx + w_idx])
            headers = self._header_names_from_zones(header_words, zones)
        elif header_columns and len(header_columns) >= 3:
            headers = [col["text"] for col in header_columns]
            col_ranges = [(col["x0"], col["x1"]) for col in header_columns]
            zones = self._build_zones(col_ranges)
        else:
            return None

        data_lines = lines[header_idx + header_window:]
        raw_rows = []
        for line in data_lines:
            row = self._words_to_columns(line, zones)
            if row and any(c for c in row):
                raw_rows.append(row)

        raw_rows = self._filter_header_like_rows(raw_rows)
        merged = self._merge_multiline_rows(raw_rows)
        if not merged:
            return None

        merged = self._remove_header_repeats(headers, merged)

        result = RawTableResult(
            engine_name=self.name,
            headers=headers,
            rows=merged,
            page_range=(1, num_pages),
            metadata={"strategy": "word_bbox"},
        )
        result.confidence = self._score(result) * 0.85
        return result

    # ------------------------------------------------------------------ #
    #  Common helpers
    # ------------------------------------------------------------------ #
    def _words_to_columns(
        self,
        words: List[Dict],
        col_zones: List[Tuple[float, float]],
    ) -> List[Optional[str]]:
        """Assign words in a single line to columns based on X position."""
        row: List[List[str]] = [[] for _ in col_zones]

        for word in words:
            word_center = (word["x0"] + word["x1"]) / 2
            best_col = 0
            best_overlap = -1

            for ci, (zl, zr) in enumerate(col_zones):
                overlap_start = max(word["x0"], zl)
                overlap_end = min(word["x1"], zr)
                overlap = max(0, overlap_end - overlap_start)
                if overlap > best_overlap:
                    best_overlap = overlap
                    best_col = ci

            if best_overlap <= 0:
                best_col = min(
                    range(len(col_zones)),
                    key=lambda ci: abs(word_center - (col_zones[ci][0] + col_zones[ci][1]) / 2)
                )

            row[best_col].append(word["text"])

        return [
            normalize_spaces(" ".join(parts)) if parts else None
            for parts in row
        ]

    _HEADER_KEYWORDS_FLAT: Optional[set] = None

    def _get_header_keywords(self) -> set:
        if self._HEADER_KEYWORDS_FLAT is None:
            from src.postprocessing.type_inference import HEADER_KEYWORD_GROUPS
            kws = set()
            for group in HEADER_KEYWORD_GROUPS.values():
                for kw in group:
                    if len(kw) > 3:
                        kws.add(kw)
            PdfplumberEngine._HEADER_KEYWORDS_FLAT = kws
        return self._HEADER_KEYWORDS_FLAT

    def _filter_header_like_rows(
        self,
        rows: List[List[Optional[str]]],
    ) -> List[List[Optional[str]]]:
        """Filter out rows that look like repeated page headers/column names."""
        kws = self._get_header_keywords()
        page_title_re = re.compile(
            r"(sao\s+kê|account\s+statement|bảng\s+kết\s+quả|bang\s+ket\s+qua|thông\s+tin\s+tài)",
            re.IGNORECASE,
        )
        filtered = []
        for row in rows:
            row_text = " ".join((c or "") for c in row).lower().strip()
            if not row_text:
                continue
            if page_title_re.search(row_text):
                continue

            non_empty = sum(1 for c in row if c and c.strip())
            hit_len = sum(len(kw) for kw in kws if kw in row_text)
            ratio = hit_len / max(len(row_text), 1)

            has_date = bool(DATE_RE.search(row_text))
            has_money = bool(self._MONEY_RE.search(row_text))

            if ratio > 0.4 and not has_date and not has_money:
                continue
            if non_empty <= 3 and hit_len > 10 and not has_date and not has_money:
                continue

            filtered.append(row)
        return filtered

    _MONEY_RE = re.compile(r"\d{1,3}([.,]\d{3})+")

    def _merge_multiline_rows(
        self,
        rows: List[List[Optional[str]]],
    ) -> List[List[Optional[str]]]:
        """
        Group consecutive lines into single transactions.
        Primary anchor: numeric transaction ID.
        Fallback: date + money values when no numeric IDs are present.
        """
        merged: List[List[Optional[str]]] = []
        current: Optional[List[Optional[str]]] = None
        ncols = max((len(r) for r in rows), default=0) if rows else 0

        time_pat = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")

        def _get_id(row: List[Optional[str]]) -> Optional[str]:
            for idx in [2, 3]:
                if idx < len(row) and row[idx]:
                    val = row[idx].strip()
                    if val.isdigit() and not time_pat.match(val):
                        return val
            return None

        def _has_money(row: List[Optional[str]]) -> bool:
            for c in row[2:] if len(row) > 2 else row:
                if c and self._MONEY_RE.search(c):
                    return True
            return False

        for row in rows:
            row_id = _get_id(row)
            has_date = any(
                ci < len(row) and row[ci] and DATE_RE.search(row[ci])
                for ci in [0, 1]
            )

            if current is None:
                if has_date or row_id:
                    current = list(row)
                continue

            current_id = _get_id(current)

            is_new = False
            if row_id and current_id and row_id != current_id:
                is_new = True
            elif not row_id and not current_id:
                if has_date and _has_money(row) and _has_money(current):
                    is_new = True

            if is_new:
                merged.append(current)
                current = list(row)
            else:
                for ci in range(min(len(current), len(row))):
                    if not row[ci]:
                        continue
                    if not current[ci]:
                        current[ci] = row[ci]
                    elif not self._MONEY_RE.search(current[ci]) and not DATE_RE.search(row[ci]):
                        current[ci] += " " + row[ci]

        if current is not None:
            merged.append(current)

        return merged

    def _auto_detect_edge_zones(
        self, pdf,
    ) -> Optional[List[Tuple[float, float]]]:
        """
        Auto-detect column zones from vertical edges without knowing the
        expected column count.  Returns zones sorted left-to-right, or None.
        """
        from collections import Counter

        all_v_xs: List[float] = []
        num_pages = len(pdf.pages)
        for page in pdf.pages:
            v_edges = [e for e in page.edges if abs(e["x0"] - e["x1"]) < 2]
            all_v_xs.extend(round(e["x0"], 0) for e in v_edges)

        if not all_v_xs:
            return None

        freq = Counter(round(x / 5) * 5 for x in all_v_xs)
        min_freq = max(num_pages * 2, 5)
        frequent_xs = sorted(x for x, cnt in freq.items() if cnt >= min_freq)

        if len(frequent_xs) < 3:
            min_freq = max(num_pages, 3)
            frequent_xs = sorted(x for x, cnt in freq.items() if cnt >= min_freq)

        if len(frequent_xs) < 3:
            return None

        boundaries = sorted(self._cluster_positions(frequent_xs, tolerance=15))
        if len(boundaries) < 3:
            return None

        ncols = len(boundaries) - 1
        return [(boundaries[i], boundaries[i + 1]) for i in range(ncols)]

    def _header_names_from_zones(
        self,
        header_words: List[Dict],
        zones: List[Tuple[float, float]],
    ) -> List[str]:
        """Map header words into column zones to build column names."""
        col_parts: List[List[str]] = [[] for _ in zones]
        for w in sorted(header_words, key=lambda w: w["x0"]):
            center = (w["x0"] + w["x1"]) / 2
            best_ci = min(
                range(len(zones)),
                key=lambda ci: abs(center - (zones[ci][0] + zones[ci][1]) / 2),
            )
            col_parts[best_ci].append(w["text"])
        return [
            normalize_spaces(" ".join(parts)) if parts else f"Column_{i + 1}"
            for i, parts in enumerate(col_parts)
        ]

    def _get_edge_zones(
        self, pdf, ncols: int,
    ) -> Optional[List[Tuple[float, float]]]:
        """
        Build column zones from vertical edge positions across all pages.
        Filters out infrequent edges (logos, one-off dividers) to keep only
        the structural table boundaries.
        """
        from collections import Counter

        all_v_xs: List[float] = []
        num_pages = len(pdf.pages)

        for page in pdf.pages:
            v_edges = [e for e in page.edges if abs(e["x0"] - e["x1"]) < 2]
            all_v_xs.extend(round(e["x0"], 0) for e in v_edges)

        if not all_v_xs:
            return None

        freq = Counter(round(x / 5) * 5 for x in all_v_xs)

        min_freq = max(num_pages * 2, 5)
        frequent_xs = sorted(x for x, cnt in freq.items() if cnt >= min_freq)

        if len(frequent_xs) < ncols + 1:
            min_freq = max(num_pages, 3)
            frequent_xs = sorted(x for x, cnt in freq.items() if cnt >= min_freq)

        if len(frequent_xs) < ncols + 1:
            return None

        boundaries = sorted(self._cluster_positions(frequent_xs, tolerance=15))

        while len(boundaries) > ncols + 1:
            min_gap = float("inf")
            min_idx = 0
            for i in range(len(boundaries) - 1):
                gap = boundaries[i + 1] - boundaries[i]
                if gap < min_gap:
                    min_gap = gap
                    min_idx = i
            avg = (boundaries[min_idx] + boundaries[min_idx + 1]) / 2
            boundaries = boundaries[:min_idx] + [avg] + boundaries[min_idx + 2:]

        if len(boundaries) == ncols + 1:
            return [(boundaries[i], boundaries[i + 1]) for i in range(ncols)]

        return None

    def _cluster_positions(self, values: List[float], tolerance: float = 10) -> List[float]:
        """Cluster nearby values and return cluster centers."""
        if not values:
            return []
        sorted_vals = sorted(set(values))
        clusters: List[List[float]] = [[sorted_vals[0]]]
        for v in sorted_vals[1:]:
            if v - clusters[-1][-1] <= tolerance:
                clusters[-1].append(v)
            else:
                clusters.append([v])
        return [statistics.mean(c) for c in clusters]

    def _build_zones(self, col_ranges: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
        """Build column zones from column X ranges."""
        zones: List[Tuple[float, float]] = []
        for i, (x0, x1) in enumerate(col_ranges):
            left = 0.0 if i == 0 else (col_ranges[i - 1][1] + x0) / 2
            right = 9999.0 if i == len(col_ranges) - 1 else (x1 + col_ranges[i + 1][0]) / 2
            zones.append((left, right))
        return zones

    def _group_into_lines(self, words: List[Dict]) -> List[List[Dict]]:
        """Group words into lines based on Y-coordinate proximity."""
        if not words:
            return []

        sorted_words = sorted(words, key=lambda w: (w["page"], w["top"], w["x0"]))
        lines: List[List[Dict]] = []
        current_line: List[Dict] = [sorted_words[0]]

        heights = [w["bottom"] - w["top"] for w in sorted_words if w["bottom"] > w["top"]]
        median_h = statistics.median(heights) if heights else 12.0
        y_tol = max(5.0, median_h * 0.6)

        for word in sorted_words[1:]:
            last = current_line[-1]
            same_page = word["page"] == last["page"]
            close_y = abs(word["top"] - last["top"]) <= y_tol

            if same_page and close_y:
                current_line.append(word)
            else:
                lines.append(sorted(current_line, key=lambda w: w["x0"]))
                current_line = [word]

        if current_line:
            lines.append(sorted(current_line, key=lambda w: w["x0"]))

        return lines

    def _find_header_line(
        self, lines: List[List[Dict]],
    ) -> Tuple[Optional[int], int, List[Dict]]:
        """
        Scan lines to find the table header. Handles multi-line headers.
        Returns (header_start_idx, header_window_size, columns).
        Data rows begin at header_start_idx + header_window_size.
        """
        best_idx = None
        best_window = 1
        best_score = 0
        best_columns: List[Dict] = []

        scan_limit = min(80, len(lines))
        for i in range(scan_limit):
            for window in [1, 2, 3]:
                if i + window > len(lines):
                    continue

                combined_line_words = []
                for w_idx in range(window):
                    combined_line_words.extend(lines[i + w_idx])

                line_text = " ".join(w["text"] for w in combined_line_words).lower()

                score = sum(
                    1 for group in HEADER_KEYWORD_GROUPS.values()
                    if any(kw in line_text for kw in group)
                )

                if score > best_score and score >= 3:
                    best_score = score
                    best_idx = i
                    best_window = window
                    best_columns = self._merge_header_words(combined_line_words)

        return best_idx, best_window, best_columns

    def _merge_header_words(self, words: List[Dict]) -> List[Dict]:
        """Merge adjacent header words into column definitions."""
        if not words:
            return []

        sorted_words = sorted(words, key=lambda w: w["x0"])
        columns: List[Dict] = []
        current = {
            "text": sorted_words[0]["text"],
            "x0": sorted_words[0]["x0"],
            "x1": sorted_words[0]["x1"],
        }

        gaps = [sorted_words[j]["x0"] - sorted_words[j - 1]["x1"] for j in range(1, len(sorted_words))]
        col_sep_threshold = max(statistics.median(gaps) * 1.5, 15.0) if gaps else 15.0

        for j in range(1, len(sorted_words)):
            gap = sorted_words[j]["x0"] - current["x1"]
            if gap <= col_sep_threshold:
                current["text"] += " " + sorted_words[j]["text"]
                current["x1"] = sorted_words[j]["x1"]
            else:
                current["text"] = normalize_spaces(current["text"])
                columns.append(current)
                current = {
                    "text": sorted_words[j]["text"],
                    "x0": sorted_words[j]["x0"],
                    "x1": sorted_words[j]["x1"],
                }

        current["text"] = normalize_spaces(current["text"])
        columns.append(current)
        return columns

    def _remove_header_repeats(
        self,
        headers: List[str],
        rows: List[List[Optional[str]]],
    ) -> List[List[Optional[str]]]:
        """Remove rows that are exact repeats or partial fragments of headers."""
        header_lower = [h.lower().strip() for h in headers]
        header_joined = " ".join(header_lower)

        filtered = []
        for row in rows:
            row_lower = [(c or "").lower().strip() for c in row]
            if row_lower == header_lower:
                continue

            row_text = " ".join(row_lower)
            if not row_text.strip():
                continue

            # Skip rows where most cells are substrings of header names
            match_count = sum(
                1 for c in row_lower
                if c and len(c) > 2 and c in header_joined
            )
            non_empty = sum(1 for c in row_lower if c)
            if non_empty > 0 and match_count / non_empty > 0.6:
                continue

            filtered.append(row)
        return filtered

    def _score(self, result: RawTableResult) -> float:
        """Score extraction quality (0.0 - 1.0)."""
        score = 0.0

        col_score = min(result.num_columns / 5.0, 1.0) if result.num_columns >= 3 else 0.3
        score += col_score * 0.25

        row_score = min(result.num_rows / 10.0, 1.0)
        score += row_score * 0.25

        score += result.non_empty_ratio * 0.3

        from src.postprocessing.type_inference import HEADER_KEYWORD_GROUPS
        header_text = " ".join(result.headers).lower()
        keyword_hits = sum(
            1 for group in HEADER_KEYWORD_GROUPS.values()
            if any(kw in header_text for kw in group)
        )
        score += min(keyword_hits / 4.0, 1.0) * 0.2

        return round(score, 4)
