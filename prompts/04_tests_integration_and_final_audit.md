This is Prompt 4 of 4 in the Modular Brokerage Positions Preprocessor package. Run it after Prompts 1–3. It tests, integrates, and audits the complete project. The functional specification is included in this file; no original script or prompt is required.

# Prompt 4 — Build tests, integrate, and audit the complete project

You are an experienced Python developer and software tester. Verify and complete the modular brokerage positions CSV preprocessor.

The project should have this structure:

```text
positions_preprocessor/
├── preprocess_positions_statements.py
├── core.py
├── providers/
│   ├── __init__.py
│   └── schwab.py
└── tests/
    ├── __init__.py
    ├── test_core.py
    ├── test_schwab.py
    └── test_integration.py
```

The complete functional specification is included below. Do not rely on the original monolithic script or prompt.

Do not unnecessarily rewrite working production modules. First inspect the existing project, run tests, identify actual defects or missing requirements, and make the smallest focused corrections. Do not change behavior merely for stylistic preference.

## 1. Testing approach

Use Python's standard-library `unittest` unless there is a compelling reason to use an already-installed test framework. Tests must be repeatable and must not depend on real brokerage files or external services.

Use temporary directories and generated CSV fixtures. Keep test fixtures readable and representative.

Tests must cover the generic core, Schwab provider, CLI/registry integration, and end-to-end file processing.

## 2. Core tests

Test:

### Decimal helpers
- `$1,234.56` parses as Decimal `1234.56`.
- `1,234.56` parses correctly.
- Negative numbers remain negative.
- `--`, blank, whitespace, `N/A`, `NA`, `NONE`, `NULL`, and configured missing tokens are missing.
- Zero remains numeric zero, not missing.
- Invalid numeric strings return `None`.
- NaN and Infinity are rejected.
- Formatting removes unnecessary trailing zeros.
- Formatting does not use scientific notation.
- Formatting zero returns `0`, not blank or `-0`.

### Average Cost
- Correct `Cost Basis / Quantity` calculation.
- Rounding to at most three decimal places with `ROUND_HALF_UP`.
- Unnecessary trailing zeros are removed.
- Negative quantities are handled mathematically.
- Missing or invalid Quantity produces blank Avg Cost and warning.
- Zero Quantity produces blank Avg Cost and warning without division-by-zero.
- Missing or invalid Cost Basis produces blank Avg Cost and warning.
- NaN/Infinity are never emitted.

### Output validation
- Required columns are enforced.
- First four columns are exactly `Date`, `Symbol`, `Quantity`, `Avg Cost`.
- Duplicate output columns are rejected.
- Rows with missing or extra keys are rejected.

### Atomic writing
- A complete CSV is written correctly.
- Existing output is not overwritten.
- Existing output produces the exact skip message.
- A destination-creation race is handled safely.
- A temporary file is removed after success.
- A temporary file is removed after failure.
- No partial final destination is left after a simulated failure.

### Generic discovery and pipeline
- CSV candidates are sorted by filename.
- Non-CSV files are ignored.
- Invalid filenames are logged and skipped.
- An invalid input directory is a fatal setup error.
- A file-level error for one file does not stop later files.
- LOG and DEBUG modes work and DEBUG does not alter processing behavior.

## 3. Schwab tests

### Filename and statement header
- Valid `Individual` filename.
- Valid `Join` and other non-empty account-name filenames (e.g., `IRA`, `Roth_IRA`) — verify no hardcoded account-type allowlist rejects valid account names.
- Invalid filename pattern.
- Invalid calendar date.
- Invalid six-digit timestamp.
- Valid statement header.
- Header with unquoted comma after `ET`.
- Optional enclosing quotes around the first physical line.
- Invalid header time/date.
- Filename/header account type mismatch.
- Filename/header date mismatch.
- Correct extraction of the last three account digits.

### CSV layout and source columns
- Correct removal of the first two records and final record.
- Insufficient records.
- Required columns present in a non-fixed order.
- Missing required column.
- Duplicate non-empty source column.
- Empty filler header with only missing/blank values is ignored.
- Empty filler header containing real data rejects the file.
- Trailing blank columns do not cause false structural errors.
- Unexpected extra non-empty fields reject the entire file.
- Malformed CSV rejects the file.

### Exclusions and cash
- `excluded_symbols` starts empty.
- With an empty list, no symbol is excluded by that rule.
- An explicitly configured symbol is excluded.
- Excluded-symbol filtering is separate from the worthless-equity filter.
- Rows with Price `N/A` are excluded after whitespace trimming.
- The exact explanatory code comments for worthless equities are present near the filter.
- Cash row is identified by original Symbol `Cash & Cash Investments`.
- Cash Symbol becomes `$CASH`.
- Cash Quantity is taken from Market Value.
- Cash Price is `1`.
- Cash Market Value is blank.
- Cash Avg Cost is blank.
- Invalid/missing cash market value results in blank Quantity and a warning.

### Bond identification
- A row qualifies only if both conditions are met:
  1. Description contains any configured substring.
  2. Asset Type equals `Fixed Income`.
- The configured substring may appear anywhere in Description; it need not be a prefix.
- Exact/case-sensitive matching works when configured.
- Case-insensitive matching works when configured.
- A non-Fixed-Income row with a matching Description is not normalized.
- A Fixed Income row without a matching Description is not normalized.
- Non-Bond asset classes remain unchanged.
- The initial substring list contains `US TREASURIES `.
- Bond matching values are read from provider configuration, not hardcoded in core.

