This is Prompt 2 of 4 in the Modular Brokerage Positions Preprocessor package. Run it after Prompt 1. It implements the Schwab-specific provider module against the shared interface. The complete Schwab requirements are in this file; no original script or prompt is required.

# Prompt 2 — Build the Schwab provider module

You are an experienced Python developer. Implement the Schwab provider module for the modular brokerage positions CSV preprocessor.

Create or update only:
- `providers/schwab.py`

You may make a minimal necessary update to `providers/__init__.py` only if required for package imports, but do not implement the CLI or change `core.py` unless a genuine interface defect prevents the module from working. If a core interface issue is found, explain it and request or propose a narrowly scoped correction rather than silently changing unrelated core behavior.

This prompt is self-contained. It defines all Schwab processing requirements. Do not rely on the original monolithic script or prompt.

## 1. Required provider interface

The module must expose:

```python
PROVIDER_NAME = "Schwab"

def get_config() -> dict:
    ...

def parse_filename(path: Path, cfg: dict, logger: logging.Logger) -> FnameInfo:
    ...

def process_statement(
    finfo: FnameInfo,
    cfg: dict,
    logger: logging.Logger,
) -> ProcessedStatement:
    ...
```

Import shared data structures, constants, numeric helpers, and `FileValidationError` from `core.py`. Do not duplicate generic logic.

The provider module is responsible for all Schwab-specific:
- Filename and statement-header patterns.
- Source CSV column names.
- Header/footer layout.
- Empty filler-column handling.
- Cash identification.
- Excluded-symbol filtering.
- Worthless-equity filtering.
- Bond identification and Bond price normalization.
- Schwab row transformations.

## 2. Schwab provider configuration

Keep all Schwab-specific values in one provider configuration dictionary in this module. `get_config()` returns that configuration. Do not mutate it during processing.

Include at least these settings:

```python
{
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
```

The `excluded_symbols` list must initially be empty. Keep it configurable.

The Bond-related values must remain in the Schwab configuration:
- Description column name.
- Asset Type column name.
- Bond substring list, initially containing `"US TREASURIES "`.
- Bond Asset Type value, `"Fixed Income"`.
- Bond Price divisor, `100`.
- Whether substring matching is case-insensitive.

Do not hardcode these values in generic code. Do not assume that other providers will use the same Bond identifiers or price conventions.

## 3. Schwab filename parsing

Schwab input filenames follow:

`AAAAA-Positions-YYYY-MM-DD-HHMMSS.csv`

Where:
- `AAAAA` is the account name/type.
- `YYYY-MM-DD` is the statement date.
- `HHMMSS` is the six-digit statement timestamp.

Accept any non-empty account name that matches the configured `fname_pattern` (for example, `Individual`, `Join`, `IRA`, or `Roth_IRA`). Do not restrict account names to a hardcoded allowlist.

Validate:
- The complete filename pattern.
- Non-empty account name (after trimming whitespace).
- Calendar validity of the date.
- Validity of the six-digit time using `%H%M%S`.

Return `core.FnameInfo` with:
- Original `Path`.
- Account name.
- ISO statement date (`YYYY-MM-DD`).
- Parsed filename timestamp.

Raise `FileValidationError` with a descriptive message for invalid filenames.

## 4. Schwab statement header parsing

The first physical line contains a statement description similar to:

`Positions for account Individual ...358 as of 05:36 AM ET, 2026/11/18`

Expected pattern:

`Positions for account AAAAA ...NNN as of HH:MM AM/PM ET, YYYY/MM/DD`

Extract:
- Account type/name.
- Last three account-number digits.
- Statement time.
- Statement date.

Important:
- The comma after `ET` is unquoted in the source CSV.
- A normal CSV reader may split this physical line into multiple fields.
- Read and parse the first physical line as raw text, not as an ordinary CSV record.
- Handle an optional pair of enclosing quotes if present.
- Reconstruct or retain the complete line so the date is not lost.
- Normalize the time whitespace and validate it with `%I:%M %p`.
- Validate the date as a real calendar date using `%Y/%m/%d`.
- Validate that the account name is non-empty after trimming whitespace (do not restrict to a fixed allowlist).
- Convert the date to `YYYY-MM-DD`.
- Return `core.HeaderInfo`.

The filename account type and date must match the statement-header account type and date. A mismatch is a file-level validation error.

## 5. CSV reading and record layout

Read the file as UTF-8 with BOM support (`utf-8-sig`). Handle file read errors and invalid UTF-8 as `FileValidationError`.

Reject an empty or whitespace-only input file.

After separately parsing the first physical line:
- Parse the CSV records robustly.
- Remove the first two CSV records.
- Remove the final CSV record.
- The first remaining record is the positions column header.
- Validate that sufficient records exist before trimming.
- Validate that at least one position row remains after trimming.

The first physical header line has a comma in its text. Ensure the CSV parsing strategy does not cause that comma to corrupt the actual positions-table record indexing. Preserve the existing behavior of correctly trimming the two initial records and final record.

