#!/usr/bin/env python3
"""Layered CI runner for the TouchWeave repository.

Exit code 0 only when no executed check failed. Untested work (missing desktop,
missing FFmpeg fixtures, unsupported legacy runtime, real device, etc.) is
recorded explicitly in the sanitized JSON report and never counted as passed.
"""
import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_report as report_lib  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
DEFAULT_LAYERS = [
    "compile", "unit", "synthetic", "loopback", "legacy", "window", "real_device",
]
LOOPBACK_TESTS = [
    "session::tests::loopback_video_and_touch",
    "session::tests::disconnect_during_slide",
]


def cargo_cmd(*args):
    return ["cargo"] + list(args)


def run_process(args, cwd=REPO, timeout=600, env=None):
    start = time.perf_counter()
    merged_env = os.environ.copy()
    merged_env["CARGO_TERM_COLOR"] = "never"
    if env:
        merged_env.update(env)
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            env=merged_env,
        )
        output = proc.stdout.decode("utf-8", "replace")
        return proc.returncode, output, int((time.perf_counter() - start) * 1000)
    except FileNotFoundError as exc:
        return 127, str(exc), int((time.perf_counter() - start) * 1000)
    except subprocess.TimeoutExpired:
        return 124, "timeout after %ss" % timeout, int((time.perf_counter() - start) * 1000)


def short_reason(text, limit=220):
    line = (text or "").strip().splitlines()
    first = line[0] if line else ""
    if len(first) > limit:
        first = first[: limit - 3] + "..."
    return first


def git_value(args, fallback="unknown"):
    try:
        out = subprocess.check_output(
            ["git"] + args, cwd=str(REPO), stderr=subprocess.DEVNULL
        ).decode("utf-8", "replace").strip()
        return out or fallback
    except Exception:
        return fallback


def rust_info():
    rc_v, out_v, _ = run_process(["rustc", "--version"], timeout=30)
    rc_c, out_c, _ = run_process(["cargo", "--version"], timeout=30)
    rc_host, out_host, _ = run_process(["rustc", "-vV"], timeout=30)
    info = {
        "rustc": out_v.strip() if rc_v == 0 else None,
        "cargo": out_c.strip() if rc_c == 0 else None,
        "host_target": None,
        "rustc_release": None,
    }
    if rc_host == 0:
        for line in out_host.splitlines():
            if line.startswith("host:"):
                info["host_target"] = line.split(":", 1)[1].strip()
            elif line.startswith("release:"):
                info["rustc_release"] = line.split(":", 1)[1].strip()
    return info


def normalize_arch(machine):
    value = (machine or "").lower()
    return {
        "amd64": "x86_64",
        "x86_64": "x86_64",
        "arm64": "aarch64",
        "aarch64": "aarch64",
        "x86": "x86",
    }.get(value, value or "unknown")


def collect_platform(target_override=None, evidence_kind="native_run"):
    system = platform.system()
    machine = platform.machine()
    info = {
        "os": system,
        "platform": platform.platform(),
        "os_release": platform.release(),
        "os_version": platform.version(),
        "arch": normalize_arch(machine),
        "machine": machine,
        "runner": "github-actions" if os.environ.get("GITHUB_ACTIONS") == "true" else "local",
        "ci_image": os.environ.get("ImageOS") or os.environ.get("ImageVersion"),
        "commit": git_value(["rev-parse", "--short=12", "HEAD"]),
        "dirty": bool(git_value(["status", "--porcelain"]) not in ("", "unknown")),
        "evidence_kind": evidence_kind,
        "display": report_lib.classify_display(system, os.environ),
        "graphics_backend": {
            "observed": False,
            "api": None,
            "note": "window probe did not run",
        },
    }
    info.update(rust_info())
    info["target_triple"] = target_override or info.get("host_target") or platform.machine()
    if target_override and target_override != info.get("host_target"):
        info["evidence_kind"] = "compile_only_cross_target"
    return info


def sanitize_tree(value, root, home):
    if isinstance(value, str):
        return report_lib.redact_text(value, root=root, home=home)
    if isinstance(value, list):
        return [sanitize_tree(item, root, home) for item in value]
    if isinstance(value, dict):
        return {key: sanitize_tree(item, root, home) for key, item in value.items()}
    return value


# --------------------------------------------------------------------------
# Layers


