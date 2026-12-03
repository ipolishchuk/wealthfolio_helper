"""Charles Schwab positions statement provider for the positions preprocessor."""

from __future__ import annotations

import csv
import logging
import re
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from core import (
    CASH_SYMBOL,
    COL_AVG_COST,
    COL_DATE,
    COL_PRICE,
    COL_QTY,
    COL_SYMBOL,
    LEADING_OUT_COLS,
    FileValidationError,
    FnameInfo,
    HeaderInfo,
    ProcessedStatement,
    calc_avg_cost,
    format_decimal,
    is_missing_token,
    parse_decimal,
)

PROVIDER_NAME = "Schwab"

_SCHWAB_CONFIG: dict[str, Any] = {
    "fname_pattern": (
        r"^(?P<acct_name>[a-zA-Z0-9_.$! -]+)-Positions-"
        r"(?P<date>\d{4}-\d{2}-\d{2})-(?P<time>\d{6})\.csv$"
    ),
    "header_pattern": (
        r"^Positions for account (?P<acct_name>.+?)\s+\.\.\.(?P<last3>\d{3})"
        r"\s+as of\s+(?P<time>\d{1,2}:\d{2}\s*(?:AM|PM))\s+ET,\s*"
        r"(?P<date>\d{4}/\d{2}/\d{2})$"
    ),
    "src_symbol": "Symbol",
    "src_qty": "Qty (Quantity)",
    "src_price": "Price",
    "src_mkt_val": "Mkt Val (Market Value)",
    "src_cost_basis": "Cost Basis",
    "excluded_symbols": [],
    "cash_label": "Cash & Cash Investments",
    "worthless_price_token": "N/A",
    "desc_col": "Description",
    "asset_type_col": "Asset Type",
    "bond_substrings": ["US TREASURIES "],
    "bond_asset_type": "Fixed Income",
    "bond_price_divisor": Decimal("100"),
    "bond_case_insensitive": False,
    "missing_tokens": ["--", "N/A"],
}


def get_config() -> dict[str, Any]:
    """Return a non-mutating copy of the Schwab provider configuration dictionary."""
    return deepcopy(_SCHWAB_CONFIG)


def _strip_optional_quotes(text: str) -> str:
    """Strip a single matching pair of surrounding single or double quotes if present."""
    stripped = text.strip()
    if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in {'"', "'"}:
        return stripped[1:-1].strip()
    return stripped


def _normalize_ws(text: str) -> str:
    """Collapse internal runs of whitespace into single spaces and trim edges."""
    return re.sub(r"\s+", " ", text).strip()


def _parse_and_validate_date(raw_date: str, fmt: str, label: str, fname: str) -> str:
    """Validate calendar date string against ``fmt`` and return ISO ``YYYY-MM-DD``."""
    candidate = raw_date.strip()
    try:
        dt = datetime.strptime(candidate, fmt)
    except ValueError as exc:
        raise FileValidationError(
            f"{fname}: Invalid {label} {candidate!r} (expected {fmt})."
        ) from exc
    return dt.strftime("%Y-%m-%d")


def _parse_and_validate_time(raw_time: str, fmt: str, label: str, fname: str) -> str:
    """Validate time string against ``fmt`` and return normalized time string."""
    candidate = _normalize_ws(raw_time).upper()
    try:
        dt = datetime.strptime(candidate, fmt)
    except ValueError as exc:
        raise FileValidationError(
            f"{fname}: Invalid {label} {raw_time!r} (expected {fmt})."
        ) from exc
    if fmt == "%H%M%S":
        return dt.strftime("%H:%M:%S")
    return _normalize_ws(dt.strftime(fmt))


