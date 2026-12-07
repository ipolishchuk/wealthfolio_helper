"""Provider-independent core architecture for brokerage positions statement preprocessing."""

from __future__ import annotations

import csv
import logging
import os
import sys
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from pathlib import Path
from typing import Any, Protocol, TypeAlias

OUT_SUFFIX = "preprocessed"

COL_DATE = "Date"
COL_SYMBOL = "Symbol"
COL_QTY = "Quantity"
COL_PRICE = "Price"
COL_AVG_COST = "Avg Cost"

CASH_SYMBOL = "$CASH"

LEADING_OUT_COLS = [COL_DATE, COL_SYMBOL, COL_QTY, COL_AVG_COST]
REQUIRED_OUT_COLS = frozenset({COL_DATE, COL_SYMBOL, COL_QTY, COL_AVG_COST, COL_PRICE})

MAX_AVG_COST_PLACES = Decimal("0.001")

MISSING_TOKENS = frozenset({"", "--", "N/A", "NA", "NONE", "NULL"})

LOG_FORMAT_CONCISE = "%(message)s"
LOG_FORMAT_DEBUG = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"

class WriteStatus(str, Enum):
    """Outcome status of an atomic destination write attempt."""

    WRITTEN = "written"
    SKIPPED_EXISTS = "skipped_exists"


ParseFilenameFn: TypeAlias = Callable[[Path, Any, logging.Logger], "FnameInfo | None"]
ProcessStatementFn: TypeAlias = Callable[["FnameInfo", Any, logging.Logger], "ProcessedStatement"]


class ProviderModule(Protocol):
    """Expected interface for a brokerage provider module or adapter."""

    PROVIDER_NAME: str

    def get_config(self) -> Any:
        """Return read-only provider configuration."""
        ...

    def parse_filename(self, path: Path, cfg: Any, logger: logging.Logger) -> FnameInfo | None:
        """Parse and validate a candidate CSV filename into FnameInfo, or return None if ignored."""
        ...

    def process_statement(
        self, finfo: FnameInfo, cfg: Any, logger: logging.Logger
    ) -> ProcessedStatement:
        """Parse, validate, and transform a statement into a ProcessedStatement."""
        ...


@dataclass(frozen=True)
class FnameInfo:
    """Parsed metadata extracted from an input statement filename."""

    path: Path
    acct_name: str
    stmt_date: str
    stmt_time: str


@dataclass(frozen=True)
class HeaderInfo:
    """Parsed metadata extracted from a statement header."""

    acct_name: str
    last3: str
    stmt_date: str
    stmt_time: str
    acct_suffix: str | None = None


@dataclass
class ProcessedStatement:
    """Normalized statement output produced by a provider."""

    header: HeaderInfo
    columns: list[str]
    rows: list[dict[str, str]]


class FileValidationError(Exception):
    """Raised when a statement file or output artifact fails validation or cannot be processed."""


def setup_logger(verbosity: str) -> logging.Logger:
    """Configure and return the shared preprocessor logger for ``LOG`` or ``DEBUG`` verbosity."""
    normalized = (verbosity or "").strip().upper()
    if normalized not in {"LOG", "DEBUG"}:
        raise ValueError(f"Unsupported verbosity level: {verbosity!r}. Expected 'LOG' or 'DEBUG'.")

    logger = logging.getLogger("positions_preprocessor")
    logger.setLevel(logging.DEBUG if normalized == "DEBUG" else logging.INFO)
    logger.propagate = False

    formatter = logging.Formatter(
        LOG_FORMAT_DEBUG if normalized == "DEBUG" else LOG_FORMAT_CONCISE
    )

    existing_stream_handler: logging.StreamHandler[Any] | None = None
    for handler in list(logger.handlers):
        if isinstance(handler, logging.StreamHandler) and getattr(handler, "stream", None) is sys.stdout:
            if existing_stream_handler is None:
                existing_stream_handler = handler
            else:
                logger.removeHandler(handler)
                handler.close()
        else:
            logger.removeHandler(handler)
            handler.close()

    if existing_stream_handler is None:
        stream_handler = logging.StreamHandler(stream=sys.stdout)
        logger.addHandler(stream_handler)
        active_handler = stream_handler
    else:
        active_handler = existing_stream_handler

    active_handler.setLevel(logging.DEBUG if normalized == "DEBUG" else logging.INFO)
    active_handler.setFormatter(formatter)
    return logger


def _build_missing_set(extra_missing: Iterable[str] | None = None) -> set[str]:
    """Build a normalized uppercase set of missing-value tokens."""
    tokens = {tok.strip().upper() for tok in MISSING_TOKENS}
    if extra_missing is not None:
        for item in extra_missing:
            if item is not None:
                tokens.add(str(item).strip().upper())
    return tokens


