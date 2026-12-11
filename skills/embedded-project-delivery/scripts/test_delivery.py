"""Run with: python3 -m unittest discover -s scripts -p 'test_*.py'."""
from pathlib import Path
from io import BytesIO
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

import delivery


class DeliveryChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='delivery-skill-test-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / '智慧教室 交付'
        (self.root / '03单片机代码').mkdir(parents=True)
        (self.root / '05实物组装视频').mkdir()
        (self.root / '03单片机代码/main.c').write_text('int main(void) { return 0; }\n')
        (self.root / '03单片机代码/SHA256SUMS.txt').write_text('nested project manifest\n')
        self.archive = self.base / '交付.zip'

    def seal(self, replace=False):
        delivery.seal(self.root, self.archive, replace)

    def test_roundtrip_and_nested_manifest_covered(self):
        self.seal()
        expected = delivery.verify_folder(self.root)
        self.assertIn('03单片机代码/SHA256SUMS.txt', expected)
        delivery.verify_archive(self.root, self.archive, expected)
        with ZipFile(self.archive) as archive:
            self.assertIn(self.root.name + '/05实物组装视频/', archive.namelist())
        (self.root / '03单片机代码/SHA256SUMS.txt').write_text('changed\n')
        with self.assertRaisesRegex(ValueError, 'differs'):
            delivery.verify_folder(self.root)

    def test_added_file_detected(self):
        self.seal()
        (self.root / 'new.txt').write_text('new user file')
        with self.assertRaisesRegex(ValueError, 'new.txt'):
            delivery.verify_folder(self.root)

    def test_valid_crc_does_not_hide_stale_zip_content(self):
        self.seal()
        expected = delivery.verify_folder(self.root)
        changed = self.base / 'stale.zip'
        with ZipFile(self.archive) as original, ZipFile(changed, 'w') as archive:
            for entry in original.infolist():
                data = original.read(entry)
                if entry.filename.endswith('/main.c'):
                    data = b'old source version'
                archive.writestr(entry, data)
        with self.assertRaisesRegex(ValueError, 'ZIP content differs'):
            delivery.verify_archive(self.root, changed, expected)

    def test_source_zip_markdown_checked_internally(self):
        source = self.root / 'App-source.zip'
        with ZipFile(source, 'w') as archive:
            archive.writestr('App/AGENTS.md', 'instructions')
            archive.writestr('App/LICENSE.txt', 'license notice')
        with self.assertRaisesRegex(ValueError, 'Markdown remains'):
            delivery.check_sources(self.root, ['App-source.zip'], True)
        with ZipFile(source, 'w') as archive:
            archive.writestr('App/LICENSE.txt', 'license notice')
        delivery.check_sources(self.root, ['03单片机代码', 'App-source.zip'], True)
        self.assertIn('App-source.zip', delivery.check_sources(self.root, [], True))

    def test_existing_archive_preserved_until_explicit_replacement(self):
        self.seal()
        old_zip = self.archive.read_bytes()
        old_sums = (self.root / delivery.SUMS).read_bytes()
        (self.root / '03单片机代码/main.c').write_text('int main(void) { return 1; }\n')
        with self.assertRaisesRegex(ValueError, 'exists'):
            self.seal()
        self.assertEqual(self.archive.read_bytes(), old_zip)
        self.assertEqual((self.root / delivery.SUMS).read_bytes(), old_sums)
        self.seal(replace=True)
        delivery.verify_archive(self.root, self.archive, delivery.verify_folder(self.root))

    def test_no_recursive_output_or_zip_traversal(self):
        with self.assertRaisesRegex(ValueError, 'outside'):
            delivery.seal(self.root, self.root / 'recursive.zip', False)
        bad = self.base / 'bad.zip'
        with ZipFile(bad, 'w') as archive:
            archive.writestr('../escape.txt', 'invalid')
        with ZipFile(bad) as archive:
            with self.assertRaisesRegex(ValueError, 'Unsupported relative path'):
                delivery.check_zip_names(archive)

    def test_sqlite_project_identity_and_read_only_inspection(self):
        project = self.base / 'old-filename.eprj2'
        with sqlite3.connect(project) as connection:
            connection.execute('create table projects(name text, updated_at text)')
            connection.execute('insert into projects values (?, ?)', ('新版工程', '2026-11-06 23:15:08'))
        before = project.read_bytes()
        info = delivery.inspect(project)
        self.assertEqual(info['projects'][0]['name'], '新版工程')
        self.assertEqual(info['projects'][0]['updated_at'], '2026-11-06 23:15:08')
        self.assertEqual(project.read_bytes(), before)

    def test_export_project_title_is_not_filename(self):
        project = self.base / 'unrelated-folder-name.epro2'
        with ZipFile(project, 'w') as archive:
            archive.writestr('project2.json', json.dumps({'title': '智慧教室'}))
            archive.writestr('design.epru', 'design content')
        self.assertEqual(delivery.inspect(project)['project_title'], '智慧教室')


class BsforgeLayoutChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='bsforge-delivery-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / '智慧教室_交付_v1.0'
        for stage in ('开题资料', '项目资料', '答辩资料'):
            (self.root / stage).mkdir(parents=True)
        (self.root / '00交付说明.txt').write_text('本次仅交付固件，答辩资料待补。', encoding='utf-8')
        self.source = '项目资料/单片机固件'
        (self.root / self.source).mkdir()
        (self.root / self.source / 'main.c').write_text('int main(void) { return 0; }\n')
        self.archive = self.root.parent / (self.root.name + '.zip')

    def run_cli(self, command, *options):
        return subprocess.run(
            [sys.executable, delivery.__file__, command, str(self.root),
             '--archive', str(self.archive), *options],
            capture_output=True, text=True,
        )

    def test_partial_delivery_keeps_empty_stages_and_checks_source_at_its_new_path(self):
        sealed = self.run_cli('seal', '--bsforge-layout')
        self.assertEqual(sealed.returncode, 0, sealed.stderr)
        verified = self.run_cli('verify', '--bsforge-layout', '--source', self.source)
        self.assertEqual(verified.returncode, 0, verified.stderr)
        with ZipFile(self.archive) as archive:
            self.assertIn(self.root.name + '/答辩资料/', archive.namelist())
            self.assertEqual(archive.read(self.root.name + '/' + self.source + '/main.c'),
                             (self.root / self.source / 'main.c').read_bytes())

    def test_strict_verify_flags_old_top_level_even_if_archive_matches(self):
        (self.root / self.source).rename(self.root / '03单片机代码')
        sealed = self.run_cli('seal')
        self.assertEqual(sealed.returncode, 0, sealed.stderr)
        verified = self.run_cli('verify', '--bsforge-layout')
        self.assertNotEqual(verified.returncode, 0)
        self.assertIn('03单片机代码', verified.stderr)

    def test_strict_seal_reports_missing_stage_and_private_manifest_before_writing(self):
        (self.root / '答辩资料').rmdir()
        (self.root / '.bsforge-sync.json').write_text('{}')
        rejected = self.run_cli('seal', '--bsforge-layout')
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn('答辩资料', rejected.stderr)
        self.assertIn('.bsforge-sync.json', rejected.stderr)
        self.assertFalse((self.root / delivery.SUMS).exists())
        self.assertFalse(self.archive.exists())

    def test_seal_rejects_source_markdown_before_replacing_previous_delivery(self):
        self.assertEqual(self.run_cli('seal').returncode, 0)
        outputs = [self.archive, Path(str(self.archive) + '.sha256'), self.root / delivery.SUMS]
        before = [p.read_bytes() for p in outputs]
        readme = self.root / self.source / 'ReadMe.MD'
        readme.write_text('development notes')
        rejected = self.run_cli('seal', '--replace-archive')
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn('ReadMe.MD', rejected.stderr)
        self.assertEqual(before, [p.read_bytes() for p in outputs])
        self.assertTrue(readme.is_file())

    def test_verify_rejects_old_checksummed_sources_containing_ai_files(self):
        for artifact in ('.cursor/rules/build.mdc', '.github/prompts/draft.txt', 'codex-session-12.jsonl',
                         '.aider.input.history', '.vscode/mcp.json', '.zcode/settings.json'):
            with self.subTest(artifact=artifact), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                path = root / '03单片机代码' / artifact
                path.parent.mkdir(parents=True)
                path.write_text('local development material')
                (root / delivery.SUMS).write_text(f'{delivery.file_hash(path)}  {path.relative_to(root)}\n')
                result = subprocess.run([sys.executable, delivery.__file__, 'verify', str(root)],
                                        capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('AI coding material', result.stderr)
                self.assertIn(artifact.split('/')[0], result.stderr)

    def test_zip_in_source_directory_checks_nested_zip_and_reports_member(self):
        inner = BytesIO()
        with ZipFile(inner, 'w') as archive:
            archive.writestr('helper/.claude/settings.json', '{}')
        with ZipFile(self.root / self.source / 'drivers.zip', 'w') as archive:
            archive.writestr('vendor/pack.ZIP', inner.getvalue())
        result = self.run_cli('seal')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('drivers.zip!/vendor/pack.ZIP!/helper/.claude/settings.json', result.stderr)

    def test_named_and_unnamed_source_archives(self):
        for filename, marker, options in [('App源码.zip', None, []), ('release.zip', 'lib/main.dart', []),
                                          ('r1.zip', None, ['--source', 'r1.zip'])]:
            with self.subTest(filename=filename):
                path = self.root / filename
                with ZipFile(path, 'w') as archive:
                    if marker:
                        archive.writestr(marker, 'void main() {}')
                    archive.writestr('docs/notes.mD', 'development notes')
                result = self.run_cli('seal', *options)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(filename + '!/docs/notes.mD', result.stderr)
                path.unlink()

    def test_source_only_package_supports_dot_and_reports_empty_rule_directory(self):
        (self.root / '.codex').mkdir()
        result = self.run_cli('seal', '--source', '.')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('.codex', result.stderr)

    def test_clean_source_preserves_product_files_licenses_external_notes_and_apk(self):
        for relative in ['LICENSE.txt', 'assets/prompt.json', 'ai_sensor.c', '.github/workflows/build.yml']:
            path = self.root / self.source / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('product or build input')
        (self.root / '答辩资料/提纲.md').write_text('答辩提纲', encoding='utf-8')
        apk = BytesIO()
        with ZipFile(apk, 'w') as binary:
            binary.writestr('assets/about.md', 'signed application resource')
        installer = self.root / '项目资料/控制端_安装包.zip'
        with ZipFile(installer, 'w') as package:
            package.writestr('控制端.apk', apk.getvalue())
        original = installer.read_bytes()
        result = self.run_cli('seal')
        self.assertEqual(result.returncode, 0, result.stderr)
        verified = self.run_cli('verify')
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertEqual(json.loads(verified.stdout)['sources_checked'], [self.source])
        with ZipFile(self.archive) as archive:
            self.assertEqual(archive.read(self.root.name + '/项目资料/控制端_安装包.zip'), original)
            self.assertIn(self.root.name + '/答辩资料/提纲.md', archive.namelist())


if __name__ == '__main__':
    unittest.main()
