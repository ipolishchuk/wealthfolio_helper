This is Prompt 5 in the Modular Brokerage Positions Preprocessor package (`05_add_fidelity_provider.md`). Run it after Prompts 1–4 (and attach `core.py`, `providers/schwab.py`, `providers/__init__.py`, and `tests/test_integration.py` for interface and style reference). It implements the Fidelity provider module, registers it, and adds unit and integration tests. The Fidelity requirements are defined in this file; no original script or prompt is required.

# Prompt 5 — Build the Fidelity provider module, register it, and add unit & integration tests

You are an experienced Python developer and software architect. Implement the Fidelity provider module for the modular brokerage positions CSV preprocessor so that it mirrors `providers/schwab.py` in style, structure, conventions, and behavior wherever applicable, while accurately handling Fidelity's aggregated multi-account CSV exports.

Create or update:
- `providers/fidelity.py` (new)
- `providers/__init__.py` (one-line registration of `Fidelity` -> `providers.fidelity`)
- `tests/test_fidelity.py` (new)
- `tests/test_integration.py` (add end-to-end Fidelity integration test case(s) alongside existing Schwab tests)

Do not modify `core.py` or `providers/schwab.py` unless a genuine interface or multi-account aggregation limitation in `core.py` prevents Fidelity from producing one output file per account. If such a constraint exists in `core.py`, explain it clearly and propose the smallest narrowly scoped change or hook rather than silently altering unrelated behavior.

This prompt is self-contained. It defines all Fidelity processing and testing requirements. Do not rely on the original monolithic script or prompt.

## 1. Required provider interface

The module `providers/fidelity.py` must expose:

```python
PROVIDER_NAME = "Fidelity"

def get_config() -> dict:
    ...

def parse_filename(path: Path, cfg: dict, logger: logging.Logger) -> FnameInfo:
    ...

def process_statements(
    finfo: FnameInfo,
    cfg: dict,
    logger: logging.Logger,
) -> list[ProcessedStatement]:
    ...
```

Import shared data structures, constants, numeric helpers, and `FileValidationError` from `core.py`. Do not duplicate generic logic.

The provider module is responsible for all Fidelity-specific:
- Filename and footer statement-timestamp patterns.
- Source CSV column names and multi-account grouping.
- Header/footer and disclaimer layout.
- Empty filler-column handling.
- Cash identification (money market and FDIC-insured deposit sweep positions).
- Excluded-symbol filtering.
- Worthless-position / non-position filtering if applicable.
- Bond identification (using `core.is_valid_cusip` and configured Description substrings) and Bond price/average-cost normalization.
- Fidelity row transformations and column ordering.

## 2. Fidelity provider configuration

Keep all Fidelity-specific values in one provider configuration dictionary in `providers/fidelity.py`. `get_config()` returns a non-mutating copy (`deepcopy`) of that configuration. Do not mutate it during processing.

Include at least these settings:

```python
{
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
```

The `excluded_symbols` list must initially be empty. Keep it configurable.

Do not hardcode specific money market fund tickers (such as `FZFXX**` or `FDRXX**`) as a rigid allowlist, because Fidelity accounts may use varying money market funds. Use structural cash indicators (`Description` and sweep symbol conventions) from configuration instead.

## 3. Fidelity filename parsing

Fidelity input filenames follow:

`Portfolio_Positions_Mon-DD-YYYY.csv`

For example:

`Portfolio_Positions_Dec-03-2026.csv`

Where:
- `Mon` is the three-letter month abbreviation (for example, `Dec`).
- `DD` is the two-digit day of month.
- `YYYY` is the four-digit year.

Validate:
- The complete filename pattern.
- Calendar validity of the parsed date (`%b-%d-%Y` -> ISO `YYYY-MM-DD`).

Because a single Fidelity export aggregates multiple accounts into one file, set a sensible default/placeholder account identifier on `FnameInfo` (such as `"ALL"` or `"Fidelity"`) and a normalized statement time (such as `"00:00:00"`), while recording the parsed ISO `stmt_date`.

Return `core.FnameInfo` with:
- Original `Path`.
- Account identifier (`acct_name`).
- ISO statement date (`YYYY-MM-DD`).
- Statement timestamp.

Raise `FileValidationError` with a descriptive message for invalid filenames or invalid dates.

## 4. Fidelity statement date and timestamp parsing (footer)

Fidelity position exports place the download/statement timestamp on a trailing line near the end of the file rather than on the first line, such as:

`Date downloaded Dec-03-2026 3:37 a.m ET`

