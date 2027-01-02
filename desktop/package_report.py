#!/usr/bin/env python3
"""Attribute the Windows single-file package size by component (#51 / OPT-3).

Inputs are the packaging staging directory, the final single-file EXE, and
optionally the build-info.json written by desktop/windows/build.py. Outputs a
JSON report (schema ``touchweave.package.v1``):

* when the embedded payload.zip is found, its members are authoritative for
  the extracted payload list: every member is attributed to exactly one
  component (main program, launcher/PE container, FFmpeg libraries, ADB
  tools, device-side service, demo resources, docs/license notices, or an
  ``other`` bucket for unknown files), using the zip entry's exact expanded
  and compressed sizes. Staging files are cross-checked against the payload
  (aliases README.md <-> README.txt and LICENSE <-> LICENSE.txt are matched);
* staged files not present in the payload and payload entries missing from
  staging are reported separately, never double-counted;
* ZIP header/EOCD bytes and the compiled launcher/PE container bytes are
  listed separately as unattributed/container residuals so component totals
  reconcile exactly with the real EXE size;
* when no embedded zip is found, staging files are attributed with raw DEFLATE
  level 9 compressed-size estimates plus estimated ZIP header overhead, and
  the estimate uncertainty is stated; a negative launcher residual is an
  error, not silently accepted;
* package budgets reuse perf_report conventions: compressed <= 20 MiB and
  expanded <= 50 MiB judged on raw bytes (20 * 1024 * 1024), with cache_mib
  and total_disk_mib (cache counted once);
* optional companion APK / slim packages are reported separately and are not
  included in the full offline budget or disk total.

The tool only measures and attributes. It never deletes components, never
changes default behavior, and FFmpeg trimming is evaluation data only.
"""
from pathlib import Path
import argparse
import hashlib
import io
import json
import struct
import sys
import zipfile
import zlib

REPORT_SCHEMA = 'touchweave.package.v1'
MIB = 1024 * 1024
COMPRESSED_BUDGET_MIB = 20.0
EXPANDED_BUDGET_MIB = 50.0
EOCD_SIG = b'PK\x05\x06'
CD_SIG = b'PK\x01\x02'

# Build metadata and runtime debug captures that are never payload.zip members
# (the launcher's Valid() also ignores home.ppm/smoke.ppm in the cache).
NON_PAYLOAD_STAGE_FILES = frozenset({
    'build-variant.json', 'home.ppm', 'smoke.ppm',
})
ZIP_NAME_ALIASES = {
    'readme.md': ('readme.txt',),
    'readme.txt': ('readme.md',),
    'readme': ('readme.txt', 'readme.md'),
    'license': ('license.txt',),
    'license.txt': ('license',),
}

REQUIRED_OFFLINE_FILES = (
    'touchweave-m0.exe',
    'adb.exe',
    'AdbWinApi.dll',
    'AdbWinUsbApi.dll',
    'scrcpy-server',
    'avcodec-62.dll',
    'avutil-60.dll',
    'swresample-6.dll',
    'demo.twv',
)
EXPECTED_REPOSITORY_LICENSE_FILES = ('LICENSE', 'THIRD_PARTY_NOTICES.md')

STAGE_COMPONENT_ORDER = (
    'main_program', 'ffmpeg', 'adb', 'device_service', 'demo', 'docs', 'other',
)
COMPONENT_LABELS = {
    'main_program': 'Main program (Rust desktop client)',
    'launcher': 'Launcher and PE container overhead',
    'ffmpeg': 'FFmpeg decode libraries',
    'adb': 'ADB tools (adb.exe + WinAPI DLLs)',
    'device_service': 'Device-side service (scrcpy-server)',
    'demo': 'Demo and media resources',
    'docs': 'Documentation and license notices',
    'other': 'Other / unclassified files',
    'unattributed': 'Payload ZIP container overhead (unattributable)',
}

LICENSE_PREFIXES = (
    'license', 'licence', 'notice', 'third_party', 'third-party', 'copyright',
)