def parse_filename(path: Path, cfg: dict[str, Any], logger: logging.Logger) -> FnameInfo:
    """Parse and validate a Schwab positions filename into ``FnameInfo``."""
    file_path = Path(path)
    fname = file_path.name
    pattern_str = str(cfg.get("fname_pattern", _SCHWAB_CONFIG["fname_pattern"]))
    match = re.match(pattern_str, fname)
    if not match:
        raise FileValidationError(
            f"{fname}: Filename does not match expected Schwab pattern."
        )

    acct_name = match.group("acct_name").strip()
    if not acct_name:
        raise FileValidationError(f"{fname}: Account name in filename cannot be blank.")

    stmt_date = _parse_and_validate_date(
        match.group("date"), "%Y-%m-%d", "filename statement date", fname
    )
    stmt_time = _parse_and_validate_time(
        match.group("time"), "%H%M%S", "filename statement time", fname
    )

    logger.debug(
        "Parsed Schwab filename %s -> acct=%r, date=%s, time=%s",
        fname,
        acct_name,
        stmt_date,
        stmt_time,
    )
    return FnameInfo(
        path=file_path,
        acct_name=acct_name,
        stmt_date=stmt_date,
        stmt_time=stmt_time,
    )


def _parse_header_line(raw_line: str, cfg: dict[str, Any], fname: str) -> HeaderInfo:
    """Parse the first physical header line as raw text and return ``HeaderInfo``."""
    cleaned_line = _normalize_ws(_strip_optional_quotes(raw_line))
    if not cleaned_line:
        raise FileValidationError(f"{fname}: Statement header line is empty.")

    header_pattern = str(cfg.get("header_pattern", _SCHWAB_CONFIG["header_pattern"]))
    match = re.match(header_pattern, cleaned_line)
    if not match:
        raise FileValidationError(
            f"{fname}: Statement header does not match expected format: {cleaned_line!r}"
        )

    acct_name = match.group("acct_name").strip()
    if not acct_name:
        raise FileValidationError(f"{fname}: Account name in statement header cannot be blank.")

    last3 = match.group("last3").strip()
    stmt_time = _parse_and_validate_time(
        match.group("time"), "%I:%M %p", "statement header time", fname
    )
    stmt_date = _parse_and_validate_date(
        match.group("date"), "%Y/%m/%d", "statement header date", fname
    )

    return HeaderInfo(
        acct_name=acct_name,
        last3=last3,
        stmt_date=stmt_date,
        stmt_time=stmt_time,
    )


def _read_raw_lines(path: Path, fname: str) -> list[str]:
    """Read file using UTF-8 with BOM support and return non-empty physical lines."""
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FileValidationError(f"{fname}: File is not valid UTF-8: {exc}") from exc
    except OSError as exc:
        raise FileValidationError(f"{fname}: Unable to read file: {exc}") from exc

    if not raw_text or not raw_text.strip():
        raise FileValidationError(f"{fname}: Input file is empty or whitespace-only.")

    lines = raw_text.splitlines()
    if not lines:
        raise FileValidationError(f"{fname}: Input file contains no lines.")
    return lines


def _parse_csv_records(csv_lines: list[str], fname: str) -> list[list[str]]:
    """Parse CSV records from lines following the raw statement header line."""
    try:
        reader = csv.reader(csv_lines)
        records = [list(row) for row in reader]
    except csv.Error as exc:
        raise FileValidationError(f"{fname}: Malformed CSV structure: {exc}") from exc

    # Expect at least: 2 leading records + 1 column header + 1 data row + 1 trailing footer = 5.
    if len(records) < 5:
        raise FileValidationError(
            f"{fname}: Insufficient CSV records ({len(records)}) for Schwab statement layout."
        )

    trimmed = records[2:-1]
    if len(trimmed) < 2:
        raise FileValidationError(
            f"{fname}: No position rows found after trimming header and footer records."
        )

    return trimmed