def layer_compile(args, platform_info):
    checks = []
    cross_targets = list(args.cross_target or [])
    if not args.cross_only:
        rc, out, dur = run_process(
            [sys.executable, "-B", "-I", str(REPO / "ci" / "test_ci_report.py")],
            timeout=120,
        )
        checks.append(
            report_lib.passed_check("ci_report_tests", duration_ms=dur)
            if rc == 0
            else report_lib.failed_check("ci_report_tests", "CI 报告逻辑测试失败（退出码 %s）：%s" % (rc, short_reason(out)), duration_ms=dur)
        )

        py_tests = sorted((REPO / "desktop" / "tests").glob("test_*.py"))
        if py_tests:
            rc, out, dur = run_process(
                [sys.executable, "-B", "-I", "-m", "unittest", "discover", "-s", "desktop/tests", "-p", "test_*.py"],
                timeout=240,
            )
            count_match = re.search(r"Ran\s+(\d+)\s+tests?", out)
            count = int(count_match.group(1)) if count_match else 0
            if rc == 0 and count > 0:
                checks.append(report_lib.passed_check("python_desktop_tests", duration_ms=dur, tests=count))
            elif rc == 0:
                checks.append(report_lib.untested_check("python_desktop_tests", "desktop/tests 的 Python 测试发现数量为 0，未计为通过"))
            else:
                checks.append(report_lib.failed_check("python_desktop_tests", "desktop/tests Python 回归失败（退出码 %s）：%s" % (rc, short_reason(out)), duration_ms=dur))
        else:
            checks.append(report_lib.untested_check("python_desktop_tests", "desktop/tests/test_*.py 未找到，未执行 Python 回归"))

        fmt_cmd = cargo_cmd("fmt", "--manifest-path", "desktop/Cargo.toml", "--all", "--", "--check")
        rc, out, dur = run_process(fmt_cmd, timeout=180)
        checks.append(
            report_lib.passed_check("cargo_fmt", duration_ms=dur)
            if rc == 0
            else report_lib.failed_check("cargo_fmt", "cargo fmt --check 失败（退出码 %s）" % rc, duration_ms=dur)
        )

        clippy_cmd = cargo_cmd(
            "clippy", "-j", "4", "--locked", "--release",
            "--manifest-path", "desktop/Cargo.toml", "--all-targets", "--", "-D", "warnings",
        )
        rc, out, dur = run_process(clippy_cmd, timeout=900)
        checks.append(
            report_lib.passed_check("cargo_clippy", duration_ms=dur)
            if rc == 0
            else report_lib.failed_check("cargo_clippy", "cargo clippy -D warnings 失败（退出码 %s）：%s" % (rc, short_reason(out)), duration_ms=dur)
        )

        build_cmd = cargo_cmd(
            "build", "-j", "4", "--locked", "--release",
            "--manifest-path", "desktop/Cargo.toml",
        )
        rc, out, dur = run_process(build_cmd, timeout=900)
        checks.append(
            report_lib.passed_check("cargo_build", duration_ms=dur)
            if rc == 0
            else report_lib.failed_check("cargo_build", "cargo build --release 失败（退出码 %s）：%s" % (rc, short_reason(out)), duration_ms=dur)
        )
    for target in cross_targets:
        cmd = cargo_cmd(
            "check", "-j", "4", "--locked", "--release",
            "--manifest-path", "desktop/Cargo.toml", "--target", target,
        )
        rc, out, dur = run_process(cmd, timeout=900)
        name = "cargo_check[%s]" % target
        checks.append(
            report_lib.passed_check(name, duration_ms=dur)
            if rc == 0
            else report_lib.failed_check(name, "目标 %s 编译检查失败（退出码 %s）：%s" % (target, rc, short_reason(out)), duration_ms=dur)
        )
    if args.cross_only and not cross_targets:
        checks.append(report_lib.failed_check("cargo_check", "--cross-only 需要至少一个 --cross-target"))
    reason = None
    if not checks:
        reason = "编译层没有执行任何检查"
    return report_lib.make_layer("compile", "编译与静态检查", checks, reason=reason)


def layer_unit(args, platform_info, loopback_selected):
    cmd = cargo_cmd(
        "test", "-j", "4", "--locked", "--release",
        "--manifest-path", "desktop/Cargo.toml", "--bins",
        "--", "--test-threads=1",
    )
    rc, out, dur = run_process(cmd, timeout=900)
    parsed = report_lib.parse_cargo_test_output(out, rc)
    checks = []
    deferred = []
    for item in parsed:
        if item["status"] == report_lib.UNTESTED and loopback_selected:
            deferred.append(item)
            continue
        checks.append(item)
    if rc != 0 and not any(c["status"] == report_lib.FAILED for c in checks):
        checks.append(report_lib.failed_check("unit_tests_exit", "cargo test 单元测试退出码 %s：%s" % (rc, short_reason(out))))
    if not parsed and rc != 0:
        # parse_cargo_test_output already emits a cargo test failure item.
        pass
    return report_lib.make_layer("unit", "原生单元测试", checks), deferred


