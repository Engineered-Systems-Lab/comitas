"""The real commit and continuity lifecycle of a runtime change, in disposable Git repositories."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from governance.tools.continuity import artifact_classification as ac
import checkpoint as c
from governance.tests.lifecycle.checkpoint_fixtures import build_runtime_repository


class RuntimeOverlayRecoveryTest(unittest.TestCase):
    """Exercise the real commit/continuity lifecycle without mocking the contract or facts."""

    def setUp(self):
        environment = {k: value for k, value in os.environ.items() if not k.startswith('GIT_')}
        env = patch.dict(os.environ, environment, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.temp = tempfile.TemporaryDirectory(prefix='runtime-overlay-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'repo'
        self.old_checkpoint = build_runtime_repository(self.root)
        self.tool = c.Checkpoint(self.root)
        self.message = Path(self.temp.name) / 'message.txt'

    def prepare(self, tool, manifest, category):
        self.message.write_text('Update fixture\n\n## Fixture\n- Update the selected paths.\n\nClass: ' +
                                category + '\nWorker: Fixture\n', encoding='utf-8', newline='\n')
        packet = tool.prepare(manifest, str(self.message), 'auto', tool.head(), tool.branch(), 'Fixture scope',
                              worker_context={'identity': 'Fixture', 'isAI': False, 'configuration': None})
        with redirect_stdout(io.StringIO()):
            tool.approve(lambda prompt: 'APPROVE ' + packet['id'] + ' ' + c.digest(c.canonical(packet)))
        return packet

    def runtime(self, tool=None):
        tool = tool or self.tool
        (tool.root / 'src/app.txt').write_text('runtime v3\n', encoding='utf-8')
        self.prepare(tool, ['src/app.txt'], 'runtime')
        return tool.commit()

    def draft(self, tool, runtime):
        """Write the Progress line, the devlog entry and its index line into the worktree; return the entry's path."""
        from datetime import datetime, timezone
        progress = tool.root / 'docs/PROGRESS.md'
        progress.write_text(progress.read_text(encoding='utf-8').replace(self.old_checkpoint, runtime), encoding='utf-8')
        moment = datetime.fromisoformat(tool.git('show', '-s', '--format=%cI', runtime).decode().strip())
        date = moment.astimezone(timezone.utc).strftime(ac.DEVLOG_DEFAULTS['date_format'])
        name = ac.date_prefix(date) + 'new-runtime.md'
        entry = 'devlog/' + name
        (tool.root / entry).write_text('# New runtime\n\nDate: ' + date + '\nSubject: New runtime\n'
            'Status: Historical / non-normative\nProvenance: Fixture\nRepository checkpoint: `' + runtime + '`\n', encoding='utf-8')
        index = tool.root / 'devlog/README.md'
        index.write_text(index.read_text(encoding='utf-8') + '\n[New runtime](' + name + ')\n', encoding='utf-8')
        return entry

    def records(self, tool, runtime):
        entry = self.draft(tool, runtime)
        self.prepare(tool, ['docs/PROGRESS.md', 'devlog/README.md', entry], 'record')
        result = tool.commit()
        self.assertEqual(result['state'], 'verified')
        tool.finish()
        return result

    def drop_runtime_cell(self):
        table = self.root / ac.TABLE
        text = table.read_text(encoding='utf-8')
        row = '| `src/` | runtime | test | runtime |'
        self.assertIn(row, text)
        table.write_text(text.replace(row, '| `src/` | runtime | test | - |'), encoding='utf-8')

    def test_a_path_cannot_leave_the_runtime_boundary_in_the_commit_that_changes_it(self):
        self.drop_runtime_cell()
        (self.root / 'src/app.txt').write_text('runtime v3\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'leaves the runtime boundary .*: src/app.txt; leaving the boundary'):
            self.prepare(self.tool, ['src/app.txt', ac.TABLE], 'runtime, tooling')
        self.assertEqual(self.tool.inventory(), [])

    def test_overlay_only_runtime_reaches_pending_and_finishes_the_records_transaction(self):
        result = self.runtime()
        self.assertEqual(result['state'], 'follow-up-pending')
        self.assertEqual(result['continuity'], 'checkpoint committed; continuity follow-up pending')
        self.assertEqual(json.loads((self.root / ac.CONTRACT).read_text())['facts'], {})
        self.assertEqual(self.tool.continue_records()['result_sha'], result['result_sha'])
        self.records(self.tool, result['result_sha'])

    def pending_with_conventions(self):
        """A follow-up-pending runtime commit in a repository whose table classes devlog/CONVENTIONS.md as governance."""
        table = self.root / ac.TABLE
        text = table.read_text(encoding='utf-8')
        folder = next(line for line in text.splitlines(True) if line.startswith('| `devlog/` |'))
        table.write_text(text.replace(folder, folder + '| `devlog/CONVENTIONS.md` | governance | test | - | - | - | - | - | - |\n'),
                         encoding='utf-8')
        (self.root / 'devlog/CONVENTIONS.md').write_text('# Conventions\n', encoding='utf-8')
        self.tool.git('add', '-A')
        self.tool.git('commit', '-qm', 'Classify the devlog conventions')
        return self.runtime()

    def test_drafted_records_pass_continue_records_and_the_next_prepare(self):
        result = self.pending_with_conventions()
        entry = self.draft(self.tool, result['result_sha'])
        self.assertEqual(self.tool.continue_records()['result_sha'], result['result_sha'])
        self.assertEqual(self.tool.continue_records()['state'], 'follow-up-pending')  # the second run is unchanged
        self.prepare(self.tool, ['docs/PROGRESS.md', 'devlog/README.md', entry], 'record')
        self.assertEqual(self.tool.commit()['state'], 'verified')
        self.tool.finish()

    def assert_refused(self, change, expected):
        result = self.pending_with_conventions()
        self.draft(self.tool, result['result_sha'])
        change()
        with self.assertRaisesRegex(ValueError, expected):
            self.tool.continue_records()
        self.assertTrue((self.tool.store / 'transaction.json').exists())
        self.assertFalse((self.tool.store / 'pending.json').exists())

    def test_continue_records_refuses_and_names_a_tracked_file_that_is_not_a_continuity_record(self):
        self.assert_refused(lambda: (self.root / 'AGENTS.md').write_text('changed\n', encoding='utf-8'),
                            r'differs from the sealed transaction at: .*AGENTS\.md')

    def test_continue_records_refuses_and_names_a_stray_untracked_file(self):
        self.assert_refused(lambda: (self.root / 'stray.txt').write_text('x\n', encoding='utf-8'),
                            r'differs from the sealed transaction at: .*stray\.txt')

    def test_continue_records_refuses_an_edit_of_the_devlog_conventions(self):
        self.assert_refused(lambda: (self.root / 'devlog/CONVENTIONS.md').write_text('# Changed\n', encoding='utf-8'),
                            r'differs from the sealed transaction at: .*devlog/CONVENTIONS\.md')

    def test_continue_records_refuses_a_worktree_devlog_setting_that_moves_the_folder(self):
        def move():
            (self.root / ac.DEVLOG).parent.mkdir(parents=True, exist_ok=True)
            (self.root / ac.DEVLOG).write_text('{"folder": "project-governance"}', encoding='utf-8')
        self.assert_refused(move, r'differs from the sealed transaction at: .*devlog\.json')

    def test_continue_records_refuses_a_staged_change(self):
        result = self.pending_with_conventions()
        entry = self.draft(self.tool, result['result_sha'])
        self.tool.git('add', '--', entry)
        with self.assertRaisesRegex(ValueError, 'HEAD/index changed'):
            self.tool.continue_records()

    def test_plain_verify_and_finish_keep_refusing_drafted_records(self):
        result = self.pending_with_conventions()
        self.draft(self.tool, result['result_sha'])
        for step in (self.tool.verify, self.tool.finish):
            with self.assertRaisesRegex(ValueError, r'differs from the sealed transaction at: .*PROGRESS\.md.*continue-records'):
                step()

    def test_the_continuity_record_rule_reads_the_settings_and_the_table_at_head(self):
        self.pending_with_conventions()
        rule = self.tool.continuity_record
        self.assertTrue(rule('docs/PROGRESS.md') and rule('devlog/new-entry.md') and rule('devlog/README.md'))
        self.assertFalse(rule('devlog/CONVENTIONS.md'))
        self.assertFalse(rule('README.md') or rule('devlog.md'))
        (self.root / ac.DEVLOG).parent.mkdir(parents=True, exist_ok=True)
        (self.root / ac.DEVLOG).write_text('{"folder": "project-governance"}', encoding='utf-8')
        self.assertFalse(rule(ac.DEVLOG) or rule('project-governance/anything.md'))
        self.assertTrue(rule('devlog/new-entry.md'))

    def edit_profiles(self, change):
        """Write the profiles file with `change` applied, uncommitted."""
        path = self.root / ac.PROFILES
        edited = json.loads(path.read_text(encoding='utf-8'))
        change(edited['profiles'])
        path.write_text(json.dumps(edited), encoding='utf-8')

    def test_a_working_copy_that_retires_a_profile_does_not_unmake_a_continuity_record(self):
        self.edit_profiles(lambda profiles: profiles.update(retired=profiles.pop('test')))
        self.assertTrue(self.tool.continuity_record('devlog/new-entry.md'))

    def test_a_working_profile_cannot_make_a_path_a_continuity_record(self):
        # A HEAD table that names a profile HEAD's own profiles lack cannot be read at HEAD, so no devlog path is a
        # record there; adding the missing profile to the working copy must not change that.
        table = self.root / ac.TABLE
        text = table.read_text(encoding='utf-8')
        folder = '| `devlog/` | record | test |'
        self.assertIn(folder, text)
        table.write_text(text.replace(folder, '| `devlog/` | record | extra |'), encoding='utf-8')
        self.tool.git('add', '--', ac.TABLE)
        self.tool.git('commit', '-qm', 'Name a profile the committed profiles lack')
        self.assertFalse(self.tool.continuity_record('devlog/new-entry.md'))
        self.edit_profiles(lambda profiles: profiles.update(extra=profiles['test']))
        self.assertFalse(self.tool.continuity_record('devlog/new-entry.md'))

    def test_committed_profiles_of_the_wrong_shape_make_the_head_table_unreadable(self):
        # Without a project profiles file the shape fails in head_table; with one, already in the merge of the two.
        project = '{"version": 4, "profiles": {}}'
        for text, overlay in (('{}', None), ('{"profiles": 1}', None),
                              ('{"version": 4}', project), ('{"version": 4, "profiles": 1}', project)):
            with self.subTest(profiles=text, project=overlay):
                (self.root / ac.PROFILES).write_text(text, encoding='utf-8')
                if overlay is not None:
                    (self.root / ac.PROJECT_PROFILES).parent.mkdir(parents=True, exist_ok=True)
                    (self.root / ac.PROJECT_PROFILES).write_text(overlay, encoding='utf-8')
                self.tool.git('add', '--', *[p for p in (ac.PROFILES, ac.PROJECT_PROFILES) if (self.root / p).exists()])
                self.tool.git('commit', '-qm', 'Commit profiles of the wrong shape')
                self.assertFalse(self.tool.continuity_record('devlog/new-entry.md'))
                self.assertTrue(self.tool.continuity_record('docs/PROGRESS.md'))
                with self.assertRaisesRegex(ValueError, 'table at HEAD cannot be read'):
                    self.tool.preparation_gate(['a.txt'])

    def test_a_path_that_differs_in_only_one_of_the_two_views_is_listed(self):
        self.pending_with_conventions()
        packet = self.tool.load()
        with patch.object(self.tool, 'snapshot', return_value={**packet['working'], 'devlog/a.md': 'changed'}):
            self.assertEqual(self.tool.sealed_differences(packet), ['devlog/a.md'])
        with patch.object(self.tool, 'residual',
                          side_effect=lambda manifest, status=None: ['?? devlog/b.md'] if status is None else []):
            self.assertEqual(self.tool.sealed_differences(packet), ['devlog/b.md'])

    def blocked(self, tool=None):
        # Reproduce 0.6.1 by substituting exactly its framework-only contract reader, not packet bytes.
        from governance.tools.continuity import validate_continuity as v
        with patch.object(v, 'reconstruction_contract', side_effect=lambda root:
                          json.loads(v.read(root, v.CONTRACT))):
            with self.assertRaisesRegex(KeyError, 'implementation_checkpoint'):
                self.runtime(tool)
        tool = tool or self.tool
        packet = tool.load()
        self.assertEqual(packet['state'], 'verification-blocked')
        return packet

    def test_blocked_verification_rechecks_exact_approval_and_then_allows_records(self):
        blocked = self.blocked()
        with self.assertRaisesRegex(ValueError, 'Cannot abandon'):
            self.tool.abandon()
        result = self.tool.verify()
        self.assertEqual(result['result_sha'], blocked['result_sha'])
        self.assertNotIn('error', result)
        self.assertEqual(self.tool.verify(), result)
        self.tool.continue_records()
        self.records(self.tool, result['result_sha'])

    def test_blocked_verification_keeps_refusing_unrelated_continuity_failure(self):
        self.blocked()
        self.tool.runner = lambda argv, root: {'argv': argv, 'exit_code': 1, 'stdout': '',
            'stderr': 'FAIL: unrelated frozen mutation', 'duration_seconds': 0}
        with self.assertRaisesRegex(ValueError, 'unexpected failure'):
            self.tool.verify()
        self.assertEqual(self.tool.load()['state'], 'verification-blocked')

    def test_blocked_verification_refuses_changed_content_index_and_head(self):
        blocked = self.blocked()
        path = self.root / 'src/app.txt'
        original = path.read_bytes()
        path.write_bytes(b'changed\n')
        with self.assertRaisesRegex(ValueError, 'working content changed'):
            self.tool.verify()
        path.write_bytes(original)
        self.tool.git('add', '--intent-to-add', 'README.md')  # An unchanged tracked path stages nothing.
        (self.root / 'README.md').write_text('# Changed\n', encoding='utf-8')
        self.tool.git('add', 'README.md')
        with self.assertRaisesRegex(ValueError, 'branch/index mismatch'):
            self.tool.verify()
        self.tool.git('restore', '--staged', '--worktree', 'README.md')
        self.tool.git('commit', '--allow-empty', '-qm', 'Unexpected HEAD')
        with self.assertRaisesRegex(ValueError, 'Blocked verification HEAD changed'):
            self.tool.verify()
        self.assertEqual(self.tool.load(), blocked)

    def test_governed_upgrade_coexists_with_blocked_mission_then_recovery_carries_the_finished_pair(self):
        from governance.tools.worktrees import guard
        lifecycle = 'governance/tools/lifecycle/checkpoint_lifecycle.py'
        fixed = (self.root / lifecycle).read_text(encoding='utf-8')
        legacy = fixed.replace('contract = continuity.reconstruction_contract(self.root)',
                               'contract = json.loads(continuity.read(self.root, continuity.CONTRACT))')
        legacy = legacy.replace("'verification-blocked', 'verified'", "'verified'")
        (self.root / lifecycle).write_text(legacy, encoding='utf-8')
        features = self.root / ac.FEATURES
        features.write_text('diff_bound_approval = true\n', encoding='utf-8')
        self.tool.git('add', lifecycle, ac.FEATURES)
        self.tool.git('commit', '-qm', 'Old driver and enabled carry fixture')
        base = self.tool.head()
        flow = guard.Worktrees(self.root)
        owned = flow.create(None, 'runtime', base)
        mission = c.Checkpoint(Path(owned['worktree']))
        blocked = self.blocked(mission)
        raw = (mission.store / c.TRANSACTION).read_bytes()
        old = subprocess.run([sys.executable, '-B', str(mission.root / 'governance/tools/checkpoint.py'),
                              '--repo', str(mission.root), 'verify'], capture_output=True)
        self.assertNotEqual(old.returncode, 0)
        self.assertIn(b'No commit attempt to verify', old.stderr)
        self.assertEqual(guard.execution_status(self.root)['level'], 'CLEAR')
        upgrade = flow.create(None, 'upgrade', base)
        newer = c.Checkpoint(Path(upgrade['worktree']))
        (newer.root / lifecycle).write_text(fixed, encoding='utf-8')
        self.prepare(newer, [lifecycle], 'tooling')
        upgraded = newer.commit()
        newer.finish()
        checker_hash = c.digest((newer.root / ac.CONTINUITY_CHECKER).read_bytes())
        flow.integrate(newer.root, 'upgrade', base, upgraded['result_sha'], checker_hash)
        self.assertEqual((mission.store / c.TRANSACTION).read_bytes(), raw)
        self.assertEqual(mission.head(), blocked['result_sha'])
        # Use committed upgraded tooling against the unchanged old mission; no packet or working-byte edits.
        for action in ('verify', 'continue-records'):
            done = subprocess.run([sys.executable, '-B', str(self.root / 'governance/tools/checkpoint.py'),
                                   '--repo', str(mission.root), action], capture_output=True)
            self.assertEqual(done.returncode, 0, done.stderr.decode())
            self.assertEqual(json.loads(done.stdout)['state'], 'follow-up-pending')
        self.records(mission, blocked['result_sha'])
        tip = mission.head()
        carried = flow.carry(mission.root, 'runtime', upgraded['result_sha'], tip)
        self.assertNotEqual(mission.head(), tip)
        checker_hash = c.digest((mission.root / ac.CONTINUITY_CHECKER).read_bytes())
        flow.integrate(mission.root, 'runtime', upgraded['result_sha'], mission.head(), checker_hash)
        self.assertEqual(flow.main.head(), mission.head())
        self.assertTrue(carried)


if __name__ == '__main__':
    unittest.main()
