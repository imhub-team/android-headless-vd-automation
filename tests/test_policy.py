from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from farm.policy import scan_no_paid_api

from .helpers import REPO_ROOT


class NoPaidApiTest(unittest.TestCase):
    def test_repository_has_no_paid_vision_api(self):
        violations = scan_no_paid_api(REPO_ROOT)
        self.assertEqual(violations, [], "\n".join(violations))

    def test_scanner_detects_paid_endpoint(self):
        host = "ocr." + "aliyuncs.com"
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bad.py"
            target.write_text(f'URL = "https://{host}/v1/ocr"\n', encoding="utf-8")
            violations = scan_no_paid_api(tmp)
        self.assertEqual(len(violations), 1)
        self.assertIn("paid_endpoint", violations[0])

    def test_scanner_detects_cloud_credential(self):
        line = "api_" + "key = 'abcdefghijklmnop1234'\n"
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bad.py"
            target.write_text(line, encoding="utf-8")
            violations = scan_no_paid_api(tmp)
        self.assertEqual(len(violations), 1)
        self.assertIn("cloud_credential", violations[0])

    def test_scanner_detects_bearer_header(self):
        line = "Authorization: Bearer " + "a" * 24 + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bad.sh"
            target.write_text(line, encoding="utf-8")
            violations = scan_no_paid_api(tmp)
        self.assertEqual(len(violations), 1)
        self.assertIn("bearer_credential", violations[0])


if __name__ == "__main__":
    unittest.main()
