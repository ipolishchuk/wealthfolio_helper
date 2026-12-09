This is Prompt 6 in the Modular Brokerage Positions Preprocessor package (`06_add_ibkr_provider.md`). Run it after Prompts 1–5 (and attach `core.py`, `providers/schwab.py`, `providers/fidelity.py`, `providers/__init__.py`, and `tests/test_integration.py` for interface and style reference). It implements the Interactive Brokers (IBKR) provider module, registers it, and adds unit and integration tests. All IBKR requirements are defined in this file; no external specification is required.

# Prompt 6 — Build the Interactive Brokers (IBKR) provider module, register it, and add unit & integration tests

You are an experienced Python developer and software architect. Implement the Interactive Brokers (`IBKR`) provider module for the modular brokerage positions CSV preprocessor so that it mirrors `providers/fidelity.py` and `providers/schwab.py` in style, structure, naming conventions, logging, and error handling, while accurately normalizing IBKR's multi-account, multi-section CSV exports for loading into Wealthfolio.

Create or update:

* `providers/ibkr.py` (new)

* `providers/__init__.py` (register `"IBKR"` -> `providers.ibkr`)

* `tests/test_ibkr.py` (new)

* `tests/test_integration.py` (add end-to-end IBKR integration test case(s) alongside existing Schwab and Fidelity tests)

Do **not** modify `core.py`, `providers/schwab.py`, or `providers/fidelity.py`.

This prompt is self-contained. It defines all IBKR processing, validation, and testing requirements.

## 1. Required provider interface

The module `providers/ibkr.py` must expose:

```
PROVIDER_NAME = "IBKR"

def get_config() -> dict[str, Any]:
    ...

def parse_filename(path: Path, cfg: dict[str, Any], logger: logging.Logger) -> FnameInfo:
    ...

def process_statements(
    finfo: FnameInfo,
    cfg: dict[str, Any],
    logger: logging.Logger,
) -> list[ProcessedStatement]:
    ...

```

Reuse shared constants, data structures, numeric helpers, and exceptions from `core.py`:

* Constants: `CASH_SYMBOL`, `COL_AVG_COST`, `COL_DATE`, `COL_PRICE`, `COL_QTY`, `COL_SYMBOL`, `LEADING_OUT_COLS`

* Data structures & errors: `FileValidationError`, `FnameInfo`, `HeaderInfo`, `ProcessedStatement`

* Helpers: `is_missing_token`, `parse_decimal`, `format_decimal`

Do not duplicate generic logic (atomic writing, output filename construction, generic output schema validation, logging setup, or decimal parsing/formatting). Treat `cfg` as strictly read-only and avoid global per-file state.

## 2. IBKR provider configuration

Keep all IBKR-specific defaults in a single module-level configuration dictionary `_IBKR_CONFIG` in `providers/ibkr.py`. `get_config()` must return `deepcopy(_IBKR_CONFIG)` so callers cannot mutate shared defaults.

Include these defaults:

```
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

```

Notes:

* `src_mark_price` (`"MarkPrice"`) is **optional** in Equity sections.

* `excluded_symbols` must default to an empty list `[]` and remain configurable.

* **Bonds are not implemented for IBKR**: do not add bond detection, do not divide prices by 100, and do not alter quantities for bond positions.

## 3. Filename parsing

`parse_filename(path, cfg, logger)` must:

* Match `path.name` against `cfg["fname_pattern"]` (default `r"^(?P<stem>.+)\.csv$"`).

* Reject filenames that do not match or whose captured `stem` is empty/whitespace-only by raising `FileValidationError` with a descriptive message.

* Return:

```
FnameInfo(
    path=Path(path),
    acct_name="ALL",
    stmt_date="",
    stmt_time="00:00:00",
)

```

* Log accepted filenames at `DEBUG` level (matching `providers/fidelity.py`).

Note: `core.discover_input_files` already skips `*_preprocessed.csv` files before calling `parse_filename`.

## 4. Input file reading & multi-section CSV layout

Read the input file as UTF-8 with BOM support (`utf-8-sig`):

* Convert `UnicodeDecodeError` and `OSError` into `FileValidationError`.

* Reject empty or whitespace-only files with `FileValidationError`.

* Parse CSV records via `csv.reader`; convert `csv.Error` into `FileValidationError`.

### Multi-account, multi-section block structure

An IBKR input CSV aggregates multiple accounts and contains repeated section blocks per account. Each section block starts with its own header row followed by zero or more data rows belonging to that section:

* **Cash section header** contains at least the required trimmed column names:

  * `ReportDate` (`src_report_date`)

  * `CurrencyPrimary` (`src_currency`)

  * `Cash` (`src_cash`)

  * `ClientAccountID` (`src_acct_id`)

  * `AccountAlias` (`src_acct_alias`)