Extract:
- Statement date (normalized to ISO `YYYY-MM-DD`).
- Statement time (normalized cleanly, handling `a.m` / `p.m` / `a.m.` / `p.m.` / `AM` / `PM` and trailing timezone markers such as `ET`).

Important:
- Fidelity CSVs may contain blank lines, trailing footnote/disclaimer rows, or quoted strings before the `"Date downloaded ..."` line.
- Locate and parse the `"Date downloaded ..."` footer line reliably without assuming it is an unquoted single-column CSV row or that no blank/disclaimer lines exist above it.
- Handle optional enclosing quotes and normalize whitespace and `a.m`/`p.m` period variants before parsing date and time.
- Validate the date as a real calendar date and validate the time.
- Verify consistency between the filename date and the footer statement date; raise `FileValidationError` on a date mismatch.

## 5. CSV reading, multi-account grouping, and record layout

Read the file as UTF-8 with BOM support (`utf-8-sig`). Handle file read errors and invalid UTF-8 as `FileValidationError`.

Reject an empty or whitespace-only input file.

Fidelity exports aggregate positions across multiple accounts in one CSV, where:
- The first column is `Account number` (alphanumeric, e.g., `123456789` or `Z1234567`).
- The second column is `Account name`.
- Subsequent columns include `Symbol`, `Description`, `Quantity`, `Last price`, `Last price change`, `Current value`, `Today's gain/loss dollar`, `Today's gain/loss percent`, `Total gain/loss dollar`, `Total gain/loss percent`, `Percent of account`, `Cost basis total`, `Average cost basis`, and `Type`.
- Trailing blank rows, footnote/disclaimer text, and the `"Date downloaded ..."` line appear after the position rows.

For each distinct account present in the file:
- Extract the account's `Account name` and the last four characters/digits (`last4`) of `Account number` (stripping non-alphanumeric/whitespace characters if needed so `last4` is clean for filenames; raise `FileValidationError` if fewer than 4 alphanumeric characters remain or if `Account number` / `Account name` is missing on a position row).
- Produce one output dataset per account so that output files follow:
  `<input_stem>_<acct_name>_<last4>_preprocessed.csv`
  (for example, `Portfolio_Positions_Dec-03-2026_Individual_7358_preprocessed.csv`), with whitespace and path separators in `<acct_name>` normalized to `_` by `core.build_output_path`.
- Emit one `ProcessedStatement` per account from `process_statements(...)`, setting `HeaderInfo(acct_name=..., last3=last4[-3:], stmt_date=..., stmt_time=..., acct_suffix=last4)` so `core.py` handles filename normalization, duplicate-destination detection, pre-write validation, no-overwrite checks, and atomic writing for every account in the file.

## 6. Empty or blank header columns

Fidelity exports may contain trailing commas, blank lines, or blank/unnamed columns.

For every source header that is empty or whitespace-only after trimming:
- Check the corresponding values across position rows.
- If all values are blank, whitespace-only, or configured missing tokens, ignore that column as an empty filler column.
- Log a DEBUG message identifying its position and that it was ignored.
- Exclude ignored columns from source mappings and output headers.
- Ensure ignored filler columns do not cause false extra-field errors.

If an empty/unnamed header column contains actual non-missing data, treat the file as structurally invalid and raise `FileValidationError`.

Also detect unexpected extra non-empty fields beyond the header width on position rows. Such a structural inconsistency invalidates the entire file; do not silently discard the extra data.

## 7. Required source columns and duplicate detection

After ignoring valid filler columns and non-position footer/disclaimer rows:
- Trim source header names.
- Reject duplicate non-empty source column names.
- Require key Fidelity columns from configuration (`Account number`, `Account name`, `Symbol`, `Description`, `Quantity`, `Last price`, `Current value`, `Cost basis total`, `Average cost basis`, `Type`).

Use configuration values for these column names.

Build a reliable mapping from source column names to their positions. Do not assume a fixed column order beyond reading `Account number` and `Account name` by name/position.

## 8. Output column construction

Each per-account output must contain the source columns, with these transformations:
- Add `Date` (populated from the statement date in `YYYY-MM-DD` format).
- Promote `Average cost basis` to `Avg Cost` in the leading output columns (just as `schwab.py` places `Avg Cost` in the fourth leading column), without recalculating `Avg Cost` from `Cost basis total` / `Quantity` because Fidelity already provides `Average cost basis`.
- Keep `Quantity` and `Last price` (and remaining non-ignored source columns) in the output.

The first four output columns must be exactly:

`Date, Symbol, Quantity, Avg Cost`

