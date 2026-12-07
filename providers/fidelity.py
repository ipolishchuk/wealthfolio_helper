"""Fidelity Investments positions statement provider for the positions preprocessor."""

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
    is_valid_cusip,
    parse_decimal,
)

PROVIDER_NAME = "Fidelity"

_FIDELITY_CONFIG: dict[str, Any] = {
    "fname_pattern": (
        r"^Portfolio_Positions_(?P<mon>[A-Za-z]{3})-(?P<day>\d{2})-(?P<year>\d{4})\.csv$"
    ),
    "footer_pattern": (
        r"^Date downloaded\s+(?P<date>[A-Za-z]{3}-\d{2}-\d{4})\s+"
        r"(?P<time>\d{1,2}:\d{2}\s*(?:a\.?m\.?|p\.?m\.?|AM|PM))\s*(?:ET|EST|EDT)$"
    ),
    "src_acct_num": "Account number",
    "src_acct_name": "Account name",
    "src_symbol": "Symbol",
    "src_desc": "Description",
    "src_qty": "Quantity",
    "src_price": "Last price",
    "src_mkt_val": "Current value",
    "src_cost_basis": "Cost basis total",
    "src_avg_cost": "Average cost basis",
    "src_type": "Type",
    "excluded_symbols": [],
    "cash_descriptions": [
        "HELD IN MONEY MARKET",
        "FDIC-INSURED DEPOSIT SWEEP",
    ],
    "sweep_symbol_prefix": "CORE",
    "bond_substrings": ["UNITED STATES TREAS "],
    "bond_price_divisor": Decimal("100"),
    "bond_case_insensitive": False,
    "missing_tokens": ["--", "N/A", "n/a"],
}


def get_config() -> dict[str, Any]:
    """Return a non-mutating copy of the Fidelity provider configuration dictionary."""
    return deepcopy(_FIDELITY_CONFIG)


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


def _parse_and_validate_footer_time(raw_time: str, fname: str) -> str:
    """Normalize ``a.m.``/``p.m.`` variants and validate time string."""
    normalized = _normalize_ws(raw_time)
    match = re.match(
        r"^(\d{1,2}:\d{2})\s*([ap])\.?m\.?$",
        normalized,
        flags=re.IGNORECASE,
    )
    if not match:
        raise FileValidationError(
            f"{fname}: Invalid footer statement time {raw_time!r}."
        )
    time_part = match.group(1)
    meridiem = f"{match.group(2).upper()}M"
    try:
        dt = datetime.strptime(f"{time_part} {meridiem}", "%I:%M %p")
    except ValueError as exc:
        raise FileValidationError(
            f"{fname}: Invalid footer statement time {raw_time!r}."
        ) from exc
    return dt.strftime("%I:%M %p")


def parse_filename(path: Path, cfg: dict[str, Any], logger: logging.Logger) -> FnameInfo:
    """Parse and validate a Fidelity positions filename into ``FnameInfo``."""
    file_path = Path(path)
    fname = file_path.name
    pattern_str = str(cfg.get("fname_pattern", _FIDELITY_CONFIG["fname_pattern"]))
    match = re.match(pattern_str, fname)
    if not match:
        raise FileValidationError(
            f"{fname}: Filename does not match expected Fidelity pattern."
        )

    raw_date = f"{match.group('mon')}-{match.group('day')}-{match.group('year')}"
    stmt_date = _parse_and_validate_date(
        raw_date, "%b-%d-%Y", "filename statement date", fname
    )

    logger.debug(
        "Parsed Fidelity filename %s -> acct='ALL', date=%s, time='00:00:00'",
        fname,
        stmt_date,
    )
    return FnameInfo(
        path=file_path,
        acct_name="ALL",
        stmt_date=stmt_date,
        stmt_time="00:00:00",
    )


def _read_raw_lines(path: Path, fname: str) -> list[str]:
    """Read file using UTF-8 with BOM support and return physical lines."""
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


def _extract_footer_candidate(row: list[str]) -> str | None:
    """Return normalized text if a CSV row is a single-cell footer candidate."""
    non_empty = [cell.strip() for cell in row if cell.strip()]
    if len(non_empty) != 1:
        return None
    return _normalize_ws(_strip_optional_quotes(non_empty[0]))


def _parse_footer_timestamp(
    records: list[list[str]],
    cfg: dict[str, Any],
    fname: str,
) -> tuple[str, str]:
    """Locate and validate the trailing ``Date downloaded ...`` footer line."""
    footer_pattern = str(cfg.get("footer_pattern", _FIDELITY_CONFIG["footer_pattern"]))

    for row in reversed(records):
        candidate = _extract_footer_candidate(row)
        if not candidate:
            continue
        match = re.match(footer_pattern, candidate)
        if match:
            stmt_date = _parse_and_validate_date(
                match.group("date"), "%b-%d-%Y", "footer statement date", fname
            )
            stmt_time = _parse_and_validate_footer_time(match.group("time"), fname)
            return stmt_date, stmt_time

    raise FileValidationError(
        f"{fname}: Missing or unparseable 'Date downloaded' footer timestamp."
    )


def _is_blank_row(row: list[str]) -> bool:
    """Return True if all cells in ``row`` are empty or whitespace."""
    return all(not str(cell).strip() for cell in row)


def _is_trailing_non_position_row(row: list[str], footer_pattern: str) -> bool:
    """Return True if ``row`` is blank, a footer timestamp, or a single-cell disclaimer."""
    if _is_blank_row(row):
        return True
    non_empty = [str(cell).strip() for cell in row if str(cell).strip()]
    if len(non_empty) == 1:
        candidate = _normalize_ws(_strip_optional_quotes(non_empty[0]))
        if re.match(footer_pattern, candidate):
            return True
        return True
    return False


def _parse_csv_records(
    lines: list[str],
    cfg: dict[str, Any],
    fname: str,
) -> tuple[list[str], list[list[str]], str, str]:
    """Parse CSV records, extract footer timestamp, and separate header and position rows."""
    try:
        reader = csv.reader(lines)
        records = [list(row) for row in reader]
    except csv.Error as exc:
        raise FileValidationError(f"{fname}: Malformed CSV structure: {exc}") from exc

    if not records:
        raise FileValidationError(f"{fname}: Input file contains no CSV records.")

    footer_date, footer_time = _parse_footer_timestamp(records, cfg, fname)
    footer_pattern = str(cfg.get("footer_pattern", _FIDELITY_CONFIG["footer_pattern"]))

    # Locate the first non-blank record as the header row.
    header_idx: int | None = None
    for idx, row in enumerate(records):
        if not _is_blank_row(row):
            header_idx = idx
            break

    if header_idx is None:
        raise FileValidationError(f"{fname}: Missing CSV header row.")

    header_row = records[header_idx]
    body_rows = records[header_idx + 1 :]

    # Strip trailing blank rows, disclaimers/footnotes, and the footer timestamp line.
    end_idx = len(body_rows)
    while end_idx > 0 and _is_trailing_non_position_row(body_rows[end_idx - 1], footer_pattern):
        end_idx -= 1

    data_rows = [row for row in body_rows[:end_idx] if not _is_blank_row(row)]
    if not data_rows:
        raise FileValidationError(
            f"{fname}: No position rows found after excluding header and trailing footer/disclaimers."
        )

    return header_row, data_rows, footer_date, footer_time


def _resolve_columns(
    header_row: list[str],
    data_rows: list[list[str]],
    cfg: dict[str, Any],
    fname: str,
    logger: logging.Logger,
) -> tuple[list[str], set[int], dict[str, int], list[str]]:
    """Validate source columns, detect blank filler columns, and build output column list."""
    raw_headers = [cell.strip() for cell in header_row]
    missing_tokens: list[str] = list(cfg.get("missing_tokens", ["", "--", "N/A", "n/a"]))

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
        str(cfg["src_acct_num"]),
        str(cfg["src_acct_name"]),
        str(cfg["src_symbol"]),
        str(cfg["src_desc"]),
        str(cfg["src_qty"]),
        str(cfg["src_price"]),
        str(cfg["src_mkt_val"]),
        str(cfg["src_cost_basis"]),
        str(cfg["src_avg_cost"]),
        str(cfg["src_type"]),
    ]
    missing_req = [col for col in required_src_cols if col not in active_col_map]
    if missing_req:
        raise FileValidationError(
            f"{fname}: Missing required source column(s): {missing_req}."
        )

    src_symbol_col = str(cfg["src_symbol"])
    src_qty_col = str(cfg["src_qty"])
    src_price_col = str(cfg["src_price"])
    src_avg_cost_col = str(cfg["src_avg_cost"])

    # Reject unexpected source layouts that already contain synthesized output column names.
    for forbidden in (COL_DATE, COL_AVG_COST):
        if forbidden in active_col_map:
            raise FileValidationError(
                f"{fname}: Source header unexpectedly contains output column {forbidden!r}."
            )
    if src_price_col != COL_PRICE and COL_PRICE in active_col_map:
        raise FileValidationError(
            f"{fname}: Duplicate output column {COL_PRICE!r} detected in schema."
        )

    output_cols: list[str] = list(LEADING_OUT_COLS)
    leading_set = set(LEADING_OUT_COLS)

    for src_col in active_source_names:
        if src_col in {src_symbol_col, src_qty_col, src_avg_cost_col}:
            # Symbol, Quantity, and Avg Cost are placed in the first four columns.
            continue
        mapped_name = COL_PRICE if src_col == src_price_col else src_col
        if mapped_name in leading_set or mapped_name in output_cols:
            raise FileValidationError(
                f"{fname}: Duplicate output column {mapped_name!r} detected in schema."
            )
        output_cols.append(mapped_name)

    if len(set(output_cols)) != len(output_cols):
        raise FileValidationError(
            f"{fname}: Output schema contains duplicate column names: {output_cols}."
        )

    return raw_headers, ignored_indices, active_col_map, output_cols


def _extract_last4(raw_acct_num: str, fname: str, row_num: int) -> str:
    """Extract the last four alphanumeric characters of ``Account number``."""
    alnum = re.sub(r"[^A-Za-z0-9]", "", raw_acct_num)
    if len(alnum) < 4:
        raise FileValidationError(
            f"{fname}: Row {row_num} has invalid Account number {raw_acct_num!r} "
            "(fewer than 4 alphanumeric characters)."
        )
    return alnum[-4:]


def _is_cash_position(
    raw_symbol: str,
    raw_desc: str,
    cfg: dict[str, Any],
) -> bool:
    """Return True when a Fidelity row represents money market or FDIC sweep cash."""
    desc_norm = raw_desc.strip().upper()
    sym_norm = raw_symbol.strip().upper()

    cash_descs = [str(d).strip().upper() for d in cfg.get("cash_descriptions", [])]
    sweep_prefix = str(cfg.get("sweep_symbol_prefix", "CORE")).strip().upper()

    if "HELD IN MONEY MARKET" in cash_descs and desc_norm == "HELD IN MONEY MARKET":
        return True

    if (
        "FDIC-INSURED DEPOSIT SWEEP" in cash_descs
        and desc_norm == "FDIC-INSURED DEPOSIT SWEEP"
        and bool(sweep_prefix)
        and sym_norm.startswith(sweep_prefix)
    ):
        return True

    return False


def _is_qualifying_bond(
    raw_symbol: str,
    raw_desc: str,
    cfg: dict[str, Any],
) -> bool:
    """Return True only when Symbol is a valid 9-char CUSIP and Description matches bond_substrings."""
    if not is_valid_cusip(raw_symbol):
        return False

    substrings: list[str] = list(cfg.get("bond_substrings", []))
    if not substrings:
        return False

    case_insensitive = bool(cfg.get("bond_case_insensitive", False))
    haystack = raw_desc.lower() if case_insensitive else raw_desc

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
    acct_label: str,
    symbol: str,
    row_num: int,
    logger: logging.Logger,
) -> tuple[str, str | None]:
    """Divide Fidelity bond price by divisor (e.g. 100) using Decimal without losing precision.

    Returns ``(formatted_price_or_raw_fallback, formatted_price_or_None)``.
    """
    price_dec = parse_decimal(raw_price, extra_missing=missing_tokens)
    if price_dec is None or divisor.is_zero() or not divisor.is_finite():
        logger.warning(
            "%s row %d (%s) [%s]: Invalid or missing Bond Price %r; preserving raw Price.",
            fname,
            row_num,
            acct_label,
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
            "%s row %d (%s) [%s]: Failed to normalize Bond Price %r (%s); preserving raw Price.",
            fname,
            row_num,
            acct_label,
            symbol,
            raw_price,
            exc,
        )
        return raw_price, None


def process_statements(
    finfo: FnameInfo,
    cfg: dict[str, Any],
    logger: logging.Logger,
) -> list[ProcessedStatement]:
    """Parse, validate, and transform an aggregated Fidelity CSV into per-account statements."""
    fname = finfo.path.name
    lines = _read_raw_lines(finfo.path, fname)

    header_row, data_rows, footer_date, footer_time = _parse_csv_records(lines, cfg, fname)

    if footer_date != finfo.stmt_date:
        raise FileValidationError(
            f"{fname}: Statement date mismatch between filename ({finfo.stmt_date}) "
            f"and footer ({footer_date})."
        )

    raw_headers, ignored_indices, col_map, output_cols = _resolve_columns(
        header_row=header_row,
        data_rows=data_rows,
        cfg=cfg,
        fname=fname,
        logger=logger,
    )

    src_acct_num_col = str(cfg["src_acct_num"])
    src_acct_name_col = str(cfg["src_acct_name"])
    src_symbol_col = str(cfg["src_symbol"])
    src_desc_col = str(cfg["src_desc"])
    src_qty_col = str(cfg["src_qty"])
    src_price_col = str(cfg["src_price"])
    src_mkt_val_col = str(cfg["src_mkt_val"])
    src_cost_basis_col = str(cfg["src_cost_basis"])
    src_avg_cost_col = str(cfg["src_avg_cost"])

    excluded_set: set[str] = {
        str(sym).strip() for sym in cfg.get("excluded_symbols", []) if str(sym).strip()
    }
    bond_divisor = Decimal(str(cfg.get("bond_price_divisor", Decimal("100"))))
    missing_tokens: list[str] = list(cfg.get("missing_tokens", ["", "--", "N/A", "n/a"]))

    acct_num_idx = col_map[src_acct_num_col]
    acct_name_idx = col_map[src_acct_name_col]
    sym_idx = col_map[src_symbol_col]
    desc_idx = col_map[src_desc_col]
    qty_idx = col_map[src_qty_col]
    price_idx = col_map[src_price_col]
    mkt_val_idx = col_map[src_mkt_val_col]
    cost_basis_idx = col_map[src_cost_basis_col]
    avg_cost_idx = col_map[src_avg_cost_col]

    header_width = len(raw_headers)
    grouped_rows: dict[tuple[str, str], list[dict[str, str]]] = {}

    for row_num, row in enumerate(data_rows, start=1):
        # 1. Detect unexpected extra non-empty fields beyond header width.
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

        # 2. Read and validate account metadata and Symbol.
        raw_acct_num = get_raw(acct_num_idx)
        raw_acct_name = get_raw(acct_name_idx)
        raw_symbol = get_raw(sym_idx)

        if not raw_acct_name:
            raise FileValidationError(
                f"{fname}: Row {row_num} is missing {src_acct_name_col!r}."
            )
        last4 = _extract_last4(raw_acct_num, fname, row_num)
        acct_label = f"{raw_acct_name} (...{last4})"

        # 3. Skip rows with missing Symbol after logging a warning.
        if not raw_symbol or is_missing_token(raw_symbol, extra_missing=missing_tokens):
            logger.warning(
                "%s row %d (%s): Missing Symbol; skipping row.",
                fname,
                row_num,
                acct_label,
            )
            continue

        # 4. Excluded symbols filter.
        if raw_symbol in excluded_set:
            logger.debug(
                "%s row %d (%s) [%s]: Excluded by configured symbol filter.",
                fname,
                row_num,
                acct_label,
                raw_symbol,
            )
            continue

        # 5. Build base output record by copying non-ignored source columns.
        out_row: dict[str, str] = {col: "" for col in output_cols}
        for src_col, c_idx in col_map.items():
            if src_col == src_avg_cost_col:
                continue
            out_col = COL_PRICE if src_col == src_price_col else src_col
            if out_col in out_row:
                out_row[out_col] = get_raw(c_idx)

        # 6. Set statement Date and normalized Symbol.
        out_row[COL_DATE] = footer_date
        out_row[COL_SYMBOL] = raw_symbol

        raw_desc = get_raw(desc_idx)
        raw_qty = get_raw(qty_idx)
        raw_price = get_raw(price_idx)
        raw_mkt_val = get_raw(mkt_val_idx)
        raw_cost_basis = get_raw(cost_basis_idx)
        raw_avg_cost = get_raw(avg_cost_idx)

        # 7. Handle cash rows (money market and FDIC-insured deposit sweep).
        if _is_cash_position(raw_symbol, raw_desc, cfg):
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
                    "%s row %d (%s) [%s]: Missing or invalid %s (%r) for cash position; leaving %s blank.",
                    fname,
                    row_num,
                    acct_label,
                    CASH_SYMBOL,
                    src_mkt_val_col,
                    raw_mkt_val,
                    COL_QTY,
                )

            logger.debug(
                "%s row %d (%s) [%s -> %s]: Cash normalized qty=%r, price=1, avg_cost=''.",
                fname,
                row_num,
                acct_label,
                raw_symbol,
                CASH_SYMBOL,
                out_row[COL_QTY],
            )
            grouped_rows.setdefault((raw_acct_name, last4), []).append(out_row)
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
                "%s row %d (%s) [%s]: Missing or invalid %s (%r); leaving %s blank.",
                fname,
                row_num,
                acct_label,
                raw_symbol,
                src_qty_col,
                raw_qty,
                COL_QTY,
            )

        # 8. Qualifying Bond identification and normalization.
        if _is_qualifying_bond(raw_symbol, raw_desc, cfg):
            norm_price_str, normalized_dec_str = _normalize_bond_price(
                raw_price=raw_price,
                divisor=bond_divisor,
                missing_tokens=missing_tokens,
                fname=fname,
                acct_label=acct_label,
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
                "%s row %d (%s) [%s]: Bond normalized | orig_qty=%r, qty_out=%r, "
                "orig_price=%r, norm_price=%r, cost_basis=%r, avg_cost=%r",
                fname,
                row_num,
                acct_label,
                raw_symbol,
                raw_qty,
                out_row[COL_QTY],
                raw_price,
                normalized_dec_str if normalized_dec_str is not None else out_row[COL_PRICE],
                raw_cost_basis,
                out_row[COL_AVG_COST],
            )
            grouped_rows.setdefault((raw_acct_name, last4), []).append(out_row)
            continue

        # 9. Non-bond, non-cash positions: copy/format Average cost basis directly.
        if is_missing_token(raw_avg_cost, extra_missing=missing_tokens):
            out_row[COL_AVG_COST] = ""
        else:
            avg_cost_dec = parse_decimal(raw_avg_cost, extra_missing=missing_tokens)
            if avg_cost_dec is not None:
                out_row[COL_AVG_COST] = format_decimal(avg_cost_dec)
            else:
                out_row[COL_AVG_COST] = ""
                logger.warning(
                    "%s row %d (%s) [%s]: Invalid %s (%r); leaving %s blank.",
                    fname,
                    row_num,
                    acct_label,
                    raw_symbol,
                    src_avg_cost_col,
                    raw_avg_cost,
                    COL_AVG_COST,
                )

        grouped_rows.setdefault((raw_acct_name, last4), []).append(out_row)

    if not grouped_rows:
        raise FileValidationError(
            f"{fname}: No valid account position rows remained after filtering."
        )

    statements: list[ProcessedStatement] = []
    for (acct_name, last4), rows in grouped_rows.items():
        header = HeaderInfo(
            acct_name=acct_name,
            last3=last4[-3:],
            stmt_date=footer_date,
            stmt_time=footer_time,
            acct_suffix=last4,
        )
        statements.append(
            ProcessedStatement(
                header=header,
                columns=list(output_cols),
                rows=rows,
            )
        )

    return statements
