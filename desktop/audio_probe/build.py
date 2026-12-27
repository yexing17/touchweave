"""Build an isolated Android 10 audio self-check and a generator-only DEX."""

import argparse
import hashlib
import os
import secrets
import subprocess
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def build(platform, tools, out, app_audio=False):
    out.mkdir(exist_ok=False, parents=True)
    jar = platform / "android.jar"
    exe = ".exe" if os.name == "nt" else ""
    classes = out / "classes"
    classes.mkdir()

    def run(*args, **kwargs):
        subprocess.run(args, check=True, **kwargs)

    source = HERE / "app" if app_audio else HERE
    java = (
        ["Consent", "Stream"]
        if app_audio
        else ["Signal", "CheckActivity", "CheckService"]
    )
    run(
        "javac",
        "-proc:none",
        "-encoding",
        "UTF-8",
        "-source",
        "8",
        "-target",
        "8",
        "-bootclasspath",
        jar,
        "-cp",
        tools / "core-lambda-stubs.jar",
        "-d",
        classes,
        *(source / (name + ".java") for name in java),
    )
    dex = [
        "java",
        "-cp",
        tools / "lib/d8.jar",
        "com.android.tools.r8.D8",
        "--lib",
        jar,
        "--min-api",
        "29",
        "--output",
    ]
    generator = out / "generator.jar"
    if not app_audio:
        run(*dex, generator, classes / "dev/touchweave/audiocheck/Signal.class")
    run(*dex, out, *classes.rglob("*.class"))
    raw = out / "unsigned.apk"
    run(
        tools / ("aapt2" + exe),
        "link",
        "--manifest",
        source / "AndroidManifest.xml",
        "-I",
        jar,
        "-o",
        raw,
    )
    with zipfile.ZipFile(raw, "a") as z:
        z.write(out / "classes.dex", "classes.dex")
    aligned = out / "aligned.apk"
    run(tools / ("zipalign" + exe), "4", raw, aligned)
    apk = out / (
        "TouchWeave-AppAudio.apk" if app_audio else "TouchWeave-AudioCheck.apk"
    )
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / "test.p12"
        env = dict(os.environ, TW_SIGN=secrets.token_hex(24))
        run(
            "keytool",
            "-genkeypair",
            "-alias",
            "check",
            "-dname",
            "CN=Local USB Audio Test",
            "-keyalg",
            "RSA",
            "-keystore",
            key,
            "-storepass:env",
            "TW_SIGN",
            "-validity",
            "30",
            env=env,
        )
        signer = tools / "lib/apksigner.jar"
        run(
            "java",
            "-jar",
            signer,
            "sign",
            "--ks",
            key,
            "--ks-pass",
            "env:TW_SIGN",
            "--out",
            apk,
            aligned,
            env=env,
        )
        run("java", "-jar", signer, "verify", apk)
    for file in [apk] if app_audio else [apk, generator]:
        print(file.name, hashlib.sha256(file.read_bytes()).hexdigest())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("platform", "tools", "out"):
        cli.add_argument("--" + arg, required=True, type=Path)
    cli.add_argument("--app-audio", action="store_true")
    args = cli.parse_args()
    build(
        args.platform.resolve(),
        args.tools.resolve(),
        args.out.resolve(),
        args.app_audio,
    )
