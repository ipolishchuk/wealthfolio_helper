"""Unit tests for provider-independent core functionality in core.py."""

from __future__ import annotations

import csv
import logging
import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

import core
from core import (
    FileValidationError,
    FnameInfo,
    HeaderInfo,
    ProcessedStatement,
    WriteStatus,
    build_output_path,
    calc_avg_cost,
    discover_input_files,
    format_decimal,
    is_missing_token,
    parse_decimal,
    process_single_file,
    run_pipeline,
    setup_logger,
    validate_output_data,
    write_csv_atomic_no_overwrite,
)


class _DummyProvider:
    """Minimal provider stub for testing core pipeline and discovery."""

    PROVIDER_NAME = "DummyBroker"

    def __init__(
        self,
        cfg: dict | None = None,
        parse_fn=None,
        process_fn=None,
    ) -> None:
        self._cfg = cfg if cfg is not None else {"mode": "readonly"}
        self._parse_fn = parse_fn
        self._process_fn = process_fn

    def get_config(self) -> dict:
        return dict(self._cfg)

    def parse_filename(self, path: Path, cfg: dict, logger: logging.Logger) -> FnameInfo | None:
        if self._parse_fn is not None:
            return self._parse_fn(path, cfg, logger)
        if not path.name.startswith("stmt_"):
            return None
        return FnameInfo(
            path=path,
            acct_name="Individual",
            stmt_date="2026-11-15",
            stmt_time="160000",
        )

    def process_statement(
        self, finfo: FnameInfo, cfg: dict, logger: logging.Logger
    ) -> ProcessedStatement:
        if self._process_fn is not None:
            return self._process_fn(finfo, cfg, logger)
        header = HeaderInfo(
            acct_name=finfo.acct_name,
            last3="123",
            stmt_date=finfo.stmt_date,
            stmt_time="04:00 PM",
        )
        return ProcessedStatement(
            header=header,
            columns=["Date", "Symbol", "Quantity", "Avg Cost", "Price"],
            rows=[
                {
                    "Date": finfo.stmt_date,
                    "Symbol": "AAPL",
                    "Quantity": "10",
                    "Avg Cost": "150",
                    "Price": "175",
                }
            ],
        )


class TestDecimalHelpers(unittest.TestCase):
    def test_parse_decimal_currency_and_commas(self) -> None:
        self.assertEqual(parse_decimal("$1,234.56"), Decimal("1234.56"))
        self.assertEqual(parse_decimal("1,234.56"), Decimal("1234.56"))

    def test_parse_decimal_negative_and_zero(self) -> None:
        self.assertEqual(parse_decimal("-$1,234.56"), Decimal("-1234.56"))
        self.assertEqual(parse_decimal("-25.5"), Decimal("-25.5"))
        self.assertEqual(parse_decimal("0"), Decimal("0"))
        self.assertEqual(parse_decimal("$0.00"), Decimal("0.00"))
        self.assertFalse(is_missing_token("0"))
        self.assertFalse(is_missing_token(0))

    def test_missing_tokens_and_invalid_strings(self) -> None:
        for tok in ["--", "", "   ", "N/A", "NA", "NONE", "NULL", "n/a", None]:
            self.assertTrue(is_missing_token(tok), f"Expected missing for {tok!r}")
            self.assertIsNone(parse_decimal(tok), f"Expected None for {tok!r}")

        self.assertTrue(is_missing_token("CUSTOM_MISSING", extra_missing=["CUSTOM_MISSING"]))
        self.assertIsNone(
            parse_decimal("CUSTOM_MISSING", extra_missing=["CUSTOM_MISSING"])
        )

        for bad in ["abc", "$12.34.56", "NaN", "nan", "Inf", "-Inf", "Infinity", "-Infinity"]:
            self.assertIsNone(parse_decimal(bad), f"Expected None for {bad!r}")

    def test_format_decimal(self) -> None:
        self.assertEqual(format_decimal(Decimal("12.3400")), "12.34")
        self.assertEqual(format_decimal(Decimal("100.000")), "100")
        self.assertEqual(format_decimal(Decimal("1E+6")), "1000000")
        self.assertEqual(format_decimal(Decimal("1E-5")), "0.00001")
        self.assertEqual(format_decimal(Decimal("0")), "0")
        self.assertEqual(format_decimal(Decimal("-0.00")), "0")
        self.assertEqual(format_decimal(None), "")
        self.assertEqual(format_decimal(Decimal("NaN")), "")
        self.assertEqual(format_decimal(Decimal("Infinity")), "")


