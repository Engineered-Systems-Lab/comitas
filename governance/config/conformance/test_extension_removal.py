"""The core never depends on an extension: remove every extension, and each one alone, from a scratch copy and check the copy.

The copy is the tracked tree in a temporary directory (a file that is new and not yet added to Git is not in it). In it the
removal script of `governance/extensions/` deletes the extensions and the extension layer, with their rows, golden entries,
policy commands, profile entries and links; then no file other than a document may still name an extension; then the copy
becomes a Git repository with removal committed over the checkout's HEAD (the identity comes from the environment, no Git
configuration is read or written; the checkout's objects are an alternate, so a commit that a record cites resolves) and the
continuity checker passes on it: links, reachability, rows, golden pins and devlog settings.

This is the quick part, which every change under `governance/` runs. The core's own test areas in such a copy are the slow
part, `test_extension_removal_areas.py`: `continuity-regressions` leaves it out with `--exclude`, and its own check runs it
when the removal can be affected; the full suite always runs it. The test skips when there is no usable Git checkout or no
extension layer to remove."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from governance.tools.continuity import artifact_classification as ac
from .extension_removal import (LAYER, REPO, SCRIPT, RemovalCase, forget_read_only, indexed, make_repository, run)

CONTINUITY = 'governance/tools/validate_continuity.py'


class RemovalTest(RemovalCase):
    def names_in_files(self, markers):
        """Tracked files of the copy, other than documents, that still carry a marker of a removed extension."""
        found = []
        for path in sorted(self.root.rglob('*')):
            relative = path.relative_to(self.root).as_posix()
            if not path.is_file() or relative.startswith('.git/') or relative.endswith('.md'):
                continue
            try:
                text = path.read_text(encoding='utf-8')
            except (UnicodeDecodeError, OSError):
                continue
            hits = sorted({marker for marker in markers if marker in text})
            if hits:
                found.append(relative + ': ' + ', '.join(hits))
        return found

    def test_removing_every_extension_and_the_layer_leaves_a_consistent_core(self):
        markers = [marker for manifest in self.manifests for marker in manifest['markers']]
        run([sys.executable, '-B', SCRIPT, '--all'], self.root)
        self.assertFalse((self.root / LAYER).exists())
        self.assertFalse((self.root / 'governance/tests/extensions').exists())
        self.assertEqual(self.names_in_files(markers), [], 'files of the core name an extension')
        self.repository()
        run([sys.executable, '-B', CONTINUITY], self.root)

    def test_removing_each_extension_keeps_the_layer_and_the_core_consistent(self):
        source = self.root
        self.addCleanup(setattr, self, 'root', source)
        for manifest in self.manifests:
            with self.subTest(extension=manifest['name']):
                self.root = self.copy_for(manifest)
                run([sys.executable, '-B', SCRIPT, manifest['name']], self.root)
                self.assertFalse((self.root / manifest['folder']).exists())
                self.assertFalse((self.root / manifest['tests']).exists())
                self.assertTrue((self.root / LAYER / 'README.md').is_file())
                pins = json.loads((self.root / 'governance/config/artifact-classification-golden.json').read_text(encoding='utf-8'))['paths']
                for path in manifest['project_files']:
                    self.assertFalse((self.root / path).exists())
                    self.assertNotIn(path, pins)
                self.repository()
                run([sys.executable, '-B', CONTINUITY], self.root)
            self.root = source


class ScratchRepositoryTest(unittest.TestCase):
    """The scratch copy keeps every commit of the checkout resolvable (generic fixtures, no project names)."""

    def test_extension_removal_is_committed_while_candidate_runtime_stays_staged(self):
        from unittest.mock import patch
        from governance.tests.lifecycle.checkpoint_fixtures import build_runtime_repository
        from governance.tools.continuity import validate_continuity as continuity
        from governance.tools.continuity.show_classification import head_table
        parent = Path(tempfile.mkdtemp(prefix='scratch-removal-runtime-'))
        self.addCleanup(shutil.rmtree, parent, onexc=forget_read_only)
        source = parent / 'source'
        with patch.dict(os.environ, {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}, clear=True):
            checkpoint = build_runtime_repository(source)
        folder = source / LAYER / 'demo'
        folder.mkdir(parents=True)
        shutil.copyfile(REPO / SCRIPT, source / SCRIPT)
        manifest = {'version': 1, 'name': 'demo', 'folder': LAYER + '/demo',
                    'tests': 'governance/tests/extensions/demo', 'policy_commands': [],
                    'invariants': ['demo-inv'], 'subclasses': [], 'project_files': [],
                    'markers': ['demo-inv'], 'prose': []}
        (folder / 'extension.json').write_text(json.dumps(manifest), encoding='utf-8')
        table = source / ac.TABLE
        lines = table.read_text(encoding='utf-8').splitlines()
        row = '| `governance/extensions/demo/` | tooling | test | - | - | demo-inv | - | - | - |'
        rows = sorted([line for line in lines if line.startswith('| `')] + [row])
        table.write_text('\n'.join([line for line in lines if not line.startswith('| `')] + rows) + '\n', encoding='utf-8')
        profiles = json.loads((source / ac.PROFILES).read_text(encoding='utf-8'))
        profiles['impact']['invariants']['demo-inv'] = {'groups': []}
        (source / ac.PROFILES).write_text(json.dumps(profiles), encoding='utf-8')
        (source / 'governance/config/artifact-classification-golden.json').write_text(
            '{"version": 1, "paths": {}}\n', encoding='utf-8')
        run(['git', 'add', '-A'], source)
        run(['git', 'commit', '-qm', 'Install fixture extension'], source)
        for option in ('demo', '--all'):
            with self.subTest(removal=option):
                copy = parent / ('layer' if option == '--all' else 'extension')
                shutil.copytree(source, copy, ignore=shutil.ignore_patterns('.git'))
                (copy / 'src/app.txt').write_text('candidate runtime\n', encoding='utf-8')
                run([sys.executable, '-B', SCRIPT, option], copy)
                make_repository(source, copy, indexed(source))
                self.assertIsNotNone(head_table(copy, ac.load_profiles(copy)))
                self.assertNotIn('demo-inv', run(['git', 'show', 'HEAD:' + ac.TABLE], copy)[1])
                self.assertNotIn('demo-inv', run(['git', 'show', 'HEAD:' + ac.PROFILES], copy)[1])
                self.assertEqual(run(['git', 'diff', '--cached', '--name-only', 'HEAD'], copy)[1].strip(), 'src/app.txt')
                self.assertEqual(run(['git', 'show', ':src/app.txt'], copy)[1], 'candidate runtime\n')
                self.assertEqual(continuity.verify_repository(copy)[1]['implementation_checkpoint'], checkpoint)

    def test_runtime_candidate_is_validated_without_inventing_committed_runtime_history(self):
        from unittest.mock import patch
        from governance.tests.lifecycle.checkpoint_fixtures import build_runtime_repository
        from governance.tools.continuity import validate_continuity as continuity
        parent = Path(tempfile.mkdtemp(prefix='scratch-runtime-'))
        self.addCleanup(shutil.rmtree, parent, onexc=forget_read_only)
        source, copy = parent / 'source', parent / 'copy'
        with patch.dict(os.environ, {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}, clear=True):
            checkpoint = build_runtime_repository(source)
        shutil.copytree(source, copy, ignore=shutil.ignore_patterns('.git'))
        (copy / 'src/app.txt').write_text('candidate runtime\n', encoding='utf-8')
        make_repository(source, copy, indexed(source))
        self.assertEqual(continuity.verify_repository(copy)[1]['implementation_checkpoint'], checkpoint)
        self.assertEqual(run(['git', 'show', ':src/app.txt'], copy)[1], 'candidate runtime\n')
        # This is the old test's precise failure: its extra commit invents runtime history past Progress.
        run(['git', 'commit', '-qm', 'Old scratch candidate'], copy)
        with self.assertRaisesRegex(ValueError, 'Stale implementation checkpoint'):
            continuity.verify_repository(copy)

    def test_a_commit_cited_by_a_record_resolves_in_the_copy_and_precedes_its_head(self):
        parent = Path(tempfile.mkdtemp(prefix='scratch-repository-'))
        self.addCleanup(shutil.rmtree, parent, onexc=forget_read_only)
        source, copy = parent / 'source', parent / 'copy'
        source.mkdir()
        run(['git', 'init', '-q', '-b', 'main'], source)
        (source / 'tool.sh').write_text('#!/bin/sh\n')
        run(['git', 'add', '-A'], source)
        run(['git', 'update-index', '--chmod=+x', 'tool.sh'], source)
        run(['git', 'commit', '-q', '-m', 'Cited'], source)
        cited = run(['git', 'rev-parse', 'HEAD'], source)[1].strip()
        entries = indexed(source)
        (copy / 'record').mkdir(parents=True)
        (copy / 'record/entry.md').write_text('Repository checkpoint: `' + cited + '`\n')
        shutil.copyfile(source / 'tool.sh', copy / 'tool.sh')
        make_repository(source, copy, entries + [('100644', 'record/entry.md')])
        run(['git', 'cat-file', '-e', cited + '^{commit}'], copy)
        run(['git', 'merge-base', '--is-ancestor', cited, 'HEAD'], copy)
        self.assertEqual(run(['git', 'rev-list', '--count', 'HEAD'], copy)[1].strip(), '2')
        self.assertIn('100755', run(['git', 'ls-files', '-s', 'tool.sh'], copy)[1])
        self.assertEqual(run(['git', 'status', '--porcelain'], copy)[1], '')

    def test_a_source_without_a_commit_gives_a_repository_with_the_copy_alone(self):
        parent = Path(tempfile.mkdtemp(prefix='scratch-repository-'))
        self.addCleanup(shutil.rmtree, parent, onexc=forget_read_only)
        source, copy = parent / 'source', parent / 'copy'
        source.mkdir()
        copy.mkdir()
        run(['git', 'init', '-q', '-b', 'main'], source)
        (copy / 'a.txt').write_text('a\n')
        make_repository(source, copy, [('100644', 'a.txt')])
        self.assertEqual(run(['git', 'rev-list', '--count', 'HEAD'], copy)[1].strip(), '1')


if __name__ == '__main__':
    unittest.main()
