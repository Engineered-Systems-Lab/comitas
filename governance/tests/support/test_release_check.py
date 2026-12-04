"""Release readiness (governance/tools/release_check.py): the binding, the delta rule, the evidence and the manifests.

No test runs the real readiness, which takes about forty minutes: the base step is exercised by the release itself. These
tests pin what decides: which deltas carry the base evidence, which release commit is bound to a delta, which interpreter
may continue, which changelog entries stop the base step, and which readiness commands the extension manifests declare.
One test runs a record-only delta end to end on a clone of this repository, with its one continuity check."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import repo_paths as rp
import runtime_guard
from governance.tools.support import release_check as r

CHANGELOG = '''# Changelog

Entries collect under `## Unreleased`. A release that needs action gets a Migration note.

## Unreleased

**New thing.** Text. No adopter action beyond replacing `governance/`.

**Moved file.** Text. Migration. Rename the file.

## 0.10.2 (2026-11-28)

**A fix.** Text. Migration. Do this first.

## 0.10.1 (2026-11-23)

**Older.** Text. Migration. Long done.
'''


def git(cwd, *args):
    return subprocess.run(['git', '-C', str(cwd), *args], check=True, capture_output=True,
                          env=r.environment(identity=True)).stdout.decode('utf-8').strip()


class DecisionTest(unittest.TestCase):
    def test_migration_notes_are_those_newer_than_the_prior_release(self):
        notes = r.migration_notes(CHANGELOG, 'v0.10.1')
        self.assertEqual(notes, [('Unreleased', 'Moved file.'), ('0.10.2 (2026-11-28)', 'A fix.')])
        self.assertEqual(r.migration_notes(CHANGELOG, 'v0.10.2'), [('Unreleased', 'Moved file.')])
        self.assertEqual(r.migration_notes(CHANGELOG.replace(' Migration. Rename the file.', ''), 'v0.10.2'), [])

    def test_a_delta_carries_only_record_and_governance_paths(self):
        self.assertTrue(r.carries({'governance/VERSION': 'governance', 'governance/RATIONALE.md': 'record'}))
        self.assertTrue(r.carries({}))
        for klass in ('tooling', 'runtime'):
            with self.subTest(klass=klass):
                self.assertFalse(r.carries({'governance/VERSION': 'governance', 'x': klass}))

    def test_the_release_commit_binds_only_a_passed_delta_with_its_parent_tree_and_message(self):
        data = {'deltas': [{'number': 1, 'verdict': 'PASS', 'parent': 'p', 'tree': 't', 'message_sha256': 'm'},
                           {'number': 2, 'verdict': 'FAIL', 'parent': 'p', 'tree': 'u', 'message_sha256': 'm'}]}
        self.assertEqual(r.bound_delta(data, 'p', 't', 'm')['number'], 1)
        for facts in (('q', 't', 'm'), ('p', 'u', 'm'), ('p', 't', 'n')):
            with self.subTest(facts=facts):
                self.assertIsNone(r.bound_delta(data, *facts))

    def test_later_steps_refuse_another_interpreter(self):
        current = runtime_guard.fingerprint()
        r.assert_interpreter({'interpreter': current})
        for pin in (dict(current, sha256='0' * 64), None):
            with self.subTest(pin=pin), self.assertRaises(r.Refused):
                r.assert_interpreter({'interpreter': pin})

    def test_the_evidence_file_must_hold_a_base(self):
        with tempfile.TemporaryDirectory() as work:
            with self.assertRaises(r.Refused):
                r.load(work)
            (Path(work) / r.EVIDENCE).write_text('{"version": 1}', encoding='utf-8')
            with self.assertRaises(r.Refused):
                r.load(work)

    def test_a_result_records_its_command_exit_and_log_digest(self):
        with tempfile.TemporaryDirectory() as work:
            runner = r.Runner(work, 'base')
            with contextlib.redirect_stdout(io.StringIO()):
                ok = runner.run('ok', 'main', ['{python}', '-c', 'print("hello")'], work)
                bad = runner.run('bad', 'main', ['{python}', '-c', 'raise SystemExit(3)'], work)
                expected = runner.run('before', 'copy', ['{python}', '-c', 'raise SystemExit(1)'], work, expect='fail')
                note = runner.run('prior', 'adopter', ['{python}', '-c', 'raise SystemExit(1)'], work, gate=False)
            log = (Path(work) / 'logs' / ok['log']).read_bytes()
            self.assertEqual(ok['log_sha256'], r.sha256(log))
            self.assertIn(b'hello', log)
            self.assertEqual((ok['passed'], bad['passed'], bad['exit'], expected['passed'], note['passed']),
                             (True, False, 3, True, False))
            self.assertEqual(r.verdict([ok, expected, note]), 'PASS')
            self.assertEqual(r.verdict([ok, bad]), 'FAIL')


class ManifestTest(unittest.TestCase):
    def manifest(self, root, name, **extra):
        data = {'version': 1, 'name': name, 'folder': 'governance/extensions/' + name,
                'tests': 'governance/tests/extensions/' + name, 'policy_commands': [], 'invariants': [], 'subclasses': [],
                'project_files': [], 'markers': [name], 'prose': [name], **extra}
        folder = Path(root) / 'governance/extensions' / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'extension.json').write_text(json.dumps(data), encoding='utf-8')

    def test_present_manifests_declare_readiness_commands_and_removal_accepts_the_key(self):
        with tempfile.TemporaryDirectory() as root:
            self.manifest(root, 'one', readiness=[['{python}', 'a.py', '{output}'], ['{python}', 'b.py']])
            self.manifest(root, 'two')
            self.assertEqual(r.readiness_commands(root), [('one', 1, ['{python}', 'a.py', '{output}']),
                                                          ('one', 2, ['{python}', 'b.py'])])
            removal = rp.ROOT / 'governance/extensions/remove_extension.py'
            if removal.is_file():  # the extension layer is optional (G042): its removal script accepts the key
                spec = importlib.util.spec_from_file_location('remove_extension_under_test', removal)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                self.assertEqual(module.load_manifest(Path(root), 'one')['readiness'][1], ['{python}', 'b.py'])
            for bad in ('x', [[]], [['a', 1]], ['a']):
                self.manifest(root, 'one', readiness=bad)
                with self.subTest(bad=bad), self.assertRaises(r.Refused):
                    r.readiness_commands(root)
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(r.readiness_commands(root), [])

    def test_this_repository_declares_well_formed_readiness_commands(self):
        for name, _, argv in r.readiness_commands(rp.ROOT):
            with self.subTest(extension=name):
                self.assertTrue((rp.ROOT / 'governance/extensions' / name).is_dir())
                self.assertEqual(argv[:2], ['{python}', '-B'])
                self.assertTrue((rp.ROOT / argv[2]).is_file(), argv[2])


class DeltaTest(unittest.TestCase):
    """A delta on a clone of this repository's HEAD: a record-only change runs its one check; a tooling change refuses."""

    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix='release-check-'))
        self.addCleanup(shutil.rmtree, self.temp, ignore_errors=True)
        self.repo = self.temp / 'repo'
        subprocess.run(['git', 'clone', '-q', '--no-local', str(rp.ROOT), str(self.repo)], check=True,
                       env=r.environment(), capture_output=True)
        self.base = git(self.repo, 'rev-parse', 'HEAD')
        self.work = self.temp / 'work'
        self.work.mkdir()
        r.save(self.work, {'version': r.VERSION, 'repository': str(self.repo), 'interpreter': runtime_guard.fingerprint(),
                           'base': {'commit': self.base, 'tree': git(self.repo, 'rev-parse', 'HEAD^{tree}'),
                                    'verdict': 'PASS'}, 'deltas': []})
        self.message = self.temp / 'message.txt'
        self.message.write_bytes(b'Change for the release check test\n\n## Test\n- Change.\n\nClass: record\nWorker: test\n')

    def candidate(self, path, text):
        """The tree of the base commit with one file changed, written as a preview writes it: into the object store and
        into no commit, so a clone of the repository does not receive it."""
        (self.repo / path).write_text(text, encoding='utf-8', newline='\n')
        git(self.repo, 'add', path)
        tree = git(self.repo, 'write-tree')
        git(self.repo, 'reset', '-q', '--hard', self.base)
        return tree

    def delta(self, tree):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = r.main(['delta', '--work', str(self.work), '--parent', self.base, '--tree', tree,
                           '--message', str(self.message)])
        return code, out.getvalue() + err.getvalue()

    def test_a_record_change_runs_its_selected_check_on_a_stand_in_commit_of_the_tree(self):
        tree = self.candidate('docs/PLAN.md', (self.repo / 'docs/PLAN.md').read_text(encoding='utf-8') + '\nA line.\n')
        code, output = self.delta(tree)
        self.assertEqual(code, 0, output)
        entry = r.load(self.work)['deltas'][0]
        self.assertEqual((entry['paths'], entry['classification'], [x['check'] for x in entry['results']]),
                         (['docs/PLAN.md'], {'docs/PLAN.md': 'record'}, ['continuity']))
        stand_in = self.work / 'delta-1'
        plain = self.temp / 'plain'  # a plain clone does not receive the tree, as it does not receive a preview's
        subprocess.run(['git', 'clone', '-q', '--no-local', str(self.repo), str(plain)], check=True, env=r.environment(),
                       capture_output=True)
        self.assertNotEqual(subprocess.run(['git', '-C', str(plain), 'cat-file', '-e', tree], capture_output=True).returncode, 0)
        self.assertEqual(git(stand_in, 'cat-file', '-t', tree), 'tree')
        self.assertEqual(git(stand_in, 'rev-parse', 'HEAD^{tree}'), tree)
        self.assertEqual(git(stand_in, 'rev-parse', 'HEAD^'), self.base)
        self.assertEqual(r.commit_message(stand_in, 'HEAD'), self.message.read_bytes())

    def test_a_tooling_change_carries_nothing_and_a_later_delta_runs_in_a_folder_of_its_own(self):
        tree = self.candidate('governance/tools/adopt.py',
                              (self.repo / 'governance/tools/adopt.py').read_text(encoding='utf-8') + '\n# changed\n')
        code, output = self.delta(tree)
        self.assertEqual(code, 2, output)
        self.assertIn('governance/tools/adopt.py', output)
        self.assertEqual(r.load(self.work)['deltas'], [])
        code, output = self.delta(git(self.repo, 'rev-parse', self.base + '^{tree}'))  # no change: no check to run
        self.assertEqual(code, 0, output)
        self.assertEqual([(d['number'], d['folder'], d['paths']) for d in r.load(self.work)['deltas']], [(1, 'delta-2', [])])

    def test_landed_refuses_a_commit_that_matches_no_delta(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = r.main(['landed', '--work', str(self.work), '--commit', self.base])
        self.assertEqual(code, 2)
        self.assertIn('matches no passed delta', err.getvalue())
        self.assertNotIn('landed', r.load(self.work))


if __name__ == '__main__':
    unittest.main()