def is_missing_token(raw_val: Any, extra_missing: Iterable[str] | None = None) -> bool:
    """Return ``True`` if ``raw_val`` is ``None``, blank/whitespace, or a missing-value token."""
    if raw_val is None:
        return True
    text = str(raw_val).strip()
    if not text:
        return True
    return text.upper() in _build_missing_set(extra_missing)


def parse_decimal(raw_val: Any, extra_missing: Iterable[str] | None = None) -> Decimal | None:
    """Parse a numeric value into a finite ``Decimal``, returning ``None`` if missing or invalid."""
    if is_missing_token(raw_val, extra_missing=extra_missing):
        return None

    cleaned = str(raw_val).strip().replace("$", "").replace(",", "")
    if not cleaned:
        return None

    try:
        parsed = Decimal(cleaned)
    except InvalidOperation:
        return None

    if not parsed.is_finite():
        return None

    return parsed


def format_decimal(value: Decimal | None) -> str:
    """Format a finite ``Decimal`` in plain non-scientific notation without trailing zeros."""
    if value is None:
        return ""
    if not isinstance(value, Decimal):
        try:
            value = Decimal(str(value))
        except InvalidOperation:
            return ""
    if not value.is_finite():
        return ""

    if value.is_zero():
        return "0"

    # Normalize exponent while avoiding scientific notation.
    normalized = value.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in {"", "-0", "+0"}:
        return "0"
    return text


