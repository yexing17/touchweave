"""Build synthetic or opt-in screen probes separately. Never modify the client/server bundle."""

import argparse
import hashlib
import os
import subprocess
import zipfile
from pathlib import Path

# Genymobile/scrcpy v4.0, 2322868e9e256eb5fce0b3d659ab2a409f29bae1, LF sources.
SOURCE_HASH = "8bd457909a3825daeebad1c768c95b44e93816908853d9d3496a4a52e84fef4f"
PACKAGE = Path("com/genymobile/scrcpy")


def instrument(text):
    # Do not introduce a per-frame log, I/O or an alternate encoding path.
    substitutions = [
        (
            "mediaCodec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);",
            (
                "UsbProbe.beforeConfigure(mediaCodec, format);\n                    "
                "mediaCodec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);"
            ),
        ),
        (
            "mediaCodec.start();",
            "mediaCodec.start();\n                    UsbProbe.started(mediaCodec);",
        ),
        ("if (!prepareRetry(constraints, size)) {", "if (UsbProbe.noRetry()) {"),
        (
            "int outputBufferId = codec.dequeueOutputBuffer(bufferInfo, -1);",
            (
                "int outputBufferId = codec.dequeueOutputBuffer(bufferInfo, -1);\n"
                "            long dequeued = System.nanoTime();"
            ),
        ),
        (
            "streamer.writePacket(codecBuffer, bufferInfo);",
            (
                "long writing = System.nanoTime();\n"
                "                    streamer.writePacket(codecBuffer, bufferInfo);\n"
                "                    long written = System.nanoTime();\n"
                "                    if (!isConfig) {\n"
                "                        UsbProbe.packet(bufferInfo, dequeued, writing, written);\n"
                "                    }"
            ),
        ),
    ]
    for old, new in substitutions:
        if text.count(old) != 1:
            raise ValueError("unexpected encoder source")
        text = text.replace(old, new)
    return text


def instrument_screen(text):
    # This experiment always uses the unfiltered surface. Do not capture protected layers.
    for old, new in [
        (
            'SurfaceControl.createDisplay("scrcpy", secure)',
            'SurfaceControl.createDisplay("scrcpy", false)',
        ),
        (
            "if (transform != null) {",
            "ScreenProbe.check(transform == null);\n        if (transform != null) {",
        ),
        ('Ln.d("Display: using DisplayManager API");', "ScreenProbe.path(1);"),
        ('Ln.d("Display: using SurfaceControl API");', "ScreenProbe.path(2);"),
    ]:
        if text.count(old) != 1:
            raise ValueError("unexpected screen source")
        text = text.replace(old, new)
    return text


def build(src, platform, tools, out, screen=False):
    files = sorted(
        p.relative_to(src).as_posix() for p in src.rglob("*") if p.suffix in (".java", ".aidl")
    )
    digest = hashlib.sha256()
    for name in files:
        digest.update(name.encode() + b"\0" + (src / name).read_bytes() + b"\0")
    if digest.hexdigest() != SOURCE_HASH:
        raise ValueError("expected exact v4.0 server/src/main Java and AIDL files with LF endings")
    out.mkdir(parents=True, exist_ok=False)
    gen, classes = out / "generated", out / "classes"
    (gen / PACKAGE / "video").mkdir(parents=True)
    classes.mkdir()
    jar = platform / "android.jar"
    aidl = tools / ("aidl.exe" if os.name == "nt" else "aidl")
    for file in files:
        if file.endswith(".aidl"):
            cmd = [aidl, "-o" + str(gen), "-I" + str(src / "aidl")]
            if "IDisplayWindowListener" in file:
                cmd += ["-p" + str(platform / "framework.aidl")]
            subprocess.run(cmd + [src / file], check=True)
    (gen / PACKAGE / "BuildConfig.java").write_text(
        "package com.genymobile.scrcpy; public final class BuildConfig {"
        ' public static final boolean DEBUG=false; public static final String VERSION_NAME="4.0"; }',
        encoding="utf8",
    )
    encoder = PACKAGE / "video/SurfaceEncoder.java"
    code = instrument((src / "java" / encoder).read_text(encoding="utf8"))
    entry = Path(__file__).resolve().with_name("UsbProbe.java")
    if screen:
        capture = PACKAGE / "video/ScreenCapture.java"
        (gen / capture).write_text(
            instrument_screen((src / "java" / capture).read_text("utf8")), encoding="utf8"
        )
        code = code.replace("UsbProbe.", "ScreenProbe.")
        entry = entry.parent / "screen" / "ScreenProbe.java"
    (gen / encoder).write_text(code, encoding="utf8")
    sources = [
        src / f
        for f in files
        if f.endswith(".java") and not (gen / Path(f).relative_to("java")).exists()
    ]
    sources += list(gen.rglob("*.java")) + [entry]
    # An argfile avoids the Windows command length limit, even with deep worktree paths.
    args = out / "sources.txt"
    args.write_text("".join('"' + p.as_posix() + '"\n' for p in sources), encoding="utf8")
    subprocess.run(
        [
            "javac",
            "-encoding",
            "UTF-8",
            "-proc:none",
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
            "@" + str(args),
        ],
        check=True,
    )
    compiled = out / "probe-classes.jar"
    with zipfile.ZipFile(compiled, "x") as z:
        for file in sorted(classes.rglob("*.class")):
            name = file.relative_to(classes).as_posix()
            if screen:
                # Exclude generic server and all input / camera entry points.
                if (
                    name.startswith(
                        (
                            "com/genymobile/scrcpy/control/",
                            "com/genymobile/scrcpy/video/CameraCapture",
                            "com/genymobile/scrcpy/Server",
                            "com/genymobile/scrcpy/CleanUp",
                        )
                    )
                    or "Clipboard" in name
                    or "NewDisplayCapture" in name
                ):
                    continue
                z.write(file, name)
                continue
            # Synthetic build has no screen source.
            if name.startswith("com/genymobile/scrcpy/") and name.split("/")[-1].split(".")[
                0
            ].split("$")[0] in (
                "UsbProbe",
                "SurfaceEncoder",
                "SurfaceCapture",
                "CaptureControl",
                "VideoConstraints",
                "Options",
                "BuildConfig",
                "AsyncProcessor",
                "AndroidVersions",
                "Streamer",
                "Size",
                "Codec",
                "CodecOption",
                "ConfigurationException",
                "AudioCodec",
                "AudioSource",
                "VideoCodec",
                "VideoSource",
                "CameraFacing",
                "CameraAspectRatio",
                "Orientation",
                "NewDisplay",
                "Ln",
                "LogUtils",
                "CodecUtils",
                "IO",
                "StringUtils",
                "Point",
                "Position",
                "Rect",
                "Threads",
            ):
                z.write(file, name)
    binary = out / ("screen-probe.jar" if screen else "usb-probe.jar")
    subprocess.run(
        [
            "java",
            "-cp",
            tools / "lib/d8.jar",
            "com.android.tools.r8.D8",
            "--min-api",
            "29",
            "--lib",
            jar,
            "--output",
            binary,
            compiled,
        ],
        check=True,
    )
    print("probe_sha256", hashlib.sha256(binary.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("src", "platform", "tools", "out"):
        parser.add_argument("--" + key, required=True, type=Path)
    parser.add_argument(
        "--screen", action="store_true", help="build the separate real display diagnostic"
    )
    args = parser.parse_args()
    build(
        args.src.resolve(),
        args.platform.resolve(),
        args.tools.resolve(),
        args.out.resolve(),
        args.screen,
    )
