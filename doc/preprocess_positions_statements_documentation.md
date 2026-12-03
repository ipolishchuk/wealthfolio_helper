# Modular Brokerage Positions Preprocessor — Technical Documentation

## 1. Overview

The **Brokerage Positions Statement Preprocessor** is a modular Python command-line utility that converts raw brokerage CSV position exports into a standardized, clean CSV format suitable for downstream portfolio tracking tools (such as Wealthfolio).

The application separates provider-independent processing (file discovery, numeric parsing, schema validation, logging, and atomic file writing) from brokerage-specific parsing and transformation rules (filename patterns, statement headers, CSV layout trimming, cash handling, and asset normalization).

---

## 2. Repository Layout

```text
positions_preprocessor/
├── preprocess_positions_statements.py   # CLI entry point
├── core.py                              # Provider-independent core engine
├── providers/
│   ├── __init__.py                      # Provider registry
│   └── schwab.py                        # Charles Schwab provider implementation
├── prompts/                             # Self-contained specification prompts
│   ├── README.md
│   ├── 01_build_shared_core.md
│   ├── 02_build_schwab_provider.md
│   ├── 03_build_cli_and_provider_registry.md
│   └── 04_tests_integration_and_final_audit.md
└── tests/                               # Unit and integration test suite
```

---

## 3. Architecture & Module Responsibilities

### 3.1 `preprocess_positions_statements.py` (CLI Entry Point)
A thin command-line wrapper built on `argparse`.
- Parses `provider`, optional `work_dir` (defaults to current working directory), and `--verbosity` (`LOG` or `DEBUG`).
- Resolves the requested provider module via `providers.get_provider()`.
- Catches unsupported provider errors cleanly (emitting a concise error message with exit code `1` and no traceback).
- Invokes `core.run_pipeline()`.

### 3.2 `core.py` (Provider-Independent Core Engine)
Contains all shared logic and enforces strict provider independence—it never imports provider modules or branches on provider names.
- **Constants & Data Structures**: Defines `OUT_SUFFIX`, canonical output column names (`Date`, `Symbol`, `Quantity`, `Avg Cost`, `Price`), `CASH_SYMBOL` (`$CASH`), `MISSING_TOKENS`, `FileValidationError`, `FnameInfo`, `HeaderInfo`, and `ProcessedStatement`.
- **Logging (`setup_logger`)**: Configures standard output logging for `LOG` (concise messages) and `DEBUG` (timestamped diagnostic traces) without duplicating handlers.
- **Decimal Financial Helpers**:
  - `is_missing_token`: Case-insensitive matching against blank strings, `MISSING_TOKENS`, and provider-configured tokens.
  - `parse_decimal`: Strips `$` and `,`, parses finite `Decimal` values, preserves negative signs and zero, and rejects `NaN`/`Infinity`.
  - `format_decimal`: Formats finite `Decimal` values in plain non-scientific notation, stripping trailing zeros and avoiding `-0`.
  - `calc_avg_cost`: Computes `Cost Basis / Quantity` using `Decimal`, rounded half-up (`ROUND_HALF_UP`) to at most 3 decimal places (`0.001`). Emits row-level warnings and returns `""` when inputs are missing, invalid, or zero.
- **Input Discovery (`discover_input_files`)**: Scans `<work_dir>/<Provider>` for `.csv` files sorted lexicographically, ignores `*_preprocessed.csv` files, delegates filename validation to the provider's `parse_filename`, and skips invalid filenames with a warning.
- **Output Naming & Validation (`build_output_path`, `validate_output_data`)**:
  - Constructs `<input_stem>_<acct_name>_<last3>_preprocessed.csv` in the same provider directory.
  - Enforces that the first four columns are `[Date, Symbol, Quantity, Avg Cost]`, `Price` is present, no duplicate column names exist, and every row matches the exact header key set.
- **Atomic No-Overwrite Writer (`write_csv_atomic_no_overwrite`)**:
  - Never overwrites an existing output file (logs `<INPUT_FILENAME> -- Output file already exists` and skips).
  - Writes UTF-8 CSV (`\n` line endings) to a same-directory temporary file, flushes and calls `os.fsync()`, and atomically links it into place via `os.link()` (handling concurrent creation races safely and always cleaning up the temporary file).
- **Pipeline Orchestration (`run_pipeline`, `process_single_file`)**: Processes each valid file independently so a `FileValidationError` in one file does not halt the batch.