class DuplicateZipEntries(ValueError):
    """The embedded payload zip lists the same member name more than once."""


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _deflate_size(data):
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    return len(compressor.compress(data) + compressor.flush())


def _zip_overhead_estimate(names):
    """Estimated local header + central directory + EOCD bytes for one zip."""
    total = 22
    for name in names:
        encoded = len(name.encode('utf-8'))
        total += 30 + encoded + 46 + encoded
    return total


def classify_stage_file(name):
    """Map a payload file name (relative POSIX path) to a component id."""
    base = name.replace('\\', '/').rsplit('/', 1)[-1].lower()
    if base.startswith('scrcpy-server'):
        return 'device_service'
    if base == 'adb.exe' or (base.startswith('adb') and base.endswith(('.exe', '.dll'))):
        return 'adb'
    if base.startswith(('avcodec', 'avutil', 'swresample', 'swscale',
                        'avformat', 'avfilter', 'postproc')) and base.endswith('.dll'):
        return 'ffmpeg'
    if base.endswith('.twv'):
        return 'demo'
    if base == 'touchweave-m0.exe' or (base.startswith('touchweave')
                                       and base.endswith('.exe')):
        return 'main_program'
    if base.startswith(LICENSE_PREFIXES) or base.startswith(('readme', 'changelog')):
        return 'docs'
    if base.endswith(('.md', '.txt')):
        return 'docs'
    return 'other'


def _match_zip_names(wanted, infos):
    """Match staged names to zip entries, allowing README/LICENSE renames."""
    lower_infos = {}
    for name in infos:
        lower_infos.setdefault(name.lower(), name)
    matched = {}
    used = set()
    for name in sorted(wanted):
        if name in infos and name not in used:
            matched[name] = name
            used.add(name)
            continue
        for candidate in ZIP_NAME_ALIASES.get(name.lower(), ()):
            actual = lower_infos.get(candidate)
            if actual is not None and actual not in used:
                matched[name] = actual
                used.add(actual)
                break
    extras = sorted(set(infos) - used)
    return matched, extras


def _find_embedded_payload(exe_bytes, wanted_names):
    """Locate the raw payload.zip embedded in the single-file EXE, if present.

    Returns (zip_bytes, entries, matched_staging_to_zip, extra_zip_names) or
    None. Only a ZIP that accounts for every staged name (directly or via
    README/LICENSE alias) is accepted; duplicate member names are rejected.
    """
    wanted = set(wanted_names)
    search_end = len(exe_bytes)
    while True:
        pos = exe_bytes.rfind(EOCD_SIG, 0, search_end)
        if pos < 0:
            return None
        search_end = pos
        if pos + 22 > len(exe_bytes):
            continue
        comment_len = struct.unpack_from('<H', exe_bytes, pos + 20)[0]
        end = pos + 22 + comment_len
        if end > len(exe_bytes):
            continue
        cd_size, cd_offset = struct.unpack_from('<II', exe_bytes, pos + 12)
        cd_abs = pos - cd_size
        if cd_size <= 0 or cd_abs < 0 or exe_bytes[cd_abs:cd_abs + 4] != CD_SIG:
            continue
        zip_start = cd_abs - cd_offset
        if not 0 <= zip_start < cd_abs:
            continue
        blob = exe_bytes[zip_start:end]
        try:
            with zipfile.ZipFile(io.BytesIO(blob)) as zf:
                infolist = zf.infolist()
                entry_names = [info.filename for info in infolist]
                seen = set()
                duplicates = set()
                for name in entry_names:
                    if name in seen:
                        duplicates.add(name)
                    seen.add(name)
                if duplicates:
                    if wanted.intersection(seen):
                        raise DuplicateZipEntries(
                            'embedded payload zip contains duplicate entries: %s'
                            % ', '.join(sorted(duplicates))
                        )
                    continue
                info_map = {info.filename: info for info in infolist}
                matched, extras = _match_zip_names(wanted, info_map)
                if len(matched) != len(wanted):
                    continue
                entries = []
                for info in sorted(infolist, key=lambda item: item.filename):
                    data = zf.read(info.filename)
                    entries.append({
                        'name': info.filename,
                        'expanded_bytes': len(data),
                        'compressed_bytes': info.compress_size,
                        'sha256': sha256_bytes(data),
                    })
                return blob, entries, matched, extras
        except DuplicateZipEntries:
            raise
        except (zipfile.BadZipFile, OSError, ValueError):
            continue


