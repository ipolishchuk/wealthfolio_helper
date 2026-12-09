# Changelog

All notable changes to the Brokerage Positions Statement Preprocessor are documented in this file.

## [2.5.0] - 2026-12-09

### Added
- **Interactive Brokers (IBKR) Provider (`providers/ibkr.py`)**:
  - Added full support for IBKR multi-account, multi-section (Cash and Equity) CSV exports via `process_statements`.
  - Parses interleaved Cash and Equity blocks by trimmed header names, ignoring blank separator lines and validating per-section header width, blank filler columns, duplicate headers, ambiguous Cash/Equity headers, and synthesized output column collisions (`Date`, `Avg Cost`, `Price`).
  - Extracts account identity from `AccountAlias` (falling back to trimmed `ClientAccountID`) and last 3 alphanumeric characters of `ClientAccountID` (`acct_suffix=None`), emitting `<input_stem>_<acct_name>_<last3>_preprocessed.csv`.
  - Validates `ReportDate` as calendar `YYYYMMDD` -> ISO `YYYY-MM-DD` and enforces a single `ReportDate` per input file.
  - Normalizes Cash rows (`CurrencyPrimary` matching `^[A-Z]{3}$`, max 1 per account) to `$CASH`, `Quantity = Cash`, `Price = 1`, `Avg Cost = ""`, and cleared `Cash`.
  - Promotes `CostBasisPrice` directly to `Avg Cost` (without recalculation), maps optional `MarkPrice` to `Price` (always emitting `Price` in the schema), leaves bonds unmodified, and retains remaining non-ignored columns deterministically.
- **Provider Registration & CLI**:
  - Registered `IBKR` in `providers/__init__.py` and exported `"ibkr"` in `__all__`.
  - Updated CLI `--help` text in `preprocess_positions_statements.py` to list `Schwab, Fidelity, IBKR`.
- **Tests & Documentation**:
  - Added unit tests in `tests/test_ibkr.py` and end-to-end IBKR integration tests in `tests/test_integration.py`.
  - Added `prompts/06_add_ibkr_provider.md` and updated `README.md` and `preprocess_positions_statements_documentation.md`.

## [2.0.1] - 2026-12-06

### Added
- **Generic CUSIP Validation (`core.py`)**:
  - Added `core.is_valid_cusip()` implementing 9-character format and Mod-10 check-digit validation for reuse across providers.
- **Fidelity Bond Treatment (`providers/fidelity.py`)**:
  - Added configurable bond identification (`bond_substrings` defaulting to `["UNITED STATES TREAS "]`, `bond_price_divisor = Decimal("100")`, `bond_case_insensitive = False`) requiring both a valid 9-character CUSIP `Symbol` and a matching `Description` substring.
  - Added per-$100 face-value `Price` normalization (dividing by `100` via `Decimal`) and `Avg Cost` calculation (`Cost basis total / Quantity`) via `core.calc_avg_cost()` for qualifying bonds, while preserving `Quantity` unchanged.
- **Tests & Documentation**:
  - Added `TestFidelityBondTreatment` unit tests in `tests/test_fidelity.py` and `TestCusipValidation` for `core.is_valid_cusip()`.
  - Updated `prompts/01_build_shared_core.md`, `prompts/05_build_fidelity_provider.md`, and `README.md`.

## [2.0.0] - 2026-12-06

### Added
- **Fidelity Provider (`providers/fidelity.py`)**:
  - Added full support for Fidelity aggregated multi-account CSV exports (`Portfolio_Positions_Mon-DD-YYYY.csv`).
  - Splits a single aggregated input file into one output CSV per account named `<input_stem>_<acct_name>_<last4>_preprocessed.csv`.
  - Parses and validates trailing `"Date downloaded ..."` footer timestamps (handling `a.m`/`p.m`/`AM`/`PM`, timezone markers, quotes, blank lines, and disclaimer rows) and enforces filename/footer date consistency.
  - Detects cash positions structurally via `"HELD IN MONEY MARKET"` (any money market ticker) and `"FDIC-INSURED DEPOSIT SWEEP"` with `CORE*` symbols, normalizing them to `$CASH`, `Price = 1`, `Quantity = Current value`, and blank `Avg Cost`.
  - Promotes Fidelity's `Average cost basis` directly into `Avg Cost` without recalculation and maps `Last price` to `Price`.
- **Multi-Account Core Pipeline (`core.py`)**:
  - Added `process_statements(finfo, cfg, logger)` hook in `core.process_single_file` and `core.run_pipeline` to support providers emitting multiple `ProcessedStatement` objects per input file.
  - Added optional `acct_suffix` field to `HeaderInfo` and whitespace/path-separator normalization (`_`) for account names in `build_output_path`.
  - Added pre-write validation across all generated account statements (including duplicate destination detection) so a file-level error emits no partial outputs.
- **Provider Registration & CLI**:
  - Registered `Fidelity` in `providers/__init__.py`.
  - Updated CLI `--help` text in `preprocess_positions_statements.py` to reference `Schwab` and `Fidelity`.
- **Tests & Documentation**:
  - Added `tests/test_fidelity.py` and Fidelity end-to-end tests in `tests/test_integration.py`.
  - Added `05_build_fidelity_provider.md` and updated prompt documentation.

### Changed
- `core.discover_input_files` skips already-preprocessed `*_preprocessed.csv` files at `DEBUG` level rather than passing them to `parse_filename`.

## [1.0.0]

### Added
- Initial modular architecture (`core.py`, `preprocess_positions_statements.py`, `providers/__init__.py`, `providers/schwab.py`).
- Charles Schwab single-account positions preprocessing, including Bond price normalization, worthless-equity (`N/A`) filtering, `$CASH` normalization, Decimal-based `Avg Cost` calculation, and atomic no-overwrite CSV writing.
- Standard-library `unittest` suite for core, Schwab, and end-to-end integration.