All remaining non-ignored source columns follow in their original relative order (excluding any ignored blank filler columns and avoiding duplicating `Average cost basis` once moved to `Avg Cost`). `Last price` and `Price` compatibility must satisfy `core.validate_output_data`—if `core.validate_output_data` requires `Price` in `REQUIRED_OUT_COLS`, explicitly map or handle `Last price` -> `Price` (or document the minimal compatibility adjustment) so output validation succeeds cleanly without duplicate columns.

Do not create duplicate output columns if `Date`, `Avg Cost`, or `Quantity` already appears in an unexpected source layout. Detect and report invalid or duplicate output schema.

## 9. Row-level transformation sequence

Process each position row independently, in this logical order:

1. Ignore trailing blank rows, disclaimer/footnote rows, and the `"Date downloaded ..."` footer line; detect unexpected extra non-empty fields on position rows and raise `FileValidationError` if found.
2. Read and trim `Account number`, `Account name`, and `Symbol`.
3. If `Symbol` is missing (or represents a non-position summary/footer line), issue a row-level warning and skip that row.
4. Apply configured excluded-symbol filtering.
5. Build the base output record by copying source fields into the output schema.
6. Set the statement `Date` and normalized `Symbol`.
7. Handle cash rows (money market and FDIC-insured deposit sweep).
8. Identify and normalize qualifying Bonds.
9. For all other non-Bond, non-cash positions, parse/format `Quantity`, copy/format `Average cost basis` directly into `Avg Cost` (without recalculating from `Cost basis total` / `Quantity`), and retain `Last price` (or `Price`) and other non-ignored fields.

Warnings should include the `Symbol` whenever possible, the account identifier, and the source row number.

### 9.1 Excluded symbols

- Read the excluded symbol list from `cfg["excluded_symbols"]`.
- Initially it must be empty.
- Exclude a row only when its `Symbol` matches a configured symbol after trimming.
- Log exclusions at DEBUG.
- Keep this rule separate from cash and missing-symbol handling.

### 9.2 Cash position

Identify a cash row when the position represents Fidelity cash rather than an ordinary investment position:
- `Description` matches `"HELD IN MONEY MARKET"` (regardless of specific Fidelity money market fund ticker such as `FZFXX**` or `FDRXX**`), OR
- `Description` matches `"FDIC-INSURED DEPOSIT SWEEP"` and `Symbol` starts with or matches `"CORE"` (such as `CORE**`).

Transform a cash row as follows:
- Set `Symbol` to the application-wide `CASH_SYMBOL` (`$CASH`).
- Set `Quantity` to the numeric value from `Current value` (using shared `parse_decimal` and `format_decimal`).
- Set `Price` (if present in output) to `"1"`.
- Clear `Current value` to blank (`""`) so cash market value is not duplicated after moving to `Quantity`.
- Set `Avg Cost` to blank (`""`).
- Do not populate or calculate `Avg Cost` for cash.
- If `Current value` is missing or invalid, leave `Quantity` blank and issue a warning.
- Log the conversion at DEBUG.

### 9.3 Bond identification and normalization

Identify a qualifying Fidelity Bond when **both** conditions are true:
1. `Symbol` is a valid 9-character CUSIP (validated via shared `core.is_valid_cusip`).
2. `Description` contains at least one configured substring from `cfg["bond_substrings"]` (by default `["UNITED STATES TREAS "]`) anywhere in the text.

Matching rules:
- Case sensitivity is controlled by `cfg["bond_case_insensitive"]` (defaults to `False` for exact/case-sensitive matching).
- Non-qualifying rows—such as a valid CUSIP without a matching Description, or a non-CUSIP symbol whose Description happens to contain the substring—are left untouched as ordinary positions.

Transform a qualifying Bond row as follows:
- **Quantity (Unchanged):** Keep the numeric value as-is without any multiplier or divisor, parsing and formatting it via `parse_decimal` and `format_decimal` to strip `$` and commas.
- **Price (Divided by 100):** Convert Fidelity's per-$100 face-value price into a fraction of 1 by dividing by `cfg["bond_price_divisor"]` (`Decimal("100")`) using exact `Decimal` arithmetic (for example, `68.01` becomes `0.6801`). Do not apply unnecessary rounding or truncation. If `Last price` is missing or invalid, log a warning and preserve the raw price string.
- **Avg Cost (`Cost basis total / Quantity`):** Call `core.calc_avg_cost()` using `Cost basis total` and the unchanged `Quantity`, rounding to at most 3 decimal places (`ROUND_HALF_UP`) without trailing zeros. If `Quantity` is missing, invalid, or zero—or `Cost basis total` is missing/invalid—log a warning and leave `Avg Cost` blank.
- **Diagnostics:** Log the original and normalized `Quantity`, `Price`, `Cost basis total`, and `Avg Cost` at `DEBUG` level.

