"""Representative reconstruction and negative recovery-chain tests of the continuity checker, on disposable fixtures; no repo mutations."""
from datetime import datetime
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from governance.tools.continuity import artifact_classification as ac
from governance.tools.continuity import validate_continuity as v
from governance.tools.support import processes
from governance.tests.fake_git import FakeGit
from governance.tools.worktrees import guard
import repo_paths as rp



GOVERNANCE_EVIDENCE = [rp.AGENTS, rp.CONSTRAINTS, rp.DECISIONS, rp.PLAN,
                       rp.DEVLOG_INDEX]


CHECKPOINT_DATE = '2026-10-10T12:00:00+00:00'  # The commit time the checkpoint entry of the fixture is dated at.


CHECKPOINT_MOMENT = datetime(2026, 10, 10, 12, 0)


DEFAULT_PATTERN = ac.DEVLOG_DEFAULTS['date_format']


LOG = 'devlog/' + ac.date_prefix(CHECKPOINT_MOMENT.strftime(DEFAULT_PATTERN)) + 'runtime-checkpoint.md'


REPORT = 'docs/REPORT.md#completion'


PROGRESS = 'docs/PROGRESS.md#recovery-facts'


FIXTURE_FROZEN = ['contracts']


FIXTURE_RUNTIME = ['src']


def required_documents(folder='devlog'):
    return [rp.AGENTS, rp.README, rp.CONSTRAINTS, rp.DECISIONS,
            rp.ARCHITECTURE, rp.PLAN, rp.PROGRESS, 'docs/REPORT.md',
            folder + '/README.md', v.CONTRACT]


FIXTURE_REQUIRED = required_documents()


FIXTURE_CONTRACT = {
    'version': 1,
    'bootstrap': 'governance/COMMAND-RECOVERY-PROMPT-v1.md',
    'completion_evidence_fact': 'checks_passed',
    'facts': {
        'implementation_checkpoint': {'source': PROGRESS, 'pattern': r'^\| implementation_checkpoint \| ([^|]+?) \|$', 'type': 'string'},
        'service': {'source': PROGRESS, 'pattern': r'^\| service \| ([^|]+?) \|$', 'type': 'string'},
        'manual_acceptance': {'source': PROGRESS, 'pattern': r'^\| manual_acceptance \| ([^|]+?) \|$', 'type': 'string'},
        'next_authorized_action': {'source': PROGRESS, 'pattern': r'^\| next_authorized_action \| ([^|]+?) \|$', 'type': 'string'},
        'checks_passed': {'source': REPORT, 'pattern': r'OK: (\d+) checks;', 'type': 'integer'},
        'smoke_result': {'source': REPORT, 'pattern': r'\| Smoke \| (PASS):', 'type': 'string'},
        'probe_calls': {'source': REPORT, 'pattern': r'\| Probe, [^\n]+?\| PASS: (\d+) requests', 'type': 'sum'},
        'frozen_contracts_and_fixtures_unchanged': {'source': 'git:frozen-invariants', 'type': 'boolean'},
    },
    'governance_evidence': GOVERNANCE_EVIDENCE,
    'required_sections': ['current_state', 'governing_constraints', 'validation_evidence', 'pending_work',
                          'next_action', 'limitations'],
}


def representative(checkpoint):
    values = {
        'implementation_checkpoint': (checkpoint, PROGRESS),
        'service': ('Fixture service', PROGRESS),
        'manual_acceptance': ('PASS', PROGRESS),
        'next_authorized_action': ('Specify the next component; nothing else is authorized', PROGRESS),
        'checks_passed': (35, REPORT),
        'smoke_result': ('PASS', REPORT),
        'probe_calls': (7, REPORT),
        'frozen_contracts_and_fixtures_unchanged': (True, 'git:frozen-invariants'),
    }
    narratives = {
        'current_state': ('The fixture service is implemented at the recorded checkpoint.', [rp.PROGRESS]),
        'governing_constraints': ('Current documents govern; frozen contracts outrank convenience; logs are historical. '
                                  'Do not stage or commit without orders.',
                                  [rp.AGENTS, rp.CONSTRAINTS, rp.DECISIONS, rp.DEVLOG_INDEX]),
        'validation_evidence': ('The completion report records 35 checks, a smoke result and seven probe calls. These are '
                                'recorded results, not newly executed checks.', [REPORT]),
        'pending_work': ('Manual acceptance is PASS on reported observations; later components remain future work.',
                         [rp.PROGRESS, rp.PLAN]),
        'next_action': ('Specify the next component; no new implementation or commit authorization is inferred.', [rp.PROGRESS]),
        'limitations': ('This artifact is a synthetic validator example, not a fresh-agent trial.', [rp.ARCHITECTURE, rp.PROGRESS]),
    }
    return {'contract_version': 1,
            'facts': {key: {'value': val, 'evidence': [ref]} for key, (val, ref) in values.items()},
            'sections': {key: {'text': text, 'evidence': refs} for key, (text, refs) in narratives.items()}}


def write_frozen(write):
    """The frozen contract of the fixture and its manifest entry."""
    write('contracts/c.txt', 'frozen contract\n')
    write(ac.FROZEN_MANIFEST, json.dumps({'version': 1, 'files': {'contracts/c.txt': v.digest(b'frozen contract\n')}}) + '\n')