* **Equity section header** contains at least the required trimmed column names:

  * `ReportDate` (`src_report_date`)

  * `Symbol` (`src_symbol`)

  * `Quantity` (`src_qty`)

  * `CostBasisPrice` (`src_cost_basis_price`)

  * `ClientAccountID` (`src_acct_id`)

  * `AccountAlias` (`src_acct_alias`)

  * Optional: `MarkPrice` (`src_mark_price`)

### Section detection & structural rules

* Ignore completely blank/whitespace-only lines before, between, or after section blocks.

* Detect section switches by matching **trimmed header names** (never hardcoded column indices or fixed column order).

* The first non-blank CSV record must be a recognized Cash or Equity header; otherwise raise `FileValidationError`.

* Whenever a non-blank row is encountered that represents a section header (or switches sections):

  * Identify whether it is a valid Cash header or a valid Equity header using trimmed column names.

  * Reject unrecognized or malformed section headers (e.g., a header row missing required Cash/Equity columns, or a section header that ambiguously mixes Cash and Equity required keys) with `FileValidationError`.

* Allow accounts to appear in any order or across interleaved blocks, and allow an account to have **Cash only**, **Equity only**, or **both Cash and Equity**, provided at least one valid position row survives in the input file.

### Per-section header & width validation

For each section block:

1. **Duplicate non-empty headers**: Reject duplicate non-empty trimmed column names within a section header with `FileValidationError`.

2. **Blank/unnamed header columns**: If a section header has one or more empty/whitespace-only column names, inspect that column index across all data rows in that section:

   * If every value in that column is blank, whitespace-only, or a configured missing token (`is_missing_token`), ignore it as an empty filler column and log a `DEBUG` message.

   * If any data row in that section has a non-missing value in that unnamed column, raise `FileValidationError`.

3. **Unexpected extra cells**: If any data row in a section has more fields than the section header width and any extra cell beyond the header width is non-empty after trimming, raise `FileValidationError`.

4. **Synthesized output column collisions**: Reject unexpected source headers that already contain synthesized output column names (`Date`, `Avg Cost`, or `Price` when `MarkPrice` is also present in the schema) with `FileValidationError`.

## 5. Account identity, dates, and output naming

For every position row (Cash or Equity):

1. **Account ID (`ClientAccountID`)**:

   * Trim whitespace.

   * Strip all non-alphanumeric characters (`re.sub(r"[^A-Za-z0-9]", "", raw_acct_id)`).

   * Require at least 3 remaining alphanumeric characters; otherwise raise `FileValidationError`.

   * Set `last3 = alnum[-3:]` and `acct_suffix = None`.

2. **Account name (`AccountAlias`)**:

   * Trim `AccountAlias`.

   * Use trimmed `AccountAlias` as `HeaderInfo.acct_name`; if blank, fall back to the trimmed `ClientAccountID`.

3. **Report date (`ReportDate`)**:

   * Validate every position row's `ReportDate` as a real calendar date strictly in `YYYYMMDD` format (8 digits, validated via `datetime.strptime(..., "%Y%m%d")`).

   * Normalize to ISO `YYYY-MM-DD`.

   * Require **all** position rows in the same input file to share the exact same normalized `ReportDate`. If multiple distinct dates appear within one file, raise `FileValidationError`.

4. **Per-account statement emission**:

   * Group surviving rows by account (preserving deterministic order of appearance) and emit one `ProcessedStatement` per account with:

   ```
   HeaderInfo(
       acct_name=acct_name,
       last3=last3,
       stmt_date=report_date_iso,
       stmt_time="00:00:00",
       acct_suffix=None,
   )
   
   ```

   * With `acct_suffix=None`, `core.build_output_path` automatically generates `<input_stem>_<acct_name>_<last3>_preprocessed.csv` (normalizing whitespace and path separators in `<acct_name>` to `_`).

   * If zero valid position rows survive across the entire file (e.g., all rows had missing/excluded symbols or sections had no data rows), raise `FileValidationError`.

## 6. Output column schema

Construct a single consistent, deterministic output column list for the statements so every emitted row contains the exact same keys (as required by `core.validate_output_data`):

1. **First four columns** are strictly:
   `Date, Symbol, Quantity, Avg Cost` (`LEADING_OUT_COLS`).

2. **`Avg Cost` promotion**:

   * `CostBasisPrice` is promoted into `Avg Cost`. Do **not** emit a duplicate `CostBasisPrice` column.

