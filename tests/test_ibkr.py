"""Unit tests for the Interactive Brokers (IBKR) positions provider."""

from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path

import core
from providers import ibkr


def _make_test_logger() -> tuple[logging.Logger, list[logging.LogRecord]]:
    """Create an isolated logger with an in-memory record collector."""
    logger = logging.getLogger(f"test_ibkr_{id(object())}")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    records: list[logging.LogRecord] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logger.handlers.clear()
    logger.addHandler(_ListHandler())
    return logger, records


class TestIBKRProvider(unittest.TestCase):
    """Comprehensive unit tests for providers.ibkr."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.logger, self.records = _make_test_logger()
        self.cfg = ibkr.get_config()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_csv(self, name: str, content: str, encoding: str = "utf-8-sig") -> Path:
        path = self.tmp_dir / name
        path.write_text(content, encoding=encoding)
        return path

    def _process(
        self, name: str, content: str, cfg: dict | None = None
    ) -> list[core.ProcessedStatement]:
        path = self._write_csv(name, content)
        use_cfg = self.cfg if cfg is None else cfg
        finfo = ibkr.parse_filename(path, use_cfg, self.logger)
        return ibkr.process_statements(finfo, use_cfg, self.logger)

    # --- Configuration ---

    def test_get_config_returns_deepcopy_and_defaults(self) -> None:
        cfg1 = ibkr.get_config()
        cfg2 = ibkr.get_config()
        self.assertEqual(ibkr.PROVIDER_NAME, "IBKR")
        self.assertEqual(cfg1["excluded_symbols"], [])
        self.assertEqual(cfg1["missing_tokens"], ["--", "N/A", "n/a"])
        self.assertEqual(cfg1["src_mark_price"], "MarkPrice")

        cfg1["excluded_symbols"].append("TSLA")
        cfg1["missing_tokens"].append("CUSTOM")
        self.assertEqual(cfg2["excluded_symbols"], [])
        self.assertEqual(cfg2["missing_tokens"], ["--", "N/A", "n/a"])

    # --- Filename parsing ---

    def test_parse_filename_valid(self) -> None:
        p = self.tmp_dir / "IBKR_Positions_20261203.csv"
        finfo = ibkr.parse_filename(p, self.cfg, self.logger)
        self.assertEqual(finfo.path, p)
        self.assertEqual(finfo.acct_name, "ALL")
        self.assertEqual(finfo.stmt_date, "")
        self.assertEqual(finfo.stmt_time, "00:00:00")

    def test_parse_filename_rejects_invalid_and_whitespace_stem(self) -> None:
        for bad_name in ["   .csv", ".csv", "positions.txt", "positions.CSV"]:
            with self.subTest(bad_name=bad_name):
                with self.assertRaises(core.FileValidationError):
                    ibkr.parse_filename(self.tmp_dir / bad_name, self.cfg, self.logger)

    # --- Multi-account interleaved Cash + Equity parsing ---

    def test_multi_account_interleaved_cash_and_equity_with_mark_price(self) -> None:
        csv_text = (
            "ReportDate,CurrencyPrimary,Cash,ClientAccountID,AccountAlias\n"
            '20261203,USD,"$12,345.67",U1234567,Taxable\n'
            "\n"
            "ClientAccountID,AccountAlias,ReportDate,Symbol,Quantity,CostBasisPrice,MarkPrice\n"
            'U1234567,Taxable,20261203,AAPL,"1,000",$150.2500,195.50\n'
            "U999-8888,,20261203,MSFT,50,310.10,420.00\n"
            "\n"
            "AccountAlias,ClientAccountID,Cash,CurrencyPrimary,ReportDate\n"
            ",U999-8888,500.00,EUR,20261203\n"
        )
        stmts = self._process("ibkr_export.csv", csv_text)
        self.assertEqual(len(stmts), 2)

        # Account 1: Taxable (...567)
        s1 = stmts[0]
        self.assertEqual(s1.header.acct_name, "Taxable")
        self.assertEqual(s1.header.last3, "567")
        self.assertIsNone(s1.header.acct_suffix)
        self.assertEqual(s1.header.stmt_date, "2026-12-03")
        self.assertEqual(s1.columns[:4], ["Date", "Symbol", "Quantity", "Avg Cost"])
        self.assertIn("Price", s1.columns)
        self.assertIn("CurrencyPrimary", s1.columns)
        self.assertNotIn("CostBasisPrice", s1.columns)
        self.assertNotIn("MarkPrice", s1.columns)

        self.assertEqual(len(s1.rows), 2)
        cash_row, eq_row = s1.rows[0], s1.rows[1]
        self.assertEqual(cash_row["Date"], "2026-12-03")
        self.assertEqual(cash_row["Symbol"], "$CASH")
        self.assertEqual(cash_row["Quantity"], "12345.67")
        self.assertEqual(cash_row["Price"], "1")
        self.assertEqual(cash_row["Avg Cost"], "")
        self.assertEqual(cash_row["Cash"], "")
        self.assertEqual(cash_row["CurrencyPrimary"], "USD")

        self.assertEqual(eq_row["Date"], "2026-12-03")
        self.assertEqual(eq_row["Symbol"], "AAPL")
        self.assertEqual(eq_row["Quantity"], "1000")
        self.assertEqual(eq_row["Avg Cost"], "150.25")
        self.assertEqual(eq_row["Price"], "195.5")
        self.assertEqual(eq_row["CurrencyPrimary"], "")

        # Account 2: fallback to ClientAccountID ("U999-8888"), last3 = "888"
        s2 = stmts[1]
        self.assertEqual(s2.header.acct_name, "U999-8888")
        self.assertEqual(s2.header.last3, "888")
        self.assertIsNone(s2.header.acct_suffix)
        self.assertEqual(len(s2.rows), 2)
        self.assertEqual(s2.rows[0]["Symbol"], "MSFT")
        self.assertEqual(s2.rows[0]["Avg Cost"], "310.1")
        self.assertEqual(s2.rows[0]["Price"], "420")
        self.assertEqual(s2.rows[1]["Symbol"], "$CASH")
        self.assertEqual(s2.rows[1]["Quantity"], "500")
        self.assertEqual(s2.rows[1]["CurrencyPrimary"], "EUR")

        # Validate output passes core.validate_output_data
        for stmt in stmts:
            core.validate_output_data(stmt.columns, stmt.rows, "ibkr_export.csv", self.logger)

    def test_cash_only_and_equity_only_accounts_without_mark_price(self) -> None:
        csv_text = (
            "ReportDate,CurrencyPrimary,Cash,ClientAccountID,AccountAlias\n"
            "20261203,USD,250.50,U1111111,CashOnly\n"
            "ReportDate,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias\n"
            "20261203,VTI,10,220.45,U2222222,EqOnly\n"
        )
        stmts = self._process("split.csv", csv_text)
        self.assertEqual(len(stmts), 2)

        cash_stmt, eq_stmt = stmts[0], stmts[1]
        self.assertEqual(cash_stmt.header.acct_name, "CashOnly")
        self.assertEqual(cash_stmt.rows[0]["Price"], "1")
        self.assertEqual(cash_stmt.rows[0]["Quantity"], "250.5")

        self.assertEqual(eq_stmt.header.acct_name, "EqOnly")
        self.assertEqual(eq_stmt.rows[0]["Symbol"], "VTI")
        self.assertEqual(eq_stmt.rows[0]["Avg Cost"], "220.45")
        self.assertEqual(eq_stmt.rows[0]["Price"], "")
        self.assertEqual(eq_stmt.rows[0]["CurrencyPrimary"], "")

    def test_cash_and_avg_cost_decimal_precision_rounding(self) -> None:
        csv_text = (
            "ReportDate,CurrencyPrimary,Cash,ClientAccountID,AccountAlias\n"
            "20261203,USD,12345.675,U1234567,Acct1\n"
            "20261203,EUR,500.004,U2345678,Acct2\n"
            "ReportDate,Symbol,Quantity,CostBasisPrice,MarkPrice,ClientAccountID,AccountAlias\n"
            "20261203,AAPL,10,150.2545,195.5555,U1234567,Acct1\n"
            "20261203,MSFT,5,310.1004,420.1234,U1234567,Acct1\n"
            "20261203,VTI,2,200.5000,250.00,U2345678,Acct2\n"
        )
        stmts = self._process("precision.csv", csv_text)
        self.assertEqual(len(stmts), 2)

        by_acct = {s.header.acct_name: s.rows for s in stmts}

        # Acct1: Cash rounded half-up to max 2 decimals; Avg Cost rounded half-up to max 3 decimals
        acct1_by_sym = {r["Symbol"]: r for r in by_acct["Acct1"]}
        self.assertEqual(acct1_by_sym["$CASH"]["Quantity"], "12345.68")
        self.assertEqual(acct1_by_sym["AAPL"]["Avg Cost"], "150.255")
        self.assertEqual(acct1_by_sym["AAPL"]["Price"], "195.5555")
        self.assertEqual(acct1_by_sym["MSFT"]["Avg Cost"], "310.1")

        # Acct2: trailing zeros stripped after rounding
        acct2_by_sym = {r["Symbol"]: r for r in by_acct["Acct2"]}
        self.assertEqual(acct2_by_sym["$CASH"]["Quantity"], "500")
        self.assertEqual(acct2_by_sym["VTI"]["Avg Cost"], "200.5")

    def test_bonds_not_altered(self) -> None:
        csv_text = (
            "ReportDate,Symbol,Quantity,CostBasisPrice,MarkPrice,ClientAccountID,AccountAlias\n"
            "20261203,912828YV6,10000,98.50,99.25,U1234567,BondAcct\n"
        )
        stmts = self._process("bonds.csv", csv_text)
        row = stmts[0].rows[0]
        self.assertEqual(row["Quantity"], "10000")
        self.assertEqual(row["Avg Cost"], "98.5")
        self.assertEqual(row["Price"], "99.25")

    def test_excluded_symbols_and_missing_symbol_warning(self) -> None:
        cfg = ibkr.get_config()
        cfg["excluded_symbols"] = ["SKIPME"]
        csv_text = (
            "ReportDate,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias\n"
            "20261203,,10,100,U1234567,Main\n"
            "20261203,SKIPME,5,50,U1234567,Main\n"
            "20261203,NVDA,2,120.5,U1234567,Main\n"
        )
        stmts = self._process("exclusions.csv", csv_text, cfg=cfg)
        self.assertEqual(len(stmts), 1)
        self.assertEqual(len(stmts[0].rows), 1)
        self.assertEqual(stmts[0].rows[0]["Symbol"], "NVDA")

        warnings = [r.getMessage() for r in self.records if r.levelno == logging.WARNING]
        self.assertTrue(any("Missing Symbol" in msg and "row 2" in msg for msg in warnings))

    def test_row_level_warnings_retain_rows_with_blank_fields(self) -> None:
        csv_text = (
            "ReportDate,CurrencyPrimary,Cash,ClientAccountID,AccountAlias\n"
            "20261203,USD,BAD_CASH,U1234567,Main\n"
            "ReportDate,Symbol,Quantity,CostBasisPrice,MarkPrice,ClientAccountID,AccountAlias\n"
            "20261203,AAPL,BAD_QTY,--,N/A,U1234567,Main\n"
            "20261203,MSFT,10,BAD_CBP,BAD_MP,U1234567,Main\n"
        )
        stmts = self._process("warnings.csv", csv_text)
        rows = stmts[0].rows
        self.assertEqual(len(rows), 3)

        # Cash row retained with blank Quantity
        self.assertEqual(rows[0]["Symbol"], "$CASH")
        self.assertEqual(rows[0]["Quantity"], "")
        self.assertEqual(rows[0]["Price"], "1")

        # AAPL: invalid Quantity -> blank + warn; missing tokens for CostBasisPrice/MarkPrice -> blank
        self.assertEqual(rows[1]["Symbol"], "AAPL")
        self.assertEqual(rows[1]["Quantity"], "")
        self.assertEqual(rows[1]["Avg Cost"], "")
        self.assertEqual(rows[1]["Price"], "")

        # MSFT: invalid CostBasisPrice & MarkPrice -> blank + warn
        self.assertEqual(rows[2]["Symbol"], "MSFT")
        self.assertEqual(rows[2]["Quantity"], "10")
        self.assertEqual(rows[2]["Avg Cost"], "")
        self.assertEqual(rows[2]["Price"], "")

        warnings = [r.getMessage() for r in self.records if r.levelno == logging.WARNING]
        self.assertGreaterEqual(len(warnings), 4)

    def test_blank_filler_header_ignored_when_empty_or_missing_tokens(self) -> None:
        csv_text = (
            "ReportDate,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias,\n"
            "20261203,AAPL,10,150,U1234567,Main,--\n"
        )
        stmts = self._process("filler.csv", csv_text)
        self.assertEqual(len(stmts), 1)
        self.assertNotIn("", stmts[0].columns)

    # --- Structural FileValidationError cases ---

    def test_empty_and_whitespace_files_raise(self) -> None:
        for content in ["", "   \n\t\n"]:
            with self.assertRaises(core.FileValidationError):
                self._process("empty.csv", content)

    def test_invalid_utf8_raises(self) -> None:
        path = self.tmp_dir / "bad_utf8.csv"
        path.write_bytes(b"\xff\xfe\x00\x00")
        finfo = ibkr.parse_filename(path, self.cfg, self.logger)
        with self.assertRaises(core.FileValidationError):
            ibkr.process_statements(finfo, self.cfg, self.logger)

    def test_malformed_csv_nul_byte_raises(self) -> None:
        path = self.tmp_dir / "nul.csv"
        path.write_text(
            "ReportDate,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias\n"
            "20261203,AAPL\x00,10,100,U1234567,Main\n",
            encoding="utf-8",
        )
        finfo = ibkr.parse_filename(path, self.cfg, self.logger)
        with self.assertRaises(core.FileValidationError):
            ibkr.process_statements(finfo, self.cfg, self.logger)

    def test_unrecognized_header_and_missing_required_cols_raise(self) -> None:
        with self.assertRaises(core.FileValidationError):
            self._process("bad_hdr.csv", "Foo,Bar,Baz\n1,2,3\n")
        with self.assertRaises(core.FileValidationError):
            self._process(
                "missing_col.csv",
                "ReportDate,Symbol,Quantity,ClientAccountID,AccountAlias\n"
                "20261203,AAPL,10,U1234567,Main\n",
            )

    def test_ambiguous_cash_and_equity_header_raises(self) -> None:
        csv_text = (
            "ReportDate,CurrencyPrimary,Cash,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias\n"
            "20261203,USD,100,AAPL,10,150,U1234567,Main\n"
        )
        with self.assertRaises(core.FileValidationError):
            self._process("ambiguous_hdr.csv", csv_text)

    def test_synthesized_output_column_collisions_raise(self) -> None:
        for bad_col in ["Date", "Avg Cost", "Price"]:
            with self.subTest(bad_col=bad_col):
                csv_text = (
                    f"ReportDate,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias,{bad_col}\n"
                    "20261203,AAPL,10,150,U1234567,Main,123\n"
                )
                with self.assertRaises(core.FileValidationError):
                    self._process("collision.csv", csv_text)

    def test_duplicate_headers_in_section_raise(self) -> None:
        csv_text = (
            "ReportDate,Symbol,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias\n"
            "20261203,AAPL,AAPL,10,100,U1234567,Main\n"
        )
        with self.assertRaises(core.FileValidationError):
            self._process("dup_hdr.csv", csv_text)

    def test_blank_header_with_data_raises(self) -> None:
        csv_text = (
            "ReportDate,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias,\n"
            "20261203,AAPL,10,100,U1234567,Main,UNEXPECTED\n"
        )
        with self.assertRaises(core.FileValidationError):
            self._process("blank_data.csv", csv_text)

    def test_extra_non_empty_fields_raise(self) -> None:
        csv_text = (
            "ReportDate,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias\n"
            "20261203,AAPL,10,100,U1234567,Main,EXTRA\n"
        )
        with self.assertRaises(core.FileValidationError):
            self._process("extra.csv", csv_text)

    def test_short_client_account_id_raises(self) -> None:
        csv_text = (
            "ReportDate,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias\n"
            "20261203,AAPL,10,100,U-1,Main\n"
        )
        with self.assertRaises(core.FileValidationError):
            self._process("short_id.csv", csv_text)

    def test_invalid_currency_raises(self) -> None:
        for bad_ccy in ["usd", "US", "USDD", "123", ""]:
            with self.subTest(bad_ccy=bad_ccy):
                csv_text = (
                    "ReportDate,CurrencyPrimary,Cash,ClientAccountID,AccountAlias\n"
                    f"20261203,{bad_ccy},100,U1234567,Main\n"
                )
                with self.assertRaises(core.FileValidationError):
                    self._process("bad_ccy.csv", csv_text)

    def test_multiple_cash_rows_same_account_raises(self) -> None:
        csv_text = (
            "ReportDate,CurrencyPrimary,Cash,ClientAccountID,AccountAlias\n"
            "20261203,USD,100,U1234567,Main\n"
            "20261203,EUR,200,U1234567,Main\n"
        )
        with self.assertRaises(core.FileValidationError):
            self._process("dup_cash.csv", csv_text)

    def test_invalid_and_mixed_report_dates_raise(self) -> None:
        with self.assertRaises(core.FileValidationError):
            self._process(
                "bad_date.csv",
                "ReportDate,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias\n"
                "20260230,AAPL,10,100,U1234567,Main\n",
            )
        with self.assertRaises(core.FileValidationError):
            self._process(
                "mixed_dates.csv",
                "ReportDate,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias\n"
                "20261203,AAPL,10,100,U1234567,Main\n"
                "20261204,MSFT,5,200,U1234567,Main\n",
            )

    def test_zero_surviving_rows_raises(self) -> None:
        csv_text = (
            "ReportDate,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias\n"
            "20261203,,10,100,U1234567,Main\n"
        )
        with self.assertRaises(core.FileValidationError):
            self._process("zero_rows.csv", csv_text)


if __name__ == "__main__":
    unittest.main()