def _budget_entry(metric, value_bytes, limit_mib):
    limit_bytes = int(round(limit_mib * MIB))
    return {
        'metric': metric,
        'value_bytes': value_bytes,
        'value_mib': round(value_bytes / MIB, 3),
        'budget': {'kind': 'value_max', 'limit': limit_mib, 'unit': 'MiB'},
        'status': 'pass' if value_bytes <= limit_bytes else 'fail',
    }


def _separate_package(path, kind):
    path = Path(path)
    if not path.is_file():
        raise ValueError('%s package not found: %s' % (kind, path))
    data = path.read_bytes()
    return {
        'kind': kind,
        'name': path.name,
        'bytes': len(data),
        'mib': round(len(data) / MIB, 3),
        'sha256': sha256_bytes(data),
        'budget_applied': False,
        'included_in_full_offline': False,
        'note': 'reported separately; not part of full offline budget or total disk',
    }


def _compliance(payload_names, repo_root, ranking):
    lowered = {name.lower(): name for name in payload_names}
    required = list(REQUIRED_OFFLINE_FILES)
    present = [name for name in required if name.lower() in lowered]
    missing_required = [name for name in required if name.lower() not in lowered]
    license_files = sorted(
        name for name in payload_names
        if Path(name).name.lower().startswith(LICENSE_PREFIXES)
    )
    if repo_root is not None:
        repo_root = Path(repo_root)
        repository_files = [
            name for name in EXPECTED_REPOSITORY_LICENSE_FILES
            if (repo_root / name).is_file()
        ]
        missing_licenses = [
            name for name in EXPECTED_REPOSITORY_LICENSE_FILES
            if name not in repository_files
        ]
    else:
        repository_files = []
        missing_licenses = []
    return {
        'offline_capability': {
            'required': required,
            'present': present,
            'missing': missing_required,
            'complete': not missing_required,
        },
        'license_notices': {
            'files': license_files,
            'present': bool(license_files),
            'repository_files': repository_files,
            'missing': missing_licenses,
        },
        'trimming_assessment': {
            'implemented': False,
            'information_only': True,
            'components_removed': [],
            'note': (
                'Attribution and ranking are evaluation data only. No component '
                'was removed, default behavior is unchanged, and FFmpeg trimming '
                'was not performed in this task.'
            ),
            'candidates': [
                {
                    'id': entry['id'],
                    'compressed_bytes': entry['compressed_bytes'],
                    'compressed_share': entry['compressed_share'],
                }
                for entry in ranking
            ],
        },
    }


def _crosscheck_build_info(path, exe_bytes, exe_sha, payload_zip_bytes,
                           payload_expanded_bytes, payload_entries):
    """Compare report totals with build-info.json produced by build.py."""
    if path is None:
        return {'provided': False}
    path = Path(path)
    if not path.is_file():
        raise ValueError('build-info.json not found: %s' % path)
    try:
        document = json.loads(path.read_text(encoding='utf8'))
    except (OSError, ValueError) as exc:
        raise ValueError('invalid build-info.json: %s' % exc)
    if not isinstance(document, dict):
        raise ValueError('build-info.json must be an object')
    result = document.get('result')
    if not isinstance(result, dict):
        result = document
    payload_sha = {
        entry['name']: entry['sha256'] for entry in payload_entries
    }
    recorded_sha = result.get('files_sha256')
    sha_mismatches = []
    if isinstance(recorded_sha, dict):
        for name in sorted(set(recorded_sha) | set(payload_sha)):
            expected = recorded_sha.get(name)
            actual = payload_sha.get(name)
            if expected is None or actual is None or expected.lower() != actual.lower():
                sha_mismatches.append({
                    'name': name,
                    'build_info_sha256': expected,
                    'report_sha256': actual,
                })
    checks = {
        'out_bytes': result.get('out_bytes') == exe_bytes,
        'out_sha256': (
            result.get('out_sha256') == exe_sha
            if result.get('out_sha256') is not None else None
        ),
        'payload_compressed_bytes': (
            result.get('payload_compressed_bytes') == payload_zip_bytes
            if result.get('payload_compressed_bytes') is not None else None
        ),
        'payload_expanded_bytes': (
            result.get('payload_expanded_bytes') == payload_expanded_bytes
            if result.get('payload_expanded_bytes') is not None else None
        ),
        'payload_files': (
            result.get('payload_files') == len(payload_entries)
            if result.get('payload_files') is not None else None
        ),
        'files_sha256': not sha_mismatches if isinstance(recorded_sha, dict) else None,
    }
    compared = [value for value in checks.values() if value is not None]
    return {
        'provided': True,
        'name': path.name,
        'checks': checks,
        'file_sha_mismatches': sha_mismatches,
        'matches': bool(compared) and all(compared),
    }


