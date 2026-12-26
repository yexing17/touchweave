"""Structured CI report helpers.

The report deliberately distinguishes executed passes from work that was not
run. Empty suites, ignored tests and missing platform dependencies are never
counted as passed.
"""
import re
from datetime import datetime, timezone

PASSED = "passed"
FAILED = "failed"
UNTESTED = "untested"
PARTIAL = "partial"
VALID_STATUSES = {PASSED, FAILED, UNTESTED, PARTIAL}

VERIFICATION_KEYS = (
    "compile",
    "native_run",
    "synthetic_protocol",
    "fragmentation",
    "bad_version",
    "disconnect",
    "key_combo_sequence",
    "legacy_library_compatibility",
    "window_interaction",
    "real_device",
)

_CARGO_TEST_RE = re.compile(r"^test\s+(\S+)\s+\.\.\.\s+(ok|ignored|FAILED)(?:,\s*(.*))?$", re.MULTILINE)


def _check(status):
    if status not in VALID_STATUSES:
        raise ValueError("unknown status: %s" % status)
    return status


def make_check(name, status, reason=None, **extra):
    item = {"name": name, "status": _check(status), "reason": reason}
    item.update(extra)
    return item


def untested_check(name, reason, **extra):
    return make_check(name, UNTESTED, reason, **extra)


def passed_check(name, **extra):
    return make_check(name, PASSED, None, **extra)


def failed_check(name, reason, **extra):
    return make_check(name, FAILED, reason, **extra)


def aggregate_status(statuses):
    statuses = list(statuses)
    if any(s == FAILED for s in statuses):
        return FAILED
    if not statuses:
        return UNTESTED
    if all(s == PASSED for s in statuses):
        return PASSED
    if all(s == UNTESTED for s in statuses):
        return UNTESTED
    return PARTIAL


def make_layer(layer_id, title, checks, reason=None):
    checks = list(checks)
    status = aggregate_status([c["status"] for c in checks])
    if reason is None and status in (UNTESTED, PARTIAL):
        untested = [c for c in checks if c["status"] in (UNTESTED, PARTIAL)]
        if untested:
            reasons = []
            for c in untested:
                text = c.get("reason") or "未执行"
                if text not in reasons:
                    reasons.append(text)
            reason = "；".join(reasons)
        elif not checks:
            reason = "没有执行任何检查"
    return {
        "id": layer_id,
        "title": title,
        "status": status,
        "reason": reason,
        "checks": checks,
    }


def parse_cargo_test_output(output, returncode=0):
    checks = []
    for line in output.splitlines():
        match = _CARGO_TEST_RE.match(line.strip())
        if not match:
            continue
        name, state, detail = match.groups()
        if state == "ok":
            checks.append(make_check(name, PASSED, None))
        elif state == "ignored":
            reason = "测试被标记为 ignored，未执行"
            if detail:
                reason += "：" + detail.strip()
            checks.append(make_check(name, UNTESTED, reason))
        else:
            checks.append(make_check(name, FAILED, "测试失败"))
    if not checks and returncode != 0:
        checks.append(make_check("cargo test", FAILED, "退出码 %s，且没有测试结果" % returncode))
    return checks


def verification_entry(status, reason=None, evidence=None):
    item = {"status": _check(status), "reason": reason}
    if evidence is not None:
        item["evidence"] = list(evidence)
    return item


def untested_result(reason):
    return verification_entry(UNTESTED, reason)


def verification_from_checks(checks):
    checks = list(checks)
    status = aggregate_status([c["status"] for c in checks])
    reasons = []
    for check in checks:
        if check["status"] in (FAILED, UNTESTED, PARTIAL):
            text = check.get("reason") or check["status"]
            if text not in reasons:
                reasons.append(text)
    if not checks:
        reasons = ["没有执行任何检查"]
    evidence = ["%s:%s" % (c["name"], c["status"]) for c in checks]
    return verification_entry(status, "；".join(reasons) if reasons else None, evidence)


def classify_display(system, env):
    name = (system or "").lower()
    if name == "windows":
        return {"kind": "windows", "detail": "Windows desktop session"}
    if name == "darwin":
        return {"kind": "macos", "detail": "macOS WindowServer session"}
    if name == "linux":
        if env.get("WAYLAND_DISPLAY"):
            return {"kind": "wayland", "detail": "WAYLAND_DISPLAY set"}
        if env.get("DISPLAY"):
            return {"kind": "x11", "detail": "DISPLAY set"}
        return {"kind": "headless", "detail": "no DISPLAY or WAYLAND_DISPLAY"}
    return {"kind": "unknown", "detail": "unrecognized platform %s" % system}


_ENV_PROBE_MARKERS = (
    "wgpu", "adapter", "surface", "display", "wayland", "x11", "vulkan",
    "no such device", "failed to create", "window creation", "no gpu", "egl",
    "headless", "platform", "renderer", "gpu", "metal", "windowserver",
    "window server", "xopen", "nsapp", "cgs",
)


