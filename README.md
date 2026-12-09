# Brokerage Positions Statement Preprocessor

A modular Python CLI tool that normalizes brokerage CSV position exports into a standardized, Wealthfolio-compatible CSV format using exact `Decimal` arithmetic and atomic, no-overwrite file writes.

## Features

* **Modular Provider Architecture**: Clean separation between the provider-independent core engine (`core.py`) and brokerage-specific adapters (`providers/`).

* **Charles Schwab Support**: Handles Schwab statement headers, layout trimming, empty filler columns, `$CASH` normalization, worthless-equity (`N/A`) filtering, and US Treasury bond price scaling (`/ 100`).

* **Fidelity Investments Support**: Splits aggregated multi-account CSV exports into per-account outputs, validates trailing `"Date downloaded ..."` footers, normalizes money market and FDIC sweep cash to `$CASH`, promotes `Average cost basis` to `Avg Cost`, and scales qualifying CUSIP US Treasury bond prices (`/ 100`).

* **Interactive Brokers (IBKR) Support**: Parses multi-account, multi-section (Cash & Equity) Flex Query CSV exports, validates `YYYYMMDD` report dates, normalizes cash rows to `$CASH` with `CurrencyPrimary`, promotes `CostBasisPrice` to `Avg Cost`, and maps optional `MarkPrice` to `Price`.

* **Exact Financial Math**: Uses Python's `Decimal` module for all parsing, scaling, and `Avg Cost` calculations—avoiding binary floating-point inaccuracies.

* **Safe Batch Processing**: Processes each CSV independently so one malformed file never halts the batch, and writes outputs atomically via temporary files and hard links so existing files are never overwritten.

## Project Structure

```
positions_preprocessor/
├── preprocess_positions_statements.py   # CLI entry point
├── core.py                              # Provider-independent pipeline & helpers
├── providers/
│   ├── __init__.py                      # Provider registry
│   ├── schwab.py                        # Charles Schwab parser & transformer
│   ├── fidelity.py                      # Fidelity Investments parser & transformer
│   └── ibkr.py                          # Interactive Brokers (IBKR) parser & transformer
├── prompts/                             # Specification prompts used to build the project
│   ├── README.md
│   ├── 01_build_shared_core.md
│   ├── 02_build_schwab_provider.md
│   ├── 03_build_cli_and_provider_registry.md
│   ├── 04_tests_integration_and_final_audit.md
│   ├── 05_build_fidelity_provider.md
│   └── 06_add_ibkr_provider.md
└── tests/                               # Unit and integration tests

```

## Requirements

* Python 3.10+ (standard library only; no third-party dependencies required).

## Quick Start

Place your brokerage CSV exports inside `<work_dir>/<Provider>/` (for example, `./Schwab/`, `./Fidelity/`, or `./IBKR/`), then run:

```
# Process files in ./Schwab, ./Fidelity, or ./IBKR using default LOG verbosity
python3 preprocess_positions_statements.py Schwab
python3 preprocess_positions_statements.py Fidelity
python3 preprocess_positions_statements.py IBKR

# Specify a custom base working directory and enable DEBUG diagnostics
python3 preprocess_positions_statements.py IBKR /path/to/statements --verbosity DEBUG

```

### Output Naming & Format

* **Output Path**: `<work_dir>/<Provider>/<original_stem>_<AccountName>_<Suffix>_preprocessed.csv` (using last 3 account digits/characters for Schwab and IBKR, and last 4 for Fidelity; whitespace and path separators in `<AccountName>` are normalized to `_`).

* **Leading Columns**: `Date, Symbol, Quantity, Avg Cost` (followed by remaining source columns in deterministic relative order, always including `Price`).

* **No-Overwrite Guarantee**: If a destination file already exists, it is skipped without modification.

## Running Tests

The test suite uses Python's standard-library `unittest` framework and requires no external dependencies or live brokerage files. Run from the repository root:

```
# Discover and run all unit and integration tests
python3 -m unittest discover -s tests -v

# Run a specific test module
python3 -m unittest tests/test_core.py -v
python3 -m unittest tests/test_schwab.py -v
python3 -m unittest tests/test_fidelity.py -v
python3 -m unittest tests/test_ibkr.py -v
python3 -m unittest tests/test_integration.py -v

```

## Maintenance & Prompt-Based Regeneration

### Incremental Changes (Recommended Workflow)

Regenerating files from prompts is **not** the primary intended workflow for day-to-day updates or bug fixes. For incremental changes:

1. **Modify the Python code directly** in the relevant module (`core.py`, `providers/*.py`, `preprocess_positions_statements.py`, or `tests/`).

2. **Run the `unittest` suite** to verify the change and prevent regressions.

3. **Update the matching specification prompt(s)** in `prompts/` so the written specifications remain synchronized with the codebase.

### Regenerating Components or the Full Program

If you need to rebuild a specific component from scratch or regenerate the entire project using an LLM, submit the complete contents of the corresponding prompt file(s) from `prompts/` in separate sessions, attaching the required existing project files so interfaces stay aligned:

1. **Shared Core (`core.py`)**
   * **Prompt**: `prompts/01_build_shared_core.md`
   * **Files to attach**: None (self-contained specification; attach existing `core.py` only if doing a targeted update).
   * **Output**: Save the generated `core.py`.

2. **Schwab Provider (`providers/schwab.py`)**
   * **Prompt**: `prompts/02_build_schwab_provider.md`
   * **Files to attach**: `core.py` (so the provider imports and matches the exact shared data structures, constants, and helpers).
   * **Output**: Save the generated `providers/schwab.py`.

3. **CLI & Provider Registry (`preprocess_positions_statements.py`, `providers/__init__.py`)**
   * **Prompt**: `prompts/03_build_cli_and_provider_registry.md`
   * **Files to attach**: `core.py` and `providers/schwab.py` (so the CLI and registry match `run_pipeline()` and the provider module interface).
   * **Output**: Save the generated `preprocess_positions_statements.py` and `providers/__init__.py`.

4. **Tests & Final Audit (`tests/`)**
   * **Prompt**: `prompts/04_tests_integration_and_final_audit.md`
   * **Files to attach**: All production files (`preprocess_positions_statements.py`, `core.py`, `providers/__init__.py`, `providers/schwab.py`), plus any existing `tests/` files if updating tests.
   * **Output**: Save the generated test modules (`tests/test_core.py`, `tests/test_schwab.py`, `tests/test_integration.py`) and any targeted audit fixes.

5. **Fidelity Provider (`providers/fidelity.py`)**
   * **Prompt**: `prompts/05_build_fidelity_provider.md`
   * **Files to attach**: `core.py`, `providers/schwab.py`, `providers/__init__.py`, and `tests/test_integration.py`.
   * **Output**: Save `providers/fidelity.py`, `tests/test_fidelity.py`, and updated `providers/__init__.py` and `tests/test_integration.py`.

6. **Interactive Brokers Provider (`providers/ibkr.py`)**
   * **Prompt**: `prompts/06_add_ibkr_provider.md`
   * **Files to attach**: `core.py`, `providers/schwab.py`, `providers/fidelity.py`, `providers/__init__.py`, and `tests/test_integration.py`.
   * **Output**: Save `providers/ibkr.py`, `tests/test_ibkr.py`, and updated `providers/__init__.py` and `tests/test_integration.py`.

*Note: When regenerating the entire program, run Prompts 1 through 6 sequentially in order. When regenerating a single element, attach its required dependencies as listed above, run only the prompt governing that module, and then run the `unittest` suite to verify integration.*

## Documentation

For detailed architecture specs, processing rules, and instructions on adding new brokerage providers, see [`preprocess_positions_statements_documentation.md`](preprocess_positions_statements_documentation.md).