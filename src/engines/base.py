"""Abstract base class for extraction engines."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

from src.models import RawTableResult


class ExtractionEngine(ABC):
    """
    Base class for all extraction engines.
    Each engine takes a file path and returns a standardized RawTableResult.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Engine identifier string."""
        ...

    @abstractmethod
    def can_handle(self, file_path: Path) -> bool:
        """Check if this engine can process the given file type."""
        ...

    @abstractmethod
    def extract(self, file_path: Path, **kwargs) -> Optional[RawTableResult]:
        """
        Extract table data from the given file.
        Returns None if extraction fails or produces no usable data.
        """
        ...

    def _clean_cell(self, value) -> Optional[str]:
        """Normalize a cell value to a clean string or None."""
        if value is None:
            return None
        s = str(value).strip()
        if not s or s.lower() in ("none", "nan", ""):
            return None
        return s

    def _clean_header(self, header) -> str:
        """Normalize a header cell to a clean string."""
        if header is None:
            return ""
        s = str(header).strip()
        # Remove newlines within header text
        s = " ".join(s.split())
        return s