def build_fixture(root, folder='devlog', pattern=None, keep_log=True, frozen_with='base'):
    """A disposable repository with a runtime checkpoint, its devlog entry, a frozen contract and the log settings.

    The frozen contract and its manifest enter with the base commit, or with the runtime checkpoint when `frozen_with` is
    'checkpoint'.

    With the defaults it has no settings file, which is how a fresh adopter starts. A folder or a date pattern other
    than the defaults is written to the settings file the tools read. With `keep_log` false the settings file says
    `"enabled": false` and the repository has no log folder, no index and no entry (the entry's path is still returned,
    unwritten). Returns the checkpoint SHA, the SHA of the older base commit and the path of the checkpoint entry.
    Nothing here touches this repository."""
    env = dict(os.environ, GIT_AUTHOR_NAME='Fixture', GIT_AUTHOR_EMAIL='fixture@example.test',
               GIT_COMMITTER_NAME='Fixture', GIT_COMMITTER_EMAIL='fixture@example.test')
    env = {k: val for k, val in env.items() if k not in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE')}

    def git(*args, when=None):
        environment = dict(env, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when) if when else env
        done = subprocess.run(['git', '-C', str(root), *args], capture_output=True, env=environment)
        assert done.returncode == 0, done.stderr.decode()
        return done.stdout.decode().strip()

    def write(name, text):
        path = Path(root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')

    Path(root).mkdir(parents=True, exist_ok=True)
    git('init', '-q', '-b', 'main')
    write(rp.AGENTS, '# Agents\n\n[Constraints](governance/CONSTRAINTS.md) [Decisions](governance/DECISIONS.md) '
          '[Architecture](docs/ARCHITECTURE.md) [Plan](docs/PLAN.md) [Progress](docs/PROGRESS.md) '
          '[Report](docs/REPORT.md)' + (' [Logs](' + folder + '/README.md)' if keep_log else '') + '\n')
    write(rp.README, '# Fixture\n')
    write(rp.CONSTRAINTS, '# Constraints\n')
    write(rp.DECISIONS, '# Decisions\n')
    write(rp.ARCHITECTURE, '# Architecture\n')
    write(rp.PLAN, '# Plan\n')
    write('docs/REPORT.md', '# Report\n\n## Completion\n\nOK: 35 checks;\n\n| Check | Result |\n| --- | --- |\n'
          '| Smoke | PASS: all |\n| Probe, one | PASS: 3 requests |\n| Probe, two | PASS: 4 requests |\n')
    write(rp.PROGRESS, '# Progress\n\n## Recovery facts\n\n| Fact | Value |\n| --- | --- |\n'
          '| implementation_checkpoint | ' + '0' * 40 + ' |\n| service | Fixture service |\n'
          '| manual_acceptance | PASS |\n'
          '| next_authorized_action | Specify the next component; nothing else is authorized |\n')
    if keep_log:
        write(folder + '/README.md', '# Logs\n')
    if not keep_log:
        write(ac.DEVLOG, json.dumps({'enabled': False}) + '\n')
    elif folder != 'devlog' or pattern is not None:
        write(ac.DEVLOG, json.dumps({'version': 1, 'folder': folder, 'date_format': pattern or DEFAULT_PATTERN}) + '\n')
    write(v.CONTRACT, json.dumps(FIXTURE_CONTRACT, indent=2) + '\n')
    write('src/app.txt', 'runtime v1\n')
    if frozen_with == 'base':
        write_frozen(write)
    git('add', '-A')
    git('commit', '-q', '-m', 'Base', when='2026-10-09T12:00:00+00:00')
    base = git('rev-parse', 'HEAD')
    write('src/app.txt', 'runtime v2\n')
    if frozen_with == 'checkpoint':
        write_frozen(write)
    git('add', '-A')
    git('commit', '-q', '-m', 'Runtime checkpoint', when=CHECKPOINT_DATE)
    checkpoint = git('rev-parse', 'HEAD')
    progress = (Path(root) / rp.PROGRESS).read_text(encoding='utf-8').replace('0' * 40, checkpoint)
    write(rp.PROGRESS, progress)
    date = CHECKPOINT_MOMENT.strftime(pattern or DEFAULT_PATTERN)
    entry = folder + '/' + ac.date_prefix(date) + 'runtime-checkpoint.md'
    if keep_log:
        write(entry, '# Runtime checkpoint\n\nDate: ' + date + '\nSubject: Runtime checkpoint\n'
              'Status: Historical / non-normative\nProvenance: Fixture\nRepository checkpoint: `' + checkpoint + '`\n')
        write(folder + '/README.md', '# Logs\n\n[Checkpoint](' + Path(entry).name + ')\n')
    git('add', '-A')
    git('commit', '-q', '-m', 'Records', when='2026-10-10T13:00:00+00:00')
    return checkpoint, base, entry


class patch_scope:
    """Patch `v.scope` as `patch.object(v, 'scope', ...)` does, and give `v.runtime_table` a table with the same runtime
    and frozen rows, because the runtime checkpoint is now found through the table and these fixtures have none."""
    VOCAB = {'profiles': {'p'}, 'invariants': set(), 'subclasses': set()}

    def __init__(self, new=None, return_value=None):
        scope = new if new is not None else (lambda root: return_value)
        self.patchers = [patch.object(v, 'scope', scope), patch.object(v, 'runtime_table', lambda root: self.table(scope(root)))]

    def table(self, scope):
        frozen, runtime, _ = scope
        rows = {'README.md': ('record', '-')}
        rows.update({p.rstrip('/') + '/': ('governance', 'frozen') for p in frozen})
        rows.update({p.rstrip('/') + '/': ('runtime', 'runtime') for p in runtime})
        lines = [ac.HEADER, ac.SEPARATOR] + ['| `%s` | %s | p | %s | - | - | - | - | - |' % (path, *rows[path])
                                            for path in sorted(rows)]
        return ac.Table.parse('\n'.join(lines) + '\n', self.VOCAB)

    def start(self):
        for patcher in self.patchers:
            patcher.start()

    def stop(self):
        for patcher in reversed(self.patchers):
            patcher.stop()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()


class ContinuityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = tempfile.TemporaryDirectory(prefix='continuity-fixture-')
        cls.addClassCleanup(cls.fixture.cleanup)
        cls.root = Path(cls.fixture.name) / 'repo'
        live_scope = v.scope

        def scope(root):  # the fixture has no table; every other root reads its own
            if Path(root).resolve() == cls.root.resolve():
                return FIXTURE_FROZEN, FIXTURE_RUNTIME, FIXTURE_REQUIRED
            return live_scope(root)
        patcher = patch_scope(scope)
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        cls.checkpoint, cls.base, cls.entry = build_fixture(cls.root)
        cls.head = v.git(cls.root, 'rev-parse', 'HEAD').decode().strip()
        cls.contract, cls.expected = v.verify_repository(cls.root)

    def test_fixture_is_pinned_and_clean(self):
        self.assertEqual(v.git(self.root, 'rev-parse', 'HEAD').decode().strip(), self.head)
        self.assertEqual(v.git(self.root, 'status', '--porcelain'), b'')
        self.assertEqual(self.expected['implementation_checkpoint'], self.checkpoint)

    @classmethod
    def tearDownClass(cls):
        # Negative assertions use mocks/external files; the fixture stays unchanged.
        if v.git(cls.root, 'status', '--porcelain'):
            raise AssertionError('Continuity fixture was mutated')

    def validate(self, artifact):
        v.validate_reconstruction(self.root, artifact, self.contract, self.expected)

    def test_representative_reconstruction(self):
        self.validate(representative(self.checkpoint))

    def test_wrong_fact(self):
        artifact = representative(self.checkpoint)
        artifact['facts']['checks_passed']['value'] = 31
        with self.assertRaisesRegex(ValueError, 'Incorrect fact/type'):
            self.validate(artifact)

    def test_wrong_types_including_bool_as_integer(self):
        for key, val in [('checks_passed', '35'), ('probe_calls', True),
                         ('frozen_contracts_and_fixtures_unchanged', 1)]:
            with self.subTest(key=key):
                artifact = representative(self.checkpoint)
                artifact['facts'][key]['value'] = val
                with self.assertRaisesRegex(ValueError, 'Incorrect fact/type'):
                    self.validate(artifact)

    def test_missing_and_extra_facts(self):
        for extra in (False, True):
            artifact = representative(self.checkpoint)
            if extra:
                artifact['facts']['invented'] = {'value': 1, 'evidence': []}
            else:
                del artifact['facts']['service']
            with self.assertRaisesRegex(ValueError, 'fact keys'):
                self.validate(artifact)

    def test_bad_version(self):
        artifact = representative(self.checkpoint)
        artifact['contract_version'] = True
        with self.assertRaisesRegex(ValueError, 'version'):
            self.validate(artifact)

    def test_missing_authoritative_citation(self):
        artifact = representative(self.checkpoint)
        artifact['facts']['checks_passed']['evidence'] = [rp.README]
        with self.assertRaisesRegex(ValueError, 'Missing authoritative'):
            self.validate(artifact)

    def test_bad_fragment(self):
        artifact = representative(self.checkpoint)
        artifact['sections']['limitations']['evidence'] = ['docs/PROGRESS.md#nonexistent']
        with self.assertRaisesRegex(ValueError, 'heading'):
            self.validate(artifact)

    def test_missing_governance(self):
        artifact = representative(self.checkpoint)
        artifact['sections']['governing_constraints']['evidence'] = [rp.AGENTS]
        with self.assertRaisesRegex(ValueError, 'Missing governance'):
            self.validate(artifact)

    def test_empty_narrative(self):
        artifact = representative(self.checkpoint)
        artifact['sections']['pending_work']['text'] = ' '
        with self.assertRaisesRegex(ValueError, 'Empty narrative'):
            self.validate(artifact)

    def test_scratch_is_prohibited_even_when_file_exists(self):
        with patch.object(Path, 'is_file', return_value=True):
            with self.assertRaisesRegex(ValueError, 'Transient/private evidence prohibited'):
                v.safe_path(self.root, 'tmp/checkpoint/handoff.json')

    def test_transient_and_escaping_evidence(self):
        for ref in ['work/before.json', 'tmp/checkpoint/handoff.json', '../outside.md', '.cache/result.md']:
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                v.source_text(self.root, ref)

    def changed_read(self, path, old, new):
        original = v.read
        def read(root, relative):
            text = original(root, relative)
            return text.replace(old, new) if relative == path else text
        return patch.object(v, 'read', side_effect=read)

    def test_broken_link(self):
        with self.changed_read(rp.AGENTS, '(governance/CONSTRAINTS.md)', '(governance/MISSING.md)'):
            with self.assertRaisesRegex(ValueError, 'Missing recovery evidence'):
                v.validate_docs(self.root)

    def test_unindexed_log(self):
        with self.changed_read(rp.DEVLOG_INDEX, '(' + Path(self.entry).name + ')', '(README.md)'):
            with self.assertRaisesRegex(ValueError, 'Log absent from index'):
                v.validate_docs(self.root)

    def test_entry_dates_and_titles_are_enforced(self):
        for old, new, message in [('Date: 2026-10-10T12:00Z', 'Date: 2026-10-10T25:00Z', 'Log date|Invalid date'),
                                  ('Date: 2026-10-10T12:00Z', 'Date: 2026-10-10T12:01Z', 'Log date'),
                                  ('Date: 2026-10-10T12:00Z', 'Date: tomorrow', 'Log date|Invalid date'),
                                  ('Date: 2026-10-10T12:00Z\n', '', 'Log metadata Date: missing'),
                                  ('# Runtime checkpoint', 'Runtime checkpoint', 'title line')]:
            with self.subTest(message=message), self.changed_read(self.entry, old, new):
                with self.assertRaisesRegex(ValueError, message):
                    v.validate_docs(self.root)

    def test_missing_required_document(self):
        original = v.read
        def read(root, relative):
            if relative == rp.CONSTRAINTS:
                raise ValueError('Missing recovery evidence: ' + relative)
            return original(root, relative)
        with patch.object(v, 'read', side_effect=read), self.assertRaisesRegex(ValueError, 'Missing recovery'):
            v.validate_docs(self.root)

    def test_stale_checkpoint(self):
        with self.changed_read(rp.PROGRESS, self.expected['implementation_checkpoint'], self.base):
            with self.assertRaisesRegex(ValueError, 'Stale implementation checkpoint'):
                v.verify_repository(self.root)

    def test_source_cardinality(self):
        with self.changed_read(rp.PROGRESS, '| service |', '| removed_service |'):
            with self.assertRaisesRegex(ValueError, 'Evidence cardinality'):
                v.extract_facts(self.root, self.contract)

    def test_frozen_mutation(self):
        relative = 'contracts/c.txt'
        original = v.safe_path
        with tempfile.TemporaryDirectory(prefix='continuity-test-') as directory:
            changed = Path(directory) / 'changed.txt'
            changed.write_bytes((self.root / relative).read_bytes() + b'changed')
            with patch.object(v, 'safe_path', side_effect=lambda root, rel: changed if rel == relative else original(root, rel)):
                with self.assertRaisesRegex(ValueError, 'Frozen content changed'):
                    v.frozen_invariants(self.root, self.expected['implementation_checkpoint'])

    def test_completion_evidence_drift(self):
        with self.changed_read('docs/REPORT.md', 'OK: 35 checks;', 'OK: 36 checks;'):
            with self.assertRaisesRegex(ValueError, 'Completion evidence no longer matches'):
                v.verify_repository(self.root)


class NoRuntimeBoundaryTest(unittest.TestCase):
    """A project with no runtime boundary declares no checkpoint fact, and is verified by its documents and logs."""

    def fixture_with_contract(self, directory, change):
        root = Path(directory) / 'repo'
        build_fixture(root)
        contract = json.loads((root / v.CONTRACT).read_text(encoding='utf-8'))
        change(contract)
        (root / v.CONTRACT).write_text(json.dumps(contract), encoding='utf-8')
        return root

    def test_a_contract_without_a_checkpoint_fact_verifies_documents_and_facts_only(self):
        def change(contract):
            contract['facts'] = {k: val for k, val in contract['facts'].items()
                                 if k in ('service', 'manual_acceptance', 'next_authorized_action')}
            contract.pop('completion_evidence_fact')
        with tempfile.TemporaryDirectory(prefix='continuity-no-runtime-') as directory:
            root = self.fixture_with_contract(directory, change)
            with patch_scope(return_value=([], [], FIXTURE_REQUIRED)):
                _, facts = v.verify_repository(root)
            self.assertEqual(sorted(facts), ['manual_acceptance', 'next_authorized_action', 'service'])

    def test_a_frozen_fact_needs_a_checkpoint_fact(self):
        with tempfile.TemporaryDirectory(prefix='continuity-no-runtime-') as directory:
            root = self.fixture_with_contract(directory, lambda contract: contract['facts'].pop('implementation_checkpoint'))
            with patch_scope(return_value=([], [], FIXTURE_REQUIRED)):
                with self.assertRaisesRegex(ValueError, 'need an implementation_checkpoint'):
                    v.verify_repository(root)


class DevlogConventionsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = tempfile.TemporaryDirectory(prefix='log-conventions-')
        self.addCleanup(self.fixture.cleanup)
        self.root = Path(self.fixture.name)
        self.log = 'devlog/2026-10-10T1200Z-event.md'
        self.write(rp.AGENTS, '[Index](devlog/README.md)\n')
        self.write(rp.README, '# Repository\n')
        self.write(v.CONTRACT, '{"bootstrap":"governance/COMMAND-RECOVERY-PROMPT-v1.md"}')
        self.write(rp.DEVLOG_INDEX, '[Rules](CONVENTIONS.md)\n[Event](2026-10-10T1200Z-event.md)\n')
        self.write('devlog/CONVENTIONS.md', '# Rules\n\nAuthoring conventions; no event metadata.\n')
        self.write(self.log, '# Event\nDate: 2026-10-10T12:00Z\nSubject: Event\n'
                   'Status: Historical / non-normative\nProvenance: Fixture\n'
                   'Repository checkpoint: `' + 'a' * 40 + '`\n')

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def validate(self):
        with patch_scope(return_value=([], [], [])), \
                patch.object(v, 'git', FakeGit().rooted):
            return v.validate_docs(self.root)

    def test_conventions_are_linked_but_not_an_event(self):
        self.assertEqual(self.validate(), [self.log])

    def test_conventions_links_still_fail_when_broken(self):
        self.write('devlog/CONVENTIONS.md', '[Missing](missing.md)\n')
        with self.assertRaisesRegex(ValueError, 'Missing recovery evidence'):
            self.validate()

    def test_other_markdown_still_requires_log_metadata(self):
        self.write('devlog/notes.md', '# Undated notes\n')
        with (self.root / rp.DEVLOG_INDEX).open('a', encoding='utf-8') as index:
            index.write('[Notes](notes.md)\n')
        with self.assertRaisesRegex(ValueError, 'Log metadata'):
            self.validate()

    def test_event_index_coverage_remains_required(self):
        self.write(rp.DEVLOG_INDEX, '[Rules](CONVENTIONS.md)\n')
        with self.assertRaisesRegex(ValueError, 'Log absent from index'):
            self.validate()

    def test_an_impossible_date_fails_even_when_the_filename_agrees(self):
        name = 'devlog/2026-13-45T1200Z-event.md'
        self.write(name, (self.root / self.log).read_text(encoding='utf-8').replace('2026-10-10T12:00Z', '2026-13-45T12:00Z'))
        (self.root / self.log).unlink()
        self.write(rp.DEVLOG_INDEX, '[Rules](CONVENTIONS.md)\n[Event](2026-13-45T1200Z-event.md)\n')
        with self.assertRaisesRegex(ValueError, 'Invalid date'):
            self.validate()

    def test_event_date_still_validates(self):
        path = self.root / self.log
        path.write_text(path.read_text(encoding='utf-8').replace('2026-10-10T12:00Z', '2026-13-45T12:00Z'), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Log date|Invalid date'):
            self.validate()


class EntryLinkTest(unittest.TestCase):
    """An entry may link to a file or to an anchor of another entry; a broken target or anchor still fails."""
    SOURCE = 'devlog/2026-10-12T1515Z-source.md'
    TARGET = 'devlog/2026-10-08T1848Z-target.md'

    def setUp(self):
        self.fixture = tempfile.TemporaryDirectory(prefix='entry-links-')
        self.addCleanup(self.fixture.cleanup)
        self.root = Path(self.fixture.name)
        self.write(self.TARGET, '# Target\n\n## First\n\nText\n\n## Twice\n\n## Twice\n')

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def links(self, target):
        self.write(self.SOURCE, '# Source\n\n[Link](' + target + ')\n')
        return v.local_links(self.root, self.SOURCE)

    def test_anchor_link_passes(self):
        self.assertEqual(self.links('2026-10-08T1848Z-target.md#first'), [self.TARGET])

    def test_whole_file_link_passes(self):
        self.assertEqual(self.links('2026-10-08T1848Z-target.md'), [self.TARGET])

    def test_missing_anchor_in_target_fails(self):
        with self.assertRaisesRegex(ValueError, 'Missing/ambiguous heading'):
            self.links('2026-10-08T1848Z-target.md#nonexistent')

    def test_duplicate_heading_slugs_resolve_once(self):
        # Duplicate headings get distinct slugs (twice, twice-1), so each resolves exactly once.
        self.assertEqual(self.links('2026-10-08T1848Z-target.md#twice-1'), [self.TARGET])

    def test_missing_target_fails(self):
        with self.assertRaisesRegex(ValueError, 'Missing recovery evidence'):
            self.links('2026-10-08T1848Z-absent.md#first')


class NonDefaultDevlogTest(unittest.TestCase):
    """A folder other than devlog and a date pattern other than the default, end to end through the continuity check."""
    FOLDER, PATTERN = 'journal', '%Y%m%d'

    @classmethod
    def setUpClass(cls):
        cls.fixture = tempfile.TemporaryDirectory(prefix='continuity-journal-')
        cls.addClassCleanup(cls.fixture.cleanup)
        cls.root = Path(cls.fixture.name) / 'repo'
        cls.checkpoint, cls.base, cls.entry = build_fixture(cls.root, cls.FOLDER, cls.PATTERN)
        patcher = patch_scope(lambda root: (FIXTURE_FROZEN, FIXTURE_RUNTIME, required_documents(cls.FOLDER)))
        patcher.start()
        cls.addClassCleanup(patcher.stop)

    def changed_read(self, path, old, new):
        original = v.read
        return patch.object(v, 'read', side_effect=lambda root, rel: original(root, rel).replace(old, new) if rel == path else original(root, rel))

    def test_the_entry_is_named_and_dated_by_the_pattern(self):
        self.assertEqual(self.entry, 'journal/20261010-runtime-checkpoint.md')
        self.assertIn('Date: 20261010\n', (self.root / self.entry).read_text(encoding='utf-8'))

    def test_the_whole_chain_verifies_on_the_named_folder_and_pattern(self):
        self.assertEqual(v.validate_docs(self.root), [self.entry])
        _, facts = v.verify_repository(self.root)
        self.assertEqual(facts['implementation_checkpoint'], self.checkpoint)

    def test_the_default_folder_is_no_longer_read(self):
        stray = self.root / 'devlog' / 'stray.md'
        stray.parent.mkdir()
        stray.write_text('# Not an entry of this log\n', encoding='utf-8')
        self.addCleanup(lambda: (stray.unlink(), stray.parent.rmdir()))
        self.assertEqual(v.validate_docs(self.root), [self.entry])

    def test_the_pattern_is_enforced_on_the_date_and_on_the_filename(self):
        for old, new, message in [('Date: 20261010', 'Date: 20261345', 'Log date|Invalid date'),
                                  ('Date: 20261010', 'Date: 20261011', 'Log date'),
                                  ('Date: 20261010', 'Date: 2026-10-10', 'Log date|Invalid date')]:
            with self.subTest(message=message), self.changed_read(self.entry, old, new):
                with self.assertRaisesRegex(ValueError, message):
                    v.validate_docs(self.root)

    def test_the_checkpoint_entry_must_be_dated_at_its_commit(self):
        with tempfile.TemporaryDirectory(prefix='continuity-journal-late-') as directory:
            root = Path(directory) / 'repo'
            _, _, entry = build_fixture(root, self.FOLDER, self.PATTERN)
            late = entry.replace('20261010', '20261011')
            (root / entry).rename(root / late)
            for name, old, new in ((late, 'Date: 20261010', 'Date: 20261011'),
                                   ('journal/README.md', Path(entry).name, Path(late).name)):
                path = root / name
                path.write_text(path.read_text(encoding='utf-8').replace(old, new), encoding='utf-8')
            self.assertEqual(v.validate_docs(root), [late])
            with self.assertRaisesRegex(ValueError, 'Checkpoint log timestamp mismatch'):
                v.verify_repository(root)


class DevlogOptOutTest(unittest.TestCase):
    """A project that sets `"enabled": false` keeps no devlog: the checkpoint pointer needs no entry beside it, and
    nothing else about the continuity check changes. With `enabled` true or absent the behavior is exactly the old one."""
    REQUIRED = [rp.AGENTS, rp.README, rp.CONSTRAINTS, rp.DECISIONS, rp.ARCHITECTURE, rp.PLAN, rp.PROGRESS, 'docs/REPORT.md',
                v.CONTRACT]

    def build(self, **options):
        directory = tempfile.TemporaryDirectory(prefix='continuity-optout-')
        self.addCleanup(directory.cleanup)
        root = Path(directory.name) / 'repo'
        built = build_fixture(root, **options)
        required = self.REQUIRED if not options.get('keep_log', True) else required_documents()
        patcher = patch_scope(lambda r: (FIXTURE_FROZEN, FIXTURE_RUNTIME, required))
        patcher.start()
        self.addCleanup(patcher.stop)
        return (root, *built)

    def test_the_whole_chain_verifies_without_any_log_entry(self):
        root, checkpoint, _, entry = self.build(keep_log=False)
        self.assertFalse((root / 'devlog').exists())
        self.assertIs(ac.devlog_settings(root)['enabled'], False)
        self.assertEqual(v.validate_docs(root), [])
        _, facts = v.verify_repository(root)
        self.assertEqual(facts['implementation_checkpoint'], checkpoint)
        self.assertTrue(facts[v.FROZEN_FACT])

    def test_the_log_folder_and_its_index_are_not_validated_when_the_log_is_off(self):
        root, *_ = self.build(keep_log=False)
        (root / 'devlog').mkdir()
        (root / 'devlog' / 'README.md').write_text('# Logs\n\n[Gone](missing.md)\n', encoding='utf-8')
        (root / 'devlog' / 'stray.md').write_text('# Not an entry\n', encoding='utf-8')
        self.assertEqual(v.validate_docs(root), [])
        v.verify_repository(root)

    def test_the_same_repository_with_the_log_on_needs_the_entry(self):
        root, *_ = self.build(keep_log=False)
        (root / 'devlog').mkdir()
        (root / 'devlog' / 'README.md').write_text('# Logs\n', encoding='utf-8')
        for text in ('{"enabled": true}\n', '{}\n'):
            with self.subTest(settings=text):
                (root / ac.DEVLOG).write_text(text, encoding='utf-8')
                self.assertEqual(v.validate_docs(root), [])
                with self.assertRaisesRegex(ValueError, 'Implementation checkpoint needs exactly one indexed log'):
                    v.verify_repository(root)

    def test_everything_but_the_log_is_still_checked(self):
        root, checkpoint, base, _ = self.build(keep_log=False)
        progress = root / rp.PROGRESS
        original = progress.read_text(encoding='utf-8')
        progress.write_text(original.replace(checkpoint, base), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Stale implementation checkpoint'):
            v.verify_repository(root)
        progress.write_text(original, encoding='utf-8')
        report = root / 'docs' / 'REPORT.md'
        report.write_text(report.read_text(encoding='utf-8').replace('OK: 35 checks;', 'OK: 36 checks;'), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Completion evidence no longer matches'):
            v.verify_repository(root)

    def test_a_frozen_change_is_still_refused(self):
        root, *_ = self.build(keep_log=False)
        (root / 'contracts' / 'c.txt').write_text('changed\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Frozen content changed'):
            v.verify_repository(root)

    def test_the_default_repository_is_unchanged(self):
        root, checkpoint, _, entry = self.build()
        self.assertTrue(ac.devlog_settings(root)['enabled'])
        self.assertEqual(v.validate_docs(root), [entry])
        _, facts = v.verify_repository(root)
        self.assertEqual(facts['implementation_checkpoint'], checkpoint)


class IsolatedOptOutTest(unittest.TestCase):
    """The integration guard's isolated candidate check honors the opt-out too: it loads the checker alone, with its
    parser, and so reads the setting through the parser and the table of the candidate's own root."""
    ROWS = [('AGENTS.md', 'record', '-', 'yes'), ('README.md', 'record', '-', '-'), ('contracts/', 'runtime', 'frozen', '-'),
            ('devlog/', 'record', '-', '-'), ('docs/', 'record', '-', '-'),
            ('docs/ARCHITECTURE.md', '', '', 'yes'), ('docs/PLAN.md', '', '', 'yes'), ('docs/PROGRESS.md', '', '', 'yes'),
            ('docs/REPORT.md', '', '', 'yes'), ('governance/', 'record', '-', '-'),
            ('governance/CONSTRAINTS.md', '', '', 'yes'), ('governance/DECISIONS.md', '', '', 'yes'),
            ('project-governance/', 'record', '-', '-'), ('src/', 'runtime', 'runtime', '-')]
    PROFILES = {'version': 4, 'profiles': {'record-only': {'checks': [], 'limitations': 'Fixture.'}},
                'impact': {'version': 1, 'invariants': {}, 'symbol_maps': {}},
                'commit_metadata': {'version': 2, 'classes': ['record', 'governance', 'tooling', 'runtime'], 'subclasses': []}}

    def table(self):
        lines = [ac.HEADER, ac.SEPARATOR]
        for path, klass, boundary, reachable in self.ROWS:
            if klass:  # a complete row; the rows without a class inherit everything but Reachable from their folder
                cells = [klass, 'record-only', boundary, '-', '-', '-', reachable, '-']
            else:
                cells = ['', '', '', '', '', '', reachable, '']
            lines.append('| `' + path + '` | ' + ' | '.join(cells) + ' |')
        return '# Fixture classification\n\n' + '\n'.join(lines) + '\n'

    def build(self, keep_log):
        directory = tempfile.TemporaryDirectory(prefix='continuity-isolated-')
        self.addCleanup(directory.cleanup)
        root = Path(directory.name) / 'repo'
        built = build_fixture(root, keep_log=keep_log)
        files = {ac.TABLE: self.table(), ac.POLICY: json.dumps({'version': 4}), ac.PROFILES: json.dumps(self.PROFILES)}
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding='utf-8', newline='\n')
        env = {k: val for k, val in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_AUTHOR_NAME='Fixture', GIT_AUTHOR_EMAIL='fixture@example.test',
                   GIT_COMMITTER_NAME='Fixture', GIT_COMMITTER_EMAIL='fixture@example.test')
        for args in (('add', '-A'), ('commit', '-q', '-m', 'Layout')):
            done = subprocess.run(['git', '-C', str(root), *args], capture_output=True, env=env)
            self.assertEqual(done.returncode, 0, done.stderr.decode())
        checker = root / 'governance' / 'tools' / 'continuity'
        checker.mkdir(parents=True)
        for name in ('validate_continuity.py', 'artifact_classification.py'):
            shutil.copyfile(rp.ROOT / rp.TOOLS / 'continuity' / name, checker / name)
        (checker.parent / 'support').mkdir()
        shutil.copyfile(rp.ROOT / ac.PROCESS_HELPER, checker.parent / 'support' / 'processes.py')  # the checker runs Git through it
        return root, built

    def isolated(self, root):
        return subprocess.run([sys.executable, '-I', '-B', '-c', guard.CANDIDATE_CONTINUITY,
                               str(root / rp.VALIDATE_CONTINUITY), str(root)], capture_output=True, text=True,
                              timeout=300, cwd=root)

    def test_a_repository_that_keeps_a_log_is_checked_as_before(self):
        root, _ = self.build(keep_log=True)
        result = self.isolated(root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('PASS: candidate committed continuity', result.stdout)
        self.assertNotIn('keeps no devlog', result.stdout)

    def test_a_repository_that_keeps_no_log_needs_no_entry(self):
        root, _ = self.build(keep_log=False)
        result = self.isolated(root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('the project keeps no devlog', result.stdout)

    def test_the_same_repository_with_the_log_on_fails_without_the_entry(self):
        root, _ = self.build(keep_log=False)
        (root / ac.DEVLOG).write_text('{"enabled": true}\n', encoding='utf-8', newline='\n')
        (root / 'devlog').mkdir()
        (root / 'devlog' / 'README.md').write_text('# Logs\n', encoding='utf-8', newline='\n')
        result = self.isolated(root)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('exactly one indexed log', result.stderr)

    def test_the_isolated_checker_runs_the_verified_sources_and_never_a_cached_pyc(self):
        """-B stops Python writing the cache, not reading it: a valid .pyc beside a verified file must not run."""
        root, _ = self.build(keep_log=False)
        planted = compile('raise SystemExit("the planted pyc ran")\n', 'planted', 'exec')
        for name in (rp.VALIDATE_CONTINUITY, ac.CLASSIFICATION_PARSER, ac.PROCESS_HELPER):
            source = root / name
            stat = source.stat()
            cache = Path(importlib.util.cache_from_source(str(source)))
            cache.parent.mkdir(exist_ok=True)
            cache.write_bytes(importlib._bootstrap_external._code_to_timestamp_pyc(planted, int(stat.st_mtime), stat.st_size))
        result = self.isolated(root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('planted', result.stdout + result.stderr)


class LatestRuntimeCommitTest(unittest.TestCase):
    """The one definition of the latest runtime commit follows the table's resolution, not Git's reading of its rows."""
    VOCAB = {'profiles': {'p'}, 'invariants': set(), 'subclasses': set()}
    ROWS = [  # path, class, boundary: a file, a folder, a filter, a row nested in the folder and one nested in the filter
        ('app.py', 'runtime', 'runtime'), ('docs/', 'record', '-'), ('notes.md', 'record', '-'),
        ('svc/', 'runtime', 'runtime'), ('svc/docs/', 'record', '-'),
        ('fed/*.py', 'runtime', 'runtime'), ('fed/tests/*.py', 'tooling', '-')]

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='latest-runtime-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for command in (['init', '-b', 'main'], ['config', 'user.name', 'T'], ['config', 'user.email', 't@example.invalid']):
            self.git(*command)
        lines = [ac.HEADER, ac.SEPARATOR] + ['| `%s` | %s | p | %s | - | - | - | - | - |' % row for row in sorted(self.ROWS)]
        self.table = ac.Table.parse('\n'.join(lines) + '\n', self.VOCAB)

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.root), *args], check=True, capture_output=True).stdout.decode().strip()

    def commit(self, *names, remove=()):
        for name in names:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(name + ' ' + self.git('rev-list', '--all', '--count') + '\n')
        for name in remove:
            self.git('rm', '-q', '--', name)
        self.git('add', '-A')
        self.git('commit', '-qm', 'Change ' + ' '.join(names or remove))
        return self.git('rev-parse', 'HEAD')

    def latest(self, revision='HEAD'):
        return v.latest_runtime_commit(self.root, revision, self.table)

    def test_prefixes_are_literal_folders_and_files_of_the_runtime_rows_only(self):
        self.assertEqual(self.table.boundary_prefixes('runtime'), ['app.py', 'fed/', 'svc/'])
        self.assertEqual(self.table.boundary_paths('runtime'), ['app.py', 'fed/*.py', 'svc'])

    def test_a_filter_row_matches_at_any_depth_and_a_file_row_exactly(self):
        self.commit('notes.md')
        self.assertEqual(self.latest(), '')  # no runtime commit yet
        first = self.commit('app.py')
        self.assertEqual(self.latest(), first)
        deep = self.commit('fed/a/b/c.py')
        self.assertEqual(self.latest(), deep)
        self.commit('fed/readme.txt', 'notes.md')  # a suffix the filter does not take, below the filter's folder
        self.assertEqual(self.latest(), deep)

    def test_the_old_literal_pathspec_log_misses_what_the_table_resolves(self):
        first = self.commit('app.py')
        deep = self.commit('fed/x/y.py')
        self.assertEqual(self.git('--literal-pathspecs', 'log', '-1', '--format=%H', 'HEAD', '--', 'app.py', 'fed/*.py', 'svc'),
                         first)
        self.assertEqual(self.latest(), deep)

    def test_a_row_nested_inside_a_runtime_folder_or_filter_takes_its_paths_out(self):
        runtime = self.commit('svc/main.py', 'fed/a.py')
        self.commit('svc/docs/guide.md', 'fed/tests/t.py', 'fed/tests/deeper/u.py')
        self.assertEqual(self.latest(), runtime)
        both = self.commit('svc/docs/guide.md', 'svc/other.go')  # one runtime path is enough
        self.assertEqual(self.latest(), both)

    def test_a_deleted_or_renamed_away_runtime_path_counts(self):
        self.commit('fed/a.py', 'svc/docs/x.md')
        self.git('mv', 'fed/a.py', 'svc/docs/a.md')
        self.git('commit', '-qm', 'Move a runtime file out of the runtime space')
        moved = self.git('rev-parse', 'HEAD')
        self.assertEqual(self.latest(), moved)
        removed = self.commit(remove=['svc/docs/x.md'])  # a deletion of a non-runtime path is not runtime
        self.assertEqual(self.latest(), moved)
        self.assertNotEqual(removed, moved)

    def test_a_merge_does_not_hide_a_newer_runtime_commit_of_the_other_side(self):
        """Git's default history simplification follows one parent of a merge that matches it on the selected paths."""
        self.commit('fed/base.py')
        self.git('checkout', '-q', '-b', 'side')
        side = self.commit('fed/side.py')
        self.git('checkout', '-q', 'main')
        self.commit('docs/main.md')
        self.git('merge', '-q', '-s', 'ours', '--no-edit', 'side')
        self.assertEqual(self.latest(), side)

    def test_the_revision_is_honoured_and_a_bad_one_refuses(self):
        first = self.commit('fed/a.py')
        self.commit('svc/b.go')
        self.assertEqual(self.latest(first), first)
        with self.assertRaisesRegex(ValueError, 'Git evidence unavailable'):
            self.latest('no-such-revision')

    def test_a_long_history_is_read_only_as_far_as_the_answer(self):
        self.commit('fed/a.py')
        runtime = self.commit('fed/b.py')
        for number in range(30):
            self.commit('docs/n%d.md' % number)
        self.assertEqual(self.latest(), runtime)
        with patch.object(v.subprocess, 'Popen', wraps=v.subprocess.Popen) as popen:
            self.assertEqual(self.latest(), runtime)
        logs = [call for call in popen.call_args_list if call.args[0][0] == 'git']  # on Windows the early stop runs taskkill too
        self.assertEqual(len(logs), 1)  # one log, filtered to the runtime rows; documents never enter the stream

    def test_the_validator_and_the_table_agree_on_the_checkpoint(self):
        """verify_repository compares the progress checkpoint with this same function, so a filter-only runtime commit is
        the current checkpoint and an older file-row commit is stale."""
        file_commit = self.commit('app.py')
        filter_commit = self.commit('fed/z/a.py')
        self.assertNotEqual(file_commit, filter_commit)
        self.assertEqual(self.latest(), filter_commit)
        self.assertTrue(v.is_runtime_path(self.table, 'fed/z/a.py'))
        self.assertFalse(v.is_runtime_path(self.table, 'fed/tests/a.py'))
        self.assertFalse(v.is_runtime_path(self.table, 'svc/docs/a.py'))


# The tests of the process helper (governance/tools/support/processes.py) live here, beside its main user: a change to the
# helper selects this folder's tests and no file of governance/tests/support/.
LAUNCHER = 'import subprocess, sys\nsys.exit(subprocess.call([sys.executable, "-I", "-B", sys.argv[1]]))\n'
CHILD_START = 'import os, pathlib, sys, time\npathlib.Path(%r).write_text(str(os.getpid()))\n'
ONE_RUNTIME_COMMIT_THEN_MORE = '''
out = sys.stdout.buffer
try:
    out.write(b'\\x01' + b'a' * 40 + b'\\0\\napp.py\\0')
    filler = (b'\\x01' + b'b' * 40 + b'\\0\\nnotes.md\\0') * 2000
    while True:  # a long log that fills the pipe, as git does when it is stopped before its end
        out.write(filler)
        out.flush()
except BaseException:
    os._exit(0)
'''
HOLD_THE_PIPES = 'time.sleep(60)\n'
# A command that uses the helper itself, as a prepare run by release readiness does: argv[1] is the repository root, and
# the rest is the command it runs, with its output inherited.
NESTED_RUN = ('import sys\nsys.path.insert(0, sys.argv[1])\nfrom governance.tools.support import processes\n'
              'processes.run(sys.argv[2:], timeout=60)\n')


def fake_launcher(folder, child):
    """The command of a stand-in for a Windows launcher such as Git for Windows' cmd\\git.exe: it starts `child` (Python
    source) as its own child, which inherits the standard output and error, and waits for it. Killing the launcher alone
    leaves the child running with the pipes open. The child writes its pid to `pid` in the folder first."""
    folder = Path(folder)
    (folder / 'launcher.py').write_text(LAUNCHER, encoding='utf-8')
    (folder / 'child.py').write_text(CHILD_START % str(folder / 'pid') + child, encoding='utf-8')
    return (sys.executable, '-I', '-B', str(folder / 'launcher.py'), str(folder / 'child.py'))


class LauncherTest(unittest.TestCase):
    """A stop, a timeout or a stall never becomes a hang when the command is a launcher whose child holds the pipes."""
    BOUND = 30  # seconds a call may take before the test fails instead of hanging

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='launcher-')
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.addCleanup(self.end_child)
        environment = patch.dict(os.environ)  # run by release readiness, this process carries the group mark: drop it
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop(processes.GROUP_MARK, None)

    def end_child(self):
        try:
            os.kill(int((self.folder / 'pid').read_text()), signal.SIGTERM)
        except (OSError, ValueError):
            pass

    def bounded(self, call):
        """The call's result, or the error it raised; the test fails if it has not returned within BOUND seconds."""
        outcome = {}

        def target():
            try:
                outcome['result'] = call()
            except BaseException as error:  # handed to the test thread
                outcome['error'] = error
        thread = threading.Thread(target=target, daemon=True)
        started = time.monotonic()
        thread.start()
        thread.join(self.BOUND)
        self.assertFalse(thread.is_alive(), 'still waiting after %d s: the call hangs' % self.BOUND)
        return outcome, time.monotonic() - started

    def test_the_latest_runtime_commit_is_found_through_a_launcher_that_keeps_writing(self):
        """The adopter's case: git from PowerShell is cmd\\git.exe, and the early stop killed only the launcher."""
        table = ac.Table.parse('\n'.join([ac.HEADER, ac.SEPARATOR, '| `app.py` | runtime | p | runtime | - | - | - | - | - |'])
                               + '\n', LatestRuntimeCommitTest.VOCAB)
        with patch.object(v, 'GIT', fake_launcher(self.folder, ONE_RUNTIME_COMMIT_THEN_MORE)):
            outcome, _ = self.bounded(lambda: v.latest_runtime_commit(self.folder, 'HEAD', table))
        self.assertNotIn('error', outcome)
        self.assertEqual(outcome['result'], 'a' * 40)

    def test_a_timeout_raises_instead_of_waiting_for_a_held_pipe(self):
        with patch.object(processes, 'STOP_SECONDS', 3):
            outcome, took = self.bounded(lambda: processes.run(fake_launcher(self.folder, HOLD_THE_PIPES),
                                                               capture_output=True, timeout=1))
        self.assertIsInstance(outcome.get('error'), subprocess.TimeoutExpired)
        self.assertLess(took, 15)

    def test_an_input_the_child_never_reads_does_not_hold_the_timeout(self):
        """The input is written on its own thread: a reviewer CLI that never reads its brief still times out."""
        with patch.object(processes, 'STOP_SECONDS', 3):
            outcome, took = self.bounded(lambda: processes.run(fake_launcher(self.folder, HOLD_THE_PIPES),
                                                               input=b'x' * 4_000_000, capture_output=True, timeout=1))
        self.assertIsInstance(outcome.get('error'), subprocess.TimeoutExpired)
        self.assertLess(took, 15)

    @unittest.skipIf(processes.WINDOWS, 'on Windows a timed-out communicate returns none of the output read so far')
    def test_output_printed_before_a_held_pipe_is_kept_on_the_timeout(self):
        """A reviewer that printed its answer and left a child holding the pipe: the answer reaches the caller. Only the
        launcher is stopped, as for a descendant that left the process group, so the pipe stays held."""
        child = 'sys.stdout.write("the answer\\n")\nsys.stdout.flush()\n' + HOLD_THE_PIPES
        with patch.object(processes, 'STOP_SECONDS', 1), patch.object(processes, 'end_tree', lambda process: process.kill()):
            outcome, _ = self.bounded(lambda: processes.run(fake_launcher(self.folder, child), capture_output=True,
                                                            timeout=2))
        self.assertIsInstance(outcome.get('error'), subprocess.TimeoutExpired)
        self.assertIn(b'the answer', outcome['error'].stdout or b'')

    @unittest.skipIf(processes.WINDOWS, 'the process group is POSIX; on Windows taskkill /T ends the tree')
    def test_a_timeout_ends_the_launchers_child_through_its_process_group(self):
        """A check's git or test subprocess does not run on after the limit: the pipe it held is released at once."""
        with patch.object(processes, 'STOP_SECONDS', 5):
            outcome, took = self.bounded(lambda: processes.run(fake_launcher(self.folder, HOLD_THE_PIPES),
                                                               capture_output=True, timeout=1))
        self.assertIsInstance(outcome.get('error'), subprocess.TimeoutExpired)
        self.assertLess(took, 5)  # a held pipe would have kept the second wait to its bound
        child = int((self.folder / 'pid').read_text())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            self.fail('the launcher\'s child (pid %d) is still running after the timeout' % child)

    @unittest.skipIf(processes.WINDOWS, 'the process group is POSIX; on Windows taskkill /T ends the tree')
    def test_a_timeout_ends_what_a_nested_use_of_the_helper_started(self):
        """Release readiness runs a prepare through the helper, which runs its checks through it: the outer stop ends
        the checks and their children too."""
        (self.folder / 'outer.py').write_text(NESTED_RUN, encoding='utf-8')
        root = str(Path(processes.__file__).resolve().parents[3])
        outer = (sys.executable, '-B', str(self.folder / 'outer.py'), root, *fake_launcher(self.folder, HOLD_THE_PIPES))
        with patch.object(processes, 'STOP_SECONDS', 5):
            def nested():
                started = processes.Stream(outer)  # the outer command; stopped below once the innermost child runs
                deadline = time.monotonic() + self.BOUND
                while not (self.folder / 'pid').is_file() and time.monotonic() < deadline:
                    time.sleep(0.05)
                return started.finish(stop=True)
            outcome, took = self.bounded(nested)
        self.assertNotIn('error', outcome)
        self.assertLess(took, self.BOUND)
        child = int((self.folder / 'pid').read_text())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            self.fail('the nested launcher\'s child (pid %d) is still running after the outer stop' % child)

    def test_a_child_that_outlives_the_stop_fails_naming_the_command_and_its_pid(self):
        """As if the tree could not be ended: only the launcher is killed and the child keeps the pipes."""
        stream = processes.Stream(fake_launcher(self.folder, HOLD_THE_PIPES))
        deadline = time.monotonic() + self.BOUND
        while not (self.folder / 'pid').is_file() and time.monotonic() < deadline:  # the child holds the pipes now
            time.sleep(0.05)
        with patch.object(processes, 'end_tree', lambda process: process.kill()):
            outcome, _ = self.bounded(lambda: stream.finish(stop=True, bound=1))
        error = outcome.get('error')
        self.assertIsInstance(error, processes.StallError)
        self.assertIn('(pid %d) did not exit' % stream.process.pid, str(error))
        self.assertIn('after the early stop', str(error))
        self.assertIn(Path(sys.executable).name, str(error))


class FakeChild:
    """A started child as end_tree sees it: its pid, whether it was reaped, and the kill it received."""

    def __init__(self, own_group, returncode=None):
        self.pid, self.own_group, self.returncode, self.killed = 4242, own_group, returncode, False

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True


class ProcessGroupTest(unittest.TestCase):
    """The POSIX branch, run on every system with stand-ins: a child starts in a session of its own, and a stop ends its
    process group. The real group is ended by LauncherTest where the system is POSIX."""

    def posix(self, group=7, session=7):
        """As on POSIX: os.killpg, os.getpgid, os.getsid and signal.SIGKILL are stand-ins (Windows has none of them), this
        process carries no group mark, and taskkill must not run."""
        killpg = patch.object(os, 'killpg', create=True).start()
        patch.object(os, 'getpgid', lambda pid: group, create=True).start()
        patch.object(os, 'getsid', lambda pid: session, create=True).start()
        patch.object(signal, 'SIGKILL', 9, create=True).start()
        patch.object(processes, 'WINDOWS', False).start()
        patch.dict(os.environ).start()
        os.environ.pop(processes.GROUP_MARK, None)
        self.addCleanup(patch.stopall)
        self.taskkill = patch.object(processes.subprocess, 'run').start()
        return killpg

    def started(self, *args, **kwargs):
        """The keyword arguments that start passed to Popen, and the process it returned."""
        with patch.object(processes.subprocess, 'Popen') as popen:
            popen.return_value = FakeChild(own_group=None)
            child = processes.start(['git', 'log'], *args, **kwargs)
        return popen.call_args.kwargs, child

    def test_a_posix_child_starts_in_a_session_of_its_own_marked_and_leads_its_group(self):
        self.posix()
        kwargs, child = self.started(cwd='x', env={'A': 'b'})
        self.assertEqual(kwargs, {'cwd': 'x', 'start_new_session': True, 'env': {'A': 'b', processes.GROUP_MARK: '1'}})
        self.assertTrue(child.own_group)
        kwargs, _ = self.started()
        self.assertEqual(kwargs['env'][processes.GROUP_MARK], '1')
        self.assertEqual(kwargs['env']['PATH'], os.environ['PATH'])  # the inherited environment, with the mark added

    def test_a_child_kept_in_the_callers_group_by_the_caller_is_not_marked(self):
        self.posix()
        kwargs, child = self.started(start_new_session=False)
        self.assertEqual(kwargs, {'start_new_session': False})
        self.assertFalse(child.own_group)

    def test_a_nested_command_keeps_its_child_in_the_group_the_helper_made(self):
        """Release readiness runs a prepare through the helper, and the prepare runs its checks: the outer stop must end
        them too, so the prepare's children stay in its group, marked, and only the direct child is killed on a stop."""
        killpg = self.posix(group=7, session=7)
        os.environ[processes.GROUP_MARK] = '1'
        kwargs, child = self.started()
        self.assertFalse(kwargs['start_new_session'])
        self.assertEqual(kwargs['env'][processes.GROUP_MARK], '1')
        self.assertFalse(child.own_group)
        processes.end_tree(child)
        killpg.assert_not_called()
        self.assertTrue(child.killed)

    def test_a_marked_process_in_a_group_of_its_own_making_starts_a_new_session(self):
        """The mark alone is not enough: a descendant that left the helper's group is not reached by its stop."""
        self.posix(group=8, session=7)
        os.environ[processes.GROUP_MARK] = '1'
        kwargs, child = self.started()
        self.assertTrue(kwargs['start_new_session'])
        self.assertTrue(child.own_group)

    def test_an_interrupt_while_the_input_is_handed_over_ends_the_tree(self):
        """Ctrl-C no longer reaches a child in a session of its own, so no step after the start may skip the stop."""
        child = FakeChild(own_group=True)
        child.stdin = None
        with patch.object(processes, 'start', return_value=child), \
                patch.object(processes, 'end_tree') as end_tree, \
                patch.object(processes.threading, 'Thread', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                processes.run(['codex', 'exec'], input=b'brief', timeout=5)
        end_tree.assert_called_with(child)

    def test_a_ctrl_c_during_the_start_is_held_until_the_stop_is_armed(self):
        """A Ctrl-C that arrives while the child starts is delivered once the handler that ends the tree is in place,
        and the previous handler is back afterwards. The test sets Python's own Ctrl-C handler itself: a process started
        in the background by a shell without job control inherits SIGINT as ignored, and the held Ctrl-C would then be
        dropped, as it would have been without the hold."""
        self.posix()
        inherited = signal.signal(signal.SIGINT, signal.default_int_handler)
        if inherited is not None:  # None: a handler Python did not install, which cannot be put back
            self.addCleanup(signal.signal, signal.SIGINT, inherited)
        child = FakeChild(own_group=True)

        def interrupted_start(argv, **kwargs):
            signal.raise_signal(signal.SIGINT)  # as if Ctrl-C came right after Popen returned
            return child
        with patch.object(processes, 'start', interrupted_start), patch.object(processes, 'end_tree') as end_tree:
            with self.assertRaises(KeyboardInterrupt):
                processes.run(['git', 'status'], timeout=5)
        end_tree.assert_called_with(child)
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)

    def test_no_ctrl_c_is_held_outside_the_main_thread_or_on_windows(self):
        outcome = []
        thread = threading.Thread(target=lambda: outcome.append(processes.hold_interrupts()))
        with patch.object(processes, 'WINDOWS', False):
            thread.start()
            thread.join(5)
        self.assertEqual(outcome, [None])
        with patch.object(processes, 'WINDOWS', True):
            self.assertIsNone(processes.hold_interrupts())

    def test_a_windows_child_starts_as_before(self):
        with patch.object(processes, 'WINDOWS', True), patch.object(processes.subprocess, 'Popen') as popen:
            popen.return_value = FakeChild(own_group=None)
            child = processes.start(['git', 'log'])
        self.assertEqual(popen.call_args.kwargs, {})
        self.assertFalse(child.own_group)

    def test_run_and_the_stream_start_their_child_through_start(self):
        started = FakeChild(own_group=True, returncode=0)
        started.communicate = lambda timeout=None: (b'out', b'')
        with patch.object(processes, 'start', return_value=started) as start:
            self.assertEqual(processes.run(['git', 'status'], timeout=5).stdout, b'out')
            self.assertEqual(start.call_args.args, (['git', 'status'],))
        stream_child = FakeChild(own_group=True)
        stream_child.stderr = type('Pipe', (), {'read': lambda self: b''})()
        with patch.object(processes, 'start', return_value=stream_child) as start:
            processes.Stream(['git', 'log']).reader.join(5)
        self.assertEqual(start.call_args.kwargs, {'stdin': subprocess.DEVNULL, 'stdout': subprocess.PIPE,
                                                  'stderr': subprocess.PIPE})

    def test_a_stop_ends_the_process_group_then_the_child(self):
        killpg = self.posix()
        child = FakeChild(own_group=True)
        processes.end_tree(child)
        killpg.assert_called_once_with(4242, 9)
        self.assertTrue(child.killed)
        self.taskkill.assert_not_called()

    def test_a_reaped_child_is_not_signalled_because_its_group_id_may_be_reused(self):
        killpg = self.posix()
        child = FakeChild(own_group=True, returncode=0)
        processes.end_tree(child)
        killpg.assert_not_called()
        self.assertFalse(child.killed)

    def test_a_group_that_cannot_be_signalled_still_kills_the_child(self):
        killpg = self.posix()
        for error in (ProcessLookupError, PermissionError):
            killpg.side_effect = error
            child = FakeChild(own_group=True)
            processes.end_tree(child)
            self.assertTrue(child.killed)

    def test_a_child_outside_a_group_of_its_own_is_killed_alone(self):
        """A caller that kept the child in its own group: signalling that group would stop the caller too."""
        killpg = self.posix()
        child = FakeChild(own_group=False)
        processes.end_tree(child)
        killpg.assert_not_called()
        self.assertTrue(child.killed)
        self.taskkill.assert_not_called()


if __name__ == '__main__':
    unittest.main()