### 3.3 `providers/__init__.py` (Provider Registry)
- Maps normalized provider names to provider modules (`"schwab"` -> `providers.schwab`).
- Exposes `get_provider(name: str)` which raises a descriptive `ValueError` listing supported providers when an unknown name is supplied.

### 3.4 `providers/schwab.py` (Charles Schwab Provider)
Implements the Schwab statement rules and configuration:
- **Configuration (`get_config`)**: Returns a deep copy of `_SCHWAB_CONFIG` so runtime execution cannot mutate shared defaults.
- **Filename Validation (`parse_filename`)**: Matches `AAAAA-Positions-YYYY-MM-DD-HHMMSS.csv`, validating calendar date and `%H%M%S` timestamp.
- **Statement Header Validation (`_parse_header_line`)**: Parses line 1 as raw text (handling the unquoted comma after `ET` and optional enclosing quotes) matching `Positions for account AAAAA ...NNN as of HH:MM AM/PM ET, YYYY/MM/DD`. Cross-checks account name and statement date against the filename.
- **CSV Structure & Filler Columns (`_parse_csv_records`, `_resolve_columns`)**:
  - Reads UTF-8 with BOM (`utf-8-sig`).
  - Trims the 2 leading introductory records and 1 trailing footer record.
  - Ignores blank/unnamed header columns if all cells in that column contain missing tokens; raises `FileValidationError` if an unnamed column or extra trailing cell contains non-missing data.
  - Maps `Qty (Quantity)` -> `Quantity`, prepends `Date` and `Avg Cost` alongside `Symbol` and `Quantity`, and preserves remaining source columns in relative order.
- **Row Transformations (`process_statement`)**:
  1. **Missing Symbol**: Logs warning and skips row.
  2. **Configured Exclusions (`excluded_symbols`)**: Exact match after trimming; skipped at `DEBUG`.
  3. **Worthless Equities**: Rows where `Price == "N/A"` are excluded at `DEBUG`.
  4. **Cash Positions (`Cash & Cash Investments`)**: Rewritten to `Symbol = "$CASH"`, `Quantity = <Mkt Val>`, `Price = "1"`, `Mkt Val = ""`, `Avg Cost = ""`.
  5. **Qualifying Bonds**: Identified when `Asset Type == "Fixed Income"` **and** `Description` contains any substring in `bond_substrings` (default `["US TREASURIES "]`). `Price` is divided by `100` using `Decimal`; `Quantity` remains unchanged; `Avg Cost` is `Cost Basis / Quantity`.
  6. **Standard Positions**: `Price` preserved as-is; `Quantity` normalized via `Decimal`; `Avg Cost` calculated via `core.calc_avg_cost`.

---

## 4. Command-Line Usage

```bash
python3 preprocess_positions_statements.py <provider> [work_dir] [--verbosity {LOG,DEBUG}]
```

### Arguments
| Argument | Required | Default | Description |
|---|---|---|---|
| `provider` | Yes | — | Brokerage name (currently `Schwab`). |
| `work_dir` | No | Current directory (`.`) | Base directory containing `<work_dir>/<Provider>/`. |
| `--verbosity` | No | `LOG` | Output detail level: `LOG` or `DEBUG`. |

### Exit Codes
- `0`: Batch completed (includes runs where individual files were skipped or failed file-level validation).
- `1`: Fatal setup error (unsupported provider, missing/invalid `<work_dir>/<Provider>` directory, or invalid provider configuration).

---

## 5. Adding a New Brokerage Provider

To add support for another brokerage (e.g., `Fidelity`):

1. **Create `providers/fidelity.py`** implementing the `ProviderModule` protocol from `core.py`:
   - `PROVIDER_NAME = "Fidelity"`
   - `get_config() -> dict[str, Any]`
   - `parse_filename(path: Path, cfg: Any, logger: logging.Logger) -> FnameInfo | None`
   - `process_statement(finfo: FnameInfo, cfg: Any, logger: logging.Logger) -> ProcessedStatement`
2. **Register the provider** in `providers/__init__.py`:
   ```python
   from providers import fidelity, schwab

   _PROVIDERS: dict[str, ModuleType] = {
       schwab.PROVIDER_NAME.lower(): schwab,
       fidelity.PROVIDER_NAME.lower(): fidelity,
   }
   ```
3. **Add unit and integration tests** under `tests/` covering filename parsing, header validation, layout quirks, and row transformations.

No modifications to `core.py` or `preprocess_positions_statements.py` are required.