def analyze(stage_dir, exe, *, apk=(), slim=(), repo_root=None,
            build_info=None, synthetic=False):
    """Build the component attribution report for a staging dir and EXE."""
    stage_dir = Path(stage_dir)
    exe = Path(exe)
    if not stage_dir.is_dir():
        raise ValueError('staging directory not found: %s' % stage_dir)
    if not exe.is_file():
        raise ValueError('final single-file executable not found: %s' % exe)

    all_stage_paths = sorted(
        (path for path in stage_dir.rglob('*') if path.is_file()),
        key=lambda path: path.relative_to(stage_dir).as_posix(),
    )
    if not all_stage_paths:
        raise ValueError('staging directory contains no files: %s' % stage_dir)
    ignored_stage_files = []
    stage_entries = []
    for path in all_stage_paths:
        name = path.relative_to(stage_dir).as_posix()
        if name in NON_PAYLOAD_STAGE_FILES:
            ignored_stage_files.append(name)
            continue
        data = path.read_bytes()
        stage_entries.append({
            'name': name,
            'data': data,
            'expanded_bytes': len(data),
            'sha256': sha256_bytes(data),
        })
    if not stage_entries:
        raise ValueError('staging directory contains no payload files: %s' % stage_dir)
    stage_total = sum(entry['expanded_bytes'] for entry in stage_entries)

    exe_bytes = exe.read_bytes()
    if not exe_bytes:
        raise ValueError('final single-file executable is empty: %s' % exe)
    exe_size = len(exe_bytes)
    exe_sha = sha256_bytes(exe_bytes)
    stage_names = [entry['name'] for entry in stage_entries]

    try:
        embedded = _find_embedded_payload(exe_bytes, stage_names)
    except DuplicateZipEntries as exc:
        raise ValueError(str(exc))
    if embedded is not None:
        payload_zip, payload_entries, matched, extras = embedded
        found = True
        payload_source = 'embedded_zip'
        payload_zip_bytes = len(payload_zip)
        entry_compressed_sum = sum(
            entry['compressed_bytes'] for entry in payload_entries)
        zip_overhead_bytes = payload_zip_bytes - entry_compressed_sum
        if zip_overhead_bytes < 0:
            raise ValueError('embedded payload zip entry sizes exceed zip bytes')
        payload_by_name = {entry['name']: entry for entry in payload_entries}
        matches = []
        alias_matches = []
        mismatches = []
        staging_only = []
        matched_zip_names = set()
        for stage_entry in stage_entries:
            stage_name = stage_entry['name']
            zip_name = matched.get(stage_name)
            if zip_name is None:
                staging_only.append(stage_name)
                continue
            matched_zip_names.add(zip_name)
            payload_entry = payload_by_name[zip_name]
            if stage_name != zip_name:
                alias_matches.append({
                    'staging_name': stage_name, 'zip_name': zip_name,
                })
            if stage_entry['expanded_bytes'] == payload_entry['expanded_bytes']:
                matches.append({
                    'staging_name': stage_name, 'zip_name': zip_name,
                })
            else:
                mismatches.append({
                    'staging_name': stage_name,
                    'zip_name': zip_name,
                    'staging_bytes': stage_entry['expanded_bytes'],
                    'payload_bytes': payload_entry['expanded_bytes'],
                })
        zip_only = sorted(
            name for name in payload_by_name if name not in matched_zip_names
        )
        expanded_total = sum(
            entry['expanded_bytes'] for entry in payload_entries)
        staging_matches_payload = (
            stage_total == expanded_total
            and not staging_only and not zip_only and not mismatches
        )
        error_note = (
            'Per-file compressed bytes are exact entry sizes from the embedded '
            'payload.zip; every zip member is attributed once. ZIP headers/EOCD '
            'are listed as unattributed container overhead; the compiled '
            'launcher and PE container are the EXE bytes outside payload.zip. '
            'If no embedded zip is found, per-file raw DEFLATE level 9 sizes '
            'estimate compressed bytes and the estimate error (header estimate '
            'plus deflate implementation/level differences) is unquantified and '
            'absorbed in the launcher container residual.'
        )
    else:
        found = False
        payload_source = 'deflate_estimate'
        payload_zip_bytes = 0
        entry_compressed_sum = 0
        zip_overhead_bytes = _zip_overhead_estimate(stage_names)
        payload_entries = [
            {
                'name': entry['name'],
                'expanded_bytes': entry['expanded_bytes'],
                'compressed_bytes': _deflate_size(entry['data']),
                'sha256': entry['sha256'],
            }
            for entry in stage_entries
        ]
        entry_compressed_sum = sum(
            entry['compressed_bytes'] for entry in payload_entries)
        payload_zip_bytes = entry_compressed_sum + zip_overhead_bytes
        expanded_total = stage_total
        staging_matches_payload = True
        matches = [
            {'staging_name': entry['name'], 'zip_name': entry['name']}
            for entry in stage_entries
        ]
        alias_matches = []
        mismatches = []
        staging_only = []
        zip_only = []
        error_note = (
            'Embedded payload zip not found; compressed bytes use a per-file '
            'raw DEFLATE level 9 estimate plus estimated ZIP header overhead. '
            'Estimate error (header estimate and deflate implementation/level '
            'differences) is unquantified and absorbed in the launcher '
            'container residual; treat compressed attribution as an estimate.'
        )
    container_bytes = exe_size - payload_zip_bytes
    if container_bytes < 0:
        raise ValueError(
            'payload (%d bytes) exceeds EXE size (%d bytes); cannot attribute '
            'a launcher container residual' % (payload_zip_bytes, exe_size)
        )

    grouped = {}
    for entry in payload_entries:
        component_id = classify_stage_file(entry['name'])
        grouped.setdefault(component_id, []).append({
            'name': entry['name'],
            'expanded_bytes': entry['expanded_bytes'],
            'compressed_bytes': entry['compressed_bytes'],
            'sha256': entry['sha256'],
        })

    components = []
    for component_id in STAGE_COMPONENT_ORDER:
        files = sorted(grouped.get(component_id, []), key=lambda item: item['name'])
        if not files:
            continue
        expanded = sum(item['expanded_bytes'] for item in files)
        compressed = sum(item['compressed_bytes'] for item in files)
        components.append({
            'id': component_id,
            'label': COMPONENT_LABELS[component_id],
            'kind': 'payload_member' if found else 'staging_payload_estimate',
            'files': files,
            'file_count': len(files),
            'expanded_bytes': expanded,
            'compressed_bytes': compressed,
            'expanded_share': round(expanded / expanded_total, 6) if expanded_total else 0.0,
            'compressed_share': round(compressed / exe_size, 6) if exe_size else 0.0,
        })
    components.append({
        'id': 'launcher',
        'label': COMPONENT_LABELS['launcher'],
        'kind': 'container_residual',
        'files': [],
        'file_count': 0,
        'expanded_bytes': 0,
        'compressed_bytes': container_bytes,
        'expanded_share': 0.0,
        'compressed_share': round(container_bytes / exe_size, 6) if exe_size else 0.0,
        'note': (
            'EXE bytes outside the embedded payload zip: compiled launcher '
            'plus PE headers/resources (and payload.zip/files.sha256 resource '
            'tables). Cannot be split further from the single-file EXE without '
            'external tooling.'
        ),
    })
    components.append({
        'id': 'unattributed',
        'label': COMPONENT_LABELS['unattributed'],
        'kind': 'unattributed_container',
        'files': [],
        'file_count': 0,
        'expanded_bytes': 0,
        'compressed_bytes': zip_overhead_bytes,
        'expanded_share': 0.0,
        'compressed_share': (
            round(zip_overhead_bytes / exe_size, 6) if exe_size else 0.0
        ),
        'note': 'ZIP local headers, central directory and EOCD bytes.',
    })

    ranking = []
    for index, component in enumerate(
            sorted(components, key=lambda item: (-item['compressed_bytes'], item['id'])),
            1):
        ranking.append({
            'rank': index,
            'id': component['id'],
            'expanded_bytes': component['expanded_bytes'],
            'compressed_bytes': component['compressed_bytes'],
            'compressed_share': component['compressed_share'],
        })

    attributed_compressed = sum(c['compressed_bytes'] for c in components)
    attributed_expanded = sum(c['expanded_bytes'] for c in components)
    residual = exe_size - attributed_compressed
    compressed_mib = round(exe_size / MIB, 3)
    expanded_mib = round(expanded_total / MIB, 3)
    payload_names = [entry['name'] for entry in payload_entries]
    crosscheck = {
        'staging_expanded_bytes': stage_total,
        'payload_expanded_bytes': expanded_total,
        'staging_matches_payload': staging_matches_payload,
        'staging_matched_files': len(matches),
        'staging_only_files': staging_only,
        'zip_only_files': zip_only,
        'size_mismatches': mismatches,
        'matched_via_alias': alias_matches,
    }
    crosscheck['build_info'] = _crosscheck_build_info(
        build_info, exe_size, exe_sha, payload_zip_bytes,
        expanded_total, payload_entries,
    )
    report = {
        'schema': REPORT_SCHEMA,
        'synthetic': bool(synthetic),
        'inputs': {
            'stage_dir': stage_dir.name or str(stage_dir),
            'stage_file_count': len(stage_entries),
            'ignored_stage_files': ignored_stage_files,
            'exe': {
                'name': exe.name,
                'bytes': exe_size,
                'sha256': exe_sha,
            },
        },
        'method': {
            'compressed_attribution': (
                'Per-file ZIP/DEFLATE compressed sizes are attributed to the '
                'payload member that produced them; shares are of final EXE bytes.'
            ),
            'expanded_attribution': (
                'Payload member expanded sizes; the launcher extracts the '
                'payload once into the versioned cache.'
            ),
            'embedded_payload': {
                'found': found,
                'source': payload_source,
                'zip_bytes': payload_zip_bytes,
                'entry_compressed_bytes': entry_compressed_sum,
                'entries_attributed': len(payload_entries),
                'staging_matched_entries': len(matches) if found else len(stage_entries),
                'zip_only_entries': zip_only,
            },
            'error_note': error_note,
        },
        'components': components,
        'ranking': ranking,
        'totals': {
            'stage_files': len(stage_entries),
            'payload_files': len(payload_entries),
            'expanded_bytes': expanded_total,
            'exe_bytes': exe_size,
            'component_compressed_bytes': attributed_compressed,
            'payload_zip_bytes': payload_zip_bytes,
            'zip_overhead_bytes': zip_overhead_bytes,
            'container_bytes': container_bytes,
            'unattributed_bytes': residual,
        },
        'crosscheck': crosscheck,
        'reconciliation': {
            'staging_expanded_bytes': stage_total,
            'payload_expanded_bytes': expanded_total,
            'attributed_expanded_bytes': attributed_expanded,
            'expanded_match': attributed_expanded == expanded_total,
            'staging_matches_payload': staging_matches_payload,
            'exe_bytes': exe_size,
            'attributed_compressed_bytes': attributed_compressed,
            'compressed_match': attributed_compressed == exe_size,
            'residual_bytes': residual,
            'cache_counted_once': True,
        },
        'package': {
            'compressed_bytes': exe_size,
            'expanded_bytes': expanded_total,
            'cache_bytes': expanded_total,
            'cache_files': len(payload_entries),
            'cache_source': (
                'embedded_payload_zip' if found else 'staging_deflate_estimate'
            ),
            'cache_note': (
                'Expanded payload extracted once by the launcher; runtime '
                'debug captures (home.ppm/smoke.ppm) are not payload members.'
            ),
            'total_disk_bytes': exe_size + expanded_total,
            'compressed_mib': compressed_mib,
            'expanded_mib': expanded_mib,
            'cache_mib': expanded_mib,
            'total_disk_mib': round((exe_size + expanded_total) / MIB, 3),
            'cache_counted_once': True,
        },
        'budgets': {
            'compressed': _budget_entry(
                'package_compressed', exe_size, COMPRESSED_BUDGET_MIB),
            'expanded': _budget_entry(
                'package_expanded', expanded_total, EXPANDED_BUDGET_MIB),
        },
        'separate_packages': [
            _separate_package(path, 'apk') for path in apk
        ] + [
            _separate_package(path, 'slim') for path in slim
        ],
        'compliance': _compliance(payload_names, repo_root, ranking),
    }
    validate_report(report)
    return report


