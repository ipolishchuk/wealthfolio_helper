"""End-to-end CLI and integration tests for the brokerage positions preprocessor."""

from __future__ import annotations

import csv
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import preprocess_positions_statements as cli


def _make_representative_schwab_csv(
    path: Path,
    acct_name: str = "Individual",
    last3: str = "456",
    date_iso: str = "2026-11-29",
    date_slash: str = "2026/11/29",
    include_extra_blank_col: bool = True,
) -> Path:
    cols = [
        "Symbol",
        "Description",
        "Qty (Quantity)",
        "Price",
        "Mkt Val (Market Value)",
        "Cost Basis",
        "Asset Type",
    ]
    if include_extra_blank_col:
        cols.append("")

    data_rows = [
        ["Cash & Cash Investments", "Cash Sweep", "--", "--", "$1,250.00", "--", "Cash & Cash Investments"],
        ["912828YV6", "US TREASURIES 1.5% 2028", "20", "92.5", "18500", "1850", "Fixed Income"],
        ["CORP99", "Corporate Note", "5", "101.25", "506.25", "506.25", "Fixed Income"],
        ["VTI", "Vanguard Total Stock Market ETF", "10", "290.5", "2905", "2500", "ETF"],
        ["DEFUNCT", "Cancelled Shares", "50", "N/A", "0", "1000", "Equity"],
    ]
    if include_extra_blank_col:
        data_rows = [row + [""] for row in data_rows]

    with path.open("w", encoding="utf-8", newline="") as f:
        f.write(f"Positions for account {acct_name} ...{last3} as of 04:00 PM ET, {date_slash}\n")
        f.write("Positions as of market close.\n")
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(cols)
        writer.writerows(data_rows)
        f.write('Total,,"$34,661.25",,,\n')
    return path

class TestEndToEndCliIntegration(unittest.TestCase):
    def test_end_to_end_schwab_cli_no_overwrite_and_batch_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            work_dir = Path(tmpdir)
            schwab_dir = work_dir / "Schwab"
            schwab_dir.mkdir()

            # Invalid input file followed by valid input file
            bad_file = schwab_dir / "Individual-Positions-2026-11-29-160000.csv"
            bad_file.write_text("Invalid header\nBad\n", encoding="utf-8")

            good_file = _make_representative_schwab_csv(
                schwab_dir / "Individual-Positions-2026-11-29-160500.csv"
            )

            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                rc = cli.main(["Schwab", str(work_dir), "--verbosity", "LOG"])

            self.assertEqual(rc, 0)
            expected_out = schwab_dir / "Individual-Positions-2026-11-29-160500_Individual_456_preprocessed.csv"
            self.assertTrue(expected_out.exists())
            self.assertFalse(
                (schwab_dir / "Individual-Positions-2026-11-29-160000_Individual_456_preprocessed.csv").exists()
            )

            with expected_out.open("r", encoding="utf-8", newline="") as f:
                rows = list(csv.reader(f))

            self.assertEqual(
                rows[0],
                [
                    "Date",
                    "Symbol",
                    "Quantity",
                    "Avg Cost",
                    "Description",
                    "Price",
                    "Mkt Val (Market Value)",
                    "Cost Basis",
                    "Asset Type",
                ],
            )
            by_sym = {r[1]: r for r in rows[1:]}
            self.assertNotIn("DEFUNCT", by_sym)
            self.assertEqual(by_sym["$CASH"][0], "2026-11-29")
            self.assertEqual(by_sym["$CASH"][2], "1250")
            self.assertEqual(by_sym["$CASH"][3], "")
            self.assertEqual(by_sym["$CASH"][5], "1")
            self.assertEqual(by_sym["$CASH"][6], "")

            self.assertEqual(by_sym["912828YV6"][2], "20")
            self.assertEqual(by_sym["912828YV6"][5], "0.925")
            self.assertEqual(by_sym["912828YV6"][3], "92.5")

            self.assertEqual(by_sym["CORP99"][5], "101.25")
            self.assertEqual(by_sym["VTI"][3], "250")

            # Re-running does not overwrite existing output
            expected_out.write_text("KEEP_EXISTING\n", encoding="utf-8")
            stdout_buf2 = io.StringIO()
            with redirect_stdout(stdout_buf2):
                rc2 = cli.main(["Schwab", str(work_dir), "--verbosity", "DEBUG"])
            self.assertEqual(rc2, 0)
            self.assertEqual(expected_out.read_text(encoding="utf-8"), "KEEP_EXISTING\n")
            self.assertIn("Output file already exists", stdout_buf2.getvalue())

    def test_unsupported_provider_exits_1_without_traceback(self) -> None:
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
            rc = cli.main(["UnknownBroker"])
        self.assertEqual(rc, 1)
        combined = stdout_buf.getvalue() + stderr_buf.getvalue()
        self.assertNotIn("Traceback (most recent call last):", combined)
        self.assertIn("Unsupported provider", combined)


if __name__ == "__main__":
    unittest.main()
