This is Prompt 3 of 4 in the Modular Brokerage Positions Preprocessor package. Run it after Prompts 1 and 2. It implements the CLI and provider registry. The requirements for this task are in this file; no original script or prompt is required.

# Prompt 3 — Build the CLI entry point and provider registration

You are an experienced Python developer. Implement the command-line interface and provider registry for the modular brokerage positions CSV preprocessor.

Create or update only:
- `preprocess_positions_statements.py`
- `providers/__init__.py`

Do not rewrite `core.py` or `providers/schwab.py` unless a genuine interface incompatibility prevents integration. If one exists, identify it and propose the smallest necessary change instead of silently changing unrelated behavior.

This prompt contains the requirements needed for this task; do not rely on the original monolithic script or prompt.

## 1. Project structure

```text
positions_preprocessor/
├── preprocess_positions_statements.py
├── core.py
├── providers/
│   ├── __init__.py
│   └── schwab.py
└── tests/
```

## 2. Provider registry

In `providers/__init__.py`, register currently supported providers.

Initially:
- `Schwab` → `providers.schwab`

Expose a function such as:

```python
def get_provider(name: str):
    ...
```

Requirements:
- Provider names are matched consistently and predictably.
- The supported provider name presented to the user remains `Schwab`.
- Unsupported names produce a descriptive error listing supported providers.
- Do not register Fidelity or Interactive Brokers until their provider modules actually exist and implement the agreed interface.
- The registry must make adding a future provider straightforward: create a provider module and add one registry entry.
- Do not put provider-specific parsing or transformation logic in the registry.

Each provider module must expose:
- `PROVIDER_NAME`
- `get_config()`
- `parse_filename(path, cfg, logger)`
- `process_statement(finfo, cfg, logger)`

## 3. CLI behavior

The executable script must be named:

`preprocess_positions_statements.py`

Accept these command-line parameters:

1. `provider` — required positional argument. Currently supported: `Schwab`.
2. `work_dir` — optional positional argument. If omitted, use the current working directory.
3. `--verbosity` — optional; choices `LOG` and `DEBUG`; default `LOG`.

Input and output files are located in:

`WORK_DIR/Provider`

For example, with provider `Schwab`, the input/output directory is `WORK_DIR/Schwab`.

The CLI must:
- Parse arguments with `argparse`.
- Resolve `WORK_DIR` to a `Path`.
- Call the provider registry (`providers.get_provider(args.provider)`).
- Catch `ValueError` from `get_provider()` for unsupported providers, emit the concise descriptive error message (without an unhandled traceback, using `core.setup_logger(args.verbosity)` or standard output/error), and return exit code `1`.
- Call the generic `core.run_pipeline(provider_module, work_dir, verbosity)`.
- Return the pipeline's exit status.
- Use a proper `if __name__ == "__main__":` entry point and `raise SystemExit(main())`.
- Be executable as a script.

Do not put processing logic in the CLI. It should remain a thin entry point.

## 4. Logging and error behavior

- `LOG` is the default.
- `DEBUG` must provide detailed diagnostics without changing behavior.
- Unsupported provider errors must be caught cleanly in the CLI, printed as a concise descriptive message without a Python traceback, and return exit code `1`.
- A fatal setup error should return a nonzero exit code.
- Individual file errors should be logged by core and should not stop processing later files.

## 5. Future providers

The registry should be the only place where a provider is registered. Adding Fidelity or Interactive Brokers later should not require changes to generic processing logic.

Do not invent their configurations or transformations now.

## 6. Prompt 3 deliverables

Return:
- The complete `preprocess_positions_statements.py`.
- The complete `providers/__init__.py`.
- A concise explanation of CLI and registry behavior.
- Assumptions, if any.
- Tests actually executed and their results. Do not claim tests passed unless run.

---