def _resolve_columns(
    header_row: list[str],
    data_rows: list[list[str]],
    cfg: dict[str, Any],
    fname: str,
    logger: logging.Logger,
) -> tuple[list[str], set[int], dict[str, int], list[str]]:
    """Validate source columns, detect blank filler columns, and build output column list."""
    raw_headers = [cell.strip() for cell in header_row]
    missing_tokens: list[str] = list(cfg.get("missing_tokens", ["", "--", "N/A"]))

    ignored_indices: set[int] = set()
    for col_idx, col_name in enumerate(raw_headers):
        if col_name == "":
            has_data = False
            for r_idx, row in enumerate(data_rows, start=1):
                val = row[col_idx] if col_idx < len(row) else ""
                if not is_missing_token(val, extra_missing=missing_tokens):
                    has_data = True
                    logger.debug(
                        "%s: Blank header at column %d contains non-missing value %r in row %d.",
                        fname,
                        col_idx + 1,
                        val,
                        r_idx,
                    )
                    break
            if has_data:
                raise FileValidationError(
                    f"{fname}: Unnamed/blank column at position {col_idx + 1} contains data."
                )
            ignored_indices.add(col_idx)
            logger.debug(
                "%s: Ignored empty filler column at position %d.",
                fname,
                col_idx + 1,
            )

    active_col_map: dict[str, int] = {}
    active_source_names: list[str] = []
    for col_idx, col_name in enumerate(raw_headers):
        if col_idx in ignored_indices:
            continue
        if not col_name:
            raise FileValidationError(
                f"{fname}: Unexpected empty column name at position {col_idx + 1}."
            )
        if col_name in active_col_map:
            raise FileValidationError(
                f"{fname}: Duplicate source column name {col_name!r}."
            )
        active_col_map[col_name] = col_idx
        active_source_names.append(col_name)

    required_src_cols = [
        str(cfg["src_symbol"]),
        str(cfg["src_qty"]),
        str(cfg["src_price"]),
        str(cfg["src_mkt_val"]),
        str(cfg["src_cost_basis"]),
        str(cfg["desc_col"]),
        str(cfg["asset_type_col"]),
    ]
    missing_req = [col for col in required_src_cols if col not in active_col_map]
    if missing_req:
        raise FileValidationError(
            f"{fname}: Missing required source column(s): {missing_req}."
        )

    src_qty_col = str(cfg["src_qty"])
    output_cols: list[str] = list(LEADING_OUT_COLS)
    leading_set = set(LEADING_OUT_COLS)

    for src_col in active_source_names:
        mapped_name = COL_QTY if src_col == src_qty_col else src_col
        if mapped_name in leading_set:
            # Date, Symbol, Quantity, and Avg Cost are placed in the first four columns.
            continue
        if mapped_name in output_cols:
            raise FileValidationError(
                f"{fname}: Duplicate output column {mapped_name!r} detected in schema."
            )
        output_cols.append(mapped_name)

    if len(set(output_cols)) != len(output_cols):
        raise FileValidationError(
            f"{fname}: Output schema contains duplicate column names: {output_cols}."
        )

    return raw_headers, ignored_indices, active_col_map, output_cols


def _is_qualifying_bond(
    description: str,
    asset_type: str,
    cfg: dict[str, Any],
) -> bool:
    """Return True only when a row matches configured Bond description substrings and asset type."""
    target_asset_type = str(cfg.get("bond_asset_type", "Fixed Income"))
    if asset_type.strip() != target_asset_type:
        return False

    substrings: list[str] = list(cfg.get("bond_substrings", []))
    if not substrings:
        return False

    case_insensitive = bool(cfg.get("bond_case_insensitive", False))
    haystack = description.lower() if case_insensitive else description

    for sub in substrings:
        needle = sub.lower() if case_insensitive else sub
        if needle and needle in haystack:
            return True

    return False


def _normalize_bond_price(
    raw_price: str,
    divisor: Decimal,
    missing_tokens: list[str],
    fname: str,
    symbol: str,
    row_num: int,
    logger: logging.Logger,
) -> tuple[str, str | None]:
    """Divide Schwab bond price by divisor (e.g. 100) using Decimal without losing precision.

    Returns ``(formatted_price_or_raw_fallback, formatted_price_or_None)``.
    """
    price_dec = parse_decimal(raw_price, extra_missing=missing_tokens)
    if price_dec is None or divisor.is_zero() or not divisor.is_finite():
        logger.warning(
            "%s row %d [%s]: Invalid or missing Bond Price %r; preserving raw Price.",
            fname,
            row_num,
            symbol,
            raw_price,
        )
        return raw_price, None

    try:
        normalized_dec = price_dec / divisor
        if not normalized_dec.is_finite():
            raise InvalidOperation("Non-finite normalized bond price")
        formatted = format_decimal(normalized_dec)
        if not formatted:
            raise InvalidOperation("Empty formatted normalized bond price")
        return formatted, formatted
    except (InvalidOperation, ArithmeticError, ZeroDivisionError) as exc:
        logger.warning(
            "%s row %d [%s]: Failed to normalize Bond Price %r (%s); preserving raw Price.",
            fname,
            row_num,
            symbol,
            raw_price,
            exc,
        )
        return raw_price, None


