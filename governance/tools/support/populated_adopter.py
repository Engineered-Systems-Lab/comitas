"""A synthetic adopter with a populated project side, upgraded from a prior release to the candidate (release readiness).

Comitas ships its own project side nearly empty, so neither main nor a fresh copy exercises the overlay of a real project:
every defect that reached adopters after 0.6.0, 0.6.1, 0.9.2 and 0.10.1 needed project data to show. This module builds
that data, synthetic and generic, in a scratch folder: the prior release exported and adopted as in route B, then

- project profiles `app-runtime` and `app-tools`, a project impact invariant `app-cli` with a project command, a
  narrowable check, project selector expectations and a project `executable_paths` glob;
- a runtime filter row (`src/app/*.py`) with a runtime commit and its recorded implementation checkpoint (Progress row,
  devlog entry, reconstruction-contract fact);
- an old commit whose Subclass names a check id, and the project's declared history exception for it.

It checks the fixture at the prior release (reported only: a failure there is a defect of the prior or of the fixture),
replaces `governance/` with the candidate's as phase 6 of the project lifecycle says, sets the executable bit the policies
name, runs the Migration-note script when one is given, commits, and checks again (these results gate). Both times it runs
continuity, the conformance folder, the history test, every present extension's readiness commands and the selection of a
runtime and a tooling path. With the candidate it also opens a mission in the adopter and prepares, validate-only, one
tooling change and one runtime change, then abandons them: the preparation gate that refused every prepare in 0.9.2.
"""
from fnmatch import fnmatch
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tarfile

from governance.tools.support.release_check import (CONFORMANCE, CONTINUITY, HISTORY, Refused, environment, export,
                                                    git, readiness_commands)

MISSION = 'release-check-fixture'
WORKER = 'release check fixture'
ROWS = (
    '| `bin/` | tooling | app-tools | - | - | app-cli | - | - | - |',
    '| `src/app/*.py` | runtime | app-runtime | runtime | - | - | - | - | - |',
    '| `tests/app/*.py` | tooling | app-tools | - | - | app-cli | - | - | - |',
)
SELECTED = ('src/app/main.py', 'bin/app')


def make_executable(root, path):
    """Set the executable bit in the index and on the disk, so that a later `git add -A` keeps it where core.filemode
    is true (Windows ignores the bits on the disk)."""
    target = Path(root) / path
    target.chmod(target.stat().st_mode | 0o111)
    git(root, 'update-index', '--chmod=+x', path)


def message(subject, klass, subclass=None):
    lines = [subject, '', '## Readiness fixture', '- ' + subject + '.', '', 'Class: ' + klass]
    if subclass:
        lines.append('Subclass: ' + subclass)
    return '\n'.join(lines + ['Worker: ' + WORKER, ''])


def commit(root, subject, klass, subclass=None):
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '--no-verify', '--cleanup=verbatim', '-F', '-', identity=True,
        data=message(subject, klass, subclass).encode('utf-8'))
    return git(root, 'rev-parse', 'HEAD')


def setup(root, argv):
    """A fixture step that must succeed; its failure is a broken fixture, not a finding."""
    result = subprocess.run([sys.executable if p == '{python}' else p for p in argv], cwd=str(root), capture_output=True,
                            env=environment())
    if result.returncode != 0:
        raise Refused('fixture step failed: ' + ' '.join(argv) + '\n' + result.stdout.decode('utf-8', 'replace')
                      + result.stderr.decode('utf-8', 'replace'))
    return result.stdout.decode('utf-8', 'replace')


def write(root, relative, text):
    path = Path(root) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')


def add_rows(root):
    """The project rows, merged into the project table's first table in byte order of their paths."""
    path = Path(root) / 'project-governance/ARTIFACT-CLASSIFICATION.md'
    lines = path.read_text(encoding='utf-8').split('\n')
    start = next(i for i, line in enumerate(lines) if line.startswith('| ---'))
    width = lines[start].count('|') - 1
    end = start + 1
    while end < len(lines) and lines[end].startswith('|'):
        end += 1
    rows = [row[:-1] + ' -' * (width - 9) + ' |' if width > 9 else row for row in ROWS]
    body = sorted(lines[start + 1:end] + rows, key=lambda row: row.split('`')[1].encode('utf-8'))
    path.write_text('\n'.join(lines[:start + 1] + body + lines[end:]), encoding='utf-8', newline='\n')


