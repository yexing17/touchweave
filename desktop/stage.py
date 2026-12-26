"""Stage the private Windows M0 build. No network or device access."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parent
PIN = '75dbeb5b00e6f64292f26f70900ae55ca397786bdfb0b9bbeb481a0549047457'
FILES = ['adb.exe', 'AdbWinApi.dll', 'AdbWinUsbApi.dll', 'scrcpy-server',
         'avcodec-62.dll', 'avutil-60.dll', 'swresample-6.dll']


def fixture(dest, width, height, count):
    # Low delay Annex B access units. Separate SPS/PPS like Android MediaCodec.
    data = subprocess.check_output(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
        f'testsrc2=size={width}x{height}:rate=60', '-frames:v', str(count), '-an',
        '-c:v', 'libx264', '-preset', 'veryfast', '-tune', 'zerolatency', '-crf', '27',
        '-x264-params', 'aud=1:repeat-headers=1:keyint=60', '-f', 'h264', '-'])
    import re
    starts = [m.start() for m in re.finditer(b'\x00\x00\x00\x01\x09', data)] + [len(data)]
    if len(starts) != count+1:
        raise ValueError('unexpected access unit count')
    with dest.open('wb') as f:
        f.write(b'h264' + struct.pack('>III', 1 << 31, width, height))
        for i, (a, b) in enumerate(zip(starts, starts[1:])):
            unit = data[a:b]
            idr = re.search(b'\x00\x00\x01[\x25\x45\x65]', unit)
            flags = round(i * 1_000_000 / 60)
            if idr:
                flags |= 1 << 61
                start = idr.start()
                f.write(struct.pack('>QI', 1 << 62, start) + unit[:start])
                unit = unit[start:]
            f.write(struct.pack('>QI', flags, len(unit)) + unit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--bench', action='store_true')
    args = parser.parse_args()
    data = args.archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != PIN:
        raise ValueError('expected the official scrcpy-win64-v4.0.zip')
    release = ROOT / 'target' / 'release'
    stage = ROOT / 'target' / 'm0-win64'
    stage.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in FILES:
            (stage / name).write_bytes(z.read('scrcpy-win64-v4.0/' + name))
    demo = stage / 'demo.twv'
    if not demo.exists():
        fixture(demo, 960, 432, 120)
    if args.bench:
        fixture(ROOT / 'target' / 'bench.twv', 2400, 1080, 180)
    exe = 'touchweave-m0.exe'
    shutil.copy2(release / exe, stage / exe)
    shutil.copy2(ROOT / 'README.md', stage / 'README.md')
    names = [*FILES, exe, 'README.md', demo.name]
    bundle = stage.with_suffix('.zip')
    with zipfile.ZipFile(bundle, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in names:
            z.write(stage / name, 'TouchWeave-M0/' + name)
    print(json.dumps({'archive_bytes': bundle.stat().st_size, 'files': {n:(stage/n).stat().st_size for n in names},
                      'expanded_bytes': sum((stage/n).stat().st_size for n in names)}))


if __name__ == '__main__':
    main()
