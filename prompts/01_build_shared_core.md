This is Prompt 1 of 4 in the Modular Brokerage Positions Preprocessor package. Run it first. It creates the provider-independent foundation. The complete requirements for this task are in this file; no original script or prompt is required.

# Prompt 1 — Build the shared architecture and `core.py`

You are an experienced Python developer. Build the shared, provider-independent foundation for a modular brokerage positions CSV preprocessor.

Create or update only:

- `core.py`

You may create the project directories and empty package marker files if needed, but do not implement Schwab logic or the CLI in this prompt. The result must be compatible with the provider interface and project structure specified below.

## 1. Architecture and boundaries

The project structure is:

```text
positions_preprocessor/
├── preprocess_positions_statements.py
├── core.py
├── providers/
│   ├── __init__.py
│   └── schwab.py
└── tests/
```

`core.py` must contain only provider-independent logic. It must not import Schwab or any other provider module and must not contain provider-specific column names, filename patterns, account labels, cash labels, Bond identification strings, or provider-specific transformation rules.

The core module must provide:
- Common data structures.
- `FileValidationError`.
- Application-wide constants.
- Logger setup.
- Numeric parsing and formatting helpers.
- Generic input discovery using a provider-supplied filename parser.
- Generic per-file workflow.
- Output schema validation.
- Output filename construction.
- Atomic, no-overwrite output writing.
- A generic pipeline entry point that receives a provider module or provider adapter.

Use the provider interface described below. The core must not branch on provider name. It should call the supplied provider functions.

## 2. Application-wide constants

Define these constants in `core.py`:

```python
OUT_SUFFIX = "preprocessed"

COL_DATE = "Date"
COL_SYMBOL = "Symbol"
COL_QTY = "Quantity"
COL_PRICE = "Price"
COL_AVG_COST = "Avg Cost"

CASH_SYMBOL = "$CASH"

LEADING_OUT_COLS = [COL_DATE, COL_SYMBOL, COL_QTY, COL_AVG_COST]

MAX_AVG_COST_PLACES = Decimal("0.001")

MISSING_TOKENS = frozenset({"", "--", "N/A", "NA", "NONE", "NULL"})
```

Add other genuinely application-wide constants only when useful. Do not put provider-specific values here.

## 3. Common data structures and error

Define:

```python
@dataclass(frozen=True)
class FnameInfo:
    path: Path
    acct_name: str
    stmt_date: str
    stmt_time: str

@dataclass(frozen=True)
class HeaderInfo:
    acct_name: str
    last3: str
    stmt_date: str
    stmt_time: str
    acct_suffix: str | None = None

@dataclass
class ProcessedStatement:
    header: HeaderInfo
    columns: list[str]
    rows: list[dict[str, str]]
```

Define `FileValidationError` for file-level validation and processing failures that make the statement unreliable or prevent a valid output from being produced.

Use type hints and docstrings.

## 4. Command-independent logging support

Implement:

```python
def setup_logger(verbosity: str) -> logging.Logger:
    ...
```

Supported levels:
- `LOG`: concise operational messages.
- `DEBUG`: all LOG messages plus detailed diagnostics.

At LOG level:
- Print the input filename after successful processing.
- Print `INPUT_FILENAME -- Output file already exists` when skipped.
- Print concise descriptive errors and warnings.
- Include the security Symbol in row-level warnings whenever available.

At DEBUG level, support detailed diagnostics from both core and provider modules. Core diagnostics should include selected provider, working/input directories, discovered files, generated output names, validation results, output-writing status, and relevant shared processing details.

DEBUG must not change processing behavior.

Use Python's standard `logging` module. Configure output to standard output, avoid duplicate handlers on repeated setup, and use a concise LOG format and a more detailed DEBUG format.

## 5. Numeric helpers

Implement reusable helpers with `Decimal`:

### `is_missing_token(raw_val, extra_missing=None)`