class TestAvgCost(unittest.TestCase):
    def setUp(self) -> None:
        self.logger = setup_logger("LOG")

    def test_avg_cost_calculation_rounding_and_trailing_zeros(self) -> None:
        # 100 / 3 = 33.3333... -> 33.333
        self.assertEqual(
            calc_avg_cost("100", "3", "test.csv", "ABC", 1, self.logger),
            "33.333",
        )
        # 10.05 / 2 = 5.025 -> 5.025
        self.assertEqual(
            calc_avg_cost("10.05", "2", "test.csv", "ABC", 2, self.logger),
            "5.025",
        )
        # 10.005 / 2 = 5.0025 -> ROUND_HALF_UP -> 5.003
        self.assertEqual(
            calc_avg_cost("10.005", "2", "test.csv", "ABC", 3, self.logger),
            "5.003",
        )
        # 200 / 4 = 50 (no trailing zeros)
        self.assertEqual(
            calc_avg_cost("$200.00", "4", "test.csv", "ABC", 4, self.logger),
            "50",
        )

    def test_avg_cost_negative_quantity(self) -> None:
        # -500 / -10 = 50
        self.assertEqual(
            calc_avg_cost("-500", "-10", "test.csv", "SHRT", 5, self.logger),
            "50",
        )
        # 500 / -4 = -125
        self.assertEqual(
            calc_avg_cost("500", "-4", "test.csv", "SHRT", 6, self.logger),
            "-125",
        )

    def test_avg_cost_missing_invalid_and_zero_quantity_or_basis(self) -> None:
        with self.assertLogs("positions_preprocessor", level="WARNING") as cm:
            self.assertEqual(calc_avg_cost("100", "0", "test.csv", "ZRO", 1, self.logger), "")
            self.assertEqual(calc_avg_cost("100", "--", "test.csv", "MIS", 2, self.logger), "")
            self.assertEqual(calc_avg_cost("100", "bad", "test.csv", "BAD", 3, self.logger), "")
            self.assertEqual(calc_avg_cost("--", "10", "test.csv", "NOB", 4, self.logger), "")
            self.assertEqual(calc_avg_cost("bad", "10", "test.csv", "EBB", 5, self.logger), "")
        self.assertEqual(len(cm.output), 5)


class TestOutputValidation(unittest.TestCase):
    def setUp(self) -> None:
        self.logger = setup_logger("LOG")

    def test_valid_output_columns_and_rows(self) -> None:
        cols = ["Date", "Symbol", "Quantity", "Avg Cost", "Price", "Extra"]
        rows = [{"Date": "2026-11-15", "Symbol": "AAPL", "Quantity": "1", "Avg Cost": "100", "Price": "110", "Extra": "x"}]
        self.assertEqual(validate_output_data(cols, rows, "in.csv", self.logger), cols)

    def test_invalid_output_schemas(self) -> None:
        valid_row = {"Date": "2026-11-15", "Symbol": "AAPL", "Quantity": "1", "Avg Cost": "100", "Price": "110"}
        # Missing Price
        with self.assertRaises(FileValidationError):
            validate_output_data(["Date", "Symbol", "Quantity", "Avg Cost"], [{"Date": "2026-11-15", "Symbol": "AAPL", "Quantity": "1", "Avg Cost": "100"}], "in.csv", self.logger)
        # Wrong leading order
        with self.assertRaises(FileValidationError):
            validate_output_data(["Date", "Symbol", "Avg Cost", "Quantity", "Price"], [valid_row], "in.csv", self.logger)
        # Duplicate columns
        with self.assertRaises(FileValidationError):
            validate_output_data(["Date", "Symbol", "Quantity", "Avg Cost", "Price", "Price"], [valid_row | {"Price": "110"}], "in.csv", self.logger)
        # Row missing key
        with self.assertRaises(FileValidationError):
            validate_output_data(["Date", "Symbol", "Quantity", "Avg Cost", "Price"], [{"Date": "2026-11-15", "Symbol": "AAPL", "Quantity": "1", "Avg Cost": "100"}], "in.csv", self.logger)
        # Row extra key
        with self.assertRaises(FileValidationError):
            validate_output_data(["Date", "Symbol", "Quantity", "Avg Cost", "Price"], [valid_row | {"Unexpected": "1"}], "in.csv", self.logger)


