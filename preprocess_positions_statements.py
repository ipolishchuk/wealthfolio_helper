#!/usr/bin/env python3
"""Command-line entry point for the brokerage positions statement preprocessor."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence

import core
import providers


def build_parser() -> argparse.ArgumentParser:
    """Create and configure the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="preprocess_positions_statements.py",
        description="Preprocess brokerage position statement CSV files.",
    )
    parser.add_argument(
        "provider",
        help="Brokerage provider name (e.g., Schwab, Fidelity, IBKR).",
    )
    parser.add_argument(
        "work_dir",
        nargs="?",
        default=None,
        help="Base working directory containing <work_dir>/<Provider> (defaults to current working directory).",
    )
    parser.add_argument(
        "--verbosity",
        choices=["LOG", "DEBUG"],
        default="LOG",
        help="Logging verbosity level: LOG (default) or DEBUG.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse CLI arguments, resolve provider and paths, and run the core pipeline."""
    parser = build_parser()
    args = parser.parse_args(argv)

    logger = core.setup_logger(args.verbosity)

    try:
        provider_module = providers.get_provider(args.provider)
    except ValueError as exc:
        logger.error("%s", exc)
        return 1

    base_dir = Path(args.work_dir) if args.work_dir is not None else Path.cwd()
    work_dir = base_dir.resolve()

    return core.run_pipeline(
        provider_module=provider_module,
        work_dir=work_dir,
        verbosity=args.verbosity,
    )


if __name__ == "__main__":
    raise SystemExit(main())