def validate_report(report):
    """Validate schema, reconciliation invariants and budget field shapes."""
    if not isinstance(report, dict):
        raise ValueError('package report must be a JSON object')
    if report.get('schema') != REPORT_SCHEMA:
        raise ValueError('expected schema %s' % REPORT_SCHEMA)
    for key in (
        'inputs', 'method', 'components', 'ranking', 'totals', 'crosscheck',
        'reconciliation', 'package', 'budgets', 'separate_packages', 'compliance',
    ):
        if key not in report:
            raise ValueError('package report lacks %s' % key)
    components = report['components']
    if not isinstance(components, list) or not components:
        raise ValueError('components must be a non-empty list')
    ids = []
    for component in components:
        if not isinstance(component, dict):
            raise ValueError('component must be an object')
        for key in ('id', 'expanded_bytes', 'compressed_bytes'):
            if key not in component:
                raise ValueError('component lacks %s' % key)
        ids.append(component['id'])
    if len(ids) != len(set(ids)):
        raise ValueError('duplicate component ids')
    reconciliation = report['reconciliation']
    if not isinstance(reconciliation, dict):
        raise ValueError('reconciliation must be an object')
    if reconciliation.get('expanded_match') is not True:
        raise ValueError('expanded bytes do not reconcile with payload')
    if reconciliation.get('compressed_match') is not True:
        raise ValueError('compressed bytes do not reconcile with EXE size')
    if reconciliation.get('residual_bytes') != 0:
        raise ValueError('attribution residual must be zero')
    compressed_sum = sum(component['compressed_bytes'] for component in components)
    expanded_sum = sum(component['expanded_bytes'] for component in components)
    totals = report['totals']
    exe_bytes = totals.get('exe_bytes')
    if compressed_sum != exe_bytes or reconciliation.get('exe_bytes') != exe_bytes:
        raise ValueError('component compressed sum does not equal EXE bytes')
    if expanded_sum != reconciliation.get('payload_expanded_bytes'):
        raise ValueError('component expanded sum does not equal payload bytes')
    if expanded_sum != totals.get('expanded_bytes'):
        raise ValueError('component expanded sum does not equal totals')
    if totals.get('payload_zip_bytes') + totals.get('container_bytes') != exe_bytes:
        raise ValueError('payload zip plus launcher container must equal EXE')
    package = report['package']
    if package.get('total_disk_bytes') != exe_bytes + package.get('expanded_bytes'):
        raise ValueError('total disk must equal EXE plus one expanded cache')
    if package.get('cache_bytes') != package.get('expanded_bytes'):
        raise ValueError('expanded cache must be counted once')
    budgets = report['budgets']
    for key in ('compressed', 'expanded'):
        entry = budgets.get(key)
        if not isinstance(entry, dict):
            raise ValueError('budgets.%s missing' % key)
        budget = entry.get('budget')
        if not isinstance(budget, dict) or budget.get('kind') != 'value_max' \
                or budget.get('unit') != 'MiB':
            raise ValueError('budgets.%s.budget must be a MiB value_max budget' % key)
        value_bytes = entry.get('value_bytes')
        if isinstance(value_bytes, bool) or not isinstance(value_bytes, int):
            raise ValueError('budgets.%s.value_bytes must be an integer' % key)
        expected = (
            'pass'
            if value_bytes <= int(round(float(budget.get('limit')) * MIB))
            else 'fail'
        )
        if entry.get('status') != expected:
            raise ValueError('budgets.%s.status is inconsistent with raw bytes'
                             % key)
    ranking = report['ranking']
    if not isinstance(ranking, list) or sorted(
            item.get('id') for item in ranking) != sorted(ids):
        raise ValueError('ranking must list every component exactly once')
    values = [item.get('compressed_bytes') for item in ranking]
    if any(a < b for a, b in zip(values, values[1:])):
        raise ValueError('ranking must be sorted by compressed bytes descending')
    return True