3. **`Price` mapping**:

   * Map `MarkPrice` -> `Price` when `MarkPrice` is present in Equity headers.

   * Always include `Price` in the output columns (even when `MarkPrice` is absent from all Equity headers or when only Cash rows exist), so `core.validate_output_data` succeeds cleanly.

   * When `MarkPrice` is absent from the input, populate `Price` as `""` on Equity rows and `"1"` on `$CASH` rows.

4. **Remaining non-ignored columns**:

   * Retain all remaining non-ignored source columns across the file's sections in deterministic first-seen order without duplicates.

   * Specifically ensure:

     * `CurrencyPrimary` from Cash rows is included in the output schema; leave it blank (`""`) on Equity rows unless `CurrencyPrimary` is also present in the Equity section.

     * No duplicate column names exist in the output schema.

     * Every row dictionary has all output columns as keys, with `""` for columns not applicable to that row's section.

## 7. Row-level transformations

Process rows in deterministic order, including the account identifier and 1-based source line/row number in warnings:

### 7.1 Cash rows

1. Validate `CurrencyPrimary` (after trimming) matches `^[A-Z]{3}$`; otherwise raise `FileValidationError`.

2. Enforce at most **one** cash row per account per input file; if a second cash row is encountered for the same account, raise `FileValidationError`.

3. Transform fields:

   * `Date` = normalized `YYYY-MM-DD` from `ReportDate`

   * `Symbol` = `CASH_SYMBOL` (`"$CASH"`)

   * `Price` = `"1"`

   * `Avg Cost` = `""`

   * Clear `Cash` (`src_cash`) column in the output row to `""` so the cash amount is not duplicated.

   * Parse `Cash` via `parse_decimal(raw_cash, extra_missing=missing_tokens)`:

     * If valid, set `Quantity = format_decimal(cash_dec)`.

     * If missing or invalid, leave `Quantity = ""` and log a `WARNING` including filename, row number, account label, `$CASH`, and raw value.

   * Log the cash normalization at `DEBUG`.

### 7.2 Equity rows

1. **Missing `Symbol`**:

   * If `Symbol` is blank or matches a configured missing token (`is_missing_token`), log a `WARNING` (with filename, row number, and account label) and skip the row.

2. **Excluded symbols**:

   * If trimmed `Symbol` is in `cfg["excluded_symbols"]` (exact match after trimming), skip the row and log at `DEBUG`.

3. **`Date` and `Symbol`**:

   * Set `Date` = normalized `YYYY-MM-DD` from `ReportDate` and `Symbol` = trimmed symbol.

4. **`Quantity`**:

   * Parse and format via `parse_decimal` and `format_decimal`.

   * If missing or invalid, leave `Quantity = ""` and log a `WARNING` (filename, row number, account, symbol, raw value).

5. **`Avg Cost` (from `CostBasisPrice`)**:

   * Copy/format `CostBasisPrice` directly into `Avg Cost` — **never** divide by `Quantity` and never call `calc_avg_cost`.

   * If `CostBasisPrice` is a missing token (`is_missing_token`), set `Avg Cost = ""`.

   * If non-missing and valid numeric, set `Avg Cost = format_decimal(cost_basis_price_dec)`.

   * If non-missing and invalid, set `Avg Cost = ""` and log a `WARNING`.

6. **`Price` (from optional `MarkPrice`)**:

   * If `MarkPrice` is present in the Equity section:

     * If `MarkPrice` is a missing token (`is_missing_token`), set `Price = ""`.

     * Else parse via `parse_decimal`; if valid, set `Price = format_decimal(mark_price_dec)`; if non-missing and invalid, set `Price = ""` and log a `WARNING`.

   * If `MarkPrice` is not present in the Equity section, set `Price = ""`.

   * If `Price` is missing in the input, always leave it blank (`""`).

## 8. Validation summary

### File-level `FileValidationError` (no outputs written for the file)

* Unreadable file, invalid UTF-8, or empty/whitespace-only file

* Malformed CSV structure (`csv.Error`)

* Unrecognized section header or missing required columns in a Cash/Equity header

* Duplicate non-empty header names within a section

* Blank/unnamed header column containing non-missing data

* Unexpected extra non-empty cells beyond section header width

* Invalid `ClientAccountID` (fewer than 3 alphanumeric characters)

* Invalid `CurrencyPrimary` (does not match `^[A-Z]{3}$`)

* More than one cash row for the same account

* Invalid `ReportDate` (not a valid `YYYYMMDD` calendar date) or mixed `ReportDate` values within one file

* Duplicate/invalid output column schema

* Zero surviving position rows across the file

### Row-level warnings (retain row except missing/excluded `Symbol`)

* Missing `Symbol` -> warn and skip row

* Excluded `Symbol` -> log at `DEBUG` and skip row

* Missing/invalid `Cash` on a Cash row -> leave `Quantity = ""` and warn

