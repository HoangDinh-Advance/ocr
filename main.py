#!/usr/bin/env python3
"""
Bank Statement Transaction Extractor — CLI Entry Point.

Extracts transaction tables from bank statements (PDF, Excel, CSV, images)
using a multi-engine approach with dynamic column discovery.

Usage:
    # Single file — outputs {filename}_transactions.md + .json in same directory
    python main.py /path/to/statement.pdf

    # Folder — processes all supported files sequentially
    python main.py /path/to/folder/

    # With debug output
    python main.py /path/to/statement.pdf --debug

    # Custom output directory
    python main.py /path/to/statement.pdf --output-dir /path/to/output/
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import List

from src.orchestrator import Orchestrator
from src.utils import eprint, get_supported_extensions


def build_arg_parser() -> argparse.ArgumentParser:
    supported = ", ".join(sorted(get_supported_extensions().keys()))

    parser = argparse.ArgumentParser(
        description="Extract transaction tables from bank statements.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"Supported file types: {supported}",
    )
    parser.add_argument(
        "input",
        type=str,
        help="Path to a file or folder containing bank statements",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default=None,
        help="Output directory (default: same directory as input file)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug output to stderr",
    )
    return parser


def collect_files(input_path: Path) -> List[Path]:
    """
    Collect files to process.
    If input is a file, return [file].
    If input is a directory, return all supported files sorted by name.
    """
    supported_exts = set(get_supported_extensions().keys())

    if input_path.is_file():
        if input_path.suffix.lower() in supported_exts:
            return [input_path]
        else:
            eprint(f"[error] Unsupported file type: {input_path.suffix}")
            return []

    if input_path.is_dir():
        files = [
            f for f in sorted(input_path.rglob("*"))
            if f.is_file() and f.suffix.lower() in supported_exts
        ]
        return files

    return []


def process_single_file(
    file_path: Path,
    output_dir: Path,
    orchestrator: Orchestrator,
) -> bool:
    """
    Process a single file and save markdown + JSON outputs.
    Returns True on success, False on failure.
    """
    # Derive output filenames from input filename
    stem = file_path.stem
    md_path = output_dir / f"{stem}_transactions.md"
    json_path = output_dir / f"{stem}_transactions.json"

    print(f"\n{'='*60}")
    print(f"📄 Processing: {file_path.name}")
    print(f"{'='*60}")

    start_time = time.time()

    try:
        parsed = orchestrator.process(file_path)
    except FileNotFoundError as exc:
        eprint(f"  ❌ {exc}")
        return False
    except ValueError as exc:
        eprint(f"  ❌ {exc}")
        return False
    except RuntimeError as exc:
        eprint(f"  ❌ {exc}")
        return False
    except Exception as exc:
        eprint(f"  ❌ Unexpected error: {exc}")
        if orchestrator.debug:
            import traceback
            traceback.print_exc()
        return False

    elapsed = time.time() - start_time

    # Save markdown output
    from src.output.markdown import to_markdown
    md = to_markdown(parsed)
    md_path.write_text(md, encoding="utf-8")

    # Save JSON output
    from src.output.json_output import to_json
    json_str = to_json(parsed)
    json_path.write_text(json_str, encoding="utf-8")

    # Print summary
    print(f"\n  📊 Results:")
    print(f"     Engine: {parsed.engine_used}")
    print(f"     Columns ({len(parsed.columns)}):")
    for col in parsed.columns:
        semantic = f" → {col.semantic_hint.value}" if col.semantic_hint.value else ""
        print(f"        • {col.name} [{col.data_type.value}]{semantic}")
    print(f"     Rows extracted: {parsed.num_rows}")

    if parsed.metadata.get("noise_rows_removed", 0) > 0:
        print(f"     🧹 Noise rows removed: {parsed.metadata['noise_rows_removed']}")

    if parsed.validation_issues:
        print(f"     ⚠️  Validation issues: {len(parsed.validation_issues)}")
    else:
        print(f"     ✅ No validation issues")

    print(f"     ⏱️  Time: {elapsed:.2f}s")
    print(f"\n  📝 Output:")
    print(f"     MD:   {md_path}")
    print(f"     JSON: {json_path}")

    return True


def main() -> int:
    parser = build_arg_parser()
    args = parser.parse_args()

    input_path = Path(args.input).expanduser().resolve()

    if not input_path.exists():
        eprint(f"[error] Path not found: {input_path}")
        return 1

    # Collect files to process
    files = collect_files(input_path)
    if not files:
        eprint(f"[error] No supported files found in: {input_path}")
        return 1

    # Determine output directory
    if args.output_dir:
        output_dir = Path(args.output_dir).expanduser().resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
    elif input_path.is_dir():
        output_dir = input_path
    else:
        output_dir = input_path.parent

    # Initialize orchestrator
    orchestrator = Orchestrator(debug=args.debug)

    # Process files
    total = len(files)
    success_count = 0
    fail_count = 0

    if total > 1:
        print(f"🔍 Found {total} files to process in: {input_path}")

    for i, file_path in enumerate(files, start=1):
        if total > 1:
            print(f"\n[{i}/{total}]", end="")

        if process_single_file(file_path, output_dir, orchestrator):
            success_count += 1
        else:
            fail_count += 1

    # Final summary for batch processing
    if total > 1:
        print(f"\n{'='*60}")
        print(f"🏁 Batch complete: {success_count} succeeded, {fail_count} failed out of {total}")
        print(f"{'='*60}")

    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
