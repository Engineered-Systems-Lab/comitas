"""Finishing a transaction and clearing its scratch, in disposable Git repositories."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from governance.tools.continuity import artifact_classification as ac
import checkpoint as c
from governance.tests.lifecycle import checkpoint_fixtures as fixtures


class ScratchLifecycleTest(fixtures.CheckpointFixture):
    def test_verified_cleanup_is_idempotent_and_next_transaction_starts(self):
        self.ready()
        committed = self.tool.commit()
        self.assertEqual(self.tool.store, self.root / '.git' / 'governance')  # the Git directory, not the working tree
        self.assertEqual(self.tool.finish()['result_sha'], committed['result_sha'])
        self.assertEqual(self.tool.finish(), {'state': 'idle'})
        self.assertEqual(sorted(p.name for p in self.tool.store.iterdir()), sorted([c.RECEIPT_KEY, ac.LANDING]))  # the landing record outlives finish
        self.parent = self.tool.head()
        (self.root / 'a.txt').write_text('another transaction\n')
        self.assertEqual(self.prepare()['state'], 'prepared')

    def test_prepared_and_failed_transactions_cannot_finish(self):
        self.prepare()
        before = (self.tool.store / c.TRANSACTION).read_bytes()
        with self.assertRaisesRegex(ValueError, 'No commit attempt'):
            self.tool.finish()
        self.assertEqual((self.tool.store / c.TRANSACTION).read_bytes(), before)

    def test_cleanup_restart_preserves_unknown_files(self):
        self.ready(); self.tool.commit()
        unknown = self.tool.store / 'operator-notes.txt'
        unknown.write_text('preserve')
        real_unlink = Path.unlink
        def interrupt(path, *args, **kwargs):
            if path.name == c.TRANSACTION:
                raise OSError('cleanup interrupted')
            return real_unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', interrupt), self.assertRaises(OSError):
            self.tool.finish()
        self.assertFalse((self.tool.store / 'handoff.json').exists())
        self.assertTrue((self.tool.store / 'cleanup.json').exists())
        resumed = c.Checkpoint(self.root)
        self.assertEqual(resumed.finish()['state'], 'idle')
        self.assertEqual(unknown.read_text(), 'preserve')

    def test_cleanup_rejects_changed_journal_and_working_content(self):
        self.ready(); self.tool.commit()
        real_unlink = Path.unlink
        def interrupt(path, *args, **kwargs):
            if path.name == c.TRANSACTION:
                raise OSError('cleanup interrupted')
            return real_unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', interrupt), self.assertRaises(OSError):
            self.tool.finish()
        (self.root / 'b.txt').write_text('unrelated change')
        with self.assertRaisesRegex(ValueError, 'validated state changed'):
            self.tool.finish()
        (self.tool.store / 'cleanup.json').write_text('{}')
        with self.assertRaises((KeyError, ValueError)):
            self.tool.finish()
        self.assertTrue((self.tool.store / c.TRANSACTION).exists())

    def test_the_store_is_outside_the_working_tree_and_needs_no_ignore_rule(self):
        (self.root / '.gitignore').write_text('')
        tool = c.Checkpoint(self.root)
        self.assertEqual(tool.store, tool.gitdir / 'governance')
        self.assertFalse(tool.store.is_relative_to(self.root / 'tmp'))
        self.assertEqual(self.git('status', '--porcelain', '--untracked-files=all', '--', 'tmp', 'governance/.git').strip(), '')

    def test_a_store_that_is_a_link_is_rejected(self):
        self.tool.store.rmdir()
        try:
            os.symlink(Path(self.temp.name), self.tool.store, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('symbolic links are not available here')
        # A directory link is removed on its own: with rmdir on Windows, where it is a directory, and with unlink elsewhere.
        self.addCleanup(lambda: os.path.islink(self.tool.store) and (os.rmdir if os.name == 'nt' else os.unlink)(self.tool.store))
        with self.assertRaisesRegex(ValueError, 'Symlink transaction store prohibited'):
            c.Checkpoint(self.root)

    def test_a_missing_key_stops_the_tool_and_is_never_made_again(self):
        self.prepare()
        key = self.tool.store / c.RECEIPT_KEY
        key.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing local receipt key'):
            self.tool.key()
        with self.assertRaisesRegex(ValueError, 'receipt key is missing.*holds .*transaction.json'):
            self.tool.ensure_key()
        self.assertFalse(key.exists())

    def test_the_key_is_made_at_the_first_use_of_an_empty_store(self):
        key = self.tool.store / c.RECEIPT_KEY
        key.unlink(missing_ok=True)
        for leftover in self.tool.store.iterdir():
            leftover.unlink()
        self.tool.ensure_key()
        self.assertEqual(len(key.read_bytes()), 32)
        if os.name != 'nt':
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)

    def test_repeat_verify_checks_approval_and_branch(self):
        self.ready(); packet = self.tool.commit()
        self.git('checkout', '-b', 'other')
        with self.assertRaisesRegex(ValueError, 'branch/configuration'):
            self.tool.verify()
        self.git('checkout', 'main')
        packet['approval']['confirmation'] = 'forged'
        self.tool.save(packet)
        with self.assertRaisesRegex(ValueError, 'approval receipt'):
            self.tool.verify()

    def pending(self):
        (self.root / 'runtime.txt').write_text('new runtime\n')
        self.prepare(['runtime.txt']); self.approve()
        with patch.object(c.Checkpoint, 'runtime_pending', return_value='pending'):
            return self.tool.commit()

    def test_pending_cannot_cleanup_and_unrelated_continuation_blocked(self):
        self.pending()
        with self.assertRaisesRegex(ValueError, 'Continuity pending'):
            self.tool.finish()
        self.tool.continue_records()
        self.assertEqual(self.tool.continue_records()['state'], 'follow-up-pending')
        with self.assertRaisesRegex(ValueError, 'only continuity records'):
            self.prepare()
        with self.assertRaisesRegex(ValueError, 'still pending'):
            self.tool.finish()

    def test_continuity_followup_commits_and_cleans_both_packets(self):
        previous = self.pending()
        self.tool.continue_records()
        (self.root / 'devlog').mkdir()
        (self.root / 'devlog/runtime.md').write_text('Durable runtime identity: ' + previous['result_sha'])
        self.parent = self.tool.head()
        self.prepare(['devlog/runtime.md']); self.approve()
        packet = self.tool.commit()
        self.assertEqual(packet['parent'], previous['result_sha'])
        self.tool.finish()
        self.assertFalse((self.tool.store / 'pending.json').exists())
        self.assertIn(previous['result_sha'], self.git('show', 'HEAD:devlog/runtime.md'))

    def test_pending_tamper_blocks_preparation(self):
        self.pending(); self.tool.continue_records()
        (self.tool.store / 'pending.json').write_text('{}')
        with self.assertRaises((ValueError, KeyError)):
            self.prepare(['devlog/new.md'])
        self.assertEqual(self.tool.inventory(), [])


if __name__ == '__main__':
    unittest.main()