def is_valid_cusip(value: Any) -> bool:
    """Return ``True`` if ``value`` is a valid 9-character CUSIP (including check digit)."""
    if value is None:
        return False
    text = str(value).strip().upper()
    if len(text) != 9 or not text[8].isdigit():
        return False

    total = 0
    for idx, ch in enumerate(text[:8]):
        if "0" <= ch <= "9":
            val = ord(ch) - ord("0")
        elif "A" <= ch <= "Z":
            val = ord(ch) - ord("A") + 10
        elif ch == "*":
            val = 36
        elif ch == "@":
            val = 37
        elif ch == "#":
            val = 38
        else:
            return False

        if idx % 2 == 1:
            val *= 2
        total += (val // 10) + (val % 10)

    expected_check = (10 - (total % 10)) % 10
    return int(text[8]) == expected_check


def calc_avg_cost(
    cost_basis: Any,
    quantity: Any,
    fname: str,
    symbol: str,
    row_num: int | None,
    logger: logging.Logger,
) -> str:
    """Calculate ``Cost Basis / Quantity`` rounded half-up to at most three decimal places."""
    row_ctx = f" row {row_num}" if row_num is not None else ""
    sym_label = symbol if symbol else "<UNKNOWN>"

    qty_dec = parse_decimal(quantity)
    basis_dec = parse_decimal(cost_basis)

    if qty_dec is None:
        logger.warning(
            "%s%s [%s]: Missing or invalid Quantity (%r); leaving %s blank.",
            fname,
            row_ctx,
            sym_label,
            quantity,
            COL_AVG_COST,
        )
        logger.debug(
            "calc_avg_cost inputs fname=%s row=%s symbol=%s basis=%r qty=%r -> '' (invalid qty)",
            fname,
            row_num,
            sym_label,
            cost_basis,
            quantity,
        )
        return ""

    if qty_dec.is_zero():
        logger.warning(
            "%s%s [%s]: Quantity is zero; leaving %s blank.",
            fname,
            row_ctx,
            sym_label,
            COL_AVG_COST,
        )
        logger.debug(
            "calc_avg_cost inputs fname=%s row=%s symbol=%s basis=%r qty=%s -> '' (zero qty)",
            fname,
            row_num,
            sym_label,
            cost_basis,
            qty_dec,
        )
        return ""

    if basis_dec is None:
        logger.warning(
            "%s%s [%s]: Missing or invalid Cost Basis (%r); leaving %s blank.",
            fname,
            row_ctx,
            sym_label,
            cost_basis,
            COL_AVG_COST,
        )
        logger.debug(
            "calc_avg_cost inputs fname=%s row=%s symbol=%s basis=%r qty=%s -> '' (invalid basis)",
            fname,
            row_num,
            sym_label,
            cost_basis,
            qty_dec,
        )
        return ""

    try:
        raw_avg = basis_dec / qty_dec
        if not raw_avg.is_finite():
            logger.warning(
                "%s%s [%s]: Non-finite average cost result; leaving %s blank.",
                fname,
                row_ctx,
                sym_label,
                COL_AVG_COST,
            )
            return ""
        rounded_avg = raw_avg.quantize(MAX_AVG_COST_PLACES, rounding=ROUND_HALF_UP)
        if not rounded_avg.is_finite():
            logger.warning(
                "%s%s [%s]: Rounded average cost is non-finite; leaving %s blank.",
                fname,
                row_ctx,
                sym_label,
                COL_AVG_COST,
            )
            return ""
    except (InvalidOperation, ArithmeticError, ZeroDivisionError) as exc:
        logger.warning(
            "%s%s [%s]: Error computing %s (%s); leaving blank.",
            fname,
            row_ctx,
            sym_label,
            COL_AVG_COST,
            exc,
        )
        logger.debug(
            "calc_avg_cost error fname=%s row=%s symbol=%s basis=%s qty=%s err=%r",
            fname,
            row_num,
            sym_label,
            basis_dec,
            qty_dec,
            exc,
        )
        return ""

    formatted = format_decimal(rounded_avg)
    logger.debug(
        "calc_avg_cost fname=%s row=%s symbol=%s basis=%s qty=%s raw=%s rounded=%s formatted=%r",
        fname,
        row_num,
        sym_label,
        basis_dec,
        qty_dec,
        raw_avg,
        rounded_avg,
        formatted,
    )
    return formatted


def discover_input_files(
    input_dir: Path,
    cfg: Any,
    parse_filename: ParseFilenameFn,
    logger: logging.Logger,
) -> list[FnameInfo]:
    """Discover and validate ``.csv`` files in ``input_dir`` using ``parse_filename``."""
    dir_path = Path(input_dir)
    logger.debug("Discovering CSV files in input directory: %s", dir_path)

    if not dir_path.exists() or not dir_path.is_dir():
        raise FileValidationError(f"Input directory does not exist or is not a directory: {dir_path}")

    csv_candidates = sorted(
        (entry for entry in dir_path.iterdir() if entry.is_file() and entry.suffix.lower() == ".csv"),
        key=lambda p: p.name,
    )
    logger.debug("Found %d .csv candidate file(s) in %s", len(csv_candidates), dir_path)

    valid_files: list[FnameInfo] = []
    for candidate in csv_candidates:
        if candidate.stem.lower().endswith(f"_{OUT_SUFFIX.lower()}"):
            logger.debug("Skipping already preprocessed output file: %s", candidate.name)
            continue

        try:
            parsed = parse_filename(candidate, cfg, logger)
        except FileValidationError as exc:
            logger.warning("%s -- Invalid filename: %s", candidate.name, exc)
            logger.debug("Filename validation error for %s: %r", candidate, exc)
            continue
        except Exception as exc:
            logger.warning("%s -- Failed to parse filename: %s", candidate.name, exc)
            logger.debug("Unexpected filename parser error for %s: %r", candidate, exc)
            continue

        if parsed is not None:
            logger.debug(
                "Accepted candidate filename %s -> acct=%r date=%r time=%r",
                candidate.name,
                parsed.acct_name,
                parsed.stmt_date,
                parsed.stmt_time,
            )
            valid_files.append(parsed)
        else:
            logger.debug("Candidate filename ignored by parser: %s", candidate.name)

    logger.debug("Returning %d valid FnameInfo record(s) from %s", len(valid_files), dir_path)
    return valid_files


def build_output_path(finfo: FnameInfo, header: HeaderInfo) -> Path:
    """Build destination CSV path alongside the input file using header account and suffix."""
    stem = finfo.path.stem
    acct_segment = "_".join(header.acct_name.replace("/", " ").replace("\\", " ").split())
    suffix = (header.acct_suffix or "").strip() or header.last3.strip()
    if not acct_segment:
        raise FileValidationError(
            f"{finfo.path.name}: Account name cannot be empty in output filename."
        )
    if not suffix:
        raise FileValidationError(
            f"{finfo.path.name}: Account suffix cannot be empty in output filename."
        )
    out_name = f"{stem}_{acct_segment}_{suffix}_{OUT_SUFFIX}.csv"
    return finfo.path.parent / out_name


def validate_output_data(
    columns: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
    filename: str,
    logger: logging.Logger,
) -> list[str]:
    """Validate output column structure and row key consistency, returning ordered column names."""
    col_list = list(columns)
    if not col_list:
        raise FileValidationError(f"{filename}: Output columns must not be empty.")

    if len(set(col_list)) != len(col_list):
        raise FileValidationError(f"{filename}: Duplicate output column names found: {col_list}")

    if len(col_list) < len(LEADING_OUT_COLS) or col_list[: len(LEADING_OUT_COLS)] != LEADING_OUT_COLS:
        raise FileValidationError(
            f"{filename}: Output columns must start with {LEADING_OUT_COLS}, got {col_list[: len(LEADING_OUT_COLS)]}."
        )

    missing_required = [col for col in REQUIRED_OUT_COLS if col not in col_list]
    if missing_required:
        raise FileValidationError(
            f"{filename}: Missing required output columns {missing_required} in {col_list}."
        )

    expected_keys = set(col_list)
    for idx, row in enumerate(rows, start=1):
        if not isinstance(row, Mapping):
            raise FileValidationError(
                f"{filename}: Row {idx} is not a mapping (got {type(row).__name__})."
            )
        row_keys = set(row.keys())
        if row_keys != expected_keys:
            missing_keys = sorted(expected_keys - row_keys)
            extra_keys = sorted(row_keys - expected_keys)
            raise FileValidationError(
                f"{filename}: Row {idx} keys mismatch. Missing={missing_keys}, Extra={extra_keys}."
            )

    logger.debug(
        "Output validation passed for %s: %d columns %s, %d rows.",
        filename,
        len(col_list),
        col_list,
        len(rows),
    )
    return col_list


def _create_hard_link_no_replace(src_path: Path, dst_path: Path) -> bool:
    """Atomically link ``src_path`` to ``dst_path`` without overwriting an existing file.

    Returns ``True`` if created, ``False`` if ``dst_path`` already exists.
    Raises ``FileValidationError`` if hard linking is unsupported or fails for other reasons.
    """
    link_fn = getattr(os, "link", None)
    if not callable(link_fn):
        raise FileValidationError(
            "Atomic no-overwrite creation requires os.link, which is unavailable on this platform."
        )

    try:
        link_fn(src_path, dst_path)
        return True
    except FileExistsError:
        return False
    except OSError as exc:
        raise FileValidationError(
            f"Failed to atomically create destination {dst_path} from {src_path}: {exc}"
        ) from exc


def write_csv_atomic_no_overwrite(
    dest_path: Path,
    columns: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
    input_filename: str,
    logger: logging.Logger,
) -> WriteStatus:
    """Write validated rows to ``dest_path`` atomically with UTF-8 and ``\\n`` without overwriting."""
    dst = Path(dest_path)
    if dst.exists():
        logger.info("%s -- Output file already exists", input_filename)
        logger.debug("Destination already exists before write; skipping: %s", dst)
        return WriteStatus.SKIPPED_EXISTS

    out_dir = dst.parent
    tmp_path: Path | None = None

    try:
        fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=str(out_dir))
        tmp_path = Path(tmp_name)
        logger.debug("Created temporary file for %s: %s", input_filename, tmp_path)

        try:
            with os.fdopen(fd, mode="w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=list(columns),
                    lineterminator="\n",
                    extrasaction="ignore",
                )
                writer.writeheader()
                for row in rows:
                    serialized_row = {
                        col: ("" if row[col] is None else str(row[col])) for col in columns
                    }
                    writer.writerow(serialized_row)
                handle.flush()
                os.fsync(handle.fileno())
        except Exception as exc:
            raise FileValidationError(
                f"{input_filename}: Failed while writing temporary output {tmp_path}: {exc}"
            ) from exc

        created = _create_hard_link_no_replace(tmp_path, dst)
        if not created:
            logger.info("%s -- Output file already exists", input_filename)
            logger.debug("Destination appeared concurrently during atomic link; skipping: %s", dst)
            return WriteStatus.SKIPPED_EXISTS

        logger.debug("Atomically created output file: %s", dst)
        return WriteStatus.WRITTEN
    except FileValidationError:
        raise
    except OSError as exc:
        raise FileValidationError(
            f"{input_filename}: Filesystem error writing destination {dst}: {exc}"
        ) from exc
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
                logger.debug("Removed temporary file: %s", tmp_path)
            except OSError as cleanup_exc:
                logger.warning(
                    "%s -- Failed to remove temporary file %s: %s",
                    input_filename,
                    tmp_path,
                    cleanup_exc,
                )