def probe_check(display_kind, returncode, stdout, stderr):
    if returncode is None:
        if display_kind == "headless":
            reason = "缺少交互桌面/显示服务（headless），窗口探针未执行"
        else:
            reason = "窗口探针未执行（显示环境：%s）" % display_kind
        return untested_check("window_probe", reason)
    if returncode == 0:
        gpu = re.search(r"home_gpu_ms=(\d+)", stdout or "")
        adapter = re.search(r"adapter=([A-Za-z0-9_+-]+)", stdout or "")
        if not gpu:
            return failed_check("window_probe", "窗口探针退出码为 0，但输出缺少 home_gpu_ms，未证明完成窗口 GPU 回读")
        item = passed_check("window_probe", home_gpu_ms=int(gpu.group(1)),
                            adapter=adapter.group(1) if adapter else "unobserved")
        return item
    combined = ((stdout or "") + "\n" + (stderr or "")).strip().lower()
    if any(marker in combined for marker in _ENV_PROBE_MARKERS):
        return untested_check("window_probe", "无交互桌面或图形后端不可用（退出码 %s）" % returncode)
    return failed_check("window_probe", "窗口探针失败（退出码 %s）" % returncode)


def redact_text(text, root=None, home=None):
    if text is None:
        return None
    clean = str(text)
    if root:
        root_text = str(root)
        clean = re.sub(re.escape(root_text), "<repo>", clean, flags=re.IGNORECASE)
        slash_root = root_text.replace("\\", "/")
        if slash_root != root_text:
            clean = re.sub(re.escape(slash_root), "<repo>", clean, flags=re.IGNORECASE)
    if home:
        home_text = str(home)
        clean = re.sub(re.escape(home_text), "<home>", clean, flags=re.IGNORECASE)
        slash_home = home_text.replace("\\", "/")
        if slash_home != home_text:
            clean = re.sub(re.escape(slash_home), "<home>", clean, flags=re.IGNORECASE)
    clean = re.sub(r"[A-Za-z]:\\Users\\[^\\\s]+", "<home>", clean, flags=re.IGNORECASE)
    clean = re.sub(r"/home/[^/\s]+", "<home>", clean)
    clean = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "<email>", clean)
    clean = re.sub(r"SECRET-[A-Za-z0-9_-]+", "<redacted>", clean)
    clean = re.sub(r"(?:ghp|gho|ghs|ghr|github_pat)_[A-Za-z0-9_]+", "<redacted>", clean)
    return clean


def make_case(case_id, title, checks):
    checks = list(checks)
    status = aggregate_status([c["status"] for c in checks])
    reason = None
    if status in (UNTESTED, PARTIAL):
        reasons = []
        for c in checks:
            if c["status"] in (UNTESTED, PARTIAL):
                text = c.get("reason") or "未执行"
                if text not in reasons:
                    reasons.append(text)
        if not checks:
            reasons = ["没有执行任何检查"]
        if status == UNTESTED:
            reason = "；".join(reasons)
    return {"id": case_id, "title": title, "status": status, "reason": reason, "checks": checks}


def build_report(platform_info, layers, verification, cases):
    layers = list(layers)
    verification = dict(verification)
    cases = dict(cases)
    tracked = [layer["status"] for layer in layers]
    tracked += [entry["status"] for entry in verification.values()]
    tracked += [case["status"] for case in cases.values()]
    counts = {key: sum(1 for s in tracked if s == key) for key in (PASSED, FAILED, PARTIAL, UNTESTED)}
    if counts[FAILED]:
        conclusion = FAILED
    elif counts[UNTESTED] or counts[PARTIAL]:
        conclusion = PARTIAL if counts[PASSED] else UNTESTED
    elif counts[PASSED]:
        conclusion = PASSED
    else:
        conclusion = UNTESTED
    untested = []
    for layer in layers:
        for check in layer["checks"]:
            if check["status"] in (UNTESTED, PARTIAL):
                untested.append({
                    "layer": layer["id"],
                    "item": check["name"],
                    "reason": check.get("reason") or "未执行",
                })
    for key, entry in verification.items():
        if entry["status"] == UNTESTED:
            untested.append({"layer": "verification", "item": key, "reason": entry.get("reason") or "未测"})
    for key, case in cases.items():
        if case["status"] == UNTESTED:
            untested.append({"layer": "case", "item": key, "reason": case.get("reason") or "未测"})
    return {
        "schema": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "platform": platform_info,
        "summary": {
            "passed": counts[PASSED],
            "failed": counts[FAILED],
            "partial": counts[PARTIAL],
            "untested": counts[UNTESTED],
            "conclusion": conclusion,
        },
        "layers": layers,
        "verification": verification,
        "cases": cases,
        "untested": untested,
    }