def process_statement(
    finfo: FnameInfo,
    cfg: dict[str, Any],
    logger: logging.Logger,
) -> ProcessedStatement:
    """Parse, validate, and transform a Schwab statement CSV into a ``ProcessedStatement``."""
    fname = finfo.path.name
    lines = _read_raw_lines(finfo.path, fname)

    header = _parse_header_line(lines[0], cfg, fname)
    if header.acct_name != finfo.acct_name:
        raise FileValidationError(
            f"{fname}: Account mismatch between filename ({finfo.acct_name!r}) "
            f"and statement header ({header.acct_name!r})."
        )
    if header.stmt_date != finfo.stmt_date:
        raise FileValidationError(
            f"{fname}: Statement date mismatch between filename ({finfo.stmt_date}) "
            f"and statement header ({header.stmt_date})."
        )

    trimmed_records = _parse_csv_records(lines[1:], fname)
    header_row = trimmed_records[0]
    data_rows = trimmed_records[1:]

    raw_headers, ignored_indices, col_map, output_cols = _resolve_columns(
        header_row=header_row,
        data_rows=data_rows,
        cfg=cfg,
        fname=fname,
        logger=logger,
    )

    src_symbol_col = str(cfg["src_symbol"])
    src_qty_col = str(cfg["src_qty"])
    src_price_col = str(cfg["src_price"])
    src_mkt_val_col = str(cfg["src_mkt_val"])
    src_cost_basis_col = str(cfg["src_cost_basis"])
    desc_col = str(cfg["desc_col"])
    asset_type_col = str(cfg["asset_type_col"])

    excluded_set: set[str] = {
        str(sym).strip() for sym in cfg.get("excluded_symbols", []) if str(sym).strip()
    }
    cash_label = str(cfg["cash_label"]).strip()
    worthless_price_token = str(cfg["worthless_price_token"]).strip()
    bond_divisor = Decimal(str(cfg.get("bond_price_divisor", Decimal("100"))))
    missing_tokens: list[str] = list(cfg.get("missing_tokens", ["", "--", "N/A"]))

    sym_idx = col_map[src_symbol_col]
    qty_idx = col_map[src_qty_col]
    price_idx = col_map[src_price_col]
    mkt_val_idx = col_map[src_mkt_val_col]
    cost_basis_idx = col_map[src_cost_basis_col]
    desc_idx = col_map[desc_col]
    asset_type_idx = col_map[asset_type_col]

    header_width = len(raw_headers)
    transformed_rows: list[dict[str, str]] = []

    for row_num, row in enumerate(data_rows, start=1):
        # 1. Detect unexpected extra non-empty fields beyond the header width.
        if len(row) > header_width:
            extra_cells = row[header_width:]
            if any(str(cell).strip() != "" for cell in extra_cells):
                raise FileValidationError(
                    f"{fname}: Row {row_num} has unexpected extra non-empty fields: {extra_cells!r}."
                )

        def get_raw(col_index: int) -> str:
            if col_index in ignored_indices or col_index >= len(row):
                return ""
            return str(row[col_index]).strip()

        # 2 & 3. Read trimmed Symbol; warn and skip if missing.
        raw_symbol = get_raw(sym_idx)
        if not raw_symbol or is_missing_token(raw_symbol, extra_missing=missing_tokens):
            logger.warning("%s row %d: Missing Symbol; skipping row.", fname, row_num)
            continue

        # 4. Excluded symbols filter (exact match after trimming).
        if raw_symbol in excluded_set:
            logger.debug(
                "%s row %d [%s]: Excluded by configured symbol filter.",
                fname,
                row_num,
                raw_symbol,
            )
            continue

        # 5. Worthless equities filter.
        raw_price = get_raw(price_idx)
        # Schwab uses "N/A" to mark worthless equities.
        # We exclude these positions from the Wealthfolio import.
        if raw_price == worthless_price_token:
            logger.debug(
                "%s row %d [%s]: Excluded worthless equity (Price=%r).",
                fname,
                row_num,
                raw_symbol,
                raw_price,
            )
            continue

        # 6. Build base output record by copying non-ignored source columns.
        out_row: dict[str, str] = {col: "" for col in output_cols}
        for src_col, c_idx in col_map.items():
            out_col = COL_QTY if src_col == src_qty_col else src_col
            if out_col in out_row:
                out_row[out_col] = get_raw(c_idx)

        # 7. Set Date and normalized Symbol.
        out_row[COL_DATE] = finfo.stmt_date
        out_row[COL_SYMBOL] = raw_symbol

        raw_qty = get_raw(qty_idx)
        raw_cost_basis = get_raw(cost_basis_idx)
        raw_mkt_val = get_raw(mkt_val_idx)
        raw_desc = get_raw(desc_idx)
        raw_asset_type = get_raw(asset_type_idx)

        # 8. Cash position handling.
        if raw_symbol == cash_label:
            out_row[COL_SYMBOL] = CASH_SYMBOL
            out_row[COL_PRICE] = "1"
            if src_mkt_val_col in out_row:
                out_row[src_mkt_val_col] = ""
            out_row[COL_AVG_COST] = ""

            mkt_val_dec = parse_decimal(raw_mkt_val, extra_missing=missing_tokens)
            if mkt_val_dec is not None:
                out_row[COL_QTY] = format_decimal(mkt_val_dec)
            else:
                out_row[COL_QTY] = ""
                logger.warning(
                    "%s row %d [%s]: Missing or invalid %s (%r) for cash position; leaving %s blank.",
                    fname,
                    row_num,
                    CASH_SYMBOL,
                    src_mkt_val_col,
                    raw_mkt_val,
                    COL_QTY,
                )

            logger.debug(
                "%s row %d [%s -> %s]: Cash normalized qty=%r, price=1, avg_cost=''.",
                fname,
                row_num,
                raw_symbol,
                CASH_SYMBOL,
                out_row[COL_QTY],
            )
            transformed_rows.append(out_row)
            continue

        # Parse quantity for non-cash rows.
        qty_dec = parse_decimal(raw_qty, extra_missing=missing_tokens)
        if qty_dec is not None:
            qty_formatted = format_decimal(qty_dec)
            out_row[COL_QTY] = qty_formatted
            qty_for_avg: Any = qty_formatted
        else:
            out_row[COL_QTY] = ""
            qty_for_avg = raw_qty
            logger.warning(
                "%s row %d [%s]: Missing or invalid %s (%r); leaving %s blank.",
                fname,
                row_num,
                raw_symbol,
                src_qty_col,
                raw_qty,
                COL_QTY,
            )

        # 9. Bond identification and normalization.
        if _is_qualifying_bond(raw_desc, raw_asset_type, cfg):
            norm_price_str, normalized_dec_str = _normalize_bond_price(
                raw_price=raw_price,
                divisor=bond_divisor,
                missing_tokens=missing_tokens,
                fname=fname,
                symbol=raw_symbol,
                row_num=row_num,
                logger=logger,
            )
            out_row[COL_PRICE] = norm_price_str
            out_row[COL_AVG_COST] = calc_avg_cost(
                cost_basis=raw_cost_basis,
                quantity=qty_for_avg,
                fname=fname,
                symbol=raw_symbol,
                row_num=row_num,
                logger=logger,
            )
            logger.debug(
                "%s row %d [%s]: Bond normalized | orig_qty=%r, qty_out=%r, "
                "orig_price=%r, norm_price=%r, cost_basis=%r, avg_cost=%r",
                fname,
                row_num,
                raw_symbol,
                raw_qty,
                out_row[COL_QTY],
                raw_price,
                normalized_dec_str if normalized_dec_str is not None else out_row[COL_PRICE],
                raw_cost_basis,
                out_row[COL_AVG_COST],
            )
            transformed_rows.append(out_row)
            continue

        # 10. All other non-Bond, non-cash positions.
        out_row[COL_PRICE] = raw_price
        out_row[COL_AVG_COST] = calc_avg_cost(
            cost_basis=raw_cost_basis,
            quantity=qty_for_avg,
            fname=fname,
            symbol=raw_symbol,
            row_num=row_num,
            logger=logger,
        )
        transformed_rows.append(out_row)

    return ProcessedStatement(
        header=header,
        columns=output_cols,
        rows=transformed_rows,
    )