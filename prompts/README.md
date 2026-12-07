# Modular Brokerage Positions Preprocessor — Prompt Package

## What this package contains

This package contains four separate, self-contained Markdown prompt files for building and maintaining a modular brokerage positions CSV preprocessor. It also includes this README, which explains the intended project structure, execution order, and maintenance workflow.

**You do not need to upload or refer to the original `Wealthfolio_Prompt.pdf` or monolithic Python script.** The prompts contain the functional requirements needed for their respective tasks.

## Files in this package

| File | Purpose | When to run |
|---|---|---|
| `01_build_shared_core.md` | Builds the provider-independent processing foundation in `core.py`. | First, for a new project; when changing shared processing rules. |
| `02_build_schwab_provider.md` | Implements Schwab-specific configuration, parsing, validation, and transformations in `providers/schwab.py`. | After Prompt 1; when changing Schwab-specific behavior. |
| `03_build_cli_and_provider_registry.md` | Implements the command-line entry point and provider registry. | After Prompts 1 and 2; when changing CLI behavior or provider registration. |
| `04_tests_integration_and_final_audit.md` | Creates/runs tests, checks integration, and audits the complete project against the requirements. | After Prompts 1–3, and after material maintenance changes. |

## Intended project structure

The prompts build the following project:

```text
positions_preprocessor/
├── preprocess_positions_statements.py
├── core.py
├── providers/
│   ├── __init__.py
│   └── schwab.py
├── prompts/
│   ├── README.md
│   ├── 01_build_shared_core.md
│   ├── 02_build_schwab_provider.md
│   ├── 03_build_cli_and_provider_registry.md
│   └── 04_tests_integration_and_final_audit.md
└── tests/
    ├── __init__.py
    ├── test_core.py
    ├── test_schwab.py
    └── test_integration.py
```

### Module responsibilities

- **`core.py`** — Shared, provider-independent data structures, numeric helpers, logging, generic discovery and processing workflow, output validation, output naming, and safe atomic writing.
- **`providers/schwab.py`** — Schwab-specific configuration, filename/header parsing, CSV layout handling, column validation, and row transformations.
- **`providers/__init__.py`** — Registry of supported providers. Schwab is the initial provider.
- **`preprocess_positions_statements.py`** — CLI argument parsing, provider selection, working-directory resolution, and application entry point.
- **`tests/`** — Unit and integration tests for shared behavior, Schwab behavior, and the end-to-end workflow.

The core must remain provider-independent. A future provider should normally be added as a new module under `providers/`, with its own tests and a registry entry, rather than by adding provider-specific branches to `core.py`.

## How to use the package to build the project

1. Create a project folder named `positions_preprocessor`.
2. Open a new ChatGPT conversation (or a coding environment with an LLM).
3. Submit the complete contents of `01_build_shared_core.md`. Review and save the resulting `core.py`.
4. Submit the complete contents of `02_build_schwab_provider.md`. Review and save `providers/schwab.py`.
5. Submit the complete contents of `03_build_cli_and_provider_registry.md`. Review and save the CLI and registry files.
6. Submit the complete contents of `04_tests_integration_and_final_audit.md`. Have the model inspect the actual files, run the tests, correct genuine defects, and report the exact test results.
7. Keep the four prompt files with the project. They are the maintained specifications for future changes.

Run each prompt as a separate task, in order. When submitting a prompt, include the entire file contents rather than just its filename; this ensures the prompt remains usable even if the package is moved or the conversation is new.

## How to maintain the project later

Use the prompt that governs the part being changed:

- Shared calculations, numeric parsing, generic CSV workflow, logging, output validation, or safe writing: **Prompt 1**.
- Schwab filename/header rules, Schwab CSV parsing, Schwab column handling, cash treatment, worthless-equity filtering, or Bond normalization: **Prompt 2**.
- CLI arguments, provider selection, or provider registration: **Prompt 3**.
- Regression tests, integration checks, or a full requirements audit: **Prompt 4**.
- Shared calculations, numeric parsing, CUSIP validation, generic CSV workflow, logging, output validation, or safe writing: **Prompt 1**.

For any change that could affect more than one module, first update the relevant implementation prompt(s), then run Prompt 4 against the complete project. Do not ask the model to rewrite unrelated modules. Require complete contents of changed files, not patches alone, and require actual test results.

## Important implementation principles captured by the prompts

- Preserve the existing Schwab processing behavior and output format specified in the prompt files.
- Keep provider-specific rules and configuration inside the provider module.
- Pass provider configuration explicitly and treat it as read-only.
- Do not store per-file processing state in globals.
- Use `Decimal` for financial calculations.
- Process input files independently so one bad file does not stop the batch.
- Never overwrite an existing output file.
- Write output safely and atomically.
- Distinguish recoverable row-level issues from file-level structural errors.
- Do not claim tests passed unless they were actually executed.

## File format

The prompt files are plain UTF-8 Markdown (`.md`). They can be opened in a text editor, copied into ChatGPT, or maintained in a Git repository alongside the code.
