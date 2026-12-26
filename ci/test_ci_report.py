import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_report as r


class ReportLogicTests(unittest.TestCase):
    def test_zero_checks_never_pass(self):
        layer = r.make_layer("unit", "Unit tests", [])
        self.assertEqual(layer["status"], r.UNTESTED)
        report = r.build_report(
            platform_info={"os": "Synthetic"},
            layers=[layer],
            verification={},
            cases={},
        )
        self.assertEqual(report["summary"]["passed"], 0)
        self.assertEqual(report["summary"]["untested"], 1)
        self.assertNotEqual(report["summary"]["conclusion"], "passed")

    def test_only_ignored_cargo_tests_are_untested(self):
        output = (
            "test session::tests::loopback_video_and_touch ... ignored\n"
            "test session::tests::disconnect_during_slide ... ignored\n"
            "test result: ok. 0 passed; 0 failed; 2 ignored; 0 measured; 0 filtered out; finished in 0.01s\n"
        )
        checks = r.parse_cargo_test_output(output, 0)
        self.assertEqual([c["status"] for c in checks], [r.UNTESTED, r.UNTESTED])
        layer = r.make_layer("loopback", "Loopback", checks)
        self.assertEqual(layer["status"], r.UNTESTED)
        self.assertEqual(r.aggregate_status([r.PASSED, r.UNTESTED]), r.PARTIAL)
        report = r.build_report(
            platform_info={"os": "Synthetic"},
            layers=[layer],
            verification={},
            cases={},
        )
        self.assertEqual(report["summary"]["passed"], 0)
        self.assertEqual(report["summary"]["untested"], 1)
        self.assertNotEqual(report["summary"]["conclusion"], "passed")


    def test_missing_dependency_check_is_explicit_untested(self):
        check = r.untested_check(
            "session::tests::disconnect_during_slide",
            "requires staged FFmpeg libraries and demo.twv",
        )
        layer = r.make_layer("loopback", "Loopback tests", [check])
        self.assertEqual(layer["status"], r.UNTESTED)
        self.assertIn("FFmpeg", layer["checks"][0]["reason"])
        report = r.build_report(
            platform_info={"os": "Synthetic"},
            layers=[layer],
            verification={"disconnect": r.verification_from_checks([check])},
            cases={"T35": r.make_case("T35", "会话隔离", [check])},
        )
        self.assertEqual(report["verification"]["disconnect"]["status"], r.UNTESTED)
        self.assertEqual(report["cases"]["T35"]["status"], r.UNTESTED)
        self.assertNotEqual(report["summary"]["conclusion"], r.PASSED)
        self.assertTrue(any(item["item"] == "disconnect" for item in report["untested"]))

    def test_headless_or_missing_desktop_is_untested(self):
        self.assertEqual(r.classify_display("Linux", {})["kind"], "headless")
        self.assertEqual(r.classify_display("Linux", {"DISPLAY": ":99"})["kind"], "x11")
        self.assertEqual(r.classify_display("Linux", {"WAYLAND_DISPLAY": "wayland-0"})["kind"], "wayland")
        self.assertEqual(r.classify_display("Windows", {})["kind"], "windows")
        self.assertEqual(r.classify_display("Darwin", {})["kind"], "macos")

        unavailable = r.probe_check("headless", None, "", "")
        self.assertEqual(unavailable["status"], r.UNTESTED)
        self.assertIn("交互桌面", unavailable["reason"])

        ok = r.probe_check(
            "windows", 0,
            "home_ms=415 adapter=Vulkan\nhome_gpu_ms=540\n", "",
        )
        self.assertEqual(ok["status"], r.PASSED)
        self.assertEqual(ok["adapter"], "Vulkan")

        no_gpu = r.probe_check("x11", 0, "home_ms=415\n", "")
        self.assertEqual(no_gpu["status"], r.FAILED)
        self.assertIn("home_gpu_ms", no_gpu["reason"])

        env_failure = r.probe_check("x11", 1, "", "wgpu error: no suitable adapter or surface")
        self.assertEqual(env_failure["status"], r.UNTESTED)
        crash = r.probe_check("windows", 1, "", "thread panicked at index out of bounds")
        self.assertEqual(crash["status"], r.FAILED)

    def test_failure_is_never_masked_and_ignored_does_not_pass(self):
        output = (
            "test alpha ... ok\n"
            "test beta ... ignored\n"
            "test gamma ... FAILED\n"
            "test result: FAILED. 1 passed; 1 failed; 1 ignored; 0 measured; 0 filtered out\n"
        )
        checks = r.parse_cargo_test_output(output, 101)
        self.assertEqual([c["status"] for c in checks], [r.PASSED, r.UNTESTED, r.FAILED])
        layer = r.make_layer("unit", "Unit", checks)
        self.assertEqual(layer["status"], r.FAILED)
        report = r.build_report(
            platform_info={"os": "Synthetic"},
            layers=[layer],
            verification={"key_combo_sequence": r.verification_from_checks(checks)},
            cases={"T37": r.make_case("T37", "输入对照", checks)},
        )
        self.assertEqual(report["summary"]["conclusion"], r.FAILED)
        self.assertGreaterEqual(report["summary"]["failed"], 2)
        self.assertNotEqual(report["verification"]["key_combo_sequence"]["status"], r.PASSED)
        self.assertNotEqual(report["cases"]["T37"]["status"], r.PASSED)

    def test_failed_cargo_exit_without_results_is_failed(self):
        checks = r.parse_cargo_test_output("error: could not compile", 101)
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0]["status"], r.FAILED)

    def test_verification_aggregation_keeps_partial_and_empty(self):
        passed = r.passed_check("a")
        untested = r.untested_check("b", "not available")
        failed = r.failed_check("c", "boom")
        self.assertEqual(r.verification_from_checks([])["status"], r.UNTESTED)
        self.assertEqual(r.verification_from_checks([passed])["status"], r.PASSED)
        partial = r.verification_from_checks([passed, untested])
        self.assertEqual(partial["status"], r.PARTIAL)
        self.assertIn("not available", partial["reason"])
        self.assertEqual(r.verification_from_checks([passed, failed])["status"], r.FAILED)

    def test_public_report_text_is_redacted(self):
        raw = (
            r"C:\Users\admin\work\touchweave user@example.com SECRET-ABC123 "
            r"/home/admin/project"
        )
        clean = r.redact_text(raw, root=r"C:\Users\admin\work\touchweave", home=r"C:\Users\admin")
        self.assertNotIn("C:\\Users\\admin", clean)
        self.assertNotIn("user@example.com", clean)
        self.assertNotIn("SECRET-ABC123", clean)
        self.assertNotIn("/home/admin", clean)
        self.assertIn("<repo>", clean)


if __name__ == "__main__":
    unittest.main()