Return `True` for:
- `None`
- Empty or whitespace-only text
- Any token in `MISSING_TOKENS`
- Any provider-configured additional missing token

Matching missing tokens must be case-insensitive after trimming.

### `parse_decimal(raw_val, extra_missing=None)`

- Return `None` for missing or invalid values.
- Trim whitespace.
- Remove `$` currency symbols.
- Remove thousands-separator commas.
- Parse with `Decimal`, never binary floating point.
- Reject non-finite values such as NaN and Infinity.
- Preserve negative values.
- Preserve the distinction between zero and missing/invalid.

### `format_decimal(value)`

- Return an empty string for `None` or non-finite values.
- Use ordinary non-scientific numeric notation.
- Remove unnecessary trailing zeros and a trailing decimal point.
- Do not turn a real zero into a blank.
- Avoid returning `-0`; format it as `0`.

### `is_valid_cusip(value)`

Return `True` only when `value` (after trimming whitespace and uppercasing) is a valid 9-character CUSIP:
- Exactly 9 characters.
- First 8 characters are alphanumeric (`0-9`, `A-Z`) or valid CUSIP special symbols (`*`, `@`, `#`).
- Ninth character is a numeric digit (`0-9`) matching the standard CUSIP Mod-10 check-digit algorithm.
- Return `False` for `None`, wrong lengths, invalid characters, or check-digit mismatches.

### `calc_avg_cost(cost_basis, quantity, fname, symbol, row_num, logger)`

Calculate:

`Avg Cost = Cost Basis / Quantity`

Requirements:
- Use `Decimal`.
- If Quantity is missing or invalid, leave Avg Cost blank and issue a warning.
- If Quantity is zero, leave Avg Cost blank and issue a warning.
- If Cost Basis is missing or invalid, leave Avg Cost blank and issue a warning.
- Do not calculate for `$CASH`; provider transformations must handle cash separately.
- Do not produce NaN or Infinity.
- Catch division and Decimal errors; do not allow them to terminate processing.
- Round to at most three decimal places using `ROUND_HALF_UP`.
- Do not pad unnecessary trailing zeros.
- Include a DEBUG message showing the calculation inputs and result.

Do not add a Treasury/Bond-specific formula to this generic helper. In the current specification, all non-cash positions, including qualifying Bonds, use Cost Basis divided by the unchanged Quantity.

## 6. Generic file discovery

Implement a generic input-discovery function that receives:
- Input directory.
- Provider configuration.
- Provider's `parse_filename` callable.
- Logger.

Behavior:
- Require the input directory to exist and be a directory; otherwise raise `FileValidationError`.
- Discover `.csv` files, case-insensitively by extension.
- Sort candidate files by filename.
- Call the provider's filename parser for each candidate.
- Log filename validation errors and continue examining other files.
- Return the valid `FnameInfo` records in filename order.
- Do not embed any provider filename regular expression or account-type rule in core.
- Skip already-preprocessed CSV output files matching _preprocessed.csv (using OUT_SUFFIX), logging the skip at DEBUG rather than passing them to parse_filename.

## 7. Output filename

Implement a generic output-path function.

For a valid input file, construct:

`INPUT_FILENAME_WITHOUT_EXTENSION_ACCOUNT_TYPE_SUFFIX_preprocessed.csv`