### Bond transformations
- Bond Quantity remains unchanged; no multiplier or divisor is applied.
- Bond Price is divided by 100 using Decimal.
- Example: `68.01` becomes `0.6801`.
- No unnecessary price rounding or truncation occurs.
- Non-Bond Price remains unchanged.
- Invalid/missing Bond Price produces a warning and does not invent a normalized value.
- Bond Avg Cost is `Cost Basis / unchanged Quantity`.
- Bond Avg Cost follows the shared at-most-three-decimal `ROUND_HALF_UP` rule.
- Missing, invalid, or zero Bond Quantity leaves Avg Cost blank with a warning.
- Missing or invalid Bond Cost Basis leaves Avg Cost blank with a warning.

### Other row transformations
- `Qty (Quantity)` is renamed to `Quantity`.
- Date is populated from the statement date in ISO format.
- Ordinary Quantity values are parsed/formatted consistently.
- Ordinary Price remains unchanged.
- Ordinary Avg Cost uses `Cost Basis / Quantity`.
- Missing Symbol causes the row to be skipped with a warning.
- Missing/invalid numeric values do not become zero.
- Negative values are preserved.
- Output rows conform to the output schema.

### Output order
- The first four columns are exactly:
  `Date, Symbol, Quantity, Avg Cost`
- All remaining columns retain their relative source order after applicable renaming and filtering.
- Price remains in the output.
- No duplicate output columns exist, and an unexpected source layout that already contains `Date`, `Avg Cost`, or `Quantity` is detected and rejected as an invalid/duplicate output schema.

## 4. End-to-end integration tests

Create representative Schwab CSV fixtures that include:
- The first statement-description physical line with the unquoted comma.
- The second introductory record.
- The positions header.
- Multiple position rows.
- The final footer record.
- At least one cash position.
- At least one qualifying Bond.
- At least one non-Bond Fixed Income position.
- At least one ordinary equity or other asset.
- At least one row filtered by Price `N/A`.
- Optional blank filler columns.

Verify:
- Running the CLI for Schwab processes matching input files.
- Output filename follows:
  `INPUT_FILENAME_WITHOUT_EXTENSION_ACCOUNT_TYPE_LAST3_preprocessed.csv`
- Output is written in the provider directory.
- Output is valid CSV.
- Output values and column order are correct.
- Existing output is not overwritten.
- One invalid input does not stop a later valid input.
- LOG and DEBUG modes both work.
- Passing an unsupported provider to the CLI prints a concise error without a traceback and returns a nonzero exit code (`1`).

## 5. Architecture and separation audit

Inspect the project and verify:
- `core.py` contains no Schwab-specific rules, names, column labels, filename patterns, or Bond matching strings.
- `providers/schwab.py` contains Schwab-specific parsing and transformation logic.
- `preprocess_positions_statements.py` is a thin CLI entry point.
- `providers/__init__.py` contains the provider registry only.
- Provider-specific configuration is passed explicitly and treated as read-only.
- No per-file data is stored in global variables.
- Core does not branch on provider name.
- Generic helpers are not duplicated in the Schwab module.
- The provider interface is consistent.
- Adding a provider requires a provider module and registry entry, not a rewrite of core.

## 6. Current behavior that must be preserved

The modular implementation must preserve these application behaviors:
- Input directory is `WORK_DIR/Provider`.
- `WORK_DIR` defaults to the current working directory.
- Provider is a required CLI argument.
- Verbosity choices are `LOG` and `DEBUG`; default is `LOG`.
- Candidate CSV files are sorted by filename.
- Invalid candidate filenames are reported and skipped.
- Each file is processed independently.
- Output file naming uses input stem, statement-header account type (with whitespace and path separators normalized to `_`), account suffix (`acct_suffix` when non-empty, otherwise `last3`), and `_preprocessed.csv`.
- Existing outputs are never overwritten.
- Output is written atomically using a same-directory temporary file and a no-replace final creation operation.
- A file-level error produces no output for that file and does not stop the batch.
- An invalid Symbol causes that row to be skipped.
- Extra non-empty CSV fields beyond the expected structure invalidate the file.
- Invalid Cost Basis retains an otherwise valid row, leaves Avg Cost blank, and produces a warning.
- Cash does not receive Avg Cost.
- Decimal arithmetic is used for financial calculations.
- Avg Cost is rounded to at most three decimal places using `ROUND_HALF_UP`, without unnecessary trailing zeros.
- Bond Price normalization is applied only to rows meeting both configured identification conditions.
- Bond Quantity is unchanged.
- Non-Bond Price is unchanged.

## 7. Code optimization

If there are inefficiencies such as redundancies, unnecessary repetitions, or complexities:
- Optimize without changing functionality.
- Do not add abstractions that make the project harder to understand.
- Preserve module boundaries.
- Avoid unnecessary object-oriented complexity.
- If no meaningful optimization is needed, state that explicitly.

## 8. Final audit and deliverables

Before reporting completion:
1. Run syntax/compile checks on all Python modules.
2. Run the complete automated test suite.
3. Run at least one end-to-end CLI test using a generated Schwab CSV fixture.
4. Inspect the final output CSV and verify values and column order.
5. Confirm that the output no-overwrite behavior works.
6. Report any tests that could not be run and why.

Deliver:
- The complete contents of every new or changed file, not diffs alone.
- The final project tree.
- A concise explanation of module responsibilities and provider interface.
- Significant implementation decisions and assumptions.
- Exact test commands executed and actual results.
- Any known limitations.

Never claim that a test passed unless it was actually executed. Do not omit a failing test; explain the failure and whether it was corrected.
