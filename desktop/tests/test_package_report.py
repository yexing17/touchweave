"""Synthetic fixture tests for per-component package attribution (#51 / OPT-3)."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile

DESKTOP = Path(__file__).resolve().parent.parent
if str(DESKTOP) not in sys.path:
    sys.path.insert(0, str(DESKTOP))

import package_report

MIB = 1024 * 1024

STAGE_FILES = {
    'touchweave-m0.exe': b'MZ' + b'app-code ' * 220,
    'adb.exe': b'adb-binary ' * 150,
    'AdbWinApi.dll': b'winapi ' * 120,
    'AdbWinUsbApi.dll': b'winusb ' * 110,
    'scrcpy-server': b'dalvik ' * 130,
    'avcodec-62.dll': b'codec ' * 400,
    'avutil-60.dll': b'util ' * 300,
    'swresample-6.dll': b'resample ' * 250,
    'demo.twv': b'h264' + bytes(range(256)) * 20,
    'README.md': b'# readme\n' * 30,
    'LICENSE.txt': b'Apache-2.0\n' * 20,
    'DIAGNOSTICS.md': b'diag\n' * 20,
}


def write_stage(stage, files):
    stage.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (stage / name).write_bytes(data)


def make_payload_zip(files, extra_entries=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name in sorted(files):
            zf.writestr(name, files[name])
        for name, data in (extra_entries or {}).items():
            zf.writestr(name, data)
    return buffer.getvalue()


def make_exe(payload_zip, *, before=b'', after=b'', total_bytes=None):
    head = b'MZ' + b'\x90' * 0x80 + b'launcher-msil-image ' * 40 + before
    tail = b'PE-OVERLAY ' * 13 + after
    blob = head + payload_zip + tail
    if total_bytes is not None:
        if total_bytes < len(head) + len(payload_zip):
            raise ValueError('requested exe size is smaller than payload')
        blob = head + payload_zip + b'\x00' * (total_bytes - len(head) - len(payload_zip))
    return blob


def build_fixture(root, files=None, *, zip_extra=None, exe_kwargs=None):
    files = dict(STAGE_FILES if files is None else files)
    stage = root / 'stage'
    write_stage(stage, files)
    payload = make_payload_zip(files, zip_extra)
    exe = root / 'TouchWeave-test-Windows-x64.exe'
    exe.write_bytes(make_exe(payload, **(exe_kwargs or {})))
    return stage, exe, files, payload


class AttributionTest(unittest.TestCase):
    def test_components_partition_staging_and_reconcile_with_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage, exe, files, payload = build_fixture(Path(tmp))
            report = package_report.analyze(stage, exe)

            self.assertEqual(report['schema'], package_report.REPORT_SCHEMA)
            self.assertFalse(report['synthetic'])
            components = {c['id']: c for c in report['components']}
            for component_id in (
                'main_program', 'launcher', 'ffmpeg', 'adb',
                'device_service', 'demo', 'docs', 'unattributed',
            ):
                self.assertIn(component_id, components)

            self.assertEqual(
                [f['name'] for f in components['main_program']['files']],
                ['touchweave-m0.exe'],
            )
            self.assertEqual(
                sorted(f['name'] for f in components['ffmpeg']['files']),
                ['avcodec-62.dll', 'avutil-60.dll', 'swresample-6.dll'],
            )
            self.assertEqual(
                sorted(f['name'] for f in components['adb']['files']),
                ['AdbWinApi.dll', 'AdbWinUsbApi.dll', 'adb.exe'],
            )
            self.assertEqual(
                [f['name'] for f in components['device_service']['files']],
                ['scrcpy-server'],
            )
            self.assertEqual(
                [f['name'] for f in components['demo']['files']],
                ['demo.twv'],
            )
            self.assertEqual(
                sorted(f['name'] for f in components['docs']['files']),
                ['DIAGNOSTICS.md', 'LICENSE.txt', 'README.md'],
            )

            expanded_total = sum(len(data) for data in files.values())
            self.assertEqual(components['main_program']['expanded_bytes'],
                             len(files['touchweave-m0.exe']))
            self.assertEqual(report['totals']['expanded_bytes'], expanded_total)
            self.assertEqual(report['totals']['exe_bytes'], exe.stat().st_size)
            self.assertTrue(report['reconciliation']['expanded_match'])
            self.assertTrue(report['reconciliation']['compressed_match'])
            self.assertEqual(report['reconciliation']['residual_bytes'], 0)
            self.assertTrue(report['crosscheck']['staging_matches_payload'])
            self.assertEqual(report['crosscheck']['staging_only_files'], [])
            self.assertEqual(report['crosscheck']['zip_only_files'], [])
            self.assertEqual(report['crosscheck']['size_mismatches'], [])

            compressed_total = sum(c['compressed_bytes'] for c in report['components'])
            self.assertEqual(compressed_total, exe.stat().st_size)
            self.assertEqual(components['launcher']['compressed_bytes'],
                             exe.stat().st_size - len(payload))
            self.assertEqual(components['launcher']['expanded_bytes'], 0)

            with zipfile.ZipFile(io.BytesIO(payload)) as zf:
                entry_sum = sum(zf.getinfo(name).compress_size for name in files)
                expectation = {
                    'avcodec-62.dll': zf.getinfo('avcodec-62.dll').compress_size,
                    'adb.exe': zf.getinfo('adb.exe').compress_size,
                    'demo.twv': zf.getinfo('demo.twv').compress_size,
                }
            self.assertEqual(
                components['ffmpeg']['compressed_bytes'],
                sum(zf.getinfo(n).compress_size for n in (
                    'avcodec-62.dll', 'avutil-60.dll', 'swresample-6.dll')),
            )
            for name, size in expectation.items():
                found = [f for c in report['components'] for f in c['files']
                         if f['name'] == name]
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0]['compressed_bytes'], size)
            self.assertEqual(components['unattributed']['compressed_bytes'],
                             len(payload) - entry_sum)
            self.assertEqual(components['unattributed']['expanded_bytes'], 0)

            method = report['method']['embedded_payload']
            self.assertTrue(method['found'])
            self.assertEqual(method['source'], 'embedded_zip')
            self.assertEqual(method['zip_bytes'], len(payload))
            self.assertEqual(method['entries_attributed'], len(files))
            self.assertEqual(method['zip_only_entries'], [])
            self.assertIn('deflate', report['method']['compressed_attribution'].lower())
            self.assertTrue(report['method']['error_note'])
            package_report.validate_report(report)

    def test_ranking_lists_components_by_compressed_share_descending(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage, exe, _files, _payload = build_fixture(Path(tmp))
            report = package_report.analyze(stage, exe)
            ranking = report['ranking']
            shares = [entry['compressed_bytes'] for entry in ranking]
            self.assertEqual(shares, sorted(shares, reverse=True))
            self.assertEqual(ranking[0]['rank'], 1)
            self.assertEqual(
                sorted(entry['id'] for entry in ranking),
                sorted(c['id'] for c in report['components']),
            )
            for item in ranking:
                self.assertAlmostEqual(
                    item['compressed_share'],
                    item['compressed_bytes'] / report['totals']['exe_bytes'],
                    places=6,
                )

    def test_repeated_runs_are_identical_and_extra_zip_entries_not_counted_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage, exe, _files, _payload = build_fixture(
                Path(tmp), zip_extra={'duplicate-copy.dat': b'x' * 999},
            )
            first = package_report.analyze(stage, exe)
            second = package_report.analyze(stage, exe)
            self.assertEqual(json.dumps(first, sort_keys=True),
                             json.dumps(second, sort_keys=True))
            # A payload member missing from staging is attributed exactly once
            # from the embedded zip and listed in the staging cross-check.
            names = [f['name'] for c in first['components'] for f in c['files']]
            self.assertEqual(names.count('duplicate-copy.dat'), 1)
            self.assertEqual(
                first['method']['embedded_payload']['zip_only_entries'],
                ['duplicate-copy.dat'],
            )
            self.assertEqual(first['crosscheck']['zip_only_files'],
                             ['duplicate-copy.dat'])
            self.assertEqual(first['crosscheck']['staging_only_files'], [])
            self.assertFalse(first['crosscheck']['staging_matches_payload'])
            self.assertEqual(
                first['totals']['expanded_bytes'],
                sum(len(v) for v in STAGE_FILES.values()) + 999,
            )
            self.assertEqual(first['crosscheck']['staging_expanded_bytes'],
                             sum(len(v) for v in STAGE_FILES.values()))
            self.assertEqual(first['reconciliation']['residual_bytes'], 0)
            package_report.validate_report(first)

    def test_live_build_partial_staging_attributes_full_embedded_payload(self):
        partial_names = (
            'touchweave-m0.exe', 'avcodec-62.dll', 'avutil-60.dll',
            'swresample-6.dll', 'demo.twv',
        )
        partial_files = {name: STAGE_FILES[name] for name in partial_names}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / 'stage'
            write_stage(stage, partial_files)
            payload = make_payload_zip(STAGE_FILES)
            exe = root / 'full.exe'
            exe.write_bytes(make_exe(payload))
            report = package_report.analyze(stage, exe)
            components = {c['id']: c for c in report['components']}
            self.assertEqual(
                sorted(f['name'] for f in components['main_program']['files']),
                ['touchweave-m0.exe'],
            )
            self.assertEqual(
                sorted(f['name'] for f in components['adb']['files']),
                ['AdbWinApi.dll', 'AdbWinUsbApi.dll', 'adb.exe'],
            )
            self.assertEqual(
                [f['name'] for f in components['device_service']['files']],
                ['scrcpy-server'],
            )
            self.assertEqual(
                sorted(f['name'] for f in components['docs']['files']),
                ['DIAGNOSTICS.md', 'LICENSE.txt', 'README.md'],
            )
            self.assertEqual(
                report['totals']['expanded_bytes'],
                sum(len(v) for v in STAGE_FILES.values()),
            )
            self.assertEqual(report['package']['cache_files'], len(STAGE_FILES))
            self.assertEqual(
                sorted(report['crosscheck']['zip_only_files']),
                sorted(set(STAGE_FILES) - set(partial_names)),
            )
            self.assertTrue(report['compliance']['offline_capability']['complete'])
            package_report.validate_report(report)

    def test_variant_marker_is_ignored_and_readme_alias_matches_embedded_zip(self):
        files = dict(STAGE_FILES)
        files['build-variant.json'] = b'{"schema":"touchweave.build_variant.v1"}'
        files['home.ppm'] = b'P6\n1 1\n255\n\x00\x00\x00'
        zip_files = dict(files)
        zip_files.pop('build-variant.json')
        zip_files.pop('home.ppm')
        zip_files['README.txt'] = zip_files.pop('README.md')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / 'stage'
            write_stage(stage, files)
            payload = make_payload_zip(zip_files)
            exe = root / 'alias.exe'
            exe.write_bytes(make_exe(payload))
            report = package_report.analyze(stage, exe)
            self.assertEqual(report['inputs']['ignored_stage_files'],
                             ['build-variant.json', 'home.ppm'])
            self.assertTrue(report['method']['embedded_payload']['found'])
            self.assertEqual(report['method']['embedded_payload']['source'],
                             'embedded_zip')
            self.assertEqual(report['totals']['expanded_bytes'],
                             sum(len(v) for v in STAGE_FILES.values()))
            names = [f['name'] for c in report['components'] for f in c['files']]
            self.assertNotIn('build-variant.json', names)
            self.assertEqual(
                report['crosscheck']['matched_via_alias'],
                [{'staging_name': 'README.md', 'zip_name': 'README.txt'}],
            )
            self.assertTrue(report['crosscheck']['staging_matches_payload'])
            self.assertEqual(report['reconciliation']['residual_bytes'], 0)
            package_report.validate_report(report)

    def test_unknown_files_are_grouped_and_still_attributed(self):
        files = dict(STAGE_FILES)
        files['mystery.bin'] = b'unknown payload ' * 77
        with tempfile.TemporaryDirectory() as tmp:
            stage, exe, _files, _payload = build_fixture(Path(tmp), files=files)
            report = package_report.analyze(stage, exe)
            components = {c['id']: c for c in report['components']}
            other = components['other']
            self.assertEqual([f['name'] for f in other['files']], ['mystery.bin'])
            self.assertEqual(other['expanded_bytes'], len(files['mystery.bin']))
            self.assertGreater(other['compressed_bytes'], 0)
            self.assertEqual(report['totals']['expanded_bytes'],
                             sum(len(v) for v in files.values()))
            self.assertEqual(report['reconciliation']['residual_bytes'], 0)
            package_report.validate_report(report)


class PackageAccountingTest(unittest.TestCase):
    def test_budgets_cache_and_total_disk_count_cache_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage, exe, files, _payload = build_fixture(Path(tmp))
            report = package_report.analyze(stage, exe)
            package = report['package']
            expanded = sum(len(v) for v in files.values())
            exe_bytes = exe.stat().st_size
            self.assertEqual(package['expanded_bytes'], expanded)
            self.assertEqual(package['cache_bytes'], expanded)
            self.assertEqual(package['compressed_bytes'], exe_bytes)
            self.assertEqual(package['cache_files'], len(files))
            self.assertEqual(package['total_disk_bytes'], exe_bytes + expanded)
            self.assertEqual(package['cache_mib'], round(expanded / MIB, 3))
            self.assertEqual(package['compressed_mib'], round(exe_bytes / MIB, 3))
            self.assertEqual(package['total_disk_mib'],
                             round((exe_bytes + expanded) / MIB, 3))
            self.assertLess(package['total_disk_mib'],
                            package['compressed_mib'] + 2 * package['cache_mib'])
            budgets = report['budgets']
            self.assertEqual(budgets['compressed']['budget'],
                             {'kind': 'value_max', 'limit': 20.0, 'unit': 'MiB'})
            self.assertEqual(budgets['expanded']['budget'],
                             {'kind': 'value_max', 'limit': 50.0, 'unit': 'MiB'})
            self.assertEqual(budgets['compressed']['status'], 'pass')
            self.assertEqual(budgets['expanded']['status'], 'pass')
            self.assertEqual(budgets['compressed']['value_bytes'], exe_bytes)
            self.assertEqual(budgets['expanded']['value_bytes'], expanded)
            self.assertTrue(report['reconciliation']['cache_counted_once'])

    def test_budgets_use_raw_bytes_at_exact_limit_and_one_byte_over(self):
        base = sum(len(v) for v in STAGE_FILES.values())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for index, (extra, expected) in enumerate((
                (50 * MIB - base, 'pass'),
                (50 * MIB - base + 1, 'fail'),
            )):
                files = dict(STAGE_FILES)
                files['pad.bin'] = b'\x00' * extra
                case = root / ('case%d' % index)
                stage, exe, _files, payload = build_fixture(
                    case, files=files,
                )
                # exe is padded to exactly 20 MiB: compressed budget passes.
                exe.write_bytes(make_exe(payload, total_bytes=20 * MIB))
                report = package_report.analyze(stage, exe)
                self.assertEqual(report['package']['expanded_bytes'], base + extra)
                self.assertEqual(report['budgets']['compressed']['status'], 'pass')
                self.assertEqual(report['budgets']['expanded']['status'], expected)
                self.assertEqual(
                    report['budgets']['expanded']['value_bytes'],
                    50 * MIB if expected == 'pass' else 50 * MIB + 1,
                )
            for size, expected in ((20 * MIB, 'pass'), (20 * MIB + 1, 'fail')):
                case = root / ('size%d' % size)
                stage, exe, _files, payload = build_fixture(
                    case, exe_kwargs={'total_bytes': size},
                )
                report = package_report.analyze(stage, exe)
                self.assertEqual(report['package']['compressed_bytes'], size)
                self.assertEqual(report['budgets']['compressed']['status'], expected)
                self.assertEqual(report['budgets']['expanded']['status'], 'pass')

    def test_budget_failures_when_over_compressed_or_expanded_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = dict(STAGE_FILES)
            files['huge.bin'] = b'\x00' * (51 * MIB - sum(len(v) for v in files.values()))
            stage = root / 'stage'
            write_stage(stage, files)
            payload = make_payload_zip(files)
            exe = root / 'over.exe'
            # 21 MiB exe: compressed budget (> 20 MiB) and expanded (> 50 MiB).
            exe.write_bytes(make_exe(payload, total_bytes=21 * MIB))
            report = package_report.analyze(stage, exe)
            self.assertEqual(report['budgets']['compressed']['status'], 'fail')
            self.assertEqual(report['budgets']['expanded']['status'], 'fail')
            self.assertEqual(report['package']['expanded_bytes'], 51 * MIB)

    def test_deflate_estimate_fallback_when_no_embedded_zip_is_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / 'stage'
            write_stage(stage, STAGE_FILES)
            exe = root / 'plain.exe'
            exe.write_bytes(b'MZ' + b'launcher image without zip ' * 1800)
            report = package_report.analyze(stage, exe)
            method = report['method']['embedded_payload']
            self.assertFalse(method['found'])
            self.assertEqual(method['source'], 'deflate_estimate')
            self.assertIn('estimate', report['method']['error_note'].lower())
            self.assertIn('unquantified', report['method']['error_note'].lower())
            self.assertGreater(method['zip_bytes'], 0)
            total = sum(c['compressed_bytes'] for c in report['components'])
            self.assertEqual(total, exe.stat().st_size)
            self.assertEqual(report['reconciliation']['residual_bytes'], 0)
            self.assertEqual(report['package']['cache_source'],
                             'staging_deflate_estimate')
            components = {c['id']: c for c in report['components']}
            self.assertGreater(components['ffmpeg']['compressed_bytes'], 0)
            self.assertGreater(components['launcher']['compressed_bytes'], 0)
            # A tiny EXE cannot cover the estimated payload: reject rather than
            # report a negative launcher container.
            tiny = root / 'tiny.exe'
            tiny.write_bytes(b'MZ' + b'\x00' * 64)
            with self.assertRaises(ValueError):
                package_report.analyze(stage, tiny)

    def test_separate_packages_reported_outside_budgets_and_compliance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage, exe, files, _payload = build_fixture(root)
            apk = root / 'TouchWeave-AppAudio.apk'
            apk.write_bytes(b'PK\x03\x04apk' * 500)
            slim = root / 'TouchWeave-slim.exe'
            slim.write_bytes(b'MZ' + b'slim' * 900)
            repo = root / 'repo'
            repo.mkdir()
            (repo / 'LICENSE').write_text('Apache-2.0\n', encoding='utf8')
            (repo / 'THIRD_PARTY_NOTICES.md').write_text('notices\n', encoding='utf8')
            report = package_report.analyze(
                stage, exe, apk=[apk], slim=[slim], repo_root=repo,
            )
            separate = {item['kind']: item for item in report['separate_packages']}
            self.assertEqual(separate['apk']['bytes'], apk.stat().st_size)
            self.assertEqual(separate['slim']['bytes'], slim.stat().st_size)
            self.assertFalse(separate['apk']['budget_applied'])
            self.assertEqual(report['totals']['exe_bytes'], exe.stat().st_size)
            self.assertEqual(report['package']['total_disk_bytes'],
                             exe.stat().st_size + sum(len(v) for v in files.values()))
            compliance = report['compliance']
            self.assertTrue(compliance['offline_capability']['complete'])
            self.assertEqual(compliance['offline_capability']['missing'], [])
            self.assertTrue(compliance['license_notices']['present'])
            self.assertIn('LICENSE.txt', compliance['license_notices']['files'])
            self.assertEqual(
                sorted(compliance['license_notices']['repository_files']),
                ['LICENSE', 'THIRD_PARTY_NOTICES.md'],
            )
            trimming = compliance['trimming_assessment']
            self.assertFalse(trimming['implemented'])
            self.assertEqual(trimming['components_removed'], [])
            self.assertTrue(trimming['information_only'])

    def test_compliance_flags_missing_offline_component_and_license(self):
        files = {k: v for k, v in STAGE_FILES.items()
                 if k not in ('adb.exe', 'LICENSE.txt')}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage, exe, _files, _payload = build_fixture(root, files=files)
            report = package_report.analyze(stage, exe, repo_root=root / 'empty')
            compliance = report['compliance']
            self.assertFalse(compliance['offline_capability']['complete'])
            self.assertIn('adb.exe', compliance['offline_capability']['missing'])
            self.assertFalse(compliance['license_notices']['present'])
            self.assertEqual(
                sorted(compliance['license_notices']['missing']),
                ['LICENSE', 'THIRD_PARTY_NOTICES.md'],
            )


class ValidationAndCliTest(unittest.TestCase):
    def test_validate_report_rejects_broken_documents(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage, exe, _files, _payload = build_fixture(Path(tmp))
            report = package_report.analyze(stage, exe)
            package_report.validate_report(report)

            broken = json.loads(json.dumps(report))
            broken['schema'] = 'touchweave.other.v1'
            with self.assertRaises(ValueError):
                package_report.validate_report(broken)

            broken = json.loads(json.dumps(report))
            broken['reconciliation']['residual_bytes'] = 1
            with self.assertRaises(ValueError):
                package_report.validate_report(broken)

            broken = json.loads(json.dumps(report))
            broken['components'][0]['compressed_bytes'] += 1
            with self.assertRaises(ValueError):
                package_report.validate_report(broken)

            broken = json.loads(json.dumps(report))
            broken['budgets']['compressed']['status'] = 'maybe'
            with self.assertRaises(ValueError):
                package_report.validate_report(broken)

    def test_missing_inputs_and_invalid_stage_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty = root / 'empty-stage'
            empty.mkdir()
            exe = root / 'fake.exe'
            exe.write_bytes(b'MZ' + b'x' * 100)
            with self.assertRaises(ValueError):
                package_report.analyze(empty, exe)
            stage = root / 'stage'
            write_stage(stage, {'touchweave-m0.exe': b'MZ' + b'x' * 100})
            with self.assertRaises(ValueError):
                package_report.analyze(stage, root / 'missing.exe')

    def test_duplicate_embedded_zip_entries_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / 'stage'
            write_stage(stage, STAGE_FILES)
            buffer = io.BytesIO()
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', UserWarning)
                with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
                    for name in sorted(STAGE_FILES):
                        zf.writestr(name, STAGE_FILES[name])
                    zf.writestr('touchweave-m0.exe',
                                STAGE_FILES['touchweave-m0.exe'])
            exe = root / 'dup.exe'
            exe.write_bytes(make_exe(buffer.getvalue()))
            with self.assertRaises(ValueError) as caught:
                package_report.analyze(stage, exe)
            self.assertIn('duplicate', str(caught.exception).lower())

    def test_build_info_crosscheck_matches_and_reports_mismatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage, exe, files, payload = build_fixture(root)
            shas = {
                name: hashlib.sha256(files[name]).hexdigest().upper()
                for name in files
            }
            info = {
                'result': {
                    'out_bytes': exe.stat().st_size,
                    'out_sha256': hashlib.sha256(exe.read_bytes()).hexdigest(),
                    'payload_files': len(files),
                    'payload_compressed_bytes': len(payload),
                    'payload_expanded_bytes': sum(len(v) for v in files.values()),
                    'files_sha256': shas,
                }
            }
            path = root / 'build-info.json'
            path.write_text(json.dumps(info), encoding='utf8')
            report = package_report.analyze(stage, exe, build_info=path)
            checked = report['crosscheck']['build_info']
            self.assertTrue(checked['provided'])
            self.assertTrue(checked['matches'])
            self.assertEqual(checked['name'], 'build-info.json')
            self.assertEqual(checked['file_sha_mismatches'], [])
            info['result']['payload_expanded_bytes'] += 1
            info['result']['files_sha256']['adb.exe'] = '0' * 64
            path.write_text(json.dumps(info), encoding='utf8')
            mismatched = package_report.analyze(stage, exe, build_info=path)
            checked = mismatched['crosscheck']['build_info']
            self.assertFalse(checked['matches'])
            self.assertFalse(checked['checks']['payload_expanded_bytes'])
            self.assertEqual(
                [item['name'] for item in checked['file_sha_mismatches']],
                ['adb.exe'],
            )

    def test_cli_emits_json_and_returns_two_on_input_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage, exe, files, _payload = build_fixture(root)
            apk = root / 'app.apk'
            apk.write_bytes(b'apk-bytes')
            out = root / 'nested' / 'dir' / 'report.json'
            proc = subprocess.run(
                [sys.executable, '-I', str(DESKTOP / 'package_report.py'),
                 '--stage', str(stage), '--exe', str(exe),
                 '--apk', str(apk), '--out', str(out)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            document = json.loads(out.read_text(encoding='utf8'))
            self.assertEqual(document['schema'], package_report.REPORT_SCHEMA)
            self.assertEqual(document['totals']['expanded_bytes'],
                             sum(len(v) for v in files.values()))
            self.assertEqual(document['separate_packages'][0]['kind'], 'apk')
            self.assertEqual(
                document['inputs']['exe']['sha256'],
                hashlib.sha256(exe.read_bytes()).hexdigest(),
            )
            bad = subprocess.run(
                [sys.executable, '-I', str(DESKTOP / 'package_report.py'),
                 '--stage', str(root / 'nope'), '--exe', str(exe)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.assertEqual(bad.returncode, 2)
            self.assertIn('error:', bad.stderr)


if __name__ == '__main__':
    unittest.main()
