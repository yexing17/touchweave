"""Configurable Cargo release-profile variants for package comparison builds.

The baseline stays exactly the existing desktop/Cargo.toml release profile
(strip = "symbols", opt-level = 2, panic = "abort", no lto override, cargo's
default codegen-units). A comparison build may override lto, codegen-units
and opt-level via CLI flags or environment variables; these settings only
create a distinct, distinguishable build variant and never change defaults or
presume a conclusion.
"""
import json
import os
from pathlib import Path
import re

SCHEMA = 'touchweave.build_variant.v1'
PROFILE_KEY_ORDER = ('lto', 'codegen-units', 'opt-level')
ENV_KEYS = {
    'lto': 'TW_BUILD_LTO',
    'codegen_units': 'TW_BUILD_CODEGEN_UNITS',
    'opt_level': 'TW_BUILD_OPT_LEVEL',
    'label': 'TW_BUILD_VARIANT_LABEL',
}
LABEL_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')
LTO_ALIASES = {
    # Cargo distinguishes lto = false from lto = "off"; keep them separate.
    'off': 'off', 'false': 'false', 'no': 'false', '0': 'false',
    'thin': 'thin',
    'fat': 'fat', 'true': 'fat', 'on': 'fat', 'yes': 'fat',
}


def normalize_lto(value):
    if isinstance(value, bool):
        value = 'true' if value else 'false'
    if not isinstance(value, str):
        raise ValueError('invalid lto setting %r; use off/false, thin, or fat/true'
                         % (value,))
    normalized = LTO_ALIASES.get(value.strip().lower())
    if normalized is None:
        raise ValueError('invalid lto setting %r; use off/false, thin, or fat/true'
                         % (value,))
    return normalized


def normalize_codegen_units(value):
    if isinstance(value, bool):
        raise ValueError('codegen-units must be an integer between 1 and 256')
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and re.fullmatch(r'[0-9]+', value.strip()):
        number = int(value.strip())
    else:
        raise ValueError('codegen-units must be an integer between 1 and 256')
    if not 1 <= number <= 256:
        raise ValueError('codegen-units must be between 1 and 256, got %d' % number)
    return number


def normalize_opt_level(value):
    if isinstance(value, bool):
        raise ValueError("opt-level must be 0-3, 's', or 'z'")
    if isinstance(value, int):
        if value not in (0, 1, 2, 3):
            raise ValueError("opt-level must be 0-3, 's', or 'z'")
        return value
    if not isinstance(value, str):
        raise ValueError("opt-level must be 0-3, 's', or 'z'")
    normalized = value.strip().lower()
    if normalized in ('0', '1', '2', '3'):
        return int(normalized)
    if normalized in ('s', 'z'):
        return normalized
    raise ValueError("invalid opt-level %r; use 0-3, 's', or 'z'" % (value,))


def validate_label(label):
    if not isinstance(label, str) or not LABEL_RE.fullmatch(label):
        raise ValueError(
            'variant label must match [A-Za-z0-9][A-Za-z0-9._-]{0,63}, got %r'
            % (label,)
        )
    return label


def _auto_label(profile):
    if not profile:
        return 'baseline'
    parts = []
    if 'lto' in profile:
        parts.append('lto-%s' % profile['lto'])
    if 'codegen-units' in profile:
        parts.append('cgu%d' % profile['codegen-units'])
    if 'opt-level' in profile:
        parts.append('opt%s' % profile['opt-level'])
    return validate_label('-'.join(parts))


def resolve_variant(cli=None, env=None):
    """Resolve profile overrides from CLI args and TW_BUILD_* env vars.

    CLI values take precedence over environment values. With no overrides the
    baseline variant is returned and the Cargo manifest is left untouched.
    """
    cli = cli or {}
    env = os.environ if env is None else env

    def pick(key):
        value = cli.get(key)
        if value is not None:
            return value
        env_value = env.get(ENV_KEYS[key])
        if isinstance(env_value, str):
            env_value = env_value.strip()
            if env_value == '':
                return None
        return env_value

    profile = {}
    lto_raw = pick('lto')
    if lto_raw is not None:
        profile['lto'] = normalize_lto(lto_raw)
    units_raw = pick('codegen_units')
    if units_raw is not None:
        profile['codegen-units'] = normalize_codegen_units(units_raw)
    opt_raw = pick('opt_level')
    if opt_raw is not None:
        profile['opt-level'] = normalize_opt_level(opt_raw)

    cli_label = cli.get('label')
    if cli_label is not None:
        label = validate_label(cli_label)
    else:
        env_label = env.get(ENV_KEYS['label'])
        if isinstance(env_label, str) and env_label.strip():
            label = validate_label(env_label.strip())
        else:
            label = _auto_label(profile)
    return {
        'schema': SCHEMA,
        'label': label,
        'profile': profile,
        'baseline': not profile,
    }