def rust_integration_targets():
    tests_dir = REPO / "desktop" / "tests"
    if not tests_dir.is_dir():
        return []
    names = [path.stem for path in tests_dir.glob("*.rs") if path.is_file()]
    for path in tests_dir.iterdir():
        if path.is_dir() and not path.name.startswith(".") and (path / "main.rs").is_file():
            names.append(path.name)
    return sorted(set(names))


def layer_synthetic(args, platform_info):
    targets = rust_integration_targets()
    if not targets:
        reason = "desktop/tests 下没有发现 Rust 集成测试文件"
        return report_lib.make_layer(
            "synthetic", "合成协议、版本与组合键回归",
            [report_lib.untested_check("rust_integration_tests", reason)], reason=reason,
        )
    cmd = cargo_cmd(
        "test", "-j", "4", "--locked", "--release",
        "--manifest-path", "desktop/Cargo.toml",
    )
    for target in targets:
        cmd.extend(["--test", target])
    cmd.extend(["--", "--test-threads=1"])
    rc, out, dur = run_process(cmd, timeout=900)
    checks = report_lib.parse_cargo_test_output(out, rc)
    if rc != 0 and not checks:
        checks.append(report_lib.failed_check("synthetic_tests", "合成测试退出码 %s：%s" % (rc, short_reason(out))))
    elif rc != 0 and not any(c["status"] == report_lib.FAILED for c in checks):
        checks.append(report_lib.failed_check("synthetic_tests_exit", "合成测试进程退出码 %s：%s" % (rc, short_reason(out))))
    if rc == 0 and not checks:
        checks = []
    return report_lib.make_layer("synthetic", "合成协议、版本与组合键回归", checks)


def stage_required_files(platform_name=None):
    plat = sys.platform if platform_name is None else platform_name
    if plat.startswith("win"):
        libs = ["avcodec-62.dll", "avutil-60.dll", "swresample-6.dll"]
    elif plat == "darwin":
        libs = ["libavcodec.62.dylib", "libavutil.60.dylib", "libswresample.6.dylib"]
    else:
        libs = ["libavcodec.so.62", "libavutil.so.60", "libswresample.so.6"]
    return libs + ["demo.twv"]


def stage_deps_status(platform_name=None):
    stage = REPO / "desktop" / "target" / "m0-win64"
    required = stage_required_files(platform_name)
    missing = [name for name in required if not (stage / name).is_file()]
    return stage, required, missing


def layer_loopback(args, platform_info, deferred_names=None):
    if deferred_names is None:
        expected_names = list(LOOPBACK_TESTS)
    else:
        expected_names = [c["name"] if isinstance(c, dict) else str(c) for c in deferred_names]
    stage, required, missing = stage_deps_status()
    if missing:
        reason = "requires staged FFmpeg libraries and demo.twv; missing: %s" % ", ".join(missing)
        if not expected_names:
            return report_lib.make_layer(
                "loopback", "原生回环断线与首帧延迟",
                [report_lib.untested_check("ignored_loopback_tests", "没有发现 ignored 回环测试")],
                reason=reason,
            )
        checks = [report_lib.untested_check(name, reason) for name in expected_names]
        return report_lib.make_layer("loopback", "原生回环断线与首帧延迟", checks, reason=reason)
    cmd = cargo_cmd(
        "test", "-j", "4", "--locked", "--release",
        "--manifest-path", "desktop/Cargo.toml", "--bins",
        "--", "--ignored", "--test-threads=1",
    )
    rc, out, dur = run_process(cmd, timeout=240)
    parsed = report_lib.parse_cargo_test_output(out, rc)
    by_name = {}
    for item in parsed:
        by_name.setdefault(item["name"], item)
    checks = []
    for name in expected_names:
        if name in by_name:
            checks.append(by_name[name])
        else:
            checks.append(report_lib.failed_check(name, "已准备 FFmpeg/demo 依赖但 ignored 回环测试未运行（退出码 %s）：%s" % (rc, short_reason(out))))
    for name, item in by_name.items():
        if name not in expected_names and name != "cargo test":
            checks.append(item)
    if not checks:
        checks.append(report_lib.untested_check("ignored_loopback_tests", "cargo test --ignored 没有发现测试"))
    if rc != 0 and not any(c["status"] == report_lib.FAILED for c in checks):
        checks.append(report_lib.failed_check("loopback_tests_exit", "回环测试退出码 %s：%s" % (rc, short_reason(out))))
    return report_lib.make_layer("loopback", "原生回环断线与首帧延迟", checks)