def populate(root):
    """The project side: rows, policy, profiles, expectations and the three project files they name."""
    agents = Path(root) / 'AGENTS.md'
    agents.write_text(agents.read_text(encoding='utf-8').replace(
        'Replace this with a sentence or two about your project.',
        'Synthetic adopter used by release readiness to check a populated upgrade.'), encoding='utf-8', newline='\n')
    write(root, 'bin/app', '#!/bin/sh\necho app\n')
    write(root, 'src/app/main.py', 'def main():\n    return 0\n')
    write(root, 'tests/app/test_app.py',
          'import unittest\n\n\nclass AppTest(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n')
    add_rows(root)
    python = '{python}'
    continuity = [python, '-B', 'governance/tools/validate_continuity.py']
    commands = {'app-offline': [python, '-B', '-c', 'print("app-offline")'],
                'app-cli-tests': [python, '-B', '-m', 'unittest', 'discover', '-s', 'tests/app', '-p', 'test_*.py'],
                'app-lint': [python, '-B', '-c', 'print("app-lint")']}
    policy = {'version': 4, 'commands': commands, 'executable_paths': ['bin/*']}
    profiles = {'version': 4, 'profiles': {
        'app-runtime': {'limitations': 'Synthetic component evidence only.', 'runtime_checks': ['app-offline'],
                        'checks': [{'id': 'continuity', 'argv': continuity},
                                   {'id': 'app-offline', 'argv': commands['app-offline']}]},
        'app-tools': {'limitations': 'Synthetic project tooling.', 'narrowable': ['app-lint'],
                      'checks': [{'id': 'continuity', 'argv': continuity},
                                 {'id': 'app-cli-tests', 'argv': commands['app-cli-tests']},
                                 {'id': 'app-lint', 'argv': commands['app-lint']}]}},
        'impact': {'invariants': {'app-cli': {'groups': ['app-cli-tests']}}}}
    expectations = {'version': 1, 'expectations': [
        {'paths': 'src/app/*.py', 'selects': ['continuity', 'app-offline'], 'never': ['app-cli-tests'],
         'why': 'runtime gates only'},
        {'paths': 'bin/*', 'selects': ['continuity', 'app-cli-tests'], 'never': ['app-offline'], 'why': 'cli invariant'}]}
    for name, data in (('checkpoint-policy.json', policy), ('checkpoint-profiles.json', profiles),
                       ('selector-expectations.json', expectations)):
        write(root, 'project-governance/config/' + name, json.dumps(data, indent=2) + '\n')


def commit_minute(root, sha, pattern):
    seconds = int(git(root, 'log', '-1', '--format=%ct', sha))
    return datetime.fromtimestamp(seconds, timezone.utc).strftime(pattern)


def record_runtime_checkpoint(root, runtime):
    """The recovery chain for the runtime commit: contract fact, Progress row, devlog entry and its index line."""
    contract_path = Path(root) / 'project-governance/config/reconstruction-contract.json'
    contract = json.loads(contract_path.read_text(encoding='utf-8'))
    contract['facts']['implementation_checkpoint'] = {
        'source': 'docs/PROGRESS.md#recovery-facts', 'pattern': '^\\| implementation_checkpoint \\| ([0-9a-f]{40}) \\|$',
        'type': 'string'}
    write(root, contract_path.relative_to(root).as_posix(), json.dumps(contract, indent=2) + '\n')
    progress = Path(root) / 'docs/PROGRESS.md'
    text = progress.read_text(encoding='utf-8')
    after = text.index('\n', text.index('| next_authorized_action |')) + 1
    progress.write_text(text[:after] + '| implementation_checkpoint | ' + runtime + ' |\n' + text[after:],
                        encoding='utf-8', newline='\n')
    name = commit_minute(root, runtime, '%Y-%m-%dT%H%MZ') + '-runtime-checkpoint.md'
    write(root, 'devlog/' + name, '# Synthetic runtime checkpoint\n\nDate: ' + commit_minute(root, runtime, '%Y-%m-%dT%H:%MZ')
          + '\nSubject: release readiness fixture\nStatus: Historical / non-normative\nProvenance: release readiness fixture\n\n'
          'Repository checkpoint: `' + runtime + '`\n')
    index = Path(root) / 'devlog/README.md'
    index.write_text(index.read_text(encoding='utf-8').rstrip('\n') + '\n\n- [' + name + '](' + name
                     + '): synthetic runtime checkpoint\n', encoding='utf-8', newline='\n')