Where:
- The input filename stem is retained exactly.
- Account type comes from the parsed statement header, with whitespace runs and path separators (`/` and `\`) normalized to `_` in the filename.
- `SUFFIX` comes from `header.acct_suffix` when non-empty after trimming, otherwise `header.last3`.
- `OUT_SUFFIX` is the application constant.

Place the output in the same provider directory as the input file.

## 8. Output validation

Implement a generic output validator receiving columns, rows, filename, and logger.

Require these output columns:
- `Date`
- `Symbol`
- `Quantity`
- `Avg Cost`
- `Price`

Requirements:
- No duplicate output column names.
- The first four columns must exactly equal `LEADING_OUT_COLS`, in this order: `Date`, `Symbol`, `Quantity`, `Avg Cost`.
- Remaining columns follow the provider-supplied relative order.
- Every output row must have exactly the same keys as the output columns, with no missing or extra fields.
- Raise `FileValidationError` for invalid output structure.
- Log successful validation at DEBUG.

## 9. Atomic output writing and no-overwrite protection

Implement a generic atomic CSV writer.

Requirements:
- Never overwrite an existing destination.
- If the destination exists, log exactly:
  `INPUT_FILENAME -- Output file already exists`
  and return a result indicating that the file was not written.
- Protect against a race in which another process creates the destination after the initial existence check.
- Create a temporary file in the destination directory.
- Write the complete CSV with UTF-8 encoding and `newline=""`.
- Use `csv.DictWriter`, the validated output column order, and `\n` line endings.
- Flush and call `os.fsync()` on the temporary file.
- Atomically create the final destination without replacing an existing file. Use a filesystem operation with no-replace behavior, such as creating a hard link from the completed same-directory temporary file.
- If the destination already exists at the atomic creation step, treat it as a normal skip, not an error.
- Always remove the temporary file after success or failure.
- Never leave a partially written final CSV.
- Convert write failures into descriptive `FileValidationError` exceptions.
- Log output creation and temporary-file cleanup at DEBUG.

Do not silently fall back to an unsafe overwrite operation if the no-replace operation is unavailable. Report a descriptive error instead.

## 10. Generic per-file workflow

Implement a generic function that processes one `FnameInfo` using the supplied provider module and configuration.

Sequence:
1. If the provider defines `process_statements(finfo, cfg, logger)`, call it to obtain a non-empty sequence of `ProcessedStatement` objects (for multi-account aggregated files); otherwise call `process_statement(finfo, cfg, logger)` to obtain a single `ProcessedStatement`.
2. Before writing any output file, build all destination paths, verify there are no duplicate destination paths within the same input file, and validate output columns and rows for every non-existing destination so a file-level validation error produces no partial outputs.
3. For each destination that already exists, skip it and log the exact skip message (at most once per input file at `LOG` level, with per-destination details at `DEBUG`).
4. Write all validated non-existing outputs atomically without overwriting.
5. Log the input filename after at least one output file is written.

The provider module is responsible for provider-specific parsing, structural validation, and transformations. Core is responsible for generic output validation and writing.

A `FileValidationError` for one input file must not prevent subsequent files from being processed.

## 11. Generic pipeline entry point

Implement a function such as:

```python
def run_pipeline(provider_module, work_dir: Path, verbosity: str) -> int:
    ...
```

Behavior:
- Configure logging.
- Obtain provider name from `provider_module.PROVIDER_NAME`.
- Obtain configuration from `provider_module.get_config()`.
- Treat configuration as read-only.
- Input directory is `work_dir / provider_name`.
- Discover valid input files using `provider_module.parse_filename`.
- Process each file independently using `provider_module.process_statements` (when provided) or `provider_module.process_statement`.
- Catch and log per-file `FileValidationError` and continue.
- Return a nonzero status for fatal setup errors such as unsupported provider/invalid input directory; otherwise return zero after the batch, even if individual files failed, matching the current batch-processing behavior.

Do not import provider modules in `core.py`.

## 12. Code quality

- Use Python standard-library modules wherever practical.
- Use meaningful names and type hints.
- Prefer clear functions over unnecessary classes or abstraction.
- Keep functions focused.
- Avoid global per-file state.
- Do not mutate provider configuration.
- Do not add provider-specific assumptions to core.
- Include useful docstrings.
- Handle expected errors explicitly.
- Keep the code readable to an experienced Python developer.

## 13. Prompt 1 deliverables

Return:
- The complete `core.py`, not a patch.
- A concise explanation of its public interface and responsibilities.
- Any assumptions.
- Tests actually executed and their results. Do not claim tests passed unless run.

Do not implement or invent Schwab rules in this prompt.

---
