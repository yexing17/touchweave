"""Tests for configurable Cargo profile variants (#51 / OPT-3 / OPT-01)."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import unittest

DESKTOP = Path(__file__).resolve().parent.parent
WINDOWS = DESKTOP / 'windows'
for path in (DESKTOP, WINDOWS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import build_variant
import live_build

BASE_CARGO = """[package]
name = "touchweave-m0"
version = "0.1.0"

[features]
timing-probe = []

[profile.release]
strip = "symbols"
opt-level = 2
panic = "abort"
"""

# Real desktop/Cargo.toml puts [profile.release] last; also verify overrides
# are inserted before a following section when one exists.
CARGO_WITH_TRAILING_SECTION = """[profile.release]
strip = "symbols"
opt-level = 2
panic = "abort"

[features]
timing-probe = []
"""


class VariantResolutionTest(unittest.TestCase):
    def test_baseline_has_no_overrides_and_keeps_default_label(self):
        variant = build_variant.resolve_variant({}, env={})
        self.assertEqual(variant['schema'], build_variant.SCHEMA)
        self.assertEqual(variant['label'], 'baseline')
        self.assertEqual(variant['profile'], {})
        self.assertEqual(build_variant.apply_profile_overrides(BASE_CARGO, variant['profile']),
                         BASE_CARGO)

    def test_size_variant_overrides_lto_codegen_units_and_opt_level(self):
        variant = build_variant.resolve_variant({
            'lto': 'fat', 'codegen_units': '1', 'opt_level': 'z',
        }, env={})
        self.assertEqual(variant['profile'], {
            'lto': 'fat', 'codegen-units': 1, 'opt-level': 'z',
        })
        self.assertEqual(variant['label'], 'lto-fat-cgu1-optz')
        baseline = build_variant.resolve_variant({}, env={})
        self.assertNotEqual(variant['label'], baseline['label'])
        thin = build_variant.resolve_variant({
            'lto': 'thin', 'codegen_units': 16, 'opt_level': '3',
        }, env={})
        self.assertNotEqual(thin['label'], variant['label'])
        self.assertEqual(thin['label'], 'lto-thin-cgu16-opt3')

    def test_environment_variables_and_cli_precedence(self):
        env = {
            'TW_BUILD_LTO': 'thin',
            'TW_BUILD_CODEGEN_UNITS': '4',
            'TW_BUILD_OPT_LEVEL': 's',
        }
        from_env = build_variant.resolve_variant({}, env=env)
        self.assertEqual(from_env['profile'], {
            'lto': 'thin', 'codegen-units': 4, 'opt-level': 's',
        })
        self.assertEqual(from_env['label'], 'lto-thin-cgu4-opts')
        overridden = build_variant.resolve_variant(
            {'lto': 'fat', 'opt_level': 'z'}, env=env,
        )
        self.assertEqual(overridden['profile'], {
            'lto': 'fat', 'codegen-units': 4, 'opt-level': 'z',
        })
        self.assertEqual(overridden['label'], 'lto-fat-cgu4-optz')
        named = build_variant.resolve_variant(
            {'label': 'size-opt-a'}, env={'TW_BUILD_VARIANT_LABEL': 'ignored'},
        )
        self.assertEqual(named['label'], 'size-opt-a')

    def test_aliases_are_canonicalized_and_off_differs_from_false(self):
        variant = build_variant.resolve_variant({
            'lto': 'true', 'opt_level': 'Z',
        }, env={})
        self.assertEqual(variant['profile'], {'lto': 'fat', 'opt-level': 'z'})
        off = build_variant.resolve_variant({'lto': 'off'}, env={})
        self.assertEqual(off['profile'], {'lto': 'off'})
        false_value = build_variant.resolve_variant({'lto': 'false'}, env={})
        self.assertEqual(false_value['profile'], {'lto': 'false'})
        self.assertIn('lto = "off"',
                      build_variant.apply_profile_overrides(BASE_CARGO, off['profile']))
        self.assertIn('lto = false',
                      build_variant.apply_profile_overrides(
                          BASE_CARGO, false_value['profile']))
        numeric = build_variant.resolve_variant({'opt_level': 2}, env={})
        self.assertEqual(numeric['profile'], {'opt-level': 2})

    def test_invalid_values_and_labels_are_rejected(self):
        for bad in (
            {'lto': 'fast'},
            {'codegen_units': 0},
            {'codegen_units': 'many'},
            {'opt_level': '4'},
            {'opt_level': 'O2'},
            {'label': '../escape'},
            {'label': 'has space'},
            {'label': ''},
        ):
            with self.assertRaises(ValueError):
                build_variant.resolve_variant(bad, env={})


class ProfileManifestTest(unittest.TestCase):
    def test_overrides_replace_and_insert_keys_inside_release_profile(self):
        profile = {'lto': 'fat', 'codegen-units': 1, 'opt-level': 'z'}
        text = build_variant.apply_profile_overrides(BASE_CARGO, profile)
        self.assertIn('[profile.release]\nstrip = "symbols"\nopt-level = "z"\n'
                      'panic = "abort"\nlto = "fat"\ncodegen-units = 1\n', text)
        self.assertEqual(text.count('[profile.release]'), 1)
        self.assertNotIn('opt-level = 2', text)
        self.assertIn('[features]\ntiming-probe = []', text)
        trailing = build_variant.apply_profile_overrides(
            CARGO_WITH_TRAILING_SECTION, profile,
        )
        self.assertIn('[profile.release]\nstrip = "symbols"\nopt-level = "z"\n'
                      'panic = "abort"\nlto = "fat"\ncodegen-units = 1\n\n'
                      '[features]', trailing)

    def test_appends_release_profile_when_absent_and_preserves_other_sections(self):
        text = build_variant.apply_profile_overrides(
            '[package]\nname = "x"\n', {'lto': 'thin', 'opt-level': 's'},
        )
        self.assertIn('[profile.release]', text)
        self.assertIn('lto = "thin"', text)
        self.assertIn('opt-level = "s"', text)
        self.assertTrue(text.startswith('[package]\nname = "x"\n'))
        with self.assertRaises(ValueError):
            build_variant.apply_profile_overrides(BASE_CARGO, {'unknown': 1})

    def test_marker_roundtrip_and_distinguishable_output_names(self):
        variant = build_variant.resolve_variant({
            'lto': 'fat', 'codegen_units': 1, 'opt_level': 'z',
        }, env={})
        self.assertEqual(
            build_variant.output_exe_name('abc1234'),
            'TouchWeave-abc1234-Windows-x64.exe',
        )
        self.assertEqual(
            build_variant.output_exe_name('abc1234', 'baseline'),
            'TouchWeave-abc1234-Windows-x64.exe',
        )
        self.assertEqual(
            build_variant.output_exe_name('abc1234', variant['label']),
            'TouchWeave-abc1234-lto-fat-cgu1-optz-Windows-x64.exe',
        )
        self.assertEqual(
            build_variant.output_work_dir_name('abc1234'),
            'work-abc1234',
        )
        self.assertEqual(
            build_variant.output_work_dir_name('abc1234', 'baseline'),
            'work-abc1234',
        )
        self.assertEqual(
            build_variant.output_work_dir_name('abc1234', variant['label']),
            'work-abc1234-lto-fat-cgu1-optz',
        )
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            marker = build_variant.write_marker(stage, variant)
            self.assertTrue(marker.is_file())
            loaded = build_variant.read_marker(stage)
            self.assertEqual(loaded, variant)
            self.assertEqual(build_variant.read_marker(Path(tmp) / 'absent'), None)
            (stage / 'build-variant.json').write_text(
                json.dumps({'schema': 'wrong', 'label': 'x'}), encoding='utf8',
            )
            with self.assertRaises(ValueError):
                build_variant.read_marker(stage)

    def test_live_build_cargo_manifest_and_cli_arguments_apply_variant(self):
        variant = build_variant.resolve_variant({
            'lto': 'fat', 'codegen_units': 1, 'opt_level': 'z',
        }, env={})
        manifest = live_build.cargo_manifest(BASE_CARGO, variant)
        self.assertIn('[dependencies.windows-sys]', manifest)
        self.assertIn('[patch.crates-io]', manifest)
        profile_section = manifest.split('[profile.release]')[1].split('\n[')[0]
        self.assertIn('lto = "fat"', profile_section)
        self.assertIn('codegen-units = 1', profile_section)
        self.assertIn('opt-level = "z"', profile_section)
        self.assertNotIn('opt-level = 2', profile_section)
        baseline = live_build.cargo_manifest(BASE_CARGO, None)
        self.assertIn('opt-level = 2', baseline)
        self.assertNotIn('lto =', baseline)

        parser = argparse.ArgumentParser()
        live_build.variant_arguments(parser)
        args = parser.parse_args([
            '--lto', 'thin', '--codegen-units', '2', '--opt-level', 's',
        ])
        resolved = live_build.resolve_cli_variant(args, env={})
        self.assertEqual(resolved['profile'], {
            'lto': 'thin', 'codegen-units': 2, 'opt-level': 's',
        })
        self.assertEqual(resolved['label'], 'lto-thin-cgu2-opts')
        named = parser.parse_args(['--variant-label', 'baseline'])
        self.assertEqual(
            live_build.resolve_cli_variant(named, env={})['label'], 'baseline',
        )


if __name__ == '__main__':
    unittest.main()