class TestAtomicWriteAndPipeline(unittest.TestCase):
    def test_atomic_write_skip_existing_and_race_and_cleanup(self) -> None:
        logger = setup_logger("LOG")
        cols = ["Date", "Symbol", "Quantity", "Avg Cost", "Price"]
        rows = [{"Date": "2026-11-15", "Symbol": "AAPL", "Quantity": "2", "Avg Cost": "100", "Price": "120"}]

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "out_preprocessed.csv"
            status = write_csv_atomic_no_overwrite(out_path, cols, rows, "in.csv", logger)
            self.assertEqual(status, WriteStatus.WRITTEN)
            self.assertTrue(out_path.exists())
            with out_path.open("r", encoding="utf-8", newline="") as f:
                parsed = list(csv.reader(f))
            self.assertEqual(parsed, [cols, ["2026-11-15", "AAPL", "2", "100", "120"]])
            leftover_temps = [p for p in Path(tmpdir).iterdir() if p != out_path]
            self.assertEqual(leftover_temps, [])

            # Existing output is not overwritten and logs exact skip message
            out_path.write_text("sentinel\n", encoding="utf-8")
            with self.assertLogs("positions_preprocessor", level="INFO") as cm:
                skip_status = write_csv_atomic_no_overwrite(out_path, cols, rows, "in.csv", logger)
            self.assertEqual(skip_status, WriteStatus.SKIPPED_EXISTS)
            self.assertEqual(out_path.read_text(encoding="utf-8"), "sentinel\n")
            self.assertTrue(any("in.csv -- Output file already exists" in m for m in cm.output))

        # Race condition when destination appears right before os.link
        with tempfile.TemporaryDirectory() as tmpdir:
            race_path = Path(tmpdir) / "race_preprocessed.csv"
            orig_link = os.link

            def racing_link(src, dst):
                Path(dst).write_text("concurrent\n", encoding="utf-8")
                return orig_link(src, dst)

            with mock.patch("core.os.link", side_effect=racing_link):
                race_status = write_csv_atomic_no_overwrite(race_path, cols, rows, "race.csv", logger)
            self.assertEqual(race_status, WriteStatus.SKIPPED_EXISTS)
            self.assertEqual(race_path.read_text(encoding="utf-8"), "concurrent\n")
            self.assertEqual([p for p in Path(tmpdir).iterdir() if p != race_path], [])

        # Failure during write removes temp file and leaves no partial destination
        with tempfile.TemporaryDirectory() as tmpdir:
            fail_path = Path(tmpdir) / "fail_preprocessed.csv"
            with mock.patch("core.csv.DictWriter.writerow", side_effect=RuntimeError("boom")):
                with self.assertRaises(FileValidationError):
                    write_csv_atomic_no_overwrite(fail_path, cols, rows, "fail.csv", logger)
            self.assertFalse(fail_path.exists())
            self.assertEqual(list(Path(tmpdir).iterdir()), [])

    def test_discovery_sorting_non_csv_invalid_fname_and_bad_dir(self) -> None:
        logger = setup_logger("LOG")
        provider = _DummyProvider()
        cfg = provider.get_config()

        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            (d / "notes.txt").write_text("ignore", encoding="utf-8")
            (d / "stmt_b.csv").write_text("b", encoding="utf-8")
            (d / "ignore_me.csv").write_text("x", encoding="utf-8")
            (d / "stmt_a.csv").write_text("a", encoding="utf-8")

            found = discover_input_files(d, cfg, provider.parse_filename, logger)
            self.assertEqual([f.path.name for f in found], ["stmt_a.csv", "stmt_b.csv"])

        with tempfile.TemporaryDirectory() as tmpdir:
            missing_dir = Path(tmpdir) / "does_not_exist"
            with self.assertRaises(FileValidationError):
                discover_input_files(missing_dir, cfg, provider.parse_filename, logger)

    def test_discovery_skips_preprocessed_files_without_error(self) -> None:
        logger = core.setup_logger("DEBUG")

        def dummy_parse(path: Path, cfg: dict, log: logging.Logger) -> core.FnameInfo:
            if not path.name.startswith("valid_"):
                raise core.FileValidationError(f"{path.name}: Invalid filename")
            return core.FnameInfo(
                path=path,
                acct_name="Individual",
                stmt_date="2026-11-20",
                stmt_time="161500",
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            in_dir = Path(tmpdir)
            (in_dir / "valid_stmt.csv").write_text("x\n", encoding="utf-8")
            (
                in_dir / "Individual-Positions-2026-11-20-161500_Individual_358_preprocessed.csv"
            ).write_text("x\n", encoding="utf-8")

            with self.assertLogs("positions_preprocessor", level="DEBUG") as cm:
                found = core.discover_input_files(in_dir, {}, dummy_parse, logger)

        self.assertEqual([f.path.name for f in found], ["valid_stmt.csv"])
        error_logs = [msg for msg in cm.output if msg.startswith("ERROR:")]
        self.assertEqual(error_logs, [])

    def test_pipeline_per_file_error_continues_and_debug_matches_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir_log, tempfile.TemporaryDirectory() as tmpdir_dbg:
            for base, mode in [(tmpdir_log, "LOG"), (tmpdir_dbg, "DEBUG")]:
                p_dir = Path(base) / "DummyBroker"
                p_dir.mkdir(parents=True)
                (p_dir / "stmt_1_bad.csv").write_text("bad", encoding="utf-8")
                (p_dir / "stmt_2_good.csv").write_text("good", encoding="utf-8")

                def flaky_process(finfo: FnameInfo, cfg: dict, lg: logging.Logger) -> ProcessedStatement:
                    if "bad" in finfo.path.name:
                        raise FileValidationError("Simulated bad row")
                    return _DummyProvider().process_statement(finfo, cfg, lg)

                prov = _DummyProvider(process_fn=flaky_process)
                with mock.patch("providers.get_provider", return_value=prov):
                    rc = run_pipeline(prov, Path(base), mode)
                self.assertEqual(rc, 0)
                self.assertFalse((p_dir / "stmt_1_bad_Individual_123_preprocessed.csv").exists())
                self.assertTrue((p_dir / "stmt_2_good_Individual_123_preprocessed.csv").exists())

            out_log = (Path(tmpdir_log) / "DummyBroker" / "stmt_2_good_Individual_123_preprocessed.csv").read_text(encoding="utf-8")
            out_dbg = (Path(tmpdir_dbg) / "DummyBroker" / "stmt_2_good_Individual_123_preprocessed.csv").read_text(encoding="utf-8")
            self.assertEqual(out_log, out_dbg)


class TestCusipValidation(unittest.TestCase):
    def test_valid_cusips(self) -> None:
        for cusip in ("037833100", "594918104", "912828ZT0", "912828YV6", "912810TT5", " 912828zt0 "):
            with self.subTest(cusip=cusip):
                self.assertTrue(core.is_valid_cusip(cusip))

    def test_invalid_cusips(self) -> None:
        for bad in (None, "", "AAPL", "912828ZT1", "912828ZT00", "12345678X", "912828$T0"):
            with self.subTest(bad=bad):
                self.assertFalse(core.is_valid_cusip(bad))

if __name__ == "__main__":
    unittest.main()
