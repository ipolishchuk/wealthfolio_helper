"""End-to-end CLI integration tests for Schwab, Fidelity, and IBKR providers."""

from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

import core
import preprocess_positions_statements as cli


class TestSchwabIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        self.schwab_dir = self.work_dir / "Schwab"
        self.schwab_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_schwab_end_to_end_and_no_overwrite(self) -> None:
        fixture = "\n".join(
            [
                "Positions for account Individual ...358 as of 05:36 AM ET, 2026/11/18",
                "",
                "Symbol,Description,Qty (Quantity),Price,Mkt Val (Market Value),Cost Basis,Asset Type,",
                'AAPL,APPLE INC,10,$200.00,"$2,000.00","$1,500.00",Equity,',
                '912828ZT0,US TREASURIES 0.25%,1000,68.01,"$680.10","$650.00",Fixed Income,',
                'DEAD,WORTHLESS CO,100,N/A,$0.00,$100.00,Equity,',
                'Cash & Cash Investments,Cash & Cash Investments,--,--,"$2,500.50",--,Cash and Money Market,',
                "Account Total,,,,$5,180.60,,,",
            ]
        )
        in_file = self.schwab_dir / "Individual-Positions-2026-11-18-053600.csv"
        in_file.write_text(fixture, encoding="utf-8")

        exit_code = cli.main(["Schwab", str(self.work_dir)])
        self.assertEqual(exit_code, 0)

        out_file = (
            self.schwab_dir
            / "Individual-Positions-2026-11-18-053600_Individual_358_preprocessed.csv"
        )
        self.assertTrue(out_file.exists())

        with out_file.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            self.assertEqual(reader.fieldnames[:4], core.LEADING_OUT_COLS)
            rows = list(reader)

        self.assertEqual(len(rows), 3)
        by_sym = {r["Symbol"]: r for r in rows}
        self.assertEqual(by_sym["AAPL"]["Avg Cost"], "150")
        self.assertEqual(by_sym["912828ZT0"]["Price"], "0.6801")
        self.assertEqual(by_sym["$CASH"]["Quantity"], "2500.5")
        self.assertEqual(by_sym["$CASH"]["Price"], "1")

        # Verify no-overwrite on second run.
        original_text = out_file.read_text(encoding="utf-8")
        out_file.write_text(original_text + "#sentinel\n", encoding="utf-8")
        self.assertEqual(cli.main(["Schwab", str(self.work_dir), "--verbosity", "DEBUG"]), 0)
        self.assertTrue(out_file.read_text(encoding="utf-8").endswith("#sentinel\n"))

    def test_unsupported_provider_returns_nonzero(self) -> None:
        self.assertEqual(cli.main(["UnknownBroker", str(self.work_dir)]), 1)


class TestFidelityIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        self.fidelity_dir = self.work_dir / "Fidelity"
        self.fidelity_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_fidelity_multi_account_end_to_end_and_no_overwrite(self) -> None:
        fixture = "\n".join(
            [
                "Account number,Account name,Symbol,Description,Quantity,Last price,"
                "Last price change,Current value,Today's gain/loss dollar,"
                "Today's gain/loss percent,Total gain/loss dollar,Total gain/loss percent,"
                "Percent of account,Cost basis total,Average cost basis,Type",
                'Z12347358,Individual,FZFXX**,HELD IN MONEY MARKET,--,$1.00,$0.00,"$1,250.50",$0.00,0.00%,$0.00,0.00%,25.00%,--,--,Cash',
                'Z12347358,Individual,VTI,VANGUARD TOTAL STOCK,10,$280.00,+$1.50,"$2,800.00",+$15.00,+0.54%,+$700.00,+33.33%,75.00%,"$2,100.00",$210.00,Cash',
                '987654321,Roth IRA,CORE**,FDIC-INSURED DEPOSIT SWEEP,--,$1.00,$0.00,"$500.00",$0.00,0.00%,$0.00,0.00%,50.00%,--,--,Cash',
                '987654321,Roth IRA,SCHF,SCHWAB INTL EQUITY,25,$20.00,+$0.10,"$500.00",+$2.50,+0.50%,+$50.00,+11.11%,50.00%,"$450.00",$18.00,Cash',
                "",
                '"The data and information in this spreadsheet is provided for informational purposes only."',
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        in_file = self.fidelity_dir / "Portfolio_Positions_Dec-03-2026.csv"
        in_file.write_text(fixture, encoding="utf-8")

        exit_code = cli.main(["Fidelity", str(self.work_dir)])
        self.assertEqual(exit_code, 0)

        out_indiv = (
            self.fidelity_dir
            / "Portfolio_Positions_Dec-03-2026_Individual_7358_preprocessed.csv"
        )
        out_ira = (
            self.fidelity_dir
            / "Portfolio_Positions_Dec-03-2026_Roth_IRA_4321_preprocessed.csv"
        )
        self.assertTrue(out_indiv.exists())
        self.assertTrue(out_ira.exists())

        with out_indiv.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            self.assertEqual(reader.fieldnames[:4], core.LEADING_OUT_COLS)
            self.assertIn("Price", reader.fieldnames)
            self.assertNotIn("Average cost basis", reader.fieldnames)
            indiv_rows = {r["Symbol"]: r for r in reader}

        self.assertEqual(indiv_rows["$CASH"]["Date"], "2026-12-03")
        self.assertEqual(indiv_rows["$CASH"]["Quantity"], "1250.5")
        self.assertEqual(indiv_rows["$CASH"]["Price"], "1")
        self.assertEqual(indiv_rows["$CASH"]["Current value"], "")
        self.assertEqual(indiv_rows["$CASH"]["Avg Cost"], "")

        self.assertEqual(indiv_rows["VTI"]["Quantity"], "10")
        self.assertEqual(indiv_rows["VTI"]["Avg Cost"], "210")
        self.assertEqual(indiv_rows["VTI"]["Price"], "$280.00")

        with out_ira.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            ira_rows = {r["Symbol"]: r for r in reader}

        self.assertEqual(ira_rows["$CASH"]["Quantity"], "500")
        self.assertEqual(ira_rows["SCHF"]["Avg Cost"], "18")

        # Verify DEBUG mode works identically and existing outputs are not overwritten.
        sentinel = "#no-overwrite\n"
        out_indiv.write_text(out_indiv.read_text(encoding="utf-8") + sentinel, encoding="utf-8")
        self.assertEqual(
            cli.main(["Fidelity", str(self.work_dir), "--verbosity", "DEBUG"]), 0
        )
        self.assertTrue(out_indiv.read_text(encoding="utf-8").endswith(sentinel))


class TestIBKRIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmp.name)
        self.ibkr_dir = self.work_dir / "IBKR"
        self.ibkr_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_ibkr_multi_account_end_to_end_and_no_overwrite(self) -> None:
        fixture = "\n".join(
            [
                "ReportDate,CurrencyPrimary,Cash,ClientAccountID,AccountAlias",
                '20261203,USD,"$12,345.67",U1234567,Taxable Main',
                "",
                "ClientAccountID,AccountAlias,ReportDate,Symbol,Quantity,CostBasisPrice,MarkPrice",
                'U1234567,Taxable Main,20261203,AAPL,"1,000",$150.2500,195.50',
                "U999-8888,,20261203,MSFT,50,310.10,--",
                "",
                "AccountAlias,ClientAccountID,Cash,CurrencyPrimary,ReportDate",
                ",U999-8888,500.00,EUR,20261203",
            ]
        )
        in_file = self.ibkr_dir / "IBKR_Flex_20261203.csv"
        in_file.write_text(fixture, encoding="utf-8-sig")

        exit_code = cli.main(["IBKR", str(self.work_dir)])
        self.assertEqual(exit_code, 0)

        out_taxable = (
            self.ibkr_dir / "IBKR_Flex_20261203_Taxable_Main_567_preprocessed.csv"
        )
        out_fallback = (
            self.ibkr_dir / "IBKR_Flex_20261203_U999-8888_888_preprocessed.csv"
        )
        self.assertTrue(out_taxable.exists())
        self.assertTrue(out_fallback.exists())

        with out_taxable.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            self.assertEqual(reader.fieldnames[:4], core.LEADING_OUT_COLS)
            self.assertIn("Price", reader.fieldnames)
            self.assertIn("CurrencyPrimary", reader.fieldnames)
            self.assertNotIn("CostBasisPrice", reader.fieldnames)
            self.assertNotIn("MarkPrice", reader.fieldnames)
            tax_rows = {r["Symbol"]: r for r in reader}

        self.assertEqual(tax_rows["$CASH"]["Date"], "2026-12-03")
        self.assertEqual(tax_rows["$CASH"]["Quantity"], "12345.67")
        self.assertEqual(tax_rows["$CASH"]["Price"], "1")
        self.assertEqual(tax_rows["$CASH"]["Avg Cost"], "")
        self.assertEqual(tax_rows["$CASH"]["Cash"], "")
        self.assertEqual(tax_rows["$CASH"]["CurrencyPrimary"], "USD")

        self.assertEqual(tax_rows["AAPL"]["Quantity"], "1000")
        self.assertEqual(tax_rows["AAPL"]["Avg Cost"], "150.25")
        self.assertEqual(tax_rows["AAPL"]["Price"], "195.5")
        self.assertEqual(tax_rows["AAPL"]["CurrencyPrimary"], "")

        with out_fallback.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            fb_rows = {r["Symbol"]: r for r in reader}

        self.assertEqual(fb_rows["MSFT"]["Avg Cost"], "310.1")
        self.assertEqual(fb_rows["MSFT"]["Price"], "")
        self.assertEqual(fb_rows["$CASH"]["Quantity"], "500")
        self.assertEqual(fb_rows["$CASH"]["CurrencyPrimary"], "EUR")

        # Verify DEBUG mode works identically and existing outputs are not overwritten.
        sentinel = "#no-overwrite\n"
        out_taxable.write_text(
            out_taxable.read_text(encoding="utf-8") + sentinel, encoding="utf-8"
        )
        self.assertEqual(
            cli.main(["IBKR", str(self.work_dir), "--verbosity", "DEBUG"]), 0
        )
        self.assertTrue(out_taxable.read_text(encoding="utf-8").endswith(sentinel))

    def test_ibkr_without_mark_price_column(self) -> None:
        fixture = "\n".join(
            [
                "ReportDate,Symbol,Quantity,CostBasisPrice,ClientAccountID,AccountAlias",
                "20261203,VTI,10,220.45,U2222222,EqOnly",
            ]
        )
        in_file = self.ibkr_dir / "IBKR_NoMark.csv"
        in_file.write_text(fixture, encoding="utf-8")

        self.assertEqual(cli.main(["IBKR", str(self.work_dir)]), 0)
        out_file = self.ibkr_dir / "IBKR_NoMark_EqOnly_222_preprocessed.csv"
        self.assertTrue(out_file.exists())

        with out_file.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            self.assertEqual(reader.fieldnames[:4], core.LEADING_OUT_COLS)
            self.assertIn("Price", reader.fieldnames)
            rows = list(reader)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Symbol"], "VTI")
        self.assertEqual(rows[0]["Avg Cost"], "220.45")
        self.assertEqual(rows[0]["Price"], "")


if __name__ == "__main__":
    unittest.main()