def render_markdown(report):
    lines = ['# TouchWeave package attribution report', '']
    if report.get('synthetic'):
        lines.append('SYNTHETIC FIXTURE: not acceptance evidence.')
    lines.append(
        'Compressed: %.3f MiB (%s <= %s MiB); expanded: %.3f MiB (%s <= %s MiB)'
        % (
            report['package']['compressed_mib'],
            report['budgets']['compressed']['status'],
            report['budgets']['compressed']['budget']['limit'],
            report['package']['expanded_mib'],
            report['budgets']['expanded']['status'],
            report['budgets']['expanded']['budget']['limit'],
        )
    )
    lines.append(
        'Cache: %.3f MiB; total disk: %.3f MiB (cache counted once)'
        % (report['package']['cache_mib'], report['package']['total_disk_mib'])
    )
    lines.append(
        'Reconciliation residual: %s bytes; embedded payload: %s'
        % (report['reconciliation']['residual_bytes'],
           report['method']['embedded_payload']['source'])
    )
    lines += ['', '| Rank | Component | Expanded bytes | Compressed bytes | Share |',
              '|---:|---|---:|---:|---:|']
    for entry in report['ranking']:
        lines.append('| %s | %s | %s | %s | %.2f%% |' % (
            entry['rank'], entry['id'], entry['expanded_bytes'],
            entry['compressed_bytes'], entry['compressed_share'] * 100.0,
        ))
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', required=True, type=Path,
                        help='packaging staging directory (expanded payload)')
    parser.add_argument('--exe', required=True, type=Path,
                        help='final single-file Windows x64 EXE')
    parser.add_argument('--apk', action='append', default=[], type=Path,
                        help='companion APK reported separately (repeatable)')
    parser.add_argument('--slim', action='append', default=[], type=Path,
                        help='separate slim package reported separately (repeatable)')
    parser.add_argument('--build-info', type=Path, default=None,
                        help='build-info.json from the package work dir (cross-check)')
    parser.add_argument('--repo-root', type=Path, default=None,
                        help='repository root checked for LICENSE/THIRD_PARTY_NOTICES.md')
    parser.add_argument('--synthetic', action='store_true',
                        help='mark report as synthetic fixture data')
    parser.add_argument('--format', choices=('json', 'markdown'), default='json')
    parser.add_argument('--out', type=Path, help='write report to this path')
    args = parser.parse_args(argv)
    repo_root = args.repo_root
    if repo_root is None:
        repo_root = Path(__file__).resolve().parent.parent
    try:
        report = analyze(
            args.stage, args.exe, apk=args.apk, slim=args.slim,
            repo_root=repo_root, build_info=args.build_info,
            synthetic=args.synthetic,
        )
        if args.format == 'markdown':
            text = render_markdown(report)
        else:
            text = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text, encoding='utf8')
        else:
            sys.stdout.write(text)
    except (OSError, ValueError) as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
