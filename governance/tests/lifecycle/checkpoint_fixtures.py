"""Shared fixtures of the checkpoint tool tests: a disposable repository with a minimal artifact classification
table, and the transaction helpers the test modules reuse. It holds no tests, and discovery never loads it as a
test module (its name does not start with test_)."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from governance.tools.continuity import artifact_classification as ac
import checkpoint as c

# The fixture repositories classify their paths with a real, minimal artifact classification table.
FIXTURE_ROWS = [  # (path, class, profile, boundary), sorted by path
    ('a.txt', 'tooling', 'test', '-'),
    ('b.txt', 'tooling', 'test', '-'),
    ('devlog/*.md', 'record', 'test', '-'),
    ('docs/*.md', 'governance', 'test', '-'),
    ('frozen/', 'governance', 'test', 'frozen'),
    ('new-component/*.txt', 'tooling', 'test', '-'),
    ('runtime.txt', 'runtime', 'test', 'runtime'),
    ('scripts/*.sh', 'tooling', 'test', '-'),
    ('scripts/plain-tool', 'tooling', 'test', '-'),
    ('scripts/run-tool', 'tooling', 'test', '-'),
    ('governance/tools/*.py', 'tooling', 'test', '-'),
]
FIXTURE_ROWS.sort()  # the table parser requires ASCII ordinal order


CONTRACT_WITH_FACT = '{"version": 1, "facts": {"implementation_checkpoint": {}}}\n'


def fixture_table(rows=None):
    lines = ['# Fixture classification', '', ac.HEADER, ac.SEPARATOR]
    lines += ['| `%s` | %s | %s | %s | - | - | - | - | - |' % row for row in (rows or FIXTURE_ROWS)]
    return '\n'.join(lines) + '\n'


def ignore_local_folder(tool):
    """Ignore the machine-local .local folder of the fixture repository without touching any tracked file."""
    (tool.common / 'info').mkdir(exist_ok=True)
    with (tool.common / 'info' / 'exclude').open('a', newline='\n') as stream:
        stream.write('/.local/\n')


def build_runtime_repository(root):
    """Real continuity, overlay-only facts, frozen content and indexed runtime logs; disposable gates only."""
    from governance.tests.continuity import test_continuity as continuity_fixtures
    checkpoint, _, _ = continuity_fixtures.build_fixture(root)
    # Only this disposable repository gets an identity. Checkpoint's environment stays free of GIT_* overrides.
    for key, value in (('user.name', 'Fixture'), ('user.email', 'fixture@example.invalid')):
        subprocess.run(['git', '-C', str(root), 'config', '--local', key, value], check=True, capture_output=True)
    shutil.copytree(Path(c.__file__).parent, root / 'governance/tools', dirs_exist_ok=True)
    (root / 'governance/__init__.py').write_text('', encoding='utf-8')
    contract = json.loads((root / ac.CONTRACT).read_text(encoding='utf-8'))
    overlay = {key: contract.pop(key) for key in ('facts', 'completion_evidence_fact')}
    overlay['version'] = 1
    contract['facts'] = {}
    (root / ac.CONTRACT).write_text(json.dumps(contract), encoding='utf-8')
    (root / ac.PROJECT_CONTRACT).write_text(json.dumps(overlay), encoding='utf-8')
    (root / '.gitignore').write_text('/.local/\n__pycache__/\n', encoding='utf-8')
    rows = [('.gitignore', 'tooling', 'test', '-'), ('AGENTS.md', 'governance', 'test', '-'),
            ('README.md', 'record', 'test', '-'), ('contracts/', 'governance', 'test', 'frozen'),
            ('devlog/', 'record', 'test', '-'), ('docs/', 'record', 'test', '-'),
            ('governance/', 'tooling', 'test', '-'), ('project-governance/', 'tooling', 'test', '-'),
            ('src/', 'runtime', 'test', 'runtime')]
    (root / ac.TABLE).write_text(fixture_table(sorted(rows)), encoding='utf-8')
    policy = {'version': 4, 'prohibited_components': ['.git', 'tmp', '__pycache__'],
              'required_checks': ['continuity'], 'commands': {
                  'continuity': ['{python}', '-B', 'governance/tools/validate_continuity.py'],
                  'runtime-fixture': ['{python}', '-B', '-c', 'print("fixture runtime gate PASS")']}}
    profiles = {'version': 4, 'profiles': {'test': {
        'checks': [{'id': name, 'argv': argv} for name, argv in policy['commands'].items()],
        'runtime_checks': ['runtime-fixture'], 'limitations': 'Synthetic runtime gate; real continuity and Git.'}},
        'impact': {'version': 1, 'invariants': {}, 'symbol_maps': {}},
        'commit_metadata': {'version': 2, 'classes': ['record', 'governance', 'tooling', 'runtime'], 'subclasses': []}}
    for name, value in ((ac.POLICY, policy), (ac.PROFILES, profiles)):
        (root / name).write_text(json.dumps(value), encoding='utf-8')
    tool = c.Checkpoint(root)
    tool.git('add', '-A')
    tool.git('commit', '-qm', 'Configure overlay fixture')
    return checkpoint


class CheckpointFixture(unittest.TestCase):
    """A disposable fixture repository with one changed file; a test class inherits it, or builds one and calls
    setUp, to prepare, approve and commit transactions in it."""

    def setUp(self):
        environment = patch.dict(os.environ, {k: v for k, v in os.environ.items()
                                             if not k.startswith('GIT_')}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.temp = tempfile.TemporaryDirectory(prefix='checkpoint-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'repo'
        self.root.mkdir()
        self.git('init', '-b', 'main')
        self.git('config', 'user.name', 'Isolated Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'core.autocrlf', 'true')
        (self.root / 'governance' / 'tools').mkdir(parents=True, exist_ok=True)
        (self.root / 'governance' / 'config').mkdir(parents=True, exist_ok=True)
        for name in (*c.DRIVER_MODULES, 'lifecycle/commit_metadata'):  # the facade and its four components are the driver
            (self.root / 'governance' / 'tools' / (name + '.py')).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(c.__file__).parent / (name + '.py'), self.root / 'governance' / 'tools' / (name + '.py'))
        self.policy = {'version': 4, 'prohibited_components': ['.git', 'work', 'tmp', '__pycache__'],
                       'required_checks': ['continuity', 'regressions'],
                       'commands': {
                           'continuity': ['{python}', '-B', '-c', 'print("PASS")'],
                           'regressions': ['{python}', '-B', '-c', 'print("tests PASS")']}}
        self.profiles = {'version': 4, 'profiles': {'test': {
            'checks': [{'id': name, 'argv': argv} for name, argv in self.policy['commands'].items()],
            'limitations': 'Disposable fixture commands only.', 'runtime_checks': ['regressions']}},
            'impact': {'version': 1, 'invariants': {}, 'symbol_maps': {}},
            'commit_metadata': {'version': 2, 'classes': ['record', 'governance', 'tooling', 'runtime'],
                                'subclasses': []}}
        (self.root / 'governance').mkdir(exist_ok=True)
        (self.root / c.TABLE).write_text(fixture_table(), encoding='utf-8', newline='\n')
        self.write_json(c.POLICY, self.policy)
        self.write_json(c.PROFILES, self.profiles)
        for name in ('a.txt', 'b.txt', 'runtime.txt'):
            (self.root / name).write_text('old\n')
        (self.root / '.gitignore').write_text('ignored/\n__pycache__/\ntmp/\n')
        self.git('add', '--', 'a.txt', 'b.txt', 'runtime.txt', '.gitignore', 'governance')
        self.git('commit', '-m', 'Initial fixture')
        self.parent = self.git('rev-parse', 'HEAD').strip()
        self.message = Path(self.temp.name) / 'message.txt'
        self.message.write_bytes(b'Exact subject\n\nBody with trailing spaces  \n# literal comment\n\n')
        (self.root / 'a.txt').write_text('new\n')
        self.tool = c.Checkpoint(self.root)
        ignore_local_folder(self.tool)
        # Synthetic transaction fixtures declare project-evidence stand-ins here.
        self.checkpoint_gate = patch.object(c.Checkpoint, 'committed_checkpoint', autospec=True,
            side_effect=lambda tool: tool.git('log', '-1', '--format=%H', 'HEAD', '--', 'runtime.txt').decode().strip())
        self.checkpoint_gate.start()
        self.addCleanup(self.checkpoint_gate.stop)
        self.durable_gate = patch.object(c.Checkpoint, 'durable_continuity', return_value=None)
        self.durable_gate.start()
        self.addCleanup(self.durable_gate.stop)

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args], stderr=subprocess.PIPE).decode()

    def write_json(self, name, value):
        (self.root / name).write_text(json.dumps(value), encoding='utf-8')

    def prepare(self, manifest=None):
        return self.tool.prepare(manifest or ['a.txt'], self.message, 'test', self.parent,
                                 'refs/heads/main', 'Lead developer delegated this exact fixture scope')

    def approve(self):
        with redirect_stdout(io.StringIO()):
            return self.tool.approve(lambda prompt: prompt.split('Type exactly: ')[1].split('\n')[0])

    def ready(self):
        self.prepare()
        self.approve()

    def consent(self, presented, response='APPROVE', source='active-task-user', channel='text-token',
                decision=None, turn='fixture-user-turn-2'):
        return {'source': source, 'conversation_id': 'disposable-active-task',
                'user_message_id': turn, 'channel': channel, 'response': response,
                'decision': decision or ('reject' if 'reject' in response.casefold() else 'approve'),
                'transaction_id': presented['transaction_id'],
                'prepared_sha256': presented['prepared_sha256']}