### 9.4 Non-Bond, non-cash positions

For positions that are neither cash nor qualifying Bonds:
- Parse and format `Quantity` using shared `parse_decimal` and `format_decimal`.
- Use `Average cost basis` directly for `Avg Cost` (parse/format cleanly with `parse_decimal` / `format_decimal` when numeric, leaving blank `""` if missing/token like `--` or `N/A`, and never recalculating from `Cost basis total` / `Quantity`).
- Preserve `Last price` (or `Price`) and other non-cash fields without inventing replacement values.
- If `Quantity` is missing or invalid, leave `Quantity` blank and issue a warning.
- Do not generate NaN or Infinity.

## 10. Numeric handling

For numeric values, support examples such as:
- `$1,234.56`
- `1,234.56`
- `--`
- Blank
- `0`
- Negative numbers

Use shared core helpers (`is_missing_token`, `parse_decimal`, `format_decimal`):
- Remove `$`.
- Remove thousands commas.
- Treat blank, `--`, `N/A`, and configured missing tokens as missing.
- Parse with `Decimal`, never binary floating point.
- Preserve negative values.
- Preserve the distinction between zero and missing/invalid.
- Do not silently convert invalid values to zero.
- Do not generate NaN or Infinity.

## 11. File-level and row-level validation

### File-level errors

Examples:
- Empty or whitespace-only input file.
- Invalid Fidelity filename or invalid filename date.
- Missing or unparseable `"Date downloaded ..."` footer date/time, or filename/footer date mismatch.
- Insufficient rows or missing header row.
- Duplicate non-empty source column names.
- Missing required source columns.
- Empty header column containing actual data.
- Unexpected extra non-empty fields on a position row.
- Malformed CSV structure.
- Invalid output column schema.

For a file-level error:
- Do not generate output files for that input file.
- Raise `core.FileValidationError` with a concise, descriptive message.
- Allow the generic core pipeline to log the error and continue to the next file.

### Row-level issues

Examples:
- Missing `Symbol`.
- Missing or invalid `Quantity`, `Last price`, `Current value`, `Cost basis total`, or `Average cost basis`.

Behavior:
- Issue a concise warning including `Symbol` whenever available and the row number.
- Skip a row only when `Symbol` is missing or a configured exclusion applies.
- Retain otherwise valid rows when numeric fields are missing or invalid; leave dependent fields blank.
- Do not create misleading replacement values.
- An unexpected extra non-empty field on a position row is a file-level structural error, not a recoverable row-level issue.

## 12. Provider registration (`providers/__init__.py`)

Update `providers/__init__.py` with a minimal one-line registration mapping `"Fidelity"` to `providers.fidelity` (matching case-insensitive / normalized lookup conventions used for `"Schwab"`). Do not put any Fidelity parsing or transformation logic in `providers/__init__.py`.

## 13. Unit & Integration Tests

Use Python's standard-library `unittest` framework. Tests must be repeatable, rely solely on temporary directories and generated CSV fixtures, and require no real brokerage files or external services.

### 13.1 Unit tests (`tests/test_fidelity.py`)

Create `tests/test_fidelity.py` covering:
- **Filename parsing**:
  - Valid `Portfolio_Positions_Mon-DD-YYYY.csv` filename (e.g., `Portfolio_Positions_Dec-03-2026.csv`).
  - Invalid filename patterns and invalid calendar dates (e.g., `Feb-30-2026`).
- **Footer date & timestamp parsing**:
  - Valid `"Date downloaded Dec-03-2026 3:37 a.m ET"`, `"p.m"`, `"AM"`, `"PM"`, and quoted footer variants.
  - Trailing blank lines and disclaimer/footnote rows preceding the footer line.
  - Missing footer line, invalid footer date/time, and filename/footer date mismatch raising `FileValidationError`.
- **CSV layout, filler columns, and required columns**:
  - Missing required columns (`Account number`, `Account name`, `Symbol`, `Description`, `Quantity`, `Last price`, `Current value`, `Cost basis total`, `Average cost basis`, `Type`).
  - Duplicate non-empty source column names.
  - Empty/blank filler header columns ignored when empty/missing, but raising `FileValidationError` if containing real data.
  - Unexpected extra non-empty fields on a position row raising `FileValidationError`.
  - Non-fixed source column order.