def find_csc():
    if not sys.platform.startswith("win"):
        return None
    root = os.environ.get("SystemRoot", r"C:\Windows")
    for sub in ("Microsoft.NET\\Framework64\\v4.0.30319\\csc.exe", "Microsoft.NET\\Framework\\v4.0.30319\\csc.exe"):
        candidate = Path(root) / sub
        if candidate.is_file():
            return candidate
    return None


CORE_SOURCES = [
    "Core/StrictJson.cs", "Core/Model.cs", "Core/Calibration.cs", "Core/LocalProfile.cs",
    "Core/Runtime.cs", "Core/Sharing.cs", "Core/Library.cs", "Core/Import.cs",
    "Core/Legacy.cs", "Core/Samples.cs", "TouchEvent.cs",
]
LEGACY_IDS = [
    "legacy_library_standard_roundtrip",
    "legacy_library_portable_roundtrip",
    "legacy_library_personal_and_calibration",
    "legacy_library_conflict_reversible",
    "legacy_library_corrupt_recovery",
    "legacy_library_four_packs",
    "legacy_library_portrait_reader",
    "legacy_bad_version_rejected",
    "legacy_profile_migration_original_unchanged",
    "legacy_shared_key_combo_layout",
    "legacy_shared_key_combos",
]


def layer_legacy(args, platform_info):
    csc = find_csc()
    reason = "旧版 C# 核心/.NET Framework 4.8 仅在 Windows 可用；本平台记为未测（独立客户端 M1.2 迁移尚未实现）"
    if csc is None:
        return report_lib.make_layer("legacy", "旧库兼容与旧核心回归", [report_lib.untested_check("legacy_csharp_core", reason)], reason=reason)
    fixtures = REPO / "ci" / "fixtures"
    if not fixtures.is_dir():
        return report_lib.make_layer("legacy", "旧库兼容与旧核心回归", [report_lib.failed_check("legacy_fixtures", "缺少合成夹具目录 ci/fixtures")])
    tmp = Path(tempfile.mkdtemp(prefix="touchweave-ci-legacy-"))
    checks = []
    try:
        common = [
            str(csc), "/nologo", "/codepage:65001", "/optimize+",
            "/r:System.Net.Http.dll", "/r:System.Web.Extensions.dll",
            "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll", "/target:exe",
        ]
        legacy_exe = tmp / "LegacyCompat.exe"
        cmd = common + ["/out:" + str(legacy_exe)] + [str(REPO / s) for s in CORE_SOURCES] + [str(REPO / "ci" / "LegacyCompat.cs")]
        rc, out, _ = run_process(cmd, timeout=180)
        if rc != 0 or not legacy_exe.is_file():
            checks.append(report_lib.failed_check("legacy_harness_compile", "LegacyCompat 编译失败（退出码 %s）：%s" % (rc, short_reason(out))))
        else:
            rc, out, _ = run_process([str(legacy_exe), str(fixtures)], timeout=180)
            seen = set()
            for line in out.splitlines():
                if not (line.startswith("PASS\t") or line.startswith("FAIL\t")):
                    continue
                parts = line.split("\t", 2)
                state, check_id = parts[0], parts[1]
                detail = parts[2] if len(parts) > 2 else ""
                seen.add(check_id)
                if state == "PASS":
                    checks.append(report_lib.passed_check(check_id))
                else:
                    checks.append(report_lib.failed_check(check_id, short_reason(detail)))
            for check_id in LEGACY_IDS:
                if check_id not in seen:
                    checks.append(report_lib.failed_check(check_id, "LegacyCompat 未产出该检查结果（退出码 %s）：%s" % (rc, short_reason(out))))
            if rc != 0 and not any(c["status"] == report_lib.FAILED for c in checks):
                checks.append(report_lib.failed_check("legacy_harness_exit", "LegacyCompat 退出码 %s" % rc))

        spec_exe = tmp / "SpecTests.exe"
        cmd = common + ["/out:" + str(spec_exe)] + [str(REPO / s) for s in CORE_SOURCES] + [str(REPO / "SpecTests.cs")]
        rc, out, _ = run_process(cmd, timeout=180)
        if rc != 0 or not spec_exe.is_file():
            checks.append(report_lib.failed_check("legacy_spec_tests_compile", "SpecTests 编译失败（退出码 %s）：%s" % (rc, short_reason(out))))
        else:
            rc, out, _ = run_process([str(spec_exe)], timeout=180)
            match = re.search(r"(\d+)\s+spec tests passed", out)
            if rc == 0 and match:
                checks.append(report_lib.passed_check("legacy_spec_tests", count=int(match.group(1))))
            else:
                checks.append(report_lib.failed_check("legacy_spec_tests", "SpecTests 失败（退出码 %s）：%s" % (rc, short_reason(out))))
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)
    return report_lib.make_layer("legacy", "旧库兼容与旧核心回归", checks)


