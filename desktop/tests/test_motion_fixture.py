"""Static offline-safety checks for the T58/T59 motion test fixture."""
from pathlib import Path
import unittest

DESKTOP = Path(__file__).resolve().parent.parent
FIXTURES = DESKTOP / "fixtures"


class MotionFixtureStaticTest(unittest.TestCase):
    def setUp(self):
        self.html = (FIXTURES / "motion.html").read_text(encoding="utf8")

    def test_offline_source_page_contract(self):
        self.assertIn("Content-Security-Policy", self.html)
        self.assertIn("default-src 'none'", self.html)
        self.assertEqual(self.html.count("<script>"), 1)
        self.assertNotRegex(self.html, r"<script[^>]+src=")
        self.assertNotRegex(self.html, r"<link\b")
        self.assertNotIn("http://", self.html)
        self.assertNotIn("https://", self.html)
        for token in (
            "local" + "Storage",
            "sessionStorage",
            "document.cookie",
            "XMLHttpRequest",
            "WebSocket",
            "sendBeacon",
            "indexedDB",
            "fetch(",
        ):
            self.assertNotIn(token, self.html)
        self.assertNotRegex(self.html, r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
        for local_marker in ("C:\\Users\\", "/home/", "file:///"):
            self.assertNotIn(local_marker, self.html)

    def test_source_is_60hz_with_17_bit_frame_bar_and_stop_resume_phases(self):
        self.assertIn('width="2400"', self.html)
        self.assertIn('height="1080"', self.html)
        self.assertIn("var SOURCE_HZ = 60;", self.html)
        self.assertIn("var BAR_BITS = 17;", self.html)
        self.assertIn("var BAR_MODULO = 1 << BAR_BITS;", self.html)
        for phase_id in ("static", "uniform", "fast", "stop", "resume", "settle"):
            self.assertIn('id: "%s"' % phase_id, self.html)
        self.assertIn("requestAnimationFrame(tick)", self.html)
        self.assertIn('evidence: "source_raf"', self.html)
        self.assertIn("not independent actual desktop presentation evidence", self.html)
        self.assertIn("不代表桌面实际呈现", self.html)
        self.assertIn("STATIC REFERENCE", self.html)
        self.assertIn("MOVING SMALL-TEXT TEXTURE", self.html)

    def test_node_browser_check_is_headless_via_shared_harness(self):
        node_test = (FIXTURES / "motion.test.mjs").read_text(encoding="utf8")
        browser_test = (FIXTURES / "motion.browser.test.mjs").read_text(encoding="utf8")
        harness = (FIXTURES / "browser-harness.mjs").read_text(encoding="utf8")
        self.assertIn('./motion.html', node_test)
        self.assertIn('from "./browser-harness.mjs"', browser_test)
        self.assertNotIn("spawn(", browser_test)
        self.assertIn("--headless=new", harness)
        for content in (node_test, browser_test):
            self.assertNotRegex(content, r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
            for local_marker in ("C:\\Users\\", "/home/"):
                self.assertNotIn(local_marker, content)


if __name__ == "__main__":
    unittest.main()
