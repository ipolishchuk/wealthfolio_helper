"""Unit tests for the Fidelity positions statement provider."""

from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path

import core
from providers import fidelity


def _make_logger(name: str = "test_fidelity") -> logging.Logger:
    logger = logging.getLogger(name)
    logger.handlers.clear()
    logger.addHandler(logging.NullHandler())
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    return logger


def _base_header() -> str:
    return (
        "Account number,Account name,Symbol,Description,Quantity,Last price,"
        "Last price change,Current value,Today's gain/loss dollar,"
        "Today's gain/loss percent,Total gain/loss dollar,Total gain/loss percent,"
        "Percent of account,Cost basis total,Average cost basis,Type"
    )


def _write_csv(directory: Path, name: str, content: str) -> Path:
    path = directory / name
    path.write_text(content, encoding="utf-8")
    return path


class TestFidelityFilenameParsing(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = fidelity.get_config()
        self.logger = _make_logger()

    def test_valid_filename(self) -> None:
        finfo = fidelity.parse_filename(
            Path("Portfolio_Positions_Dec-03-2026.csv"), self.cfg, self.logger
        )
        self.assertEqual(finfo.stmt_date, "2026-12-03")
        self.assertEqual(finfo.acct_name, "ALL")
        self.assertEqual(finfo.stmt_time, "00:00:00")

    def test_invalid_filename_pattern(self) -> None:
        with self.assertRaises(core.FileValidationError):
            fidelity.parse_filename(
                Path("Individual-Positions-2026-12-03-053600.csv"),
                self.cfg,
                self.logger,
            )

    def test_invalid_calendar_date(self) -> None:
        with self.assertRaises(core.FileValidationError):
            fidelity.parse_filename(
                Path("Portfolio_Positions_Feb-30-2026.csv"), self.cfg, self.logger
            )


class TestFidelityFooterAndLayout(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = fidelity.get_config()
        self.logger = _make_logger()
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_footer_variants_and_disclaimers(self) -> None:
        variants = [
            "Date downloaded Dec-03-2026 3:37 a.m ET",
            '"Date downloaded Dec-03-2026 11:45 p.m. EST"',
            "Date downloaded Dec-03-2026 09:05 AM EDT",
            "Date downloaded Dec-03-2026 4:15 PM ET",
        ]
        for idx, footer in enumerate(variants):
            with self.subTest(footer=footer):
                csv_text = "\n".join(
                    [
                        _base_header(),
                        'Z12347358,Individual,AAPL,APPLE INC,10,$200.00,+$1.00,"$2,000.00",+$10.00,+0.50%,+$500.00,+33.33%,100.00%,"$1,500.00",$150.00,Cash',
                        "",
                        '"The data and information in this spreadsheet is provided for informational purposes only."',
                        footer,
                    ]
                )
                p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
                finfo = fidelity.parse_filename(p, self.cfg, self.logger)
                stmts = fidelity.process_statements(finfo, self.cfg, self.logger)
                self.assertEqual(len(stmts), 1)
                self.assertEqual(stmts[0].header.stmt_date, "2026-12-03")
                self.assertEqual(stmts[0].header.acct_suffix, "7358")
                self.assertEqual(stmts[0].header.last3, "358")

    def test_missing_footer_raises(self) -> None:
        csv_text = "\n".join(
            [
                _base_header(),
                'Z12347358,Individual,AAPL,APPLE INC,10,$200.00,0,"$2,000.00",0,0,0,0,100%,"$1,500.00",$150.00,Cash',
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
        finfo = fidelity.parse_filename(p, self.cfg, self.logger)
        with self.assertRaises(core.FileValidationError):
            fidelity.process_statements(finfo, self.cfg, self.logger)

    def test_footer_date_mismatch_raises(self) -> None:
        csv_text = "\n".join(
            [
                _base_header(),
                'Z12347358,Individual,AAPL,APPLE INC,10,$200.00,0,"$2,000.00",0,0,0,0,100%,"$1,500.00",$150.00,Cash',
                "Date downloaded Dec-04-2026 3:37 a.m ET",
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
        finfo = fidelity.parse_filename(p, self.cfg, self.logger)
        with self.assertRaises(core.FileValidationError):
            fidelity.process_statements(finfo, self.cfg, self.logger)

    def test_missing_required_column_raises(self) -> None:
        header = _base_header().replace(",Average cost basis", "")
        csv_text = "\n".join(
            [
                header,
                'Z12347358,Individual,AAPL,APPLE INC,10,$200.00,0,"$2,000.00",0,0,0,0,100%,"$1,500.00",Cash',
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
        finfo = fidelity.parse_filename(p, self.cfg, self.logger)
        with self.assertRaises(core.FileValidationError):
            fidelity.process_statements(finfo, self.cfg, self.logger)

    def test_duplicate_source_column_raises(self) -> None:
        header = _base_header() + ",Symbol"
        csv_text = "\n".join(
            [
                header,
                'Z12347358,Individual,AAPL,APPLE INC,10,$200.00,0,"$2,000.00",0,0,0,0,100%,"$1,500.00",$150.00,Cash,AAPL',
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
        finfo = fidelity.parse_filename(p, self.cfg, self.logger)
        with self.assertRaises(core.FileValidationError):
            fidelity.process_statements(finfo, self.cfg, self.logger)

    def test_empty_filler_column_ignored_but_populated_filler_raises(self) -> None:
        header = _base_header() + ","
        ok_csv = "\n".join(
            [
                header,
                'Z12347358,Individual,AAPL,APPLE INC,10,$200.00,0,"$2,000.00",0,0,0,0,100%,"$1,500.00",$150.00,Cash,',
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", ok_csv)
        finfo = fidelity.parse_filename(p, self.cfg, self.logger)
        stmts = fidelity.process_statements(finfo, self.cfg, self.logger)
        self.assertNotIn("", stmts[0].columns)

        bad_csv = "\n".join(
            [
                header,
                'Z12347358,Individual,AAPL,APPLE INC,10,$200.00,0,"$2,000.00",0,0,0,0,100%,"$1,500.00",$150.00,Cash,UNEXPECTED',
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        p.write_text(bad_csv, encoding="utf-8")
        with self.assertRaises(core.FileValidationError):
            fidelity.process_statements(finfo, self.cfg, self.logger)

    def test_extra_non_empty_field_raises(self) -> None:
        csv_text = "\n".join(
            [
                _base_header(),
                'Z12347358,Individual,AAPL,APPLE INC,10,$200.00,0,"$2,000.00",0,0,0,0,100%,"$1,500.00",$150.00,Cash,EXTRA',
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
        finfo = fidelity.parse_filename(p, self.cfg, self.logger)
        with self.assertRaises(core.FileValidationError):
            fidelity.process_statements(finfo, self.cfg, self.logger)

    def test_non_fixed_column_order(self) -> None:
        reordered_header = (
            "Type,Average cost basis,Cost basis total,Current value,Last price,"
            "Quantity,Description,Symbol,Account name,Account number"
        )
        csv_text = "\n".join(
            [
                reordered_header,
                'Cash,$150.25,"$1,502.50","$2,000.00",$200.00,10,APPLE INC,AAPL,Individual,Z12347358',
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
        finfo = fidelity.parse_filename(p, self.cfg, self.logger)
        stmts = fidelity.process_statements(finfo, self.cfg, self.logger)
        self.assertEqual(stmts[0].columns[:4], core.LEADING_OUT_COLS)
        self.assertEqual(stmts[0].rows[0]["Avg Cost"], "150.25")
        self.assertEqual(stmts[0].rows[0]["Price"], "$200.00")


class TestFidelityTransformationsAndGrouping(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = fidelity.get_config()
        self.logger = _make_logger()
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_multi_account_grouping_and_output_paths(self) -> None:
        csv_text = "\n".join(
            [
                _base_header(),
                'Z12347358,Individual,VTI,VANGUARD TOTAL STOCK,10,$280.00,0,"$2,800.00",0,0,0,0,50%,"$2,100.00",$210.50,Cash',
                "987654321,Roth IRA,SCHF,SCHWAB INTL EQUITY,20,$21.00,0,$420.00,0,0,0,0,100%,$400.00,$20.00,Cash",
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
        finfo = fidelity.parse_filename(p, self.cfg, self.logger)
        stmts = fidelity.process_statements(finfo, self.cfg, self.logger)

        self.assertEqual(len(stmts), 2)
        out0 = core.build_output_path(finfo, stmts[0].header)
        out1 = core.build_output_path(finfo, stmts[1].header)
        self.assertEqual(out0.name, "Portfolio_Positions_Dec-03-2026_Individual_7358_preprocessed.csv")
        self.assertEqual(out1.name, "Portfolio_Positions_Dec-03-2026_Roth_IRA_4321_preprocessed.csv")

    def test_cash_detection_money_market_and_sweep(self) -> None:
        csv_text = "\n".join(
            [
                _base_header(),
                'Z12347358,Individual,FZFXX**,HELD IN MONEY MARKET,--,$1.00,0,"$1,234.56",0,0,0,0,50%,--,--,Cash',
                'Z12347358,Individual,CUSTOMMM**,HELD IN MONEY MARKET,--,$1.00,0,"$500.00",0,0,0,0,20%,--,--,Cash',
                'Z12347358,Individual,CORE**,FDIC-INSURED DEPOSIT SWEEP,--,$1.00,0,"$250.25",0,0,0,0,10%,--,--,Cash',
                'Z12347358,Individual,FDRXX**,HELD IN MONEY MARKET,--,$1.00,0,--,0,0,0,0,0%,--,--,Cash',
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
        finfo = fidelity.parse_filename(p, self.cfg, self.logger)
        stmts = fidelity.process_statements(finfo, self.cfg, self.logger)
        rows = stmts[0].rows

        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["Symbol"], "$CASH")
        self.assertEqual(rows[0]["Quantity"], "1234.56")
        self.assertEqual(rows[0]["Price"], "1")
        self.assertEqual(rows[0]["Current value"], "")
        self.assertEqual(rows[0]["Avg Cost"], "")

        self.assertEqual(rows[1]["Symbol"], "$CASH")
        self.assertEqual(rows[1]["Quantity"], "500")

        self.assertEqual(rows[2]["Symbol"], "$CASH")
        self.assertEqual(rows[2]["Quantity"], "250.25")

        # Missing Current value on cash row leaves Quantity blank.
        self.assertEqual(rows[3]["Symbol"], "$CASH")
        self.assertEqual(rows[3]["Quantity"], "")

    def test_excluded_symbols_and_missing_symbol(self) -> None:
        self.assertEqual(self.cfg["excluded_symbols"], [])
        custom_cfg = fidelity.get_config()
        custom_cfg["excluded_symbols"] = ["SKIPME"]

        csv_text = "\n".join(
            [
                _base_header(),
                "Z12347358,Individual,SKIPME,EXCLUDED CO,5,$10.00,0,$50.00,0,0,0,0,10%,$40.00,$8.00,Cash",
                "Z12347358,Individual,,MISSING SYM,5,$10.00,0,$50.00,0,0,0,0,10%,$40.00,$8.00,Cash",
                "Z12347358,Individual,KEEP,KEEP CO,5,$10.00,0,$50.00,0,0,0,0,10%,$999.00,$12.34,Cash",
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
        finfo = fidelity.parse_filename(p, custom_cfg, self.logger)
        stmts = fidelity.process_statements(finfo, custom_cfg, self.logger)

        self.assertEqual(len(stmts[0].rows), 1)
        row = stmts[0].rows[0]
        self.assertEqual(row["Symbol"], "KEEP")
        # Avg Cost is copied from Average cost basis ($12.34), NOT recalculated from $999 / 5.
        self.assertEqual(row["Avg Cost"], "12.34")
        self.assertNotIn("Average cost basis", stmts[0].columns)


class TestFidelityBondTreatment(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = fidelity.get_config()
        self.logger = _make_logger("test_fidelity_bonds")
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_default_bond_config(self) -> None:
        from decimal import Decimal

        self.assertEqual(self.cfg["bond_substrings"], ["UNITED STATES TREAS "])
        self.assertEqual(self.cfg["bond_price_divisor"], Decimal("100"))
        self.assertFalse(self.cfg["bond_case_insensitive"])

    def test_qualifying_and_non_qualifying_bonds(self) -> None:
        csv_text = "\n".join(
            [
                _base_header(),
                # Qualifying bond: valid CUSIP + substring at start of Description
                'Z12347358,Individual,912828ZT0,UNITED STATES TREAS NOTES 0.25%,"$1,000",68.01,0,"$680.10",0,0,0,0,40%,"$650.00",$99.99,Cash',
                # Qualifying bond: valid CUSIP + substring in middle of Description, checks rounding half-up to 3 decimals
                'Z12347358,Individual,912810TT5,NOTE UNITED STATES TREAS 2052,300,101.255,0,"$303.77",0,0,0,0,20%,"$200.00",$88.88,Cash',
                # Valid CUSIP without matching Description -> ordinary position (uses Average cost basis)
                'Z12347358,Individual,037833100,APPLE INC CORPORATE NOTE,10,101.50,0,"$1,015.00",0,0,0,0,20%,"$900.00",$95.00,Cash',
                # Non-CUSIP symbol with matching Description -> ordinary position
                'Z12347358,Individual,USTETF,UNITED STATES TREAS ETF,10,$50.00,0,"$500.00",0,0,0,0,20%,"$400.00",$42.00,Cash',
                # Invalid CUSIP check digit (912828ZT1) with matching Description -> ordinary position
                'Z12347358,Individual,912828ZT1,UNITED STATES TREAS BAD CHECK,100,99.00,0,"$99.00",0,0,0,0,0%,"$98.00",$97.00,Cash',
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
        finfo = fidelity.parse_filename(p, self.cfg, self.logger)
        stmts = fidelity.process_statements(finfo, self.cfg, self.logger)
        by_sym = {r["Symbol"]: r for r in stmts[0].rows}

        # Qualifying bond 1: Quantity unchanged (stripped), Price / 100, Avg Cost = 650 / 1000 = 0.65
        self.assertEqual(by_sym["912828ZT0"]["Quantity"], "1000")
        self.assertEqual(by_sym["912828ZT0"]["Price"], "0.6801")
        self.assertEqual(by_sym["912828ZT0"]["Avg Cost"], "0.65")

        # Qualifying bond 2: Price / 100 without truncation, Avg Cost = 200 / 300 = 0.667
        self.assertEqual(by_sym["912810TT5"]["Quantity"], "300")
        self.assertEqual(by_sym["912810TT5"]["Price"], "1.01255")
        self.assertEqual(by_sym["912810TT5"]["Avg Cost"], "0.667")

        # Non-qualifying valid CUSIP -> untouched Price, Avg Cost copied from Average cost basis
        self.assertEqual(by_sym["037833100"]["Price"], "101.50")
        self.assertEqual(by_sym["037833100"]["Avg Cost"], "95")

        # Non-CUSIP with matching Description -> untouched
        self.assertEqual(by_sym["USTETF"]["Price"], "$50.00")
        self.assertEqual(by_sym["USTETF"]["Avg Cost"], "42")

        # Invalid CUSIP check digit -> untouched
        self.assertEqual(by_sym["912828ZT1"]["Price"], "99.00")
        self.assertEqual(by_sym["912828ZT1"]["Avg Cost"], "97")

    def test_bond_case_sensitivity(self) -> None:
        csv_text = "\n".join(
            [
                _base_header(),
                'Z12347358,Individual,912828YV6,united states treas notes,1000,99.50,0,"$995.00",0,0,0,0,100%,"$980.00",$98.00,Cash',
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
        finfo = fidelity.parse_filename(p, self.cfg, self.logger)

        # Default case-sensitive: lowercase Description does not qualify
        stmts_cs = fidelity.process_statements(finfo, self.cfg, self.logger)
        self.assertEqual(stmts_cs[0].rows[0]["Price"], "99.50")
        self.assertEqual(stmts_cs[0].rows[0]["Avg Cost"], "98")

        # Case-insensitive enabled: lowercase Description qualifies
        ci_cfg = fidelity.get_config()
        ci_cfg["bond_case_insensitive"] = True
        stmts_ci = fidelity.process_statements(finfo, ci_cfg, self.logger)
        self.assertEqual(stmts_ci[0].rows[0]["Price"], "0.995")
        self.assertEqual(stmts_ci[0].rows[0]["Avg Cost"], "0.98")

    def test_bond_invalid_price_zero_qty_and_missing_cost_basis_warn(self) -> None:
        csv_text = "\n".join(
            [
                _base_header(),
                # Invalid Price -> preserved raw, warning logged; Avg Cost still computed
                'Z12347358,Individual,912828ZT0,UNITED STATES TREAS NOTES,1000,BADPRICE,0,"$680.10",0,0,0,0,50%,"$650.00",$99.99,Cash',
                # Zero Quantity -> Avg Cost blank with warning
                'Z12347358,Individual,912828YV6,UNITED STATES TREAS ZERO,0,99.50,0,$0.00,0,0,0,0,0%,"$650.00",$99.99,Cash',
                # Missing Cost basis total -> Avg Cost blank with warning
                'Z12347358,Individual,912810TT5,UNITED STATES TREAS NOBASIS,1000,98.00,0,"$980.00",0,0,0,0,50%,--,$99.99,Cash',
                "Date downloaded Dec-03-2026 3:37 a.m ET",
            ]
        )
        p = _write_csv(self.tmp_dir, "Portfolio_Positions_Dec-03-2026.csv", csv_text)
        finfo = fidelity.parse_filename(p, self.cfg, self.logger)

        with self.assertLogs(self.logger, level="WARNING") as cm:
            stmts = fidelity.process_statements(finfo, self.cfg, self.logger)

        by_sym = {r["Symbol"]: r for r in stmts[0].rows}
        self.assertEqual(by_sym["912828ZT0"]["Price"], "BADPRICE")
        self.assertEqual(by_sym["912828ZT0"]["Avg Cost"], "0.65")
        self.assertEqual(by_sym["912828YV6"]["Price"], "0.995")
        self.assertEqual(by_sym["912828YV6"]["Avg Cost"], "")
        self.assertEqual(by_sym["912810TT5"]["Price"], "0.98")
        self.assertEqual(by_sym["912810TT5"]["Avg Cost"], "")
        self.assertGreaterEqual(len(cm.output), 3)


if __name__ == "__main__":
    unittest.main()