- **Multi-account grouping and naming**:
  - Aggregated input CSV with 2+ distinct accounts (`Account number` and `Account name`).
  - Extraction of last 4 alphanumeric characters of `Account number` (`last4`).
  - Separate per-account outputs following `<input_stem>_<acct_name>_<last4>_preprocessed.csv`.
- **Exclusions and cash positions**:
  - `excluded_symbols` starts empty; configured symbol is excluded while others remain.
  - Money market cash detected via `Description == "HELD IN MONEY MARKET"` regardless of ticker (e.g., `FZFXX**`, `FDRXX**`, or any custom money market symbol).
  - Sweep cash detected via `Description == "FDIC-INSURED DEPOSIT SWEEP"` and `Symbol` starting with `CORE` (e.g., `CORE**`).
  - Cash row transformed to `$CASH`, `Quantity` set from `Current value`, `Price` set to `"1"`, `Current value` cleared to `""`, and `Avg Cost` set to `""`.
  - Missing/invalid cash `Current value` leaves `Quantity` blank and logs a warning.
- **Bond identification and normalization**:
  - Valid 9-character CUSIP + matching `Description` substring (`"UNITED STATES TREAS "`) qualifies as a Bond.
  - Non-CUSIP symbol with matching Description, or valid CUSIP without matching Description, does not qualify and remains an ordinary position.
  - Case-sensitive (`bond_case_insensitive=False`) and case-insensitive (`bond_case_insensitive=True`) matching behavior.
  - Bond `Quantity` remains unchanged (formatted without `$` or commas).
  - Bond `Price` is divided by `100` using `Decimal` without precision loss (e.g., `68.01` -> `0.6801`); invalid/missing Bond Price logs a warning and preserves raw price.
  - Bond `Avg Cost` is computed via `core.calc_avg_cost(Cost basis total, Quantity)` (rounded half-up to at most 3 decimal places), rather than copying `Average cost basis`.
- **Non-Bond, non-cash positions and output column order**:
  - First four columns are strictly `Date, Symbol, Quantity, Avg Cost`.
  - `Avg Cost` is populated directly from `Average cost basis` (not recalculated from `Cost basis total / Quantity`) and formatted without `$` or commas; missing/token `Average cost basis` (e.g., `--`) becomes `""`.
  - No duplicate `Average cost basis` column remains in output.
  - Missing `Symbol` skips the row with a warning.

### 13.2 End-to-end integration tests (`tests/test_integration.py`)

Add a Fidelity end-to-end integration test case (or test method) in `tests/test_integration.py` that:
- Creates a realistic multi-account Fidelity CSV fixture inside `<tmp_dir>/Fidelity/Portfolio_Positions_Dec-03-2026.csv` containing:
  - At least two accounts (e.g., an individual taxable account and a retirement/IRA account).
  - Money market cash (`HELD IN MONEY MARKET` with e.g. `FZFXX**` / `FDRXX**`) and sweep cash (`FDIC-INSURED DEPOSIT SWEEP` with `CORE**`).
  - Ordinary equities/ETFs with `$` and comma-formatted numeric fields and `Average cost basis`.
  - Trailing blank lines, disclaimer text, and `"Date downloaded Dec-03-2026 3:37 a.m ET"`.
- Executes `preprocess_positions_statements.main(["Fidelity", str(tmp_dir)])` (and verifies `DEBUG` verbosity works identically).
- Asserts exit code `0`, confirms one output file per account named `Portfolio_Positions_Dec-03-2026_<AccountName>_<last4>_preprocessed.csv`, verifies column order (`Date, Symbol, Quantity, Avg Cost, ...`) and transformed values, and confirms existing output files are not overwritten on a second run.

## 14. Provider module quality & deliverables

- Use Python standard-library modules wherever practical and `Decimal` for numeric parsing/formatting.
- Keep Fidelity-specific logic in `providers/fidelity.py`; reuse shared helpers and data structures from `core.py`.
- Do not mutate configuration and avoid global per-file state.
- Use meaningful names, type hints, and docstrings.

Before reporting completion:
1. Run syntax/compile checks on all Python modules (`python3 -m py_compile ...`).
2. Run the complete automated test suite (`python3 -m unittest discover -s tests -v`).

Return:
- The complete contents of `providers/fidelity.py`, `providers/__init__.py`, `tests/test_fidelity.py`, and `tests/test_integration.py` (plus any minimal compatibility change to `core.py` if strictly required).
- A concise explanation of the provider interface, multi-account output handling, and key implementation decisions.
- Exact test commands executed and their actual results.