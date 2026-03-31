"""Shared utility functions."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Optional


def eprint(*args) -> None:
    """Print to stderr."""
    print(*args, file=sys.stderr)


def normalize_spaces(text: str) -> str:
    """Collapse multiple whitespace into single space and strip."""
    return re.sub(r"\s+", " ", (text or "")).strip()


def safe_mkdir(path: Optional[Path]) -> None:
    """Create directory if it doesn't exist."""
    if path:
        path.mkdir(parents=True, exist_ok=True)


def detect_text_layer(pdf_path: Path, min_chars: int = 40) -> bool:
    """Check if a PDF has an extractable text layer."""
    try:
        import pdfplumber
        with pdfplumber.open(str(pdf_path)) as pdf:
            total_chars = 0
            for page in pdf.pages[:3]:
                txt = page.extract_text() or ""
                total_chars += len(txt.strip())
                if total_chars >= min_chars:
                    return True
    except Exception as exc:
        eprint(f"[warn] text-layer detection failed: {exc}")
    return False


def get_supported_extensions() -> dict:
    """Map of supported file extensions to their categories."""
    return {
        # PDF
        ".pdf": "pdf",
        # Images
        ".png": "image",
        ".jpg": "image",
        ".jpeg": "image",
        ".webp": "image",
        ".bmp": "image",
        ".tiff": "image",
        ".tif": "image",
        # Spreadsheets
        ".xlsx": "excel",
        ".xls": "excel",
        ".csv": "csv",
    }