def build(adopter, repository, prior):
    """The adopter at the prior release, set up and populated, with its history."""
    export(repository, prior, adopter)
    git(adopter, 'init', '-q', '-b', 'main')
    git(adopter, 'add', '-A')
    setup(adopter, ['{python}', '-B', 'governance/tools/adopt.py'])
    git(adopter, 'commit', '-q', '-m', 'Adopt Comitas', identity=True)
    first = git(adopter, 'rev-parse', 'HEAD')
    history = Path(adopter) / 'project-governance/config/commit-history.json'
    history.write_text(json.dumps({'version': 1, 'convention_after': first}) + '\n', encoding='utf-8', newline='\n')
    populate(adopter)
    git(adopter, 'add', '-A')
    make_executable(adopter, 'bin/app')
    commit(adopter, 'Set up the synthetic project', 'governance')
    agents = Path(adopter) / 'AGENTS.md'
    agents.write_text(agents.read_text(encoding='utf-8') + '\nA note made by hand.\n', encoding='utf-8', newline='\n')
    bad = commit(adopter, 'Make a hand-taken change with an unregistered subclass', 'governance', 'continuity')
    history.write_text(json.dumps({'version': 1, 'convention_after': first, 'exceptions': [
        {'commit': bad, 'rules': ['subclass'], 'reason': 'readiness fixture: continuity is a check id, not a subclass'}]})
        + '\n', encoding='utf-8', newline='\n')
    commit(adopter, 'Declare the history exception for the hand-taken commit', 'governance')
    write(adopter, 'src/app/main.py', 'def main():\n    return 1\n')
    runtime = commit(adopter, 'Change the synthetic runtime', 'runtime')
    record_runtime_checkpoint(adopter, runtime)
    commit(adopter, 'Record the synthetic runtime checkpoint', 'record')


def checks(runner, label, adopter, extensions, outputs, gate):
    runner.run('continuity', label, CONTINUITY, adopter, gate=gate)
    runner.run('conformance', label, CONFORMANCE, adopter, gate=gate)
    runner.run('history', label, HISTORY, adopter, gate=gate)
    revision = git(adopter, 'rev-parse', 'HEAD')
    for name, index, argv in extensions:
        if not (Path(adopter) / 'governance/extensions' / name).is_dir():
            continue
        output = Path(outputs) / ('%s-%s-%d' % (label, name, index))
        filled = [part.replace('{revision}', revision).replace('{output}', str(output)) for part in argv]
        runner.run('readiness-%s-%d' % (name, index), label, filled, adopter, gate=gate)
    runner.run('selection', label, ['{python}', '-B', 'governance/tools/show_classification.py', *SELECTED, '--checks'],
               adopter, gate=gate)


def executable_globs(root):
    globs = []
    for name in ('governance/config/checkpoint-policy.json', 'project-governance/config/checkpoint-policy.json'):
        path = Path(root) / name
        if path.is_file():
            globs.extend(json.loads(path.read_text(encoding='utf-8')).get('executable_paths', []))
    return globs or ['*.sh']