def exe_path_for(stage=False):
    if sys.platform.startswith("win"):
        name = "touchweave-m0.exe"
    else:
        name = "touchweave-m0"
    base = REPO / "desktop" / "target"
    if stage:
        return base / "m0-win64" / name
    return base / "release" / name


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def layer_window(args, platform_info):
    checks = []
    exe = exe_path_for(False)
    display_kind = platform_info["display"]["kind"]
    adapter = None
    probe_ok = False
    if not exe.is_file():
        checks.append(report_lib.untested_check("window_probe", "release 可执行文件尚未构建，窗口探针未执行"))
    elif display_kind in ("headless", "unknown"):
        probe = report_lib.probe_check(display_kind, None, "", "")
        checks.append(probe)
    else:
        rc, out, dur = run_process([str(exe), "--probe"], cwd=exe.parent, timeout=40)
        probe = report_lib.probe_check(display_kind, rc, out, "")
        probe["duration_ms"] = dur
        checks.append(probe)
        if probe["status"] == report_lib.PASSED:
            probe_ok = True
            adapter = probe.get("adapter")
    if probe_ok:
        platform_info["graphics_backend"] = {
            "observed": True,
            "api": adapter if adapter and adapter != "unobserved" else None,
            "source": "touchweave-m0 --probe",
        }
    else:
        platform_info["graphics_backend"] = {
            "observed": False,
            "api": None,
            "note": short_reason(checks[0].get("reason") or "probe did not run"),
        }

    stage, required, missing = stage_deps_status()
    if missing:
        checks.append(report_lib.untested_check("window_video_smoke", "requires staged FFmpeg libraries and demo.twv; missing: %s" % ", ".join(missing)))
    elif not probe_ok:
        checks.append(report_lib.untested_check("window_video_smoke", "首页窗口探针未通过，跳过离线视频窗口冒烟"))
    else:
        bundle = None
        smoke_exe = None
        try:
            try:
                release_digest = file_sha256(exe)
                bundle = Path(tempfile.mkdtemp(prefix="touchweave-ci-window-"))
                smoke_exe = bundle / exe.name
                shutil.copy2(exe, smoke_exe)
                for name in required:
                    shutil.copy2(stage / name, bundle / name)
                copied_digest = file_sha256(smoke_exe)
            except OSError as exc:
                checks.append(report_lib.untested_check(
                    "window_video_smoke",
                    "无法准备隔离冒烟副本：%s" % short_reason(str(exc)),
                ))
                smoke_exe = None
            else:
                if copied_digest != release_digest:
                    checks.append(report_lib.untested_check(
                        "window_video_smoke",
                        "当前 release 可执行文件在准备隔离副本时摘要不一致，未执行离线视频窗口冒烟",
                    ))
                    smoke_exe = None
            if smoke_exe is not None:
                rc, out, dur = run_process([str(smoke_exe), "--smoke"], cwd=bundle, timeout=40)
                ok = rc == 0 and "home_gpu_ms=" in out and "rendered=" in out
                checks.append(
                    report_lib.passed_check("window_video_smoke", duration_ms=dur)
                    if ok
                    else report_lib.failed_check("window_video_smoke", "离线视频窗口冒烟失败（退出码 %s）：%s" % (rc, short_reason(out)), duration_ms=dur)
                )
        finally:
            if bundle is not None:
                shutil.rmtree(bundle, ignore_errors=True)
    checks.append(report_lib.untested_check(
        "interactive_focus_scaling_ime_keyboard",
        "需要交互桌面人工或窗口自动化验证失焦停止、窗口尺寸/缩放、键盘导航与中文输入法；本层只验证窗口创建与 GPU 回读",
    ))
    return report_lib.make_layer("window", "窗口交互冒烟", checks)