## 6. Empty or blank header columns

Schwab exports may contain trailing commas or blank/unnamed columns.

For every source header that is empty or whitespace-only after trimming:
- Check the corresponding values across all position rows.
- If all values are blank, whitespace-only, or configured missing tokens such as `--` or `N/A`, ignore that column as an empty filler column.
- Log a DEBUG message identifying its position and that it was ignored.
- Exclude ignored columns from source mappings and output headers.
- Ensure ignored filler columns do not cause false extra-field errors.

If an empty/unnamed header column contains actual non-missing data, treat the file as structurally invalid and raise `FileValidationError`.

Also detect unexpected extra non-empty fields beyond the header width. Such a structural inconsistency invalidates the entire file; do not silently discard the extra data.

## 7. Required source columns and duplicate detection

After ignoring valid filler columns:
- Trim source header names.
- Reject duplicate non-empty source column names.
- Require all of these source columns:
  - `Symbol`
  - `Qty (Quantity)`
  - `Price`
  - `Mkt Val (Market Value)`
  - `Cost Basis`
  - `Description`
  - `Asset Type`

Use configuration values for these names.

Build a reliable mapping from source column names to their positions. Do not assume a fixed column order.

## 8. Output column construction

The output must contain the source columns, with these transformations:
- Rename `Qty (Quantity)` to `Quantity`.
- Add `Date`.
- Add `Avg Cost`.

The first four output columns must be exactly:

`Date, Symbol, Quantity, Avg Cost`

All remaining source columns follow in their original relative order, after applying the Quantity rename and excluding ignored blank filler columns. `Price` must remain present.

Do not create duplicate output columns if `Date`, `Avg Cost`, or `Quantity` already appears in an unexpected source layout. Detect and report invalid or duplicate output schema.

## 9. Row-level transformation sequence

Process each position row independently, in this logical order:

1. Detect unexpected extra non-empty fields. If found, raise `FileValidationError` for the entire file because the CSV structure is inconsistent.
2. Read and trim the original Symbol.
3. If Symbol is missing, issue a row-level warning and skip that row.
4. Apply configured excluded-symbol filtering.
5. Apply the worthless-equity filter.
6. Build the base output record by copying source fields into the output schema.
7. Set the statement Date and normalized Symbol.
8. Handle cash rows.
9. Identify and normalize qualifying Bonds.
10. For all other positions, retain the ordinary Price and calculate ordinary Avg Cost.

Warnings should include the Symbol whenever possible and the source row number.

### 9.1 Excluded symbols

- Read the excluded symbol list from `cfg["excluded_symbols"]`.
- Initially it must be empty.
- Exclude a row only when its original Symbol exactly matches a configured symbol after trimming.
- Log exclusions at DEBUG.
- Keep this rule separate from the worthless-equity filter.

### 9.2 Worthless equities

- Exclude all rows where the original Price value, after trimming whitespace, equals the configured `worthless_price_token` (`"N/A"`).
- This is a separate filter from excluded symbols.
- Add these exact explanatory code comments near the filter:

```python
# Schwab uses "N/A" to mark worthless equities.
# We exclude these positions from the Wealthfolio import.
```

- Log excluded rows at DEBUG, including filename, Symbol, Price token, and row number.

### 9.3 Cash position

Identify a cash row by its original Symbol matching the configured cash label:

`Cash & Cash Investments`

Transform it as follows:
- Set Symbol to the application-wide `CASH_SYMBOL` (`$CASH`).
- Set Quantity to the numeric value from `Mkt Val (Market Value)`.
- Set Price to `"1"`.
- Set `Mkt Val (Market Value)` to blank.
- Set Avg Cost to blank.
- Do not calculate Avg Cost for cash.
- Parse market value using the shared Decimal helper and configured missing tokens.
- If market value is missing or invalid, leave Quantity blank and issue a warning.
- Log the conversion at DEBUG.

### 9.4 Bond identification

Bond identification and normalization are provider-specific.

For Schwab, a row is a Bond only when **both** conditions are true:

1. Its Description contains at least one member of the configured `bond_substrings` list.
2. Its Asset Type equals the configured `bond_asset_type` (`"Fixed Income"`).

For the initial Schwab configuration:
- `bond_substrings` is `["US TREASURIES "]`.
- `bond_asset_type` is `"Fixed Income"`.
- The substring matching behavior is controlled by `bond_case_insensitive`.
- The initial setting is exact/case-sensitive matching (`False`).

Substring matching means the configured string can occur anywhere within Description; it does not have to be at the beginning. In exact/case-sensitive mode, the configured substring must occur verbatim. In case-insensitive mode, compare case-insensitively.

If the Asset Type does not match, the row is not a Bond even if Description contains a configured substring. If Description does not contain any configured substring, the row is not a Bond even if Asset Type is `Fixed Income`.

Do not normalize other Fixed Income positions or other asset classes.

Use only values from the provider configuration for:
- Description source column.
- Asset Type source column.
- Substring list.
- Target Asset Type.
- Price divisor.
- Matching behavior.

