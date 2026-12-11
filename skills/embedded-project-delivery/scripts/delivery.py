#!/usr/bin/env python3
"""Inspect EDA identity and seal/verify a prepared delivery using only stdlib."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import tempfile
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile


SUMS = 'SHA256SUMS.txt'
BSFORGE_STAGE_DIRS = ('开题资料', '项目资料', '答辩资料')
SOURCE_NAME = re.compile(r'(?:源码|源代码|单片机固件|单片机代码)(?:$|[ ._(-]|包$|工程$)|'
                         r'(?:^|[ ._-])(?:code|src|sources?|source[ _-]?code|firmware)(?:$|[ ._-])', re.I)
PROJECT_MARKERS = {'pubspec.yaml', 'platformio.ini', 'package.json', 'pyproject.toml',
                   'cargo.toml', 'go.mod', 'cmakelists.txt', 'main.c', 'main.cpp', 'main.dart'}
AI_TOOL_ENTRIES = frozenset("""
    .agent .agents .claude .claude.json .claude-plugin .claudeignore .codex .codex-plugin .cursor .cursor-plugin
    .cursorrules .cursorignore .cursorindexingignore .windsurf .windsurfrules .windsurfignore
    .clinerules .clineignore .roo .roorules .rooignore .roomodes .kilocode .kilocoderules
    .aiderignore .copilot .copilotignore .gemini .antigravity .kiro .qoder .qoder-cn .codebuddy .workbuddy
    .zcode .zcodeignore .dsh .kimi-code .continue .devin .opencode opencode.json opencode.jsonc .mcp.json