def _prepare_statements(
    finfo: FnameInfo,
    statements: Sequence[ProcessedStatement],
    logger: logging.Logger,
) -> list[tuple[ProcessedStatement, Path, list[str] | None]]:
    """Validate statement objects, destination uniqueness, and output schemas prior to writing."""
    input_name = finfo.path.name
    seen_paths: set[Path] = set()
    prepared: list[tuple[ProcessedStatement, Path, list[str] | None]] = []

    for processed in statements:
        if not isinstance(processed, ProcessedStatement):
            raise FileValidationError(
                f"{input_name}: Provider did not return a ProcessedStatement."
            )

        dest_path = build_output_path(finfo, processed.header)
        logger.debug("Computed destination path for %s: %s", input_name, dest_path)

        if dest_path in seen_paths:
            raise FileValidationError(
                f"{input_name}: Duplicate output destination path generated: {dest_path.name}"
            )
        seen_paths.add(dest_path)

        if dest_path.exists():
            prepared.append((processed, dest_path, None))
            continue

        ordered_cols = validate_output_data(
            columns=processed.columns,
            rows=processed.rows,
            filename=input_name,
            logger=logger,
        )
        prepared.append((processed, dest_path, ordered_cols))

    return prepared


def process_single_file(
    finfo: FnameInfo,
    provider_module: ProviderModule,
    cfg: Any,
    logger: logging.Logger,
) -> WriteStatus:
    """Execute the per-file workflow for a single ``FnameInfo`` using the supplied provider."""
    input_name = finfo.path.name
    logger.debug("Processing file %s", finfo.path)

    multi_fn = getattr(provider_module, "process_statements", None)
    if callable(multi_fn):
        statements = multi_fn(finfo, cfg, logger)
        if not isinstance(statements, Sequence) or isinstance(statements, (str, bytes)):
            raise FileValidationError(
                f"{input_name}: Provider process_statements did not return a sequence of ProcessedStatement."
            )
        if not statements:
            raise FileValidationError(
                f"{input_name}: Provider process_statements returned no account statements."
            )
    else:
        processed = provider_module.process_statement(finfo, cfg, logger)
        statements = [processed]

    prepared = _prepare_statements(finfo, statements, logger)

    any_written = False
    logged_skip = False
    for processed, dest_path, ordered_cols in prepared:
        if ordered_cols is None:
            if not logged_skip:
                logger.info("%s -- Output file already exists", input_name)
                logged_skip = True
            logger.debug("Skipping existing destination prior to validation/write: %s", dest_path)
            continue

        status = write_csv_atomic_no_overwrite(
            dest_path=dest_path,
            columns=ordered_cols,
            rows=processed.rows,
            input_filename=input_name,
            logger=logger,
        )
        if status == WriteStatus.WRITTEN:
            any_written = True
        elif status == WriteStatus.SKIPPED_EXISTS:
            logged_skip = True

    if any_written:
        logger.info("%s", input_name)
        return WriteStatus.WRITTEN

    return WriteStatus.SKIPPED_EXISTS