def _toml_value(key, value):
    if key == 'lto':
        return 'false' if value == 'false' else '"%s"' % value
    if key == 'opt-level':
        return str(value) if isinstance(value, int) else '"%s"' % value
    return str(value)


def output_work_dir_name(sha, label='baseline'):
    """Default work dir name; baseline keeps the existing name."""
    if label in (None, '', 'baseline'):
        return 'work-%s' % sha
    validate_label(label)
    return 'work-%s-%s' % (sha, label)


def apply_profile_overrides(cargo_toml_text, profile):
    """Apply overrides inside the existing [profile.release] table.

    Existing keys are replaced in place; missing keys are appended at the end
    of the release profile before the next table header. An empty profile
    returns the manifest text unchanged. Returns a new string.
    """
    if not profile:
        return cargo_toml_text
    for key in profile:
        if key not in PROFILE_KEY_ORDER:
            raise ValueError('unsupported Cargo profile override: %r' % (key,))
    canonical = {}
    if 'lto' in profile:
        canonical['lto'] = normalize_lto(profile['lto'])
    if 'codegen-units' in profile:
        canonical['codegen-units'] = normalize_codegen_units(
            profile['codegen-units'])
    if 'opt-level' in profile:
        canonical['opt-level'] = normalize_opt_level(profile['opt-level'])

    header = '[profile.release]'
    ending = '\n' if cargo_toml_text.endswith('\n') else ''
    lines = cargo_toml_text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.strip() == header:
            start = index
            break
    if start is None:
        base = cargo_toml_text
        if base and not base.endswith('\n'):
            base += '\n'
        if base and not base.endswith('\n\n'):
            base += '\n'
        body = ['%s = %s' % (key, _toml_value(key, canonical[key]))
                for key in PROFILE_KEY_ORDER if key in canonical]
        return base + header + '\n' + '\n'.join(body) + '\n'

    end = len(lines)
    for index in range(start + 1, len(lines)):
        stripped = lines[index].strip()
        if stripped.startswith('[') and stripped.endswith(']'):
            end = index
            break

    replaced = set()
    for index in range(start + 1, end):
        for key in PROFILE_KEY_ORDER:
            if key not in canonical or key in replaced:
                continue
            if re.match(r'^\s*%s\s*=' % re.escape(key), lines[index]):
                lines[index] = '%s = %s' % (key, _toml_value(key, canonical[key]))
                replaced.add(key)
    missing = [
        '%s = %s' % (key, _toml_value(key, canonical[key]))
        for key in PROFILE_KEY_ORDER
        if key in canonical and key not in replaced
    ]
    if missing:
        insertion = end
        while insertion > start + 1 and lines[insertion - 1].strip() == '':
            insertion -= 1
        lines[insertion:insertion] = missing
    return '\n'.join(lines) + ending


def output_exe_name(sha, label='baseline'):
    """Distinguishable single-file name; baseline keeps the existing name."""
    if label in (None, '', 'baseline'):
        return 'TouchWeave-%s-Windows-x64.exe' % sha
    validate_label(label)
    return 'TouchWeave-%s-%s-Windows-x64.exe' % (sha, label)


def write_marker(stage_dir, variant):
    """Write build-variant.json into a staging or version directory."""
    if not isinstance(variant, dict) or variant.get('schema') != SCHEMA:
        raise ValueError('variant must declare schema %s' % SCHEMA)
    validate_label(variant.get('label'))
    path = Path(stage_dir) / 'build-variant.json'
    path.write_text(
        json.dumps(variant, ensure_ascii=False, indent=2, sort_keys=True) + '\n',
        encoding='utf8',
    )
    return path


def read_marker(directory):
    """Read build-variant.json if present; None when absent; ValueError if bad."""
    path = Path(directory) / 'build-variant.json'
    if not path.is_file():
        return None
    try:
        document = json.loads(path.read_text(encoding='utf8'))
    except (OSError, ValueError) as exc:
        raise ValueError('invalid build-variant.json: %s' % exc)
    if not isinstance(document, dict) or document.get('schema') != SCHEMA:
        raise ValueError('build-variant.json must declare schema %s' % SCHEMA)
    validate_label(document.get('label'))
    profile = document.get('profile')
    if not isinstance(profile, dict):
        raise ValueError('build-variant.json profile must be an object')
    for key, value in profile.items():
        if key == 'lto':
            normalize_lto(value)
        elif key == 'codegen-units':
            normalize_codegen_units(value)
        elif key == 'opt-level':
            normalize_opt_level(value)
        else:
            raise ValueError('unsupported profile key in build-variant.json: %r'
                             % (key,))
    return document