""".split())
COPILOT_DIRS = {'agents', 'chatmodes', 'instructions', 'prompts', 'skills', 'hooks'}
AI_DEV_EXPORT = re.compile(
    r'^(?:codex|claude(?:[-_ ]code)?|copilot|cursor|cline|aider|zcode)[. _-]+'
    r'(?:sessions?|transcript|chat[-_ ](?:export|history)|instructions)(?:[. _-].*)?'
    r'\.(?:jsonl?|txt|log|ya?ml)$', re.I)


def fail(message):
    raise ValueError(message)


def stream_hash(stream):
    result = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b''):
        result.update(block)
    return result.hexdigest()


def file_hash(path):
    with path.open('rb') as stream:
        return stream_hash(stream)


def atomic_text(path, value):
    descriptor, name = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(value)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def safe_relative(value):
    rel = PurePosixPath(value)
    if (not value or not rel.parts or rel.is_absolute() or '\\' in value or '\n' in value
            or '\r' in value or '\x00' in value or '..' in rel.parts
            or rel.as_posix() != value or ':' in rel.parts[0]):
        fail('Unsupported relative path: ' + repr(value))
    return rel


def check_bsforge_layout(root):
    if root.is_symlink() or not root.is_dir():
        fail('Delivery must be an existing real directory')
    entries = list(root.iterdir())
    folders = {entry.name for entry in entries if not entry.is_symlink() and entry.is_dir()}
    problems = []
    missing = [stage for stage in BSFORGE_STAGE_DIRS if stage not in folders]
    if missing:
        problems.append('missing stage directories: ' + ', '.join(missing))
    extra = sorted(folders.difference(BSFORGE_STAGE_DIRS))
    if extra:
        problems.append('unexpected top-level directories: ' + ', '.join(extra))
    if any(entry.name == '.bsforge-sync.json' for entry in entries):
        problems.append('exclude the desktop sync manifest .bsforge-sync.json')
    if problems:
        fail('BSForge layout: ' + ' / '.join(problems))


def inventory(root):
    if root.is_symlink() or not root.is_dir():
        fail('Delivery must be an existing real directory')
    files = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            fail('Resolve symlinks before delivery: ' + str(path))
        if not path.is_file():
            continue
        name = path.relative_to(root).as_posix()
        safe_relative(name)
        if name != SUMS:
            files[name] = file_hash(path)
    return files


def read_sums(root):
    path = root / SUMS
    if path.is_symlink():
        fail('Checksum file cannot be a symlink')
    result = {}
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  (.+)', line)
        if not match:
            fail('Malformed checksum record')
        value, name = match.groups()
        safe_relative(name)
        if name == SUMS or name in result:
            fail('Self-referencing or duplicate checksum: ' + name)
        result[name] = value
    return result


def verify_folder(root):
    expected = read_sums(root)
    actual = inventory(root)
    if expected != actual:
        changed = sorted(set(expected) ^ set(actual))
        changed += sorted(k for k in expected.keys() & actual.keys()
                          if expected[k] != actual[k])
        fail('Directory differs from checksums: ' + ', '.join(changed[:10]))
    return expected


def check_zip_names(archive):
    seen = set()
    for entry in archive.infolist():
        name = entry.filename.rstrip('/') if entry.is_dir() else entry.filename
        safe_relative(name)
        if entry.filename in seen:
            fail('Duplicate ZIP entry: ' + entry.filename)
        if stat.S_ISLNK(entry.external_attr >> 16):
            fail('ZIP contains symlink: ' + entry.filename)
        seen.add(entry.filename)
    bad = archive.testzip()
    if bad:
        fail('ZIP CRC failed: ' + bad)


def verify_archive(root, archive_path, expected):
    prefix = root.name + '/'
    with ZipFile(archive_path) as archive:
        check_zip_names(archive)
        actual = {entry.filename for entry in archive.infolist() if not entry.is_dir()}
        hashes = dict(expected)
        hashes[SUMS] = file_hash(root / SUMS)
        wanted = {prefix + name for name in hashes}
        if actual != wanted:
            fail('ZIP file inventory differs from directory')
        for name, value in hashes.items():
            with archive.open(prefix + name) as stream:
                if stream_hash(stream) != value:
                    fail('ZIP content differs: ' + name)
        expected_dirs = {prefix}
        expected_dirs.update(prefix + p.relative_to(root).as_posix() + '/'
                             for p in root.rglob('*') if p.is_dir())
        actual_dirs = {entry.filename for entry in archive.infolist() if entry.is_dir()}
        if actual_dirs | {prefix} != expected_dirs:
            fail('ZIP directory inventory differs, including empty directories')


def check_source_entry(path, label, is_dir):
    parts = tuple(part.casefold() for part in path.parts)
    if not is_dir and parts[-1].endswith(('.md', '.markdown')):
        fail('Source Markdown remains: ' + label)
    if not is_dir and AI_DEV_EXPORT.fullmatch(parts[-1]):
        fail('AI coding material remains: ' + label)
    for part in parts:
        if part in AI_TOOL_ENTRIES or part.startswith('.aider.'):
            fail('AI coding material remains: ' + label)
        if part in {'.git', '.hg', '.svn'}:
            fail('Version control history remains in source: ' + label)
    for parent, child in zip(parts, parts[1:]):
        if (parent == '.github' and child in COPILOT_DIRS) or (parent == '.vscode' and child == 'mcp.json'):
            fail('AI coding material remains: ' + label)


def check_source_zip(source, label):
    try:
        with ZipFile(source) as archive:
            check_zip_names(archive)
            for entry in archive.infolist():
                path = PurePosixPath(entry.filename)
                member = label + '!/' + entry.filename
                check_source_entry(path, member, entry.is_dir())
                if not entry.is_dir() and path.suffix.casefold() == '.zip':
                    with archive.open(entry) as stream, tempfile.TemporaryFile() as nested:
                        shutil.copyfileobj(stream, nested)
                        nested.seek(0)
                        check_source_zip(nested, member)
    except (BadZipFile, RuntimeError) as error:
        fail(f'Cannot inspect source ZIP {label}: {error}')


def has_project_marker(names):
    return any(name.casefold() in PROJECT_MARKERS or name.casefold().endswith(('.uvproj', '.uvprojx'))
               for name in names)


def is_source_zip(path):
    if SOURCE_NAME.search(path.stem):
        return True
    try:
        with ZipFile(path) as archive:
            return has_project_marker(PurePosixPath(entry.filename).name
                                      for entry in archive.infolist() if not entry.is_dir())
    except BadZipFile:
        # The caller explicitly declares custom source archives that lack identifiable project files.
        return False


def discover_sources(root):
    for current, directories, files in os.walk(root):
        folder = Path(current)
        delivery_root = folder == root and any(d in directories for d in (*BSFORGE_STAGE_DIRS, '03单片机代码', '04上位机安装包'))
        if not delivery_root and (has_project_marker(files) or SOURCE_NAME.search(folder.name)):
            if folder != root and folder.name.casefold() == 'mdk-arm' and any(
                    name.casefold().endswith(('.uvproj', '.uvprojx')) for name in files):
                folder = folder.parent
            yield folder.relative_to(root).as_posix()
            directories.clear()
            continue
        for name in files:
            path = folder / name
            if path.suffix.casefold() == '.zip' and is_source_zip(path):
                yield path.relative_to(root).as_posix()


def check_sources(root, names=(), no_markdown=False):
    if root.is_symlink() or not root.is_dir():
        fail('Delivery must be an existing real directory')
    selected = set(discover_sources(root))
    for name in names:
        if name != '.':
            safe_relative(name)
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            fail('Source must be inside the delivery directory: ' + name)
        if not (path.is_dir() or (path.is_file() and path.suffix.casefold() == '.zip')):
            fail('--source must identify a directory or ZIP: ' + name)
        selected.add(name)
    if no_markdown and not selected:
        fail('--no-source-markdown requires a source directory or ZIP')

    checked = []
    for name in sorted(selected, key=lambda n: (len(PurePosixPath(n).parts), n)):
        if any(PurePosixPath(parent) in PurePosixPath(name).parents for parent in checked):
            continue
        source = root / name
        if name != '.':
            check_source_entry(PurePosixPath(name), name, source.is_dir())
        if source.is_dir():
            for item in source.rglob('*'):
                relative = item.relative_to(root)
                check_source_entry(relative, relative.as_posix(), item.is_dir())
                if item.is_file() and item.suffix.casefold() == '.zip':
                    check_source_zip(item, relative.as_posix())
        else:
            check_source_zip(source, name)
        checked.append(name)
    return checked


def inspect(path):
    if not path.is_file():
        fail('Inspect expects a file: ' + str(path))
    info = {'path': str(path), 'bytes': path.stat().st_size, 'sha256': file_hash(path)}
    if path.suffix.lower() == '.eprj2':
        with path.open('rb') as stream:
            header = stream.read(16)
        if header != b'SQLite format 3\x00':
            fail('Not a SQLite eprj2 project: ' + str(path))
        connection = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
        try:
            integrity = connection.execute('pragma integrity_check').fetchall()
            if integrity != [('ok',)]:
                fail('SQLite integrity check failed')
            connection.execute('pragma query_only=on')
            columns = {row[1] for row in connection.execute('pragma table_info(projects)')}
            fields = [name for name in ('name', 'updated_at', 'created_at') if name in columns]
            if 'name' not in fields:
                fail('Missing EDA project identity')
            rows = connection.execute('select ' + ','.join(fields) + ' from projects limit 20').fetchall()
            info.update({'format': 'eprj2', 'integrity': 'ok',
                         'projects': [dict(zip(fields, row)) for row in rows]})
        finally:
            connection.close()
    elif path.suffix.lower() in ('.epro2', '.zip'):
        with ZipFile(path) as archive:
            check_zip_names(archive)
            info.update({'format': 'zip', 'crc': 'passed', 'entries': len(archive.infolist())})
            if 'project2.json' in archive.namelist():
                metadata = json.loads(archive.read('project2.json').decode('utf-8-sig'))
                info.update({'format': 'epro2', 'project_title': metadata.get('title')})
    return info


def seal(root, archive_path, replace, sources=()):
    root = root.absolute()
    archive_path = archive_path.absolute()
    if archive_path.resolve().is_relative_to(root.resolve()):
        fail('Place the ZIP outside the delivery directory')
    sidecar = archive_path.with_suffix(archive_path.suffix + '.sha256')
    if not replace and (archive_path.exists() or sidecar.exists()):
        fail('Archive or sidecar exists; use --replace-archive for an authorized update')
    if archive_path.is_symlink() or sidecar.is_symlink() or (root / SUMS).is_symlink():
        fail('Output paths cannot be symlinks')
    files = inventory(root)
    checked = check_sources(root, sources)
    atomic_text(root / SUMS, ''.join(value + '  ' + name + '\n' for name, value in files.items()))
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix='.' + archive_path.name + '-', dir=archive_path.parent)
    os.close(descriptor)
    temp = Path(name)
    try:
        with ZipFile(temp, 'w', ZIP_DEFLATED, compresslevel=6) as archive:
            archive.write(root, root.name + '/')
            for path in sorted(root.rglob('*')):
                if path.is_symlink():
                    fail('Symlink appeared during packaging: ' + str(path))
                archive.write(path, root.name + '/' + path.relative_to(root).as_posix())
        verify_archive(root, temp, files)
        verify_folder(root)
        value = file_hash(temp)
        os.replace(temp, archive_path)
        atomic_text(sidecar, value + '  ' + archive_path.name + '\n')
    finally:
        temp.unlink(missing_ok=True)
    return {'directory': str(root), 'archive': str(archive_path), 'files': len(files) + 1,
            'archive_bytes': archive_path.stat().st_size, 'sha256': value,
            'verification': 'directory and archive match', 'sources_checked': checked}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    item = commands.add_parser('inspect', help='Report hashes and supported EDA identity')
    item.add_argument('paths', nargs='+', type=Path)
    package = argparse.ArgumentParser(add_help=False)
    package.add_argument('directory', type=Path)
    package.add_argument('--source', action='append', default=[],
                         help='Additional source directory or ZIP, relative to the delivery root (use . for a source-only package)')
    package.add_argument('--bsforge-layout', action='store_true',
                         help='Check the three BSForge stage directories and exclude desktop sync metadata')
    seal_parser = commands.add_parser('seal', parents=[package], help='Write checksums, build ZIP and verify it')
    seal_parser.add_argument('--archive', type=Path, required=True)
    seal_parser.add_argument('--replace-archive', action='store_true')
    verify_parser = commands.add_parser('verify', parents=[package], help='Verify checksums, optional ZIP and source policy')
    verify_parser.add_argument('--archive', type=Path)
    verify_parser.add_argument('--no-source-markdown', action='store_true',
                               help='Legacy option; marked and discovered sources are always checked')
    args = parser.parse_args()
    try:
        if getattr(args, 'bsforge_layout', False):
            check_bsforge_layout(args.directory)
        if args.command == 'inspect':
            result = [inspect(path) for path in args.paths]
        elif args.command == 'seal':
            result = seal(args.directory, args.archive, args.replace_archive, args.source)
        else:
            expected = verify_folder(args.directory)
            if args.archive:
                verify_archive(args.directory, args.archive, expected)
                sidecar = args.archive.with_suffix(args.archive.suffix + '.sha256')
                if sidecar.exists():
                    wanted = file_hash(args.archive) + '  ' + args.archive.name
                    if sidecar.read_text(encoding='utf-8-sig').strip() != wanted:
                        fail('ZIP sidecar checksum differs')
            checked = check_sources(args.directory, args.source, args.no_source_markdown)
            result = {'verification': 'passed', 'files': len(expected) + 1,
                      'archive_checked': bool(args.archive), 'sources_checked': checked,
                      'source_markdown_forbidden': True}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError, sqlite3.Error, KeyError, BadZipFile) as error:
        parser.exit(1, 'Delivery check failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