def layer_real_device(args, platform_info):
    reason = "真机验证需用户安排的授权 Android 设备；自动化不枚举设备、不连接手机"
    return report_lib.make_layer("real_device", "真机验证", [report_lib.untested_check("authorized_android_device", reason)], reason=reason)


# --------------------------------------------------------------------------
# Aggregation


def all_checks(layers, layer_ids):
    checks = []
    for layer in layers:
        if layer["id"] in layer_ids:
            checks.extend(layer["checks"])
    return checks


def named(checks, name):
    return [c for c in checks if c["name"] == name]


def matching(checks, needles):
    result = []
    for check in checks:
        lower = check["name"].lower()
        if any(needle.lower() in lower for needle in needles):
            result.append(check)
    return result


def build_verification_and_cases(layers, platform_info):
    unit_synth_loop = all_checks(layers, {"unit", "synthetic", "loopback"})
    synthetic_checks = all_checks(layers, {"synthetic"})
    legacy_checks = all_checks(layers, {"legacy"})
    window_checks = all_checks(layers, {"window"})
    compile_checks = all_checks(layers, {"compile"})
    real_checks = all_checks(layers, {"real_device"})

    frag = []
    for name in ("protocol::tests::split_stream_and_rotation", "fragmented_protocol_stream_reassembles_across_chunk_boundaries"):
        frag.extend(named(unit_synth_loop, name))
    bad_version = matching(unit_synth_loop + legacy_checks, ["wrong_service_version", "missing_server_is_rejected", "reject_wrong_codec", "reject_invalid", "legacy_bad_version_rejected"])
    disconnect = matching(unit_synth_loop, ["disconnect"])
    key_combo = matching(unit_synth_loop + legacy_checks, ["key_combo_sequences", "legacy_shared_key_combos", "legacy_shared_key_combo_layout"])

    verification = {
        "compile": report_lib.verification_from_checks(compile_checks),
        "native_run": report_lib.verification_from_checks(
            all_checks(layers, {"unit", "synthetic", "loopback", "window"})
        ),
        "synthetic_protocol": report_lib.verification_from_checks(synthetic_checks),
        "fragmentation": report_lib.verification_from_checks(frag),
        "bad_version": report_lib.verification_from_checks(bad_version),
        "disconnect": report_lib.verification_from_checks(disconnect),
        "key_combo_sequence": report_lib.verification_from_checks(key_combo),
        "legacy_library_compatibility": report_lib.verification_from_checks(legacy_checks),
        "window_interaction": report_lib.verification_from_checks(window_checks),
        "real_device": report_lib.verification_from_checks(real_checks),
    }

    t35_checks = []
    t35_checks.extend(disconnect)
    t35_checks.extend(named(unit_synth_loop, "no_events_before_arm_and_blocked_keys_need_release"))
    t35_checks.extend(named(unit_synth_loop, "touch_wire_message_is_32_bytes_with_release_zeroing"))
    t35_checks.extend(named(unit_synth_loop, "session::tests::loopback_video_and_touch"))
    t35_checks.append(report_lib.untested_check(
        "session_cancel_switch_missing_control_rotation_reconnect",
        "首帧迟到取消、切机、缺控制通道、旋转与重连的完整会话窗口场景尚未自动化；合成层覆盖协议断线与输入回放",
    ))
    t35_checks.append(report_lib.untested_check(
        "focus_loss_takeover_block",
        "失焦停止与接管前零输入需交互桌面窗口验证；离线/单元覆盖了 block 与 stop 语义",
    ))

    t36_checks = list(legacy_checks)
    t36_checks.append(report_lib.untested_check(
        "new_client_legacy_library_migration",
        "独立客户端 M1.2 旧库识别与迁移尚未实现；旧版 C# 核心兼容结果单列，不代表新客户端已通过",
    ))

    t37_checks = list(key_combo)
    t37_checks.extend(named(unit_synth_loop, "input::tests::multi_slide_and_release"))
    t37_checks.extend(named(unit_synth_loop, "input::tests::normal_reversal"))
    t37_checks.append(report_lib.untested_check(
        "old_new_mouse_side_keys_and_focus_change",
        "新旧核心鼠标侧键与焦点变化对照尚未在独立客户端实现；旧版 C# 夹具已验证 mouse:X1/X2 包解析与竖屏离线输入",
    ))
    t37_checks.append(report_lib.untested_check(
        "platform_missing_equivalent_key_warning",
        "平台缺少等价键时的重绑提示需各平台原生输入适配器；当前 M0 未实现鼠标/平台键适配",
    ))

    t38_checks = []
    t38_checks.extend(matching(unit_synth_loop, ["chinese_composition_in_editor"]))
    t38_checks.extend(window_checks)
    t38_checks.append(report_lib.untested_check(
        "resolution_scaling_contrast_keyboard_nav",
        "1366x768、1920x1080、4K 与 100%-200% 缩放、对比度、键盘导航需逐平台交互桌面验收",
    ))
    t38_checks.append(report_lib.untested_check(
        "cross_platform_experience_matrix",
        "Windows 10/11、Linux X11 与 Wayland、macOS Apple Silicon 需分别单列通过和未测；本报告只代表当前平台",
    ))

    t54_checks = []
    t54_checks.extend(compile_checks)
    t54_checks.extend(all_checks(layers, {"unit", "synthetic", "loopback"}))
    t54_checks.append(report_lib.untested_check(
        "platform_full_flow_real_device",
        "各目标系统本机完整主流程与按键差异需真机/交互桌面运行；交叉编译检查不能代替运行",
    ))

    cases = {
        "T35": report_lib.make_case("T35", "会话隔离", t35_checks),
        "T36": report_lib.make_case("T36", "兼容性", t36_checks),
        "T37": report_lib.make_case("T37", "输入对照", t37_checks),
        "T38": report_lib.make_case("T38", "跨平台体验", t38_checks),
        "T54": report_lib.make_case("T54", "平台矩阵", t54_checks),
    }
    return verification, cases


