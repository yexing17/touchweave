#!/usr/bin/env python3
"""Build the TouchWeave GUI/CLI Windows x64 single-file EXE.

This is a copy of the bin/m0-onefile-next scheme adapted for the new launcher:
  * final inputs are a version directory and SHA (--version-dir, --sha); no git
    calls are made and the old packages/caches are never written;
  * the new package gets an independent cache root
    (%LOCALAPPDATA%\\TouchWeave\\Desktop\\<sha>) and mutex;
  * no-argument launch opens the GUI; legacy modes, --diagnostics and strict
    --cli argument validation live in Launcher.cs.in;
  * the work directory must be fresh and the output EXE must not exist;
  * Windows x64 only (/platform:x64, .NET Framework 4.x csc.exe). Building does
    not run the packaged app, access devices, or touch caches.

Typical final build (after the final version directory and SHA are supplied):
  python desktop/windows/build.py --version-dir <dir> --sha <content-digest>
Use --dry-run to validate inputs and render the launcher without writing.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build_variant

UPSTREAM_PIN = "75dbeb5b00e6f64292f26f70900ae55ca397786bdfb0b9bbeb481a0549047457"
BUILD_VARIANT = "build-variant.json"
UPSTREAM_MEMBERS = [
    "adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll",
    "avcodec-62.dll", "avutil-60.dll", "swresample-6.dll", "scrcpy-server",
]
OLD_SHAS = ("58e34cc", "7557c54")
OLD_README_SHA256 = "6fd39bf99da60cf6367fa32e415c75b405673eb472f39df67dd2c25d07861613"
TOKENS = [
    "ASSEMBLY_TITLE", "ASSEMBLY_PRODUCT", "ASSEMBLY_DESCRIPTION",
    "INFORMATIONAL_VERSION", "ASSEMBLY_VERSION", "VERSION", "APP_EXE",
    "DISPLAY_NAME",
]


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fail(message):
    raise SystemExit("error: " + message)


def cs_escape(value):
    if any(c in value for c in ("\r", "\n", "@@")):
        fail("C# metadata value contains forbidden characters: %r" % value)
    return value.replace("\\", "\\\\").replace('"', '\\"')


def normalize_readme(raw):
    text = raw.decode("utf-8-sig")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        fail("README file is empty")
    for marker in ("{{", "}}", "@@"):
        if marker in text:
            fail("README still contains placeholder marker %r" % marker)
    return text.replace("\n", "\r\n").encode("utf-8-sig")


def parse_cargo_version(repo):
    path = repo / "desktop" / "Cargo.toml"
    if not path.is_file():
        return "0.0.0"
    m = re.search(r'(?m)^\s*version\s*=\s*"([^"]+)"\s*$', path.read_text(encoding="utf-8"))
    return m.group(1) if m else "0.0.0"


def assembly_version(version):
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", version)
    if not m:
        return "0.0.0.0"
    return "%s.%s.%s.0" % m.groups()


def validate_name(name):
    if (not name or name in (".", "..") or "/" in name or "\\" in name
            or any(c in '<>:"|?*' for c in name) or any(ord(c) < 32 for c in name)
            or name != name.strip() or name.endswith(".")):
        fail("invalid payload file name: %r" % name)


def parse_extra_files(items):
    extras = []
    for item in items or []:
        if "=" not in item:
            fail("--extra-file must be NAME=PATH, got %r" % item)
        name, path = item.split("=", 1)
        validate_name(name)
        path = Path(path)
        if not path.is_file():
            fail("--extra-file source not found: %s" % path)
        extras.append((name, path))
    return extras


def snapshot_paths(paths):
    result = {}
    for path in paths:
        result[str(path)] = sha256_file(path) if path.is_file() else None
    return result


def resolve_readme(args):
    candidates = []
    if args.readme is not None:
        candidates.append(("--readme", args.readme))
    else:
        for name in ("README.txt", "README.md"):
            p = args.version_dir / name
            if p.is_file():
                candidates.append(("version-dir/" + name, p))
        fallback = args.repo / "desktop" / "README.md"
        if fallback.is_file():
            candidates.append(("desktop/README.md", fallback))
    if not candidates:
        fail("no README found; supply --readme or put README.txt in --version-dir")
    source, path = candidates[0]
    path = path.resolve()
    if not path.is_file():
        fail("README file not found: %s" % path)
    raw = path.read_bytes()
    readme_bytes = normalize_readme(raw)
    if sha256_bytes(readme_bytes) == OLD_README_SHA256:
        fail("refusing the old 58e34cc README copy; use the final new README")
    return source, path, readme_bytes


def main():
    here = Path(__file__).resolve().parent
    repo = here.parents[1]
    parser = argparse.ArgumentParser(
        description="Build the TouchWeave GUI/CLI Windows x64 single-file EXE (fresh versioned cache; never overwrites old packages).")
    parser.add_argument("--version-dir", required=True, type=Path,
                        help="final version directory containing touchweave-m0.exe and demo.twv")
    parser.add_argument("--sha", required=True,
                        help="independent content-based version ID (7-40 lowercase hex)")
    parser.add_argument("--readme", type=Path, default=None,
                        help="final README text (default: README.txt/README.md in version dir, else desktop/README.md)")
    parser.add_argument("--app-name", default="touchweave-m0.exe", help="payload executable file name")
    parser.add_argument("--out", type=Path, default=None,
                        help="new output EXE (default bin/TouchWeave-<sha>-Windows-x64.exe); must not exist")
    parser.add_argument("--work-dir", type=Path, default=None,
                        help="fresh build work dir (default bin/m0-cli-onefile/work-<sha>); must not exist")
    parser.add_argument("--title", default="TouchWeave", help="AssemblyTitle metadata")
    parser.add_argument("--product", default="TouchWeave", help="AssemblyProduct metadata")
    parser.add_argument("--display-name", default="TouchWeave", help="window/dialog display name")
    parser.add_argument("--description", default=None, help="AssemblyDescription metadata")
    parser.add_argument("--app-version", default=None, help="app version (default: parsed from desktop/Cargo.toml)")
    parser.add_argument("--extra-file", action="append", default=[], metavar="NAME=PATH",
                        help="additional payload file (repeatable)")
    parser.add_argument("--variant-label", default=None,
                        help="build variant label recorded in output naming/info "
                             "(overrides build-variant.json in the version dir)")
    parser.add_argument("--dry-run", action="store_true", help="validate inputs and render launcher; write nothing")
    args = parser.parse_args()
    args.repo = repo

    if not (sys.platform.startswith("win") or os.name == "nt"):
        fail("this packaging script targets Windows x64 only")
    sha = args.sha.strip()
    if not re.fullmatch(r"[0-9a-f]{7,40}", sha):
        fail("--sha must be 7-40 lowercase hex characters")
    if sha in OLD_SHAS:
        fail("refusing old SHA %s; the original package/cache must stay untouched" % sha)
    if not re.fullmatch(r"[A-Za-z0-9._-]+", args.app_name):
        fail("--app-name contains unsupported characters")
    validate_name(args.app_name)

    old_work_58 = (repo / "bin" / "m0-onefile-58e34cc").resolve()
    old_work_755 = (repo / "bin" / "m0-onefile-7557c54").resolve()
    old_out_58 = (repo / "bin" / "TouchWeave-M0-58e34cc-Windows-x64.exe").resolve()
    old_out_755 = (repo / "bin" / "TouchWeave-M0-7557c54-Windows-x64.exe").resolve()
    old_dirs = [old_work_58, old_work_755]
    old_files = [
        old_out_58, old_out_755,
        old_work_58 / "files.sha256", old_work_58 / "payload.zip", old_work_58 / "Launcher.cs",
        old_work_755 / "files.sha256", old_work_755 / "payload.zip", old_work_755 / "Launcher.cs",
    ]
    old_before = snapshot_paths(old_files)

    try:
        marker = build_variant.read_marker(args.version_dir)
    except ValueError as exc:
        fail(str(exc))
    if args.variant_label is not None:
        try:
            variant_label = build_variant.validate_label(args.variant_label)
        except ValueError as exc:
            fail(str(exc))
        variant_profile = dict(marker.get("profile", {})) if marker else {}
        variant_source = "--variant-label"
    elif marker is not None:
        variant_label = marker["label"]
        variant_profile = dict(marker.get("profile", {}))
        variant_source = BUILD_VARIANT
    else:
        variant_label = "baseline"
        variant_profile = {}
        variant_source = "default"

    out = (args.out if args.out is not None
           else repo / "bin" / build_variant.output_exe_name(sha, variant_label)).resolve()
    work_dir = (args.work_dir if args.work_dir is not None
                else here / build_variant.output_work_dir_name(sha, variant_label)).resolve()
    for label, path in (("output", out), ("work dir", work_dir)):
        rp = path.resolve()
        if rp in (old_out_58, old_out_755) or any(rp == d or d in rp.parents for d in old_dirs):
            fail("%s must not be inside the old package/work paths: %s" % (label, rp))
    if out.suffix.lower() != ".exe":
        fail("--out must end with .exe")
    if not out.parent.is_dir():
        fail("output directory does not exist: %s" % out.parent)
    if out.exists():
        fail("refusing to overwrite existing output: %s" % out)
    if work_dir.exists():
        fail("work dir must be fresh (already exists): %s" % work_dir)
    if work_dir == out or work_dir in out.parents:
        fail("output must not be inside the work dir")

    version_dir = args.version_dir.resolve()
    if not version_dir.is_dir():
        fail("version directory not found: %s" % version_dir)
    app_path = version_dir / args.app_name
    if not app_path.is_file():
        fail("app executable not found in version dir: %s" % app_path)
    app_bytes = app_path.read_bytes()
    if len(app_bytes) < 1024:
        fail("app executable looks too small: %s" % app_path)
    demo_path = version_dir / "demo.twv"
    if not demo_path.is_file():
        fail("demo.twv not found in version dir: %s" % demo_path)

    readme_source, readme_path, readme_bytes = resolve_readme(args)

    upstream_zip = repo / "bin" / "m0-tools" / "upstream" / "scrcpy-win64-v4.0.zip"
    if not upstream_zip.is_file():
        fail("upstream scrcpy zip not found: %s" % upstream_zip)
    if sha256_file(upstream_zip) != UPSTREAM_PIN:
        fail("upstream zip does not match pinned SHA256 %s" % UPSTREAM_PIN)
    with zipfile.ZipFile(upstream_zip) as zf:
        zip_names = set(zf.namelist())
        missing = [n for n in UPSTREAM_MEMBERS if ("scrcpy-win64-v4.0/" + n) not in zip_names]
        if missing:
            fail("upstream zip is missing members: %r" % missing)
        # Cross-check any companion files present in the version directory.
        for name in UPSTREAM_MEMBERS:
            staged = version_dir / name
            if staged.is_file():
                with zf.open("scrcpy-win64-v4.0/" + name) as src:
                    if staged.read_bytes() != src.read():
                        fail("version-dir %s differs from pinned upstream zip" % staged)

    for marker in (str(repo), str(Path.home()), '\\orca\\workspaces\\', 'TW_LAB_', 'TW_SCREEN_ABORT'):
        if any(marker.encode(codec) in app_bytes for codec in ('utf-8', 'utf-16-le')):
            fail('private build path or lab-only option present in client')
    license_path = repo / "LICENSE"
    if not license_path.is_file():
        fail("LICENSE not found")
    extras = parse_extra_files(args.extra_file)

    payload_sources = [(args.app_name, app_path, app_bytes)]
    for name in UPSTREAM_MEMBERS:
        payload_sources.append((name, upstream_zip, None))  # read from pinned zip during build
    payload_sources.append(("demo.twv", demo_path, None))
    payload_sources.append(("LICENSE.txt", license_path.resolve(), None))
    payload_sources.append(("README.txt", readme_path, readme_bytes))
    for doc_name in ("DIAGNOSTICS.md", "VIDEO-QUALITY.md"):
        doc_path = version_dir / doc_name
        if doc_path.is_file():
            payload_sources.append((doc_name, doc_path.resolve(), None))
    for name, path in extras:
        payload_sources.append((name, path.resolve(), None))

    seen = set()
    for name, _, _ in payload_sources:
        if name.lower() in seen:
            fail("duplicate payload file name: %s" % name)
        seen.add(name.lower())

    app_version = args.app_version or parse_cargo_version(repo)
    description = args.description or ("TouchWeave Windows x64 local test build %s" % sha)
    template_path = here / "Launcher.cs.in"
    template = template_path.read_text(encoding="utf-8")
    missing_tokens = [t for t in TOKENS if ("@@" + t + "@@") not in template]
    if missing_tokens:
        fail("Launcher.cs.in lacks tokens: %r" % missing_tokens)
    values = {
        "ASSEMBLY_TITLE": cs_escape(args.title),
        "ASSEMBLY_PRODUCT": cs_escape(args.product),
        "ASSEMBLY_DESCRIPTION": cs_escape(description),
        "INFORMATIONAL_VERSION": cs_escape("%s+%s" % (app_version, sha)),
        "ASSEMBLY_VERSION": assembly_version(app_version),
        "VERSION": sha,
        "APP_EXE": args.app_name,
        "DISPLAY_NAME": cs_escape(args.display_name),
    }
    launcher = template
    for key, value in values.items():
        launcher = launcher.replace("@@" + key + "@@", value)
    if "@@" in launcher:
        fail("unreplaced token remains in rendered Launcher.cs")
    for old_sha in OLD_SHAS:
        if old_sha in launcher:
            fail("rendered Launcher.cs unexpectedly references old SHA %s" % old_sha)
    required_cache = 'Path.Combine(local, "TouchWeave", "Desktop", Version)'
    required_mutex = '@"Local\\TouchWeave.Desktop.Package." + Version'
    if required_cache not in launcher or required_mutex not in launcher:
        fail("rendered Launcher.cs lacks independent Desktop cache/mutex isolation")
    if '"M0", Version' in launcher:
        fail("rendered Launcher.cs still references old M0 cache path")
    for required in (
        "UseShellExecute = false",
        "CreateProcessW",
        "0x00020002",
        "OpenStandardOutput",
        "PeekNamedPipe",
        "WaitForSingleObject",
        "SetHandleInformation",
        "ValidSession",
        "ValidTransport",
        '"--diagnostics"',
        '"--cli"',
        "ZeroArgCliCommands",
    ):
        if required not in launcher:
            fail("rendered Launcher.cs lacks required CLI/GUI behavior marker: %s" % required)
    launcher_bytes = launcher.encode("utf-8")
    launcher_sha = sha256_bytes(launcher_bytes)

    plan = {
        "sha": sha,
        "app_version": app_version,
        "variant": {
            "label": variant_label,
            "profile": variant_profile,
            "source": variant_source,
        },
        "out": str(out.relative_to(repo)) if repo in out.parents else str(out),
        "work_dir": str(work_dir.relative_to(repo)) if repo in work_dir.parents else str(work_dir),
        "cache_root": "%LOCALAPPDATA%\\TouchWeave\\Desktop\\" + sha,
        "mutex": "Local\\TouchWeave.Desktop.Package." + sha,
        "version_dir": str(version_dir),
        "app": {"path": str(app_path), "bytes": len(app_bytes), "sha256": sha256_bytes(app_bytes)},
        "readme": {"source": readme_source, "path": str(readme_path), "bytes": len(readme_bytes),
                   "sha256": sha256_bytes(readme_bytes)},
        "upstream_zip": {"path": str(upstream_zip), "sha256": UPSTREAM_PIN},
        "launcher_sha256": launcher_sha,
        "metadata": values,
        "payload": [name for name, _, _ in payload_sources],
        "old_package": {
            "files_before": old_before,
        },
        "dry_run": bool(args.dry_run),
    }
    if args.dry_run:
        print(json.dumps(dict(plan, wrote=False), ensure_ascii=False, indent=2))
        return

    csc = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    if not csc.is_file():
        fail("Windows x64 .NET Framework 4.x csc.exe not found: %s" % csc)

    work_dir.mkdir(parents=True, exist_ok=False)
    payload = {}
    try:
        with zipfile.ZipFile(upstream_zip) as zf:
            for name, path, data in payload_sources:
                if name in UPSTREAM_MEMBERS and data is None:
                    data = zf.read("scrcpy-win64-v4.0/" + name)
                    validate_name(name)
                elif data is None:
                    data = path.read_bytes()
                payload[name] = data
        payload_path = work_dir / "payload.zip"
        with zipfile.ZipFile(payload_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for name, data in payload.items():
                z.writestr(name, data)
        manifest = "".join(sha256_bytes(data).upper() + "  " + name + "\n" for name, data in payload.items())
        (work_dir / "files.sha256").write_text(manifest, encoding="ascii")
        (work_dir / "Launcher.cs").write_bytes(launcher_bytes)

        work_out = work_dir / "out.exe"
        cmd = [
            str(csc), "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/codepage:65001",
            "/r:System.IO.Compression.dll", "/r:System.Windows.Forms.dll",
            "/res:payload.zip,payload.zip", "/res:files.sha256,files.sha256",
            "/out:out.exe", "Launcher.cs",
        ]
        proc = subprocess.run(cmd, cwd=str(work_dir), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError("csc failed (%d):\n%s" % (proc.returncode, proc.stdout))
        if not work_out.is_file():
            raise RuntimeError("csc did not produce out.exe")
        if out.exists():
            raise RuntimeError("output appeared during build; refusing to overwrite: %s" % out)
        os.rename(work_out, out)  # Windows: fails if destination exists
    except Exception as exc:
        print("build failed; fresh work dir kept for inspection: %s" % work_dir, file=sys.stderr)
        raise SystemExit("error: " + str(exc))

    old_after = snapshot_paths(old_files)
    if old_after != old_before:
        raise SystemExit("error: old package files changed unexpectedly during build")

    out_sha = sha256_file(out)
    info = dict(plan, dry_run=False, wrote=True, result={
        "out_bytes": out.stat().st_size,
        "out_sha256": out_sha,
        "payload_files": len(payload),
        "payload_compressed_bytes": (work_dir / "payload.zip").stat().st_size,
        "payload_expanded_bytes": sum(len(v) for v in payload.values()),
        "files_sha256": {k: sha256_bytes(v) for k, v in payload.items()},
        "old_package_unchanged": True,
        "built_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    })
    (work_dir / "build-info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n",
                                             encoding="utf-8")
    print(json.dumps({k: info[k] for k in (
        "sha", "out", "work_dir", "cache_root", "mutex", "app", "readme", "launcher_sha256", "result")},
        ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