def run_pipeline(provider_module: ProviderModule, work_dir: Path, verbosity: str) -> int:
    """Run the preprocessing pipeline for ``provider_module`` on ``work_dir / provider_name``."""
    logger = setup_logger(verbosity)

    provider_name = getattr(provider_module, "PROVIDER_NAME", None)
    if not isinstance(provider_name, str) or not provider_name.strip():
        logger.error("Invalid or missing PROVIDER_NAME on provider module.")
        return 1

    get_config_fn = getattr(provider_module, "get_config", None)
    parse_filename_fn = getattr(provider_module, "parse_filename", None)
    process_statement_fn = getattr(provider_module, "process_statement", None)
    process_statements_fn = getattr(provider_module, "process_statements", None)

    if (
        not callable(get_config_fn)
        or not callable(parse_filename_fn)
        or (not callable(process_statement_fn) and not callable(process_statements_fn))
    ):
        logger.error("Provider %r is missing required callable attributes.", provider_name)
        return 1

    logger.debug("Selected provider: %s", provider_name)
    logger.debug("Working directory: %s", Path(work_dir))

    try:
        cfg = get_config_fn()
    except Exception as exc:
        logger.error("Failed to load configuration for provider %r: %s", provider_name, exc)
        logger.debug("Provider get_config error: %r", exc)
        return 1

    input_dir = Path(work_dir) / provider_name
    logger.debug("Provider input directory: %s", input_dir)

    try:
        finfo_list = discover_input_files(
            input_dir=input_dir,
            cfg=cfg,
            parse_filename=parse_filename_fn,
            logger=logger,
        )
    except FileValidationError as exc:
        logger.error("%s", exc)
        logger.debug("Input discovery failed: %r", exc)
        return 1

    for finfo in finfo_list:
        try:
            process_single_file(
                finfo=finfo,
                provider_module=provider_module,
                cfg=cfg,
                logger=logger,
            )
        except FileValidationError as exc:
            logger.error("%s -- %s", finfo.path.name, exc)
            logger.debug("Per-file FileValidationError for %s: %r", finfo.path.name, exc)
            continue

    logger.debug("Completed batch pipeline for provider %s.", provider_name)
    return 0