def print_console_summary(report):
    platform_info = report["platform"]
    print("platform: %s %s (%s) evidence=%s" % (
        platform_info.get("os"), platform_info.get("arch"),
        platform_info.get("target_triple"), platform_info.get("evidence_kind"),
    ))
    print("graphics_backend: %s" % json.dumps(platform_info.get("graphics_backend"), ensure_ascii=False))
    summary = report["summary"]
    print("summary: passed=%s failed=%s partial=%s untested=%s conclusion=%s" % (
        summary.get("passed"), summary.get("failed"), summary.get("partial"),
        summary.get("untested"), summary.get("conclusion"),
    ))
    for layer in report["layers"]:
        reason = (" — " + layer["reason"]) if layer.get("reason") else ""
        print("  [%s] %s (%s)%s" % (layer["status"], layer["id"], layer["title"], reason))
    for key, entry in report["verification"].items():
        reason = (" — " + entry["reason"]) if entry.get("reason") else ""
        print("  verify %-28s %s%s" % (key, entry["status"], reason))
    for key, case in report["cases"].items():
        print("  case %-4s %-8s %s" % (key, case["status"], case["title"]))


def summarize_report(path):
    try:
        report = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as exc:
        text = "## CI report 摘要不可用\n\n无法读取 `%s`：%s\n" % (path, exc)
        print(text)
        append_step_summary(text)
        return 0
    p = report.get("platform", {})
    s = report.get("summary", {})
    gb = p.get("graphics_backend", {})
    if gb.get("observed"):
        gb_text = "%s（已观测：%s）" % (gb.get("api"), gb.get("source"))
    else:
        gb_text = "未观测（%s）" % (gb.get("note") or "无探针结果")
    lines = [
        "## CI 报告 · %s %s" % (p.get("os"), p.get("arch")),
        "",
        "- 目标：`%s`，证据类型：`%s`，提交：`%s`" % (p.get("target_triple"), p.get("evidence_kind"), p.get("commit")),
        "- 工具链：%s / %s" % (p.get("rustc"), p.get("cargo")),
        "- 系统：%s；显示环境：%s（%s）" % (p.get("platform"), p.get("display", {}).get("kind"), p.get("display", {}).get("detail")),
        "- 图形后端：%s" % gb_text,
        "- 结论：**%s**（passed=%s, failed=%s, partial=%s, untested=%s）" % (
            s.get("conclusion"), s.get("passed"), s.get("failed"), s.get("partial"), s.get("untested")),
        "",
        "| 层 | 状态 | 未测原因 |",
        "|---|---|---|",
    ]
    for layer in report.get("layers", []):
        lines.append("| %s | %s | %s |" % (layer.get("id"), layer.get("status"), (layer.get("reason") or "").replace("|", "\\|")))
    lines += ["", "| 验证项 | 状态 | 原因 |", "|---|---|---|"]
    for key, entry in report.get("verification", {}).items():
        lines.append("| %s | %s | %s |" % (key, entry.get("status"), (entry.get("reason") or "").replace("|", "\\|")))
    lines += ["", "| 用例 | 状态 | 说明 |", "|---|---|---|"]
    for key, case in report.get("cases", {}).items():
        lines.append("| %s | %s | %s |" % (key, case.get("status"), (case.get("reason") or case.get("title") or "").replace("|", "\\|")))
    untested = report.get("untested", [])
    if untested:
        lines += ["", "### 未测项", ""]
        for item in untested:
            lines.append("- `%s/%s`：%s" % (item.get("layer"), item.get("item"), item.get("reason")))
    text = "\n".join(lines) + "\n"
    print(text)
    append_step_summary(text)
    return 0