def upgrade(runner, adopter, repository, candidate, migration):
    """Phase 6 of the project lifecycle: replace governance/, set the executable bits, apply the Migration steps."""
    git(adopter, 'rm', '-r', '-q', 'governance')
    archive = Path(adopter).parent / 'candidate-governance.tar'
    with archive.open('wb') as stream:
        subprocess.run(['git', '-C', str(repository), 'archive', '--format=tar', candidate, 'governance'], stdout=stream,
                       check=True, env=environment())
    with tarfile.open(archive) as tar:
        tar.extractall(adopter, filter='tar')
    archive.unlink()
    if migration is not None:
        runner.run('migration', 'adopter-upgrade', ['{python}', '-B', str(migration)], adopter)
    git(adopter, 'add', '-A')
    globs = executable_globs(adopter)
    for line in git(adopter, 'ls-files', '-s').splitlines():
        mode, _, _, path = line.split(None, 3)
        if mode == '100644' and any(fnmatch(path, glob) for glob in globs):
            make_executable(adopter, path)
    commit(adopter, 'Upgrade Comitas to the candidate', 'governance')


def prepare_in_mission(runner, adopter, folder):
    """A mission in the adopter and a validate-only prepare of a tooling change and of a runtime change, each abandoned."""
    head = git(adopter, 'rev-parse', 'HEAD')
    created = runner.run('create-mission', 'adopter-candidate', [
        '{python}', '-B', 'governance/tools/worktree.py', '--main', str(adopter), 'create', '--owner', MISSION,
        '--expected-main', head], adopter)
    if not created['passed']:  # the candidate's lifecycle guard refused: a finding, recorded; nothing to prepare in
        return
    text = (runner.logs / created['log']).read_text(encoding='utf-8', errors='replace')
    workspace = Path(json.loads(text[text.index('{'):])['worktree'])
    folder.mkdir(parents=True, exist_ok=True)
    context = folder / 'worker-context.json'
    context.write_text(json.dumps({'identity': WORKER, 'isAI': False, 'configuration': None}) + '\n',
                       encoding='utf-8', newline='\n')
    changes = (('tooling', 'bin/app', '#!/bin/sh\necho app 2\n', 'Change the synthetic tool'),
               ('runtime', 'src/app/main.py', 'def main():\n    return 2\n', 'Change the synthetic runtime again'))
    for klass, path, text, subject in changes:
        original = (workspace / path).read_bytes()
        write(workspace, path, text)
        manifest, note = folder / (klass + '-manifest.json'), folder / (klass + '-message.txt')
        manifest.write_text(json.dumps([path]) + '\n', encoding='utf-8', newline='\n')
        note.write_text(message(subject, klass), encoding='utf-8', newline='\n')
        runner.run('prepare-' + klass, 'adopter-candidate', [
            '{python}', '-B', 'governance/tools/checkpoint.py', '--repo', '.', 'prepare', '--validate-only',
            '--manifest', str(manifest), '--message', str(note), '--worker-context', str(context), '--profile', 'auto',
            '--expected-head', head, '--expected-branch', 'refs/heads/tx/' + MISSION,
            '--delegation', 'release readiness fixture: validate-only'], workspace)
        runner.run('abandon-' + klass, 'adopter-candidate', ['{python}', '-B', 'governance/tools/checkpoint.py', '--repo', '.',
                                                     'abandon', '--reason', 'release readiness fixture'], workspace)
        (workspace / path).write_bytes(original)


def rehearse(runner, repository, prior, candidate, folder, candidate_root, migration):
    """Build the adopter at the prior release, check it, upgrade it to the candidate and check it again."""
    folder = Path(folder)
    adopter = folder / 'adopter'
    extensions = readiness_commands(candidate_root)
    print('populated adopter: %s -> %s in %s' % (prior, candidate, adopter), flush=True)
    build(adopter, repository, prior)
    checks(runner, 'adopter-prior', adopter, extensions, folder, gate=False)
    upgrade(runner, adopter, repository, candidate, migration)
    checks(runner, 'adopter-candidate', adopter, extensions, folder, gate=True)
    prepare_in_mission(runner, adopter, folder / 'mission')
