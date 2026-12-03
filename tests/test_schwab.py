"""Unit tests for Schwab provider parsing, filtering, and normalization in providers/schwab.py."""

from __future__ import annotations

import inspect
import logging
import tempfile
import unittest
import csv
from pathlib import Path

from core import FnameInfo, FileValidationError, setup_logger
from providers import schwab

def _write_schwab_csv(
    path: Path,
    first_line: str,
    second_line: str,
    cols: list[str],
    rows: list[list[str]],
    footer_line: str = "Account Total",
    bom: bool = False,
) -> Path:
    encoding = "utf-8-sig" if bom else "utf-8"
    with path.open("w", encoding=encoding, newline="") as f:
        f.write(first_line + "\n")
        f.write(second_line + "\n")
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(cols)
        writer.writerows(rows)
        f.write(footer_line + "\n")
    return path

class TestSchwabFilenameAndHeader(unittest.TestCase):
    def setUp(self) -> None:
        self.logger = setup_logger("LOG")
        self.cfg = schwab.get_config()

    def test_valid_filenames_including_non_allowlist_account_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            for acct in ["Individual", "Join", "IRA", "Roth_IRA"]:
                p = base / f"{acct}-Positions-2026-11-20-161500.csv"
                info = schwab.parse_filename(p, self.cfg, self.logger)
                self.assertEqual(info.acct_name, acct)
                self.assertEqual(info.stmt_date, "2026-11-20")
                self.assertEqual(info.stmt_time, "16:15:00")

    def test_invalid_filenames_dates_and_times(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            bad_names = [
                "Individual-2026-11-20-161500.csv",
                "Individual-Positions-2026-11-20-161500.txt",
                "Individual-Positions-2026-02-30-161500.csv",  # Feb 30 invalid calendar date
                "Individual-Positions-2026-11-20-250000.csv",  # Hour 25 invalid time
                "Individual-Positions-2026-11-20-1615.csv",    # 4 digits instead of 6
            ]
            for name in bad_names:
                with self.assertRaises(FileValidationError, msg=f"Should fail for {name}"):
                    schwab.parse_filename(base / name, self.cfg, self.logger)

    def test_valid_and_invalid_statement_headers_and_last3(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            col_names = [
                "Symbol",
                "Description",
                "Qty (Quantity)",
                "Price",
                "Mkt Val (Market Value)",
                "Cost Basis",
                "Asset Type",
            ]
            row = ["AAPL", "Apple Inc", "10", "200", "2000", "1500", "Equity"]

            # Unquoted comma after ET + optional quotes on first line + last3 extraction
            p_ok = _write_schwab_csv(
                base / "Individual-Positions-2026-11-20-161500.csv",
                '"Positions for account Individual ...789 as of 04:00 PM ET, 2026/11/20"',
                '"Positions as of market close."',
                col_names,
                [row],
                bom=True,
            )
            finfo = schwab.parse_filename(p_ok, self.cfg, self.logger)
            stmt = schwab.process_statement(finfo, self.cfg, self.logger)
            self.assertEqual(stmt.header.last3, "789")
            self.assertEqual(stmt.header.acct_name, "Individual")
            self.assertEqual(stmt.header.stmt_date, "2026-11-20")

            # Account mismatch
            p_acct_mm = _write_schwab_csv(
                base / "Individual-Positions-2026-11-20-161500.csv",
                "Positions for account IRA ...789 as of 04:00 PM ET, 2026/11/20",
                "Intro",
                col_names,
                [row],
            )
            with self.assertRaises(FileValidationError):
                schwab.process_statement(
                    schwab.parse_filename(p_acct_mm, self.cfg, self.logger),
                    self.cfg,
                    self.logger,
                )

            # Date mismatch
            p_date_mm = _write_schwab_csv(
                base / "Individual-Positions-2026-11-20-161500.csv",
                "Positions for account Individual ...789 as of 04:00 PM ET, 2026/11/21",
                "Intro",
                col_names,
                [row],
            )
            with self.assertRaises(FileValidationError):
                schwab.process_statement(
                    schwab.parse_filename(p_date_mm, self.cfg, self.logger),
                    self.cfg,
                    self.logger,
                )

            # Invalid header time/date
            p_bad_hdr = _write_schwab_csv(
                base / "Individual-Positions-2026-11-20-161500.csv",
                "Positions for account Individual ...789 as of 25:99 ET, 2026/11/20",
                "Intro",
                col_names,
                [row],
            )
            with self.assertRaises(FileValidationError):
                schwab.process_statement(
                    schwab.parse_filename(p_bad_hdr, self.cfg, self.logger),
                    self.cfg,
                    self.logger,
                )


class TestSchwabLayoutColumnsExclusionsAndCash(unittest.TestCase):
    def setUp(self) -> None:
        self.logger = setup_logger("LOG")
        self.cfg = schwab.get_config()

    def test_record_trimming_insufficient_records_and_column_ordering(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            # Non-fixed column order + trailing blank column
            cols = [
                "Asset Type",
                "Cost Basis",
                "Price",
                "Symbol",
                "Mkt Val (Market Value)",
                "Description",
                "Qty (Quantity)",
                "",
            ]
            rows = [
                ["Equity", "1000", "110", "MSFT", "1100", "Microsoft", "10", ""],
            ]
            p = _write_schwab_csv(
                base / "IRA-Positions-2026-11-20-161500.csv",
                "Positions for account IRA ...321 as of 04:00 PM ET, 2026/11/20",
                "Intro line",
                cols,
                rows,
                footer_line="Footer line",
            )
            stmt = schwab.process_statement(
                schwab.parse_filename(p, self.cfg, self.logger), self.cfg, self.logger
            )
            self.assertEqual(
                stmt.columns,
                [
                    "Date",
                    "Symbol",
                    "Quantity",
                    "Avg Cost",
                    "Asset Type",
                    "Cost Basis",
                    "Price",
                    "Mkt Val (Market Value)",
                    "Description",
                ],
            )
            self.assertEqual(len(stmt.rows), 1)
            self.assertEqual(stmt.rows[0]["Symbol"], "MSFT")
            self.assertEqual(stmt.rows[0]["Quantity"], "10")
            self.assertEqual(stmt.rows[0]["Avg Cost"], "100")
            self.assertEqual(stmt.rows[0]["Price"], "110")

            # Too few records
            p_short = base / "IRA-Positions-2026-11-20-161500.csv"
            p_short.write_text("Header\nIntro\nSymbol,Price\n", encoding="utf-8")
            with self.assertRaises(FileValidationError):
                schwab.process_statement(
                    schwab.parse_filename(p_short, self.cfg, self.logger), self.cfg, self.logger
                )

    def test_empty_filler_column_with_data_and_extra_fields_and_missing_col(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            cols = ["Symbol", "", "Qty (Quantity)", "Price", "Mkt Val (Market Value)", "Cost Basis", "Description", "Asset Type"]

            # Blank header with real data
            p_filler_data = _write_schwab_csv(
                base / "IRA-Positions-2026-11-20-161500.csv",
                "Positions for account IRA ...321 as of 04:00 PM ET, 2026/11/20",
                "Intro",
                cols,
                [["AAPL", "leaked", "5", "100", "500", "400", "Apple", "Equity"]],
            )
            with self.assertRaises(FileValidationError):
                schwab.process_statement(
                    schwab.parse_filename(p_filler_data, self.cfg, self.logger), self.cfg, self.logger
                )

            # Extra non-empty field beyond header width
            p_extra = _write_schwab_csv(
                base / "IRA-Positions-2026-11-20-161500.csv",
                "Positions for account IRA ...321 as of 04:00 PM ET, 2026/11/20",
                "Intro",
                ["Symbol", "Qty (Quantity)", "Price", "Mkt Val (Market Value)", "Cost Basis", "Description", "Asset Type"],
                [["AAPL", "5", "100", "500", "400", "Apple", "Equity", "EXTRA_CELL"]],
            )
            with self.assertRaises(FileValidationError):
                schwab.process_statement(
                    schwab.parse_filename(p_extra, self.cfg, self.logger), self.cfg, self.logger
                )

            # Missing required column
            p_missing_col = _write_schwab_csv(
                base / "IRA-Positions-2026-11-20-161500.csv",
                "Positions for account IRA ...321 as of 04:00 PM ET, 2026/11/20",
                "Intro",
                ["Symbol", "Qty (Quantity)", "Price", "Mkt Val (Market Value)", "Cost Basis", "Description"],
                [["AAPL", "5", "100", "500", "400", "Apple"]],
            )
            with self.assertRaises(FileValidationError):
                schwab.process_statement(
                    schwab.parse_filename(p_missing_col, self.cfg, self.logger), self.cfg, self.logger
                )

            # Duplicate non-empty source column
            p_dup_col = _write_schwab_csv(
                base / "IRA-Positions-2026-11-20-161500.csv",
                "Positions for account IRA ...321 as of 04:00 PM ET, 2026/11/20",
                "Intro",
                ["Symbol", "Symbol", "Qty (Quantity)", "Price", "Mkt Val (Market Value)", "Cost Basis", "Description", "Asset Type"],
                [["AAPL", "AAPL", "5", "100", "500", "400", "Apple", "Equity"]],
            )
            with self.assertRaises(FileValidationError):
                schwab.process_statement(
                    schwab.parse_filename(p_dup_col, self.cfg, self.logger), self.cfg, self.logger
                )

    def test_exclusions_worthless_comments_and_cash_handling(self) -> None:
        self.assertEqual(self.cfg["excluded_symbols"], [])
        self.assertIn("US TREASURIES ", self.cfg["bond_substrings"])

        src_source = inspect.getsource(schwab)
        self.assertIn('Schwab uses "N/A" to mark worthless equities.', src_source)
        self.assertIn("We exclude these positions from the Wealthfolio import.", src_source)

        cfg_custom = schwab.get_config()
        cfg_custom["excluded_symbols"] = ["SKIPME"]

        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            cols = ["Symbol", "Description", "Qty (Quantity)", "Price", "Mkt Val (Market Value)", "Cost Basis", "Asset Type"]
            rows = [
                ["SKIPME", "Excluded Symbol", "1", "50", "50", "50", "Equity"],
                ["DEAD", "Worthless Co", "100", " N/A ", "0", "500", "Equity"],
                ["Cash & Cash Investments", "Cash", "--", "--", "$2,500.50", "--", "Cash & Cash Investments"],
                ["Cash & Cash Investments", "Bad Cash", "--", "--", "bad_val", "--", "Cash & Cash Investments"],
                ["", "No Symbol Row", "5", "10", "50", "50", "Equity"],
            ]
            p = _write_schwab_csv(
                base / "Individual-Positions-2026-11-20-161500.csv",
                "Positions for account Individual ...111 as of 04:00 PM ET, 2026/11/20",
                "Intro",
                cols,
                rows,
            )
            with self.assertLogs("positions_preprocessor", level="WARNING") as cm:
                stmt = schwab.process_statement(
                    schwab.parse_filename(p, cfg_custom, self.logger), cfg_custom, self.logger
                )

            self.assertEqual(len(stmt.rows), 2)
            cash_ok, cash_bad = stmt.rows
            self.assertEqual(cash_ok["Symbol"], "$CASH")
            self.assertEqual(cash_ok["Quantity"], "2500.5")
            self.assertEqual(cash_ok["Price"], "1")
            self.assertEqual(cash_ok["Mkt Val (Market Value)"], "")
            self.assertEqual(cash_ok["Avg Cost"], "")

            self.assertEqual(cash_bad["Symbol"], "$CASH")
            self.assertEqual(cash_bad["Quantity"], "")
            self.assertEqual(cash_bad["Price"], "1")
            self.assertEqual(cash_bad["Avg Cost"], "")
            self.assertTrue(any("Bad Cash" in m or "$CASH" in m for m in cm.output))


class TestSchwabBondsAndOtherRows(unittest.TestCase):
    def setUp(self) -> None:
        self.logger = setup_logger("LOG")
        self.cfg = schwab.get_config()

    def test_bond_identification_and_price_normalization(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            cols = ["Symbol", "Description", "Qty (Quantity)", "Price", "Mkt Val (Market Value)", "Cost Basis", "Asset Type"]
            rows = [
                # Qualifying bond: substring anywhere in Description + Fixed Income
                ["912828ZT0", "NOTE US TREASURIES 2.5% 2030", "10", "68.01", "6801", "680.1", "Fixed Income"],
                # Non-Fixed Income with matching description -> not normalized
                ["OTHER1", "Prefix US TREASURIES Suffix", "10", "68.01", "680.1", "680.1", "Equity"],
                # Fixed Income without matching description -> not normalized
                ["CORP1", "Corporate Bond", "10", "99.50", "995", "995", "Fixed Income"],
                # Qualifying bond with invalid price -> preserves raw price and warns
                ["BADBOND", "Prefix US TREASURIES Suffix", "10", "invalid", "1000", "1000", "Fixed Income"],
            ]
            p = _write_schwab_csv(
                base / "Individual-Positions-2026-11-20-161500.csv",
                "Positions for account Individual ...222 as of 04:00 PM ET, 2026/11/20",
                "Intro",
                cols,
                rows,
            )
            with self.assertLogs("positions_preprocessor", level="WARNING"):
                stmt = schwab.process_statement(
                    schwab.parse_filename(p, self.cfg, self.logger), self.cfg, self.logger
                )

            by_sym = {r["Symbol"]: r for r in stmt.rows}
            self.assertEqual(by_sym["912828ZT0"]["Quantity"], "10")
            self.assertEqual(by_sym["912828ZT0"]["Price"], "0.6801")
            self.assertEqual(by_sym["912828ZT0"]["Avg Cost"], "68.01")

            self.assertEqual(by_sym["OTHER1"]["Price"], "68.01")
            self.assertEqual(by_sym["CORP1"]["Price"], "99.50")
            self.assertEqual(by_sym["BADBOND"]["Price"], "invalid")
            self.assertEqual(by_sym["BADBOND"]["Avg Cost"], "100")

        # Case-insensitive bond matching when configured
        cfg_ci = schwab.get_config()
        cfg_ci["bond_case_insensitive"] = True
        with tempfile.TemporaryDirectory() as tmpdir:
            p_ci = _write_schwab_csv(
                Path(tmpdir) / "Individual-Positions-2026-11-20-161500.csv",
                "Positions for account Individual ...222 as of 04:00 PM ET, 2026/11/20",
                "Intro",
                ["Symbol", "Description", "Qty (Quantity)", "Price", "Mkt Val (Market Value)", "Cost Basis", "Asset Type"],
                [["TBILL", "bill us treasuries 2027", "5", "98.5", "492.5", "492.5", "Fixed Income"]],
            )
            stmt_ci = schwab.process_statement(
                schwab.parse_filename(p_ci, cfg_ci, self.logger), cfg_ci, self.logger
            )
            self.assertEqual(stmt_ci.rows[0]["Price"], "0.985")


if __name__ == "__main__":
    unittest.main()