def append_step_summary(text):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    except OSError:
        pass


def main(argv=None):
    global REPO
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", default=str(REPO))
    parser.add_argument("--report", default=str(REPO / "desktop" / "target" / "ci-report.json"))
    parser.add_argument("--layers", default=",".join(DEFAULT_LAYERS))
    parser.add_argument("--cross-target", action="append", default=[])
    parser.add_argument("--cross-only", action="store_true")
    parser.add_argument("--summarize", metavar="REPORT_JSON")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    if args.summarize:
        return summarize_report(args.summarize)

    REPO = Path(args.repo_root).resolve()
    selected = [s.strip() for s in args.layers.split(",") if s.strip()]
    unknown = [s for s in selected if s not in DEFAULT_LAYERS]
    if unknown:
        parser.error("unknown layers: " + ", ".join(unknown))
    platform_info = collect_platform(
        target_override=(args.cross_target[0] if args.cross_only and len(args.cross_target) == 1 else None)
    )
    if args.cross_target:
        platform_info["cross_targets"] = list(args.cross_target)
    if args.cross_only:
        platform_info["evidence_kind"] = "compile_only_cross_target"
        if len(args.cross_target) > 1:
            platform_info["target_triple"] = ",".join(args.cross_target)
    layers = []
    deferred_unit_untested = []
    try:
        if "compile" in selected:
            layers.append(layer_compile(args, platform_info))
        if "unit" in selected:
            unit_layer, deferred_unit_untested = layer_unit(args, platform_info, "loopback" in selected)
            layers.append(unit_layer)
            if deferred_unit_untested and "loopback" not in selected:
                pass
        if "synthetic" in selected:
            layers.append(layer_synthetic(args, platform_info))
        if "loopback" in selected:
            deferred_names = [c["name"] for c in deferred_unit_untested] if "unit" in selected else None
            layers.append(layer_loopback(args, platform_info, deferred_names))
        if "legacy" in selected:
            layers.append(layer_legacy(args, platform_info))
        if "window" in selected:
            layers.append(layer_window(args, platform_info))
        if "real_device" in selected:
            layers.append(layer_real_device(args, platform_info))
    except Exception as exc:  # keep a durable report even on harness errors
        layers.append(report_lib.make_layer(
            "harness", "CI 运行器内部错误",
            [report_lib.failed_check("ci_runner", "内部异常：%s" % short_reason(str(exc)))],
        ))
    if "compile" not in selected and not any(layer["id"] == "compile" for layer in layers):
        layers.insert(0, report_lib.make_layer(
            "compile", "编译与静态检查",
            [report_lib.untested_check("compile_layer", "本次未选择 compile 层，编译/静态检查未执行")],
        ))
    verification, cases = build_verification_and_cases(layers, platform_info)
    report = report_lib.build_report(platform_info, layers, verification, cases)
    report["notes"] = [
        "所有测试仅使用合成夹具和临时目录；不上传个人配置、原始截图或连接记录。",
        "未测/部分通过项不会被计为通过；跳过或 ignored 测试单独标记。",
    ]
    root_text = str(REPO)
    home_text = str(Path.home())
    report = sanitize_tree(report, root_text, home_text)
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print_console_summary(report)
    if args.verbose:
        for layer in layers:
            for check in layer["checks"]:
                if check["status"] in (report_lib.FAILED, report_lib.UNTESTED):
                    print("    %s: %s — %s" % (check["status"], check["name"], check.get("reason")))
    return 1 if report["summary"]["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