### 9.5 Bond normalization

Apply these rules only to qualifying Schwab Bond rows:

**Quantity**
- Preserve the source Quantity unchanged in value.
- Do not multiply or divide Quantity.
- Parse/format it using the existing numeric conventions so valid numeric quantities do not retain currency symbols or thousands separators.
- Do not apply a Bond-specific Quantity multiplier.

**Price**
- Schwab represents Bond prices per $100 face value.
- Wealthfolio requires the price as a fraction of 1.
- Divide the source Price by the configured Bond Price divisor (`100`).
- Example: `68.01` becomes `0.6801`.
- Use `Decimal` arithmetic; never use binary floating point.
- Do not apply unnecessary rounding or truncate precision.
- Use conventional non-scientific numeric formatting.
- If Price is missing or invalid, issue a row-level warning and retain the row. Do not invent a normalized value. Preserve the original raw Price text if normalization cannot be performed, matching the existing behavior.

**Average Cost**
- Calculate using the unchanged Quantity:

`Avg Cost = Cost Basis / Quantity`

- Use the shared Decimal-based average-cost calculation.
- Round to at most three decimal places using `ROUND_HALF_UP`, without unnecessary trailing zeros.
- If Cost Basis or Quantity is missing, invalid, or zero, leave Avg Cost blank and issue a warning.
- Do not generate NaN or Infinity.
- Do not allow division-by-zero errors.

Log Bond identification and normalization at DEBUG, including:
- Symbol.
- Original Quantity.
- Quantity retained.
- Original Price.
- Normalized Price.
- Cost Basis.
- Calculated Avg Cost.

### 9.6 All non-Bond, non-cash positions

For positions that are neither cash nor qualifying Bonds:
- Preserve the source Price unchanged.
- Parse and format Quantity using the shared Decimal helper.
- Calculate Avg Cost as `Cost Basis / Quantity`.
- Use Decimal and round to at most three decimal places with `ROUND_HALF_UP`, without unnecessary trailing zeros.
- If Quantity or Cost Basis is missing/invalid, or Quantity is zero, leave Avg Cost blank and warn.
- Do not generate NaN or Infinity.

## 10. Numeric handling

For numeric values, support examples such as:
- `$1,234.56`
- `1,234.56`
- `--`
- Blank
- `0`
- Negative numbers

Use shared core helpers:
- Remove `$`.
- Remove thousands commas.
- Treat blank, `--`, and configured missing tokens as missing.
- Parse with `Decimal`.
- Preserve negative values.
- Preserve the distinction between zero and missing/invalid.
- Do not silently convert invalid values to zero.
- Do not generate NaN or Infinity.
- Use Decimal for Avg Cost and Bond Price normalization.

For ordinary copied source columns, preserve the source values unless a specific transformation above requires changing them. Quantity is parsed/formatted as described. Do not apply Bond Price normalization to non-Bond positions.

## 11. File-level and row-level validation

### File-level errors

Examples:
- Empty input file.
- Invalid Schwab filename.
- Invalid filename date or time.
- Invalid statement header.
- Invalid statement time or date.
- Filename/header account-type mismatch.
- Filename/header statement-date mismatch.
- Insufficient CSV records.
- Duplicate non-empty source column names.
- Missing required source columns.
- Empty header column containing actual data.
- Unexpected extra non-empty fields.
- Malformed CSV structure.
- Invalid output column schema.

For a file-level error:
- Do not generate an output file.
- Raise `core.FileValidationError` with a concise, descriptive message.
- Allow the generic core pipeline to log the error and continue to the next file.

### Row-level issues

Examples:
- Missing Symbol.
- Missing or invalid Quantity.
- Missing or invalid Price.
- Missing or invalid Cost Basis.
- Zero Quantity for Avg Cost calculation.
- Invalid Bond Price normalization.

Behavior:
- Issue a concise warning.
- Include the Symbol whenever available.
- Include the row number.
- Skip a row only when Symbol is missing or a configured exclusion applies.
- Retain otherwise valid rows when numeric fields are missing or invalid; leave dependent calculated fields blank.
- Do not create misleading replacement values.
- An unexpected extra non-empty field is a file-level structural error, not a recoverable row-level issue.

## 12. Provider module quality

- Use Python standard-library modules wherever practical.
- Use `Decimal` for financial calculations.
- Keep Schwab-specific logic in this module.
- Reuse shared helpers and data structures from `core.py`.
- Do not duplicate generic logging, atomic writing, output filename construction, or generic output validation.
- Do not mutate configuration.
- Avoid global per-file state.
- Use meaningful names, type hints, and docstrings.
- Avoid unnecessary classes and abstraction.
- Keep the module readable and maintainable.

## 13. Prompt 2 deliverables

Return:
- The complete `providers/schwab.py`, not a diff.
- Any minimal required package initialization change, clearly identified.
- A concise explanation of the provider interface and important implementation decisions.
- Assumptions, if any.
- Tests actually executed and their results. Do not claim tests passed unless run.

---
