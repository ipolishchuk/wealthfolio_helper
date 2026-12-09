"""Interactive Brokers (IBKR) positions statement provider for the positions preprocessor."""

from __future__ import annotations

import csv
import io
import logging
import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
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
    MAX_AVG_COST_PLACES,
    FileValidationError,
    FnameInfo,
    HeaderInfo,
    ProcessedStatement,
    format_decimal,
    is_missing_token,
    parse_decimal,
)

PROVIDER_NAME = "IBKR"

_IBKR_CONFIG: dict[str, Any] = {
    "fname_pattern": r"^(?P<stem>.+)\.csv$",
    "src_report_date": "ReportDate",
    "src_acct_id": "ClientAccountID",
    "src_acct_alias": "AccountAlias",
    "src_currency": "CurrencyPrimary",
    "src_cash": "Cash",
    "src_symbol": "Symbol",
    "src_qty": "Quantity",
    "src_cost_basis_price": "CostBasisPrice",
    "src_mark_price": "MarkPrice",
    "excluded_symbols": [],
    "missing_tokens": ["--", "N/A", "n/a"],
}

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_REPORT_DATE_RE = re.compile(r"^\d{8}$")
MAX_CASH_PLACES = Decimal("0.01")


@dataclass
class _SectionBlock:
    """Raw parsed IBKR CSV section (either ``cash`` or ``equity``)."""

    kind: str
    header_row: list[str]
    header_line_num: int
    data_rows: list[tuple[int, list[str]]]


@dataclass
class _ValidatedSection:
    """Validated section header metadata paired with its raw data rows."""

    kind: str
    raw_headers: list[str]
    ignored_indices: set[int]
    col_map: dict[str, int]
    active_source_names: list[str]
    data_rows: list[tuple[int, list[str]]]


def get_config() -> dict[str, Any]:
    """Return a non-mutating copy of the IBKR provider configuration dictionary."""
    return deepcopy(_IBKR_CONFIG)


def parse_filename(path: Path, cfg: dict[str, Any], logger: logging.Logger) -> FnameInfo:
    """Parse and validate an IBKR positions CSV filename into ``FnameInfo``."""
    file_path = Path(path)
    fname = file_path.name
    pattern_str = str(cfg.get("fname_pattern", _IBKR_CONFIG["fname_pattern"]))
    match = re.match(pattern_str, fname)
    if not match:
        raise FileValidationError(
            f"{fname}: Filename does not match expected IBKR pattern."
        )

    stem = match.group("stem") if "stem" in match.groupdict() else file_path.stem
    if not stem or not stem.strip():
        raise FileValidationError(
            f"{fname}: Filename stem must not be empty or whitespace-only."
        )

    logger.debug(
        "Parsed IBKR filename %s -> acct='ALL', date='', time='00:00:00'",
        fname,
    )
    return FnameInfo(
        path=file_path,
        acct_name="ALL",
        stmt_date="",
        stmt_time="00:00:00",
    )


def _read_raw_text(path: Path, fname: str) -> str:
    """Read input CSV using UTF-8 with BOM support and reject empty files."""
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FileValidationError(f"{fname}: File is not valid UTF-8: {exc}") from exc
    except OSError as exc:
        raise FileValidationError(f"{fname}: Unable to read file: {exc}") from exc

    if not raw_text or not raw_text.strip():
        raise FileValidationError(f"{fname}: Input file is empty or whitespace-only.")
    if "\x00" in raw_text:
        raise FileValidationError(
            f"{fname}: Malformed CSV structure: input contains NUL byte."
        )
    return raw_text


def _is_blank_row(row: list[str]) -> bool:
    """Return True if all cells in ``row`` are empty or whitespace."""
    return all(not str(cell).strip() for cell in row)


def _classify_header_row(
    row: list[str],
    cash_required: set[str],
    equity_required: set[str],
    header_indicator_keys: set[str],
    fname: str,
    line_num: int,
    *,
    must_be_header: bool,
) -> str | None:
    """Classify a CSV record as ``'cash'``, ``'equity'``, or ``None`` (data row).

    Raises ``FileValidationError`` if the row is an unrecognized, incomplete, or
    ambiguous section header.
    """
    trimmed = [str(cell).strip() for cell in row]
    header_set = {cell for cell in trimmed if cell}

    is_cash = cash_required.issubset(header_set)
    is_equity = equity_required.issubset(header_set)

    if is_cash and is_equity:
        raise FileValidationError(
            f"{fname}: Line {line_num} ambiguously matches both Cash and Equity section headers."
        )
    if is_cash:
        return "cash"
    if is_equity:
        return "equity"

    if must_be_header:
        raise FileValidationError(
            f"{fname}: Line {line_num} is not a recognized IBKR Cash or Equity section header."
        )

    if header_set & header_indicator_keys:
        raise FileValidationError(
            f"{fname}: Line {line_num} appears to be an unrecognized or incomplete section header."
        )

    return None


