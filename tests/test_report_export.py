import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from report_export import _read_printed_pdf


class ReportExportTests(unittest.TestCase):
    def test_delayed_and_partial_browser_output(self):
        with TemporaryDirectory() as folder:
            dest = Path(folder) / "report.pdf"
            complete = b"%PDF-1.7\nexample\n%%EOF\n"
            chunks = iter((complete[:12], complete))
            with patch("report_export.time.sleep", side_effect=lambda _: dest.write_bytes(next(chunks))):
                self.assertEqual(_read_printed_pdf(dest, time.monotonic() + 5), complete)
            dest.write_bytes(complete[:12])
            with self.assertRaises(TimeoutError):
                _read_printed_pdf(dest, time.monotonic())