* Missing/invalid `Quantity` on an Equity row -> leave `Quantity = ""` and warn

* Invalid (non-missing) `CostBasisPrice` on an Equity row -> leave `Avg Cost = ""` and warn

* Invalid (non-missing) `MarkPrice` on an Equity row -> leave `Price = ""` and warn

## 9. Provider registration (`providers/__init__.py`)

Update `providers/__init__.py` to import `ibkr` and register `ibkr.PROVIDER_NAME.lower(): ibkr` alongside `schwab` and `fidelity`. Keep `providers/__init__.py` strictly a thin registry with no parsing or transformation logic.

## 10. Unit & integration tests (`unittest`)

Use Python's standard-library `unittest` with temporary directories and generated CSV fixtures (no external files or services).

### 10.1 Unit tests (`tests/test_ibkr.py`)

Cover at minimum:

* **Config & immutability**: `get_config()` returns a deep copy; defaults match specification (`excluded_symbols == []`, `missing_tokens == ["--", "N/A", "n/a"]`, etc.).

* **Filename parsing**: valid `.csv` filenames return `FnameInfo(..., acct_name="ALL", stmt_date="", stmt_time="00:00:00")`; non-`.csv` or whitespace-only stems raise `FileValidationError`.

* **Multi-account interleaved Cash + Equity parsing**:

  * Interleaved Cash and Equity section blocks across multiple accounts, with blank lines between blocks and non-fixed column orders.

  * Cash-only account and Equity-only account handling.

  * `AccountAlias` used as `acct_name`, and fallback to trimmed `ClientAccountID` when `AccountAlias` is blank.

  * `ClientAccountID` non-alphanumeric stripping and `last3` extraction with `acct_suffix=None`.

* **Date normalization & consistency**: `YYYYMMDD` -> `YYYY-MM-DD`; invalid calendar dates (e.g., `20260230`) and mixed dates within one file raise `FileValidationError`.

* **Cash transformations**: `$CASH` symbol, `Quantity` formatted from `Cash`, `Price = "1"`, `Avg Cost = ""`, `Cash` cleared to `""`, `CurrencyPrimary` preserved on Cash rows and blank on Equity rows; invalid `CurrencyPrimary` and >1 cash row per account raise `FileValidationError`; missing/invalid `Cash` leaves `Quantity = ""` with warning.

* **Equity transformations**:

  * Direct `CostBasisPrice` -> `Avg Cost` (never divided by `Quantity`; no duplicate `CostBasisPrice` column).

  * `MarkPrice` present -> formatted into `Price`; `MarkPrice` absent -> `Price = ""` on equity rows; missing `MarkPrice` value -> `Price = ""`; non-missing invalid `MarkPrice` / `CostBasisPrice` / `Quantity` -> blank field + warning.

  * Bonds are not divided by 100 and quantities are not altered.

  * Missing `Symbol` skipped with warning; configured `excluded_symbols` skipped at `DEBUG`.

* **Structural `FileValidationError` cases**: empty/whitespace-only file, invalid UTF-8, malformed CSV, unrecognized section header, missing required columns, duplicate headers within a section, blank header with data (vs blank filler header with only missing tokens ignored), extra non-empty fields, `<3`-char `ClientAccountID`, zero surviving rows.

### 10.2 Integration tests (`tests/test_integration.py`)

Add end-to-end IBKR tests that:

* Create a realistic multi-account IBKR CSV fixture under `<tmp_dir>/IBKR/` (including interleaved Cash + Equity blocks, `AccountAlias` present and blank fallback, `MarkPrice` present and absent scenarios, `$`/comma-formatted numbers).

* Run `preprocess_positions_statements.main(["IBKR", str(tmp_dir)])` (and verify `--verbosity DEBUG`).

* Assert exit code `0`, verify output filenames `<input_stem>_<acct_name>_<last3>_preprocessed.csv`, validate exact leading columns `Date, Symbol, Quantity, Avg Cost`, `Price` presence/values, `$CASH` rows, `CurrencyPrimary` handling, and confirm no-overwrite behavior on a second run.

## 11. Quality checks & deliverables

Before reporting completion:

1. Run syntax/compile checks on all Python modules (`python3 -m py_compile core.py preprocess_positions_statements.py providers/__init__.py providers/schwab.py providers/fidelity.py providers/ibkr.py tests/*.py`).

2. Run the full test suite (`python3 -m unittest discover -s tests -v`).

Return:

* Complete contents of `providers/ibkr.py`, `providers/__init__.py`, `tests/test_ibkr.py`, and `tests/test_integration.py` (not diffs).

* A concise summary of key implementation decisions and how multi-section schema merging and `Price` handling work.

* Exact commands run and their actual test results.