def _parse_section_blocks(
    raw_text: str,
    cfg: dict[str, Any],
    fname: str,
) -> list[_SectionBlock]:
    """Parse CSV text into ordered Cash and Equity section blocks."""
    src_report_date = str(cfg["src_report_date"])
    src_acct_id = str(cfg["src_acct_id"])
    src_acct_alias = str(cfg["src_acct_alias"])
    src_currency = str(cfg["src_currency"])
    src_cash = str(cfg["src_cash"])
    src_symbol = str(cfg["src_symbol"])
    src_qty = str(cfg["src_qty"])
    src_cost_basis_price = str(cfg["src_cost_basis_price"])

    cash_required = {
        src_report_date,
        src_currency,
        src_cash,
        src_acct_id,
        src_acct_alias,
    }
    equity_required = {
        src_report_date,
        src_symbol,
        src_qty,
        src_cost_basis_price,
        src_acct_id,
        src_acct_alias,
    }
    header_indicator_keys = {src_report_date, src_acct_id, src_acct_alias}

    blocks: list[_SectionBlock] = []
    current_block: _SectionBlock | None = None

    try:
        reader = csv.reader(io.StringIO(raw_text, newline=""))
        for row in reader:
            line_num = reader.line_num
            if _is_blank_row(row):
                continue

            kind = _classify_header_row(
                row=row,
                cash_required=cash_required,
                equity_required=equity_required,
                header_indicator_keys=header_indicator_keys,
                fname=fname,
                line_num=line_num,
                must_be_header=(current_block is None),
            )
            if kind is not None:
                current_block = _SectionBlock(
                    kind=kind,
                    header_row=list(row),
                    header_line_num=line_num,
                    data_rows=[],
                )
                blocks.append(current_block)
            else:
                assert current_block is not None
                current_block.data_rows.append((line_num, list(row)))
    except csv.Error as exc:
        raise FileValidationError(f"{fname}: Malformed CSV structure: {exc}") from exc

    if not blocks:
        raise FileValidationError(f"{fname}: Input file contains no CSV records.")

    return blocks


def _validate_section_block(
    block: _SectionBlock,
    cfg: dict[str, Any],
    missing_tokens: list[str],
    fname: str,
    logger: logging.Logger,
) -> _ValidatedSection:
    """Validate section width, blank filler columns, duplicate headers, and schema collisions."""
    raw_headers = [str(cell).strip() for cell in block.header_row]
    header_width = len(raw_headers)

    # 1. Check section width: unexpected extra non-empty cells raise FileValidationError.
    for line_num, row in block.data_rows:
        if len(row) > header_width:
            extra_cells = row[header_width:]
            if any(str(cell).strip() != "" for cell in extra_cells):
                raise FileValidationError(
                    f"{fname}: Row {line_num} has unexpected extra non-empty fields: {extra_cells!r}."
                )

    # 2. Blank header columns are ignored only if all values in that section are missing tokens.
    ignored_indices: set[int] = set()
    for col_idx, col_name in enumerate(raw_headers):
        if col_name == "":
            for line_num, row in block.data_rows:
                val = row[col_idx] if col_idx < len(row) else ""
                if not is_missing_token(val, extra_missing=missing_tokens):
                    raise FileValidationError(
                        f"{fname}: Unnamed/blank column at position {col_idx + 1} "
                        f"(section header line {block.header_line_num}) contains data {val!r} at row {line_num}."
                    )
            ignored_indices.add(col_idx)
            logger.debug(
                "%s: Ignored empty filler column at position %d in %s section (line %d).",
                fname,
                col_idx + 1,
                block.kind,
                block.header_line_num,
            )

    # 3. Reject duplicate non-empty headers within a section.
    col_map: dict[str, int] = {}
    active_source_names: list[str] = []
    for col_idx, col_name in enumerate(raw_headers):
        if col_idx in ignored_indices:
            continue
        if col_name in col_map:
            raise FileValidationError(
                f"{fname}: Duplicate source column name {col_name!r} "
                f"in {block.kind} section header (line {block.header_line_num})."
            )
        col_map[col_name] = col_idx
        active_source_names.append(col_name)

    # 4. Reject collisions with synthesized output columns.
    src_mark_price = str(cfg["src_mark_price"])
    for forbidden in (COL_DATE, COL_AVG_COST):
        if forbidden in col_map:
            raise FileValidationError(
                f"{fname}: Source header unexpectedly contains output column {forbidden!r} "
                f"(line {block.header_line_num})."
            )
    if src_mark_price != COL_PRICE and COL_PRICE in col_map:
        raise FileValidationError(
            f"{fname}: Duplicate output column {COL_PRICE!r} detected in source header "
            f"(line {block.header_line_num})."
        )

    return _ValidatedSection(
        kind=block.kind,
        raw_headers=raw_headers,
        ignored_indices=ignored_indices,
        col_map=col_map,
        active_source_names=active_source_names,
        data_rows=block.data_rows,
    )


def _build_output_columns(
    sections: list[_ValidatedSection],
    cfg: dict[str, Any],
    fname: str,
) -> list[str]:
    """Build deterministic unified output columns across all sections in the file."""
    src_symbol = str(cfg["src_symbol"])
    src_qty = str(cfg["src_qty"])
    src_cost_basis_price = str(cfg["src_cost_basis_price"])
    src_mark_price = str(cfg["src_mark_price"])

    promoted_src_cols = {src_symbol, src_qty, src_cost_basis_price}
    output_cols: list[str] = list(LEADING_OUT_COLS)
    seen_cols: set[str] = set(LEADING_OUT_COLS)

    for section in sections:
        for src_col in section.active_source_names:
            if src_col in promoted_src_cols:
                continue
            mapped_name = COL_PRICE if src_col == src_mark_price else src_col
            if mapped_name not in seen_cols:
                output_cols.append(mapped_name)
                seen_cols.add(mapped_name)

    if COL_PRICE not in seen_cols:
        output_cols.append(COL_PRICE)
        seen_cols.add(COL_PRICE)

    if len(set(output_cols)) != len(output_cols):
        raise FileValidationError(
            f"{fname}: Output schema contains duplicate column names: {output_cols}."
        )

    return output_cols


def _parse_report_date(raw_date: str, fname: str, line_num: int) -> str:
    """Validate ``ReportDate`` as a calendar date in ``YYYYMMDD`` and return ISO ``YYYY-MM-DD``."""
    candidate = raw_date.strip()
    if not _REPORT_DATE_RE.match(candidate):
        raise FileValidationError(
            f"{fname}: Row {line_num} has invalid ReportDate {candidate!r} (expected YYYYMMDD)."
        )
    try:
        dt = datetime.strptime(candidate, "%Y%m%d")
    except ValueError as exc:
        raise FileValidationError(
            f"{fname}: Row {line_num} has invalid calendar ReportDate {candidate!r}."
        ) from exc
    return dt.strftime("%Y-%m-%d")


def _extract_last3(raw_acct_id: str, fname: str, line_num: int) -> str:
    """Strip non-alphanumeric chars from ``ClientAccountID`` and return its last 3 characters."""
    alnum = re.sub(r"[^A-Za-z0-9]", "", raw_acct_id)
    if len(alnum) < 3:
        raise FileValidationError(
            f"{fname}: Row {line_num} has invalid ClientAccountID {raw_acct_id!r} "
            "(fewer than 3 alphanumeric characters)."
        )
    return alnum[-3:]


def process_statements(
    finfo: FnameInfo,
    cfg: dict[str, Any],
    logger: logging.Logger,
) -> list[ProcessedStatement]:
    """Parse, validate, and transform an aggregated IBKR CSV into per-account statements."""
    fname = finfo.path.name
    raw_text = _read_raw_text(finfo.path, fname)

    missing_tokens: list[str] = list(cfg.get("missing_tokens", ["", "--", "N/A", "n/a"]))
    excluded_set: set[str] = {
        str(sym).strip() for sym in cfg.get("excluded_symbols", []) if str(sym).strip()
    }

    blocks = _parse_section_blocks(raw_text, cfg, fname)
    sections = [
        _validate_section_block(block, cfg, missing_tokens, fname, logger)
        for block in blocks
    ]
    output_cols = _build_output_columns(sections, cfg, fname)

    src_report_date = str(cfg["src_report_date"])
    src_acct_id = str(cfg["src_acct_id"])
    src_acct_alias = str(cfg["src_acct_alias"])
    src_currency = str(cfg["src_currency"])
    src_cash = str(cfg["src_cash"])
    src_symbol = str(cfg["src_symbol"])
    src_qty = str(cfg["src_qty"])
    src_cost_basis_price = str(cfg["src_cost_basis_price"])
    src_mark_price = str(cfg["src_mark_price"])

    promoted_src_cols = {src_symbol, src_qty, src_cost_basis_price}

    file_report_date: str | None = None
    grouped_rows: dict[tuple[str, str], list[dict[str, str]]] = {}
    cash_seen_keys: set[tuple[str, str]] = set()
    cash_seen_acct_ids: set[str] = set()

    for section in sections:
        col_map = section.col_map
        ignored_indices = section.ignored_indices

        report_date_idx = col_map[src_report_date]
        acct_id_idx = col_map[src_acct_id]
        acct_alias_idx = col_map[src_acct_alias]

        for line_num, row in section.data_rows:
            def get_raw(col_index: int) -> str:
                if col_index in ignored_indices or col_index >= len(row):
                    return ""
                return str(row[col_index]).strip()

            # Validate ReportDate and enforce single report date across the file.
            raw_report_date = get_raw(report_date_idx)
            report_date_iso = _parse_report_date(raw_report_date, fname, line_num)
            if file_report_date is None:
                file_report_date = report_date_iso
            elif report_date_iso != file_report_date:
                raise FileValidationError(
                    f"{fname}: Mixed ReportDate values in input file "
                    f"({file_report_date} vs {report_date_iso} at row {line_num})."
                )

            # Extract account identity.
            raw_acct_id = get_raw(acct_id_idx)
            raw_acct_alias = get_raw(acct_alias_idx)
            last3 = _extract_last3(raw_acct_id, fname, line_num)
            acct_name = raw_acct_alias if raw_acct_alias else raw_acct_id
            acct_key = (acct_name, last3)
            acct_label = f"{acct_name} (...{last3})"

            if section.kind == "cash":
                currency_idx = col_map[src_currency]
                cash_idx = col_map[src_cash]

                raw_currency = get_raw(currency_idx)
                if not _CURRENCY_RE.match(raw_currency):
                    raise FileValidationError(
                        f"{fname}: Row {line_num} ({acct_label}) has invalid "
                        f"{src_currency} {raw_currency!r} (expected 3 uppercase letters)."
                    )

                if acct_key in cash_seen_keys or raw_acct_id in cash_seen_acct_ids:
                    raise FileValidationError(
                        f"{fname}: Multiple cash rows found for account {acct_label} (row {line_num})."
                    )
                cash_seen_keys.add(acct_key)
                cash_seen_acct_ids.add(raw_acct_id)

                out_row: dict[str, str] = {col: "" for col in output_cols}
                for src_col, c_idx in col_map.items():
                    if src_col in promoted_src_cols:
                        continue
                    out_col = COL_PRICE if src_col == src_mark_price else src_col
                    if out_col in out_row:
                        out_row[out_col] = get_raw(c_idx)

                out_row[COL_DATE] = report_date_iso
                out_row[COL_SYMBOL] = CASH_SYMBOL
                out_row[COL_PRICE] = "1"
                out_row[COL_AVG_COST] = ""
                if src_cash in out_row:
                    out_row[src_cash] = ""

                raw_cash = get_raw(cash_idx)
                cash_dec = parse_decimal(raw_cash, extra_missing=missing_tokens)
                if cash_dec is not None:
                    rounded_cash = cash_dec.quantize(
                        MAX_CASH_PLACES, rounding=ROUND_HALF_UP
                    )
                    out_row[COL_QTY] = format_decimal(rounded_cash)
                else:
                    out_row[COL_QTY] = ""
                    logger.warning(
                        "%s row %d (%s) [%s]: Missing or invalid %s (%r) for cash position; leaving %s blank.",
                        fname,
                        line_num,
                        acct_label,
                        CASH_SYMBOL,
                        src_cash,
                        raw_cash,
                        COL_QTY,
                    )

                logger.debug(
                    "%s row %d (%s) [%s]: Cash normalized qty=%r, price='1', avg_cost=''.",
                    fname,
                    line_num,
                    acct_label,
                    CASH_SYMBOL,
                    out_row[COL_QTY],
                )
                grouped_rows.setdefault(acct_key, []).append(out_row)
                continue

            # Equity section row.
            sym_idx = col_map[src_symbol]
            qty_idx = col_map[src_qty]
            cbp_idx = col_map[src_cost_basis_price]
            mark_price_idx = col_map.get(src_mark_price)

            raw_symbol = get_raw(sym_idx)
            if not raw_symbol or is_missing_token(raw_symbol, extra_missing=missing_tokens):
                logger.warning(
                    "%s row %d (%s): Missing Symbol; skipping row.",
                    fname,
                    line_num,
                    acct_label,
                )
                continue

            if raw_symbol in excluded_set:
                logger.debug(
                    "%s row %d (%s) [%s]: Excluded by configured symbol filter.",
                    fname,
                    line_num,
                    acct_label,
                    raw_symbol,
                )
                continue

            out_row = {col: "" for col in output_cols}
            for src_col, c_idx in col_map.items():
                if src_col in promoted_src_cols or src_col == src_mark_price:
                    continue
                if src_col in out_row:
                    out_row[src_col] = get_raw(c_idx)

            out_row[COL_DATE] = report_date_iso
            out_row[COL_SYMBOL] = raw_symbol

            raw_qty = get_raw(qty_idx)
            qty_dec = parse_decimal(raw_qty, extra_missing=missing_tokens)
            if qty_dec is not None:
                out_row[COL_QTY] = format_decimal(qty_dec)
            else:
                out_row[COL_QTY] = ""
                logger.warning(
                    "%s row %d (%s) [%s]: Missing or invalid %s (%r); leaving %s blank.",
                    fname,
                    line_num,
                    acct_label,
                    raw_symbol,
                    src_qty,
                    raw_qty,
                    COL_QTY,
                )

            raw_cbp = get_raw(cbp_idx)
            if is_missing_token(raw_cbp, extra_missing=missing_tokens):
                out_row[COL_AVG_COST] = ""
            else:
                cbp_dec = parse_decimal(raw_cbp, extra_missing=missing_tokens)
                if cbp_dec is not None:
                    rounded_cbp = cbp_dec.quantize(
                        MAX_AVG_COST_PLACES, rounding=ROUND_HALF_UP
                    )
                    out_row[COL_AVG_COST] = format_decimal(rounded_cbp)
                else:
                    out_row[COL_AVG_COST] = ""
                    logger.warning(
                        "%s row %d (%s) [%s]: Invalid %s (%r); leaving %s blank.",
                        fname,
                        line_num,
                        acct_label,
                        raw_symbol,
                        src_cost_basis_price,
                        raw_cbp,
                        COL_AVG_COST,
                    )

            if mark_price_idx is not None:
                raw_mark_price = get_raw(mark_price_idx)
                if is_missing_token(raw_mark_price, extra_missing=missing_tokens):
                    out_row[COL_PRICE] = ""
                else:
                    mp_dec = parse_decimal(raw_mark_price, extra_missing=missing_tokens)
                    if mp_dec is not None:
                        out_row[COL_PRICE] = format_decimal(mp_dec)
                    else:
                        out_row[COL_PRICE] = ""
                        logger.warning(
                            "%s row %d (%s) [%s]: Invalid %s (%r); leaving %s blank.",
                            fname,
                            line_num,
                            acct_label,
                            raw_symbol,
                            src_mark_price,
                            raw_mark_price,
                            COL_PRICE,
                        )
            else:
                out_row[COL_PRICE] = ""

            grouped_rows.setdefault(acct_key, []).append(out_row)

    if not grouped_rows or file_report_date is None:
        raise FileValidationError(
            f"{fname}: No valid account position rows remained after filtering."
        )

    statements: list[ProcessedStatement] = []
    for (acct_name, last3), rows in grouped_rows.items():
        header = HeaderInfo(
            acct_name=acct_name,
            last3=last3,
            stmt_date=file_report_date,
            stmt_time="00:00:00",
            acct_suffix=None,
        )
        statements.append(
            ProcessedStatement(
                header=header,
                columns=list(output_cols),
                rows=rows,
            )
        )

    return statements
