import argparse
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_report as r
import run_checks as rc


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


class WindowSmokeTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        patcher = mock.patch.object(rc, "REPO", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.release = self.root / "desktop" / "target" / "release"
        self.stage = self.root / "desktop" / "target" / "m0-win64"
        self.release.mkdir(parents=True)
        self.stage.mkdir(parents=True)
        self.exe_name = "touchweave-m0.exe" if sys.platform.startswith("win") else "touchweave-m0"

    def write_release(self, data=b"current-release"):
        exe = self.release / self.exe_name
        exe.write_bytes(data)
        return exe

    def required_stage_files(self):
        if sys.platform.startswith("win"):
            return ["avcodec-62.dll", "avutil-60.dll", "swresample-6.dll", "demo.twv"]
        if sys.platform == "darwin":
            return ["libavcodec.62.dylib", "libavutil.60.dylib", "libswresample.6.dylib", "demo.twv"]
        return ["libavcodec.so.62", "libavutil.so.60", "libswresample.so.6", "demo.twv"]

    def write_stage_deps(self, omit=None):
        for name in self.required_stage_files():
            if name == omit:
                continue
            (self.stage / name).write_bytes(("dep:" + name).encode())

    def run_layer_window(self, fake_run):
        platform_info = {
            "display": {"kind": "windows", "detail": "synthetic"},
            "graphics_backend": {},
        }
        with mock.patch.object(rc, "run_process", side_effect=fake_run):
            return rc.layer_window(argparse.Namespace(), platform_info)

    def test_missing_swresample_6_is_reported(self):
        for name in ("avcodec-62.dll", "avutil-60.dll", "demo.twv"):
            (self.stage / name).write_bytes(b"x")
        _, required, missing = rc.stage_deps_status("win32")
        self.assertIn("swresample-6.dll", required)
        self.assertEqual(missing, ["swresample-6.dll"])

    def test_missing_swresample_marks_smoke_untested_and_skips_smoke(self):
        self.write_release()
        swresample = next(name for name in self.required_stage_files() if "swresample" in name)
        self.write_stage_deps(omit=swresample)
        calls = []

        def fake_run(args, cwd=rc.REPO, timeout=600, env=None):
            calls.append(list(args))
            return 0, "home_ms=1 adapter=Vulkan home_gpu_ms=2\n", 1

        layer = self.run_layer_window(fake_run)
        smoke = next(c for c in layer["checks"] if c["name"] == "window_video_smoke")
        self.assertEqual(smoke["status"], r.UNTESTED)
        self.assertIn(swresample, smoke["reason"])
        self.assertFalse(any("--smoke" in args for args in calls))

    def test_smoke_uses_isolated_release_copy_not_stale_stage_exe(self):
        self.write_release(b"current-release")
        self.write_stage_deps()
        (self.stage / self.exe_name).write_bytes(b"stale-stage")
        seen = {}

        def fake_run(args, cwd=rc.REPO, timeout=600, env=None):
            if "--probe" in args:
                return 0, "home_ms=1 adapter=Vulkan home_gpu_ms=2\n", 1
            command = Path(args[0])
            directory = Path(cwd)
            seen["exe"] = command
            seen["cwd"] = directory
            seen["bytes"] = command.read_bytes()
            seen["files"] = {
                path.name: path.read_bytes()
                for path in directory.iterdir()
                if path.is_file()
            }
            return 0, "home_gpu_ms=1 rendered=2x2 first_update_ms=1 decoded=2\n", 1

        layer = self.run_layer_window(fake_run)
        smoke = next(c for c in layer["checks"] if c["name"] == "window_video_smoke")
        self.assertEqual(smoke["status"], r.PASSED)
        self.assertEqual(seen["exe"].name, self.exe_name)
        self.assertEqual(seen["bytes"], b"current-release")
        self.assertNotEqual(seen["cwd"], self.stage)
        self.assertNotEqual(seen["cwd"], self.release)
        for name in self.required_stage_files():
            self.assertEqual(seen["files"].get(name), (self.stage / name).read_bytes())
        self.assertFalse(seen["cwd"].exists(), "temporary smoke bundle should be cleaned up")
        self.assertEqual((self.stage / self.exe_name).read_bytes(), b"stale-stage")
        self.assertEqual(
            sorted(path.name for path in self.stage.iterdir()),
            sorted(self.required_stage_files() + [self.exe_name]),
        )

    def test_stale_stage_success_does_not_mask_current_release_failure(self):
        self.write_release(b"current-release")
        self.write_stage_deps()
        (self.stage / self.exe_name).write_bytes(b"stale-stage")
        smoke_paths = []

        def fake_run(args, cwd=rc.REPO, timeout=600, env=None):
            if "--probe" in args:
                return 0, "home_ms=1 adapter=Vulkan home_gpu_ms=2\n", 1
            command = Path(args[0])
            smoke_paths.append(command)
            if command.read_bytes() == b"stale-stage":
                return 0, "home_gpu_ms=1 rendered=2x2 first_update_ms=1 decoded=2\n", 1
            return 1, "current release failed\n", 1

        layer = self.run_layer_window(fake_run)
        smoke = next(c for c in layer["checks"] if c["name"] == "window_video_smoke")
        self.assertEqual(smoke["status"], r.FAILED)
        self.assertIn("current release failed", smoke["reason"])
        self.assertEqual(len(smoke_paths), 1)
        self.assertNotEqual(smoke_paths[0], self.stage / self.exe_name)

    def test_release_copy_digest_mismatch_is_untested(self):
        release = self.write_release(b"current-release")
        self.write_stage_deps()
        (self.stage / self.exe_name).write_bytes(b"stale-stage")
        real_copy2 = shutil.copy2

        def racing_copy(src, dst, *args, **kwargs):
            real_copy2(src, dst, *args, **kwargs)
            if Path(src) == release:
                Path(dst).write_bytes(b"changed-during-copy")

        calls = []

        def fake_run(args, cwd=rc.REPO, timeout=600, env=None):
            calls.append(list(args))
            return 0, "home_ms=1 adapter=Vulkan home_gpu_ms=2\n", 1

        with mock.patch.object(rc.shutil, "copy2", side_effect=racing_copy):
            layer = self.run_layer_window(fake_run)
        smoke = next(c for c in layer["checks"] if c["name"] == "window_video_smoke")
        self.assertEqual(smoke["status"], r.UNTESTED)
        self.assertIn("摘要", smoke["reason"])
        self.assertFalse(any("--smoke" in args for args in calls))


if __name__ == "__main__":
    unittest.main()
