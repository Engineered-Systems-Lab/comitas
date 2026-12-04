"""Release readiness in three steps, bound to the tree (G057 tree-bound readiness extension).

Usage, from the framework repository's root, with a work folder outside every checkout:

    python -B governance/tools/release_check.py base --work '<folder>' [--commit <sha>] [--prior <tag>] [--migration <script>]
    python -B governance/tools/release_check.py delta --work '<folder>' --parent <sha> --tree <sha> --message '<file>'
    python -B governance/tools/release_check.py landed --work '<folder>' [--commit <sha>]

`base` runs the heavy checks once on a commit, normally main's tip just before the cut: continuity and the full suite in
a clone of it, continuity once from PowerShell on Windows, a fresh export adopted as in route B and a copy made the way
"Use this template" makes one (history test before and after initialization, continuity, the conformance folder), and the
upgrade of a synthetic adopter with a populated project side from the prior release (populated_adopter.py).

`delta` takes the release preview's parent, tree and exact message file. It asks the checkpoint selector of the new tree
which checks the paths changed since the base tree select. When no such path is of class tooling or runtime, it runs
exactly those checks on a stand-in commit (the preview's parent, tree and message, in a clone) and carries the rest of the
base evidence; otherwise it refuses and readiness starts again with `base`.

`landed` checks that the release commit has the parent, tree and message of a passed delta, then runs what reads the real
commit: continuity, the conformance folder and the history test, in a clone at that commit.

Everything runs in clones under the work folder; the repository it reads is never written. Each step adds its results to
`evidence.json` there (ids, the interpreter fingerprint, each command line, exit code, duration and the SHA-256 of its log)
and every log stays under `logs/`. `delta` and `landed` refuse an interpreter other than the one `base` ran on. The tool
reports PASS or FAIL per check and overall; it decides nothing: the lead developer declares readiness.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

import runtime_guard
from governance.tools.support import processes

EVIDENCE = 'evidence.json'
VERSION = 1
TIMEOUT = 3 * 3600  # seconds per command: a hang fails the check instead of the release
POLICY = 'governance/config/checkpoint-policy.json'
FULL_SUITE = 'python-regressions'  # the policy's command for the whole suite, so readiness follows its start folders
CONTINUITY = ['{python}', '-B', 'governance/tools/validate_continuity.py']
CONFORMANCE = ['{python}', '-B', 'governance/tools/run_tests.py', '-s', 'governance/config', '-p', 'test_*.py']
HISTORY = ['{python}', '-B', 'governance/tools/run_tests.py', '-s', 'governance/tests', '-p', 'test_commit_history_conformance.py']
CARRIED_CLASSES = ('record', 'governance')  # a delta of only these classes carries the base evidence
EXTENSIONS = 'governance/extensions'
IDENTITY = {'GIT_AUTHOR_NAME': 'Release check', 'GIT_COMMITTER_NAME': 'Release check',
            'GIT_AUTHOR_EMAIL': 'noreply@example.invalid', 'GIT_COMMITTER_EMAIL': 'noreply@example.invalid'}
TEMPLATE_MESSAGE = 'Initial commit'
ADOPT_MESSAGE = 'Adopt Comitas'


class Refused(Exception):
    """A step that cannot run as asked; nothing it would have bound was recorded."""


def environment(identity=False):
    """The inherited environment without GIT_* variables; with the scratch commit identity when asked."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    return {**clean, **IDENTITY} if identity else clean


def git_bytes(cwd, *args, identity=False, data=None):
    result = subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, input=data, env=environment(identity))
    if result.returncode != 0:
        raise Refused('git ' + ' '.join(args) + ' failed in ' + str(cwd) + ': ' + result.stderr.decode('utf-8', 'replace').strip())
    return result.stdout


def git(cwd, *args, identity=False, data=None):
    return git_bytes(cwd, *args, identity=identity, data=data).decode('utf-8').strip()


def free_folder(work, stem):
    """The first `<stem>-<n>` folder of the work folder that does not exist, so a step that was refused or failed can be
    run again without touching what the earlier attempt left for diagnosis."""
    number = 1
    while (Path(work) / ('%s-%d' % (stem, number))).exists():
        number += 1
    return Path(work) / ('%s-%d' % (stem, number))


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def resolve(argv):
    return [sys.executable if part == '{python}' else part for part in argv]


# --- The evidence file -----------------------------------------------------------------------------------------------

def load(work):
    path = Path(work) / EVIDENCE
    if not path.is_file():
        raise Refused('no ' + EVIDENCE + ' in ' + str(work) + ': run `base` first')
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('version') != VERSION or 'base' not in data:
        raise Refused(EVIDENCE + ' in ' + str(work) + ' is not a version ' + str(VERSION) + ' evidence file with a base')
    return data


def save(work, data):
    path = Path(work) / EVIDENCE
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8', newline='\n')
    os.replace(temporary, path)


def assert_interpreter(data):
    """`delta` and `landed` run on the interpreter `base` ran on: the binding includes it."""
    pinned = data.get('interpreter')
    differing = runtime_guard.differences(pinned, runtime_guard.fingerprint())
    if differing:
        executable = pinned.get('executable') if isinstance(pinned, dict) else None
        raise Refused('the interpreter differs from the one `base` ran on (' + ', '.join(differing) + '): run it with '
                      + str(executable) + ', or start again with `base`')


class Runner:
    """Runs commands, writes one log per command and collects the results of one step."""

    def __init__(self, work, step, record=None):
        self.logs = Path(work) / 'logs'
        self.logs.mkdir(parents=True, exist_ok=True)
        self.step = step
        self.results = []
        self.record = record  # called with the results after each check, so a step stopped midway keeps what ran

    def run(self, check, where, argv, cwd, expect='pass', gate=True, shell_argv=None):
        """Run one check; `expect` is 'pass' (exit 0) or 'fail' (any other exit). A gate=False result is reported only."""
        name = '-'.join((self.step, where, check))
        log = self.logs / (name + '.log')
        command = shell_argv or resolve(argv)
        started = time.monotonic()
        try:
            completed = processes.run(command, cwd=str(cwd), env=environment(), stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, timeout=TIMEOUT)
            output, code = completed.stdout or b'', completed.returncode
        except subprocess.TimeoutExpired as error:
            output, code = (error.output or b'') + b'\nrelease_check: stopped after the time limit\n', None
        except OSError as error:
            output, code = ('release_check: could not start: ' + str(error) + '\n').encode('utf-8'), None
        seconds = round(time.monotonic() - started, 1)
        log.write_bytes(output)
        passed = code == 0 if expect == 'pass' else code not in (0, None)
        result = {'check': check, 'where': where, 'argv': argv if shell_argv is None else shell_argv,
                  'exit': code, 'expect': expect, 'gate': gate, 'passed': passed, 'seconds': seconds,
                  'log': log.name, 'log_sha256': sha256(output)}
        self.results.append(result)
        if self.record is not None:
            self.record(self.results)
        print('%-4s %s %s: exit %s, %.0f s' % ('PASS' if passed else ('note' if not gate else 'FAIL'), where, check,
                                              code, seconds), flush=True)
        return result


def verdict(results):
    return 'PASS' if all(r['passed'] for r in results if r['gate']) else 'FAIL'


# --- Reading the candidate -------------------------------------------------------------------------------------------

def policy_argv(root, name):
    policy = json.loads((Path(root) / POLICY).read_text(encoding='utf-8'))
    argv = policy.get('commands', {}).get(name)
    if not isinstance(argv, list) or not argv or not all(isinstance(part, str) for part in argv):
        raise Refused('the policy at ' + str(root) + ' has no usable command ' + name)
    return argv


def readiness_commands(root):
    """The readiness commands that each present extension declares in its manifest: (extension, index, argv) triples.

    The optional manifest key `readiness` is a list of commands, each a non-empty list of strings, run in a populated
    adopter's root; `{python}` is the running interpreter, `{revision}` the adopter's HEAD and `{output}` a fresh empty
    folder outside the adopter. The core names no extension: it reads whatever manifests are there."""
    found = []
    folder = Path(root) / EXTENSIONS
    if not folder.is_dir():
        return found
    for manifest in sorted(folder.glob('*/extension.json')):
        data = json.loads(manifest.read_text(encoding='utf-8'))
        commands = data.get('readiness', []) if isinstance(data, dict) else None
        if not isinstance(commands, list) or not all(isinstance(c, list) and c and all(isinstance(p, str) for p in c)
                                                     for c in commands):
            raise Refused(manifest.relative_to(root).as_posix() + ': readiness must be a list of commands, '
                          'each a non-empty list of strings')
        for index, argv in enumerate(commands, 1):
            found.append((manifest.parent.name, index, argv))
    return found


VERSION_HEADING = re.compile(r'^## (\d+(?:\.\d+)*)\b', re.M)


def version_key(text):
    return tuple(int(part) for part in text.split('.'))


def migration_notes(changelog, prior):
    """The changelog entries newer than the prior version (Unreleased included) that carry a Migration note.

    A Migration note is written `Migration.` inside an entry ([the changelog's convention](../../CHANGELOG.md)); each
    returned item is (section heading, the entry's first sentence)."""
    prior_key = version_key(prior.lstrip('v'))
    notes, section, newer = [], None, False
    for block in re.split(r'\n(?=## )', changelog):
        heading = block.splitlines()[0] if block else ''
        if heading.startswith('## Unreleased'):
            section, newer = heading[3:], True
        else:
            match = VERSION_HEADING.match(heading)
            if match:
                section, newer = heading[3:], version_key(match.group(1)) > prior_key
            elif not heading.startswith('## '):
                continue
        if not newer:
            continue
        for entry in block.split('\n\n')[1:]:
            if re.search(r'(?:^|\s)Migration\.', entry):
                first = entry.strip().split('**')[1] if entry.strip().startswith('**') else entry.strip()[:80]
                notes.append((section, first))
    return notes


# --- base ------------------------------------------------------------------------------------------------------------

def clone_at(repository, commit, target):
    """A clone of the repository with its main branch at the commit; the repository is only read."""
    if Path(target).exists():
        raise Refused(str(target) + ' already exists: the work folder holds an earlier attempt')
    result = subprocess.run(['git', 'clone', '-q', '--no-local', '--no-checkout', str(repository), str(target)],
                            env=environment(), capture_output=True)
    if result.returncode != 0:
        raise Refused('git clone of ' + str(repository) + ' failed: ' + result.stderr.decode('utf-8', 'replace').strip())
    git(target, 'checkout', '-q', '-B', 'main', commit)
    return target


def export(repository, commit, target):
    """The tracked files of the commit, as `git archive` gives them, unpacked into the target folder."""
    target.mkdir(parents=True)
    archive = target.parent / (target.name + '.tar')
    with archive.open('wb') as stream:
        subprocess.run(['git', '-C', str(repository), 'archive', '--format=tar', commit], stdout=stream, check=True,
                       env=environment())
    with tarfile.open(archive) as tar:
        tar.extractall(target, filter='tar')
    archive.unlink()
    return target


def copy_checks(runner, where, root):
    """The checks of a fresh copy: the history test fails before initialization, then passes after it with the rest."""
    runner.run('history-before-initialization', where, HISTORY, root, expect='fail')
    head = git(root, 'rev-parse', 'HEAD')
    (root / 'project-governance/config/commit-history.json').write_text(
        json.dumps({'version': 1, 'convention_after': head}) + '\n', encoding='utf-8', newline='\n')
    runner.run('continuity', where, CONTINUITY, root)
    runner.run('conformance', where, CONFORMANCE, root)
    runner.run('history', where, HISTORY, root)


def powershell_continuity(runner, root):
    """Continuity once from Windows PowerShell with the machine's and the user's PATH, where `git` is Git for Windows'
    launcher (cmd\\git.exe) rather than the git of Git Bash; the log names the git it found."""
    script = ("$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + "
              "[Environment]::GetEnvironmentVariable('Path','User'); "
              "Write-Output ('git: ' + (Get-Command git).Source); "
              "& '" + sys.executable.replace("'", "''") + "' -B governance/tools/validate_continuity.py; exit $LASTEXITCODE")
    argv = ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script]
    runner.run('continuity-powershell', 'main', None, root, shell_argv=argv)


def base(args):
    from governance.tools.support import populated_adopter
    repository = Path(args.repo).resolve()
    work = Path(args.work).resolve()
    if work.exists() and any(work.iterdir()):
        raise Refused('the work folder ' + str(work) + ' is not empty: give a new folder for each release')
    if work == repository or repository in work.parents:
        raise Refused('the work folder must be outside the repository')
    commit = git(repository, 'rev-parse', '--verify', (args.commit or 'main') + '^{commit}')
    tree = git(repository, 'rev-parse', commit + '^{tree}')
    prior = args.prior or git(repository, 'describe', '--tags', '--abbrev=0', '--match', 'v[0-9]*', commit)
    git(repository, 'rev-parse', '--verify', prior + '^{commit}')
    changelog = git(repository, 'show', commit + ':governance/CHANGELOG.md')
    notes = migration_notes(changelog, prior)
    if notes and not args.migration:
        raise Refused('the changelog has Migration notes newer than ' + prior + '; write their steps as a Python script '
                      'run in the adopter after governance/ is replaced, and pass it with --migration:\n'
                      + '\n'.join('  ' + s + ': ' + e for s, e in notes))
    migration = Path(args.migration).resolve() if args.migration else None
    work.mkdir(parents=True, exist_ok=True)
    data = {'version': VERSION, 'repository': str(repository), 'interpreter': runtime_guard.fingerprint(),
            'base': {'commit': commit, 'tree': tree, 'prior': prior, 'started': now(),
                     'migration': None if migration is None else {'path': str(migration), 'sha256': sha256(migration.read_bytes())},
                     'migration_notes': [list(n) for n in notes]},
            'deltas': []}
    save(work, data)

    def record(results):
        data['base']['results'] = list(results)
        save(work, data)
    runner = Runner(work, 'base', record)
    print('base: commit %s, tree %s, prior %s, work %s' % (commit, tree, prior, work), flush=True)
    main_clone = clone_at(repository, commit, work / 'main')
    runner.run('continuity', 'main', CONTINUITY, main_clone)
    if os.name == 'nt':
        powershell_continuity(runner, main_clone)
    runner.run('full-suite', 'main', policy_argv(main_clone, FULL_SUITE), main_clone)
    copy = export(repository, commit, work / 'export')
    git(copy, 'init', '-q', '-b', 'main')
    git(copy, 'add', '-A')
    runner.run('adopt', 'export', ['{python}', '-B', 'governance/tools/adopt.py'], copy)
    git(copy, 'commit', '-q', '-m', ADOPT_MESSAGE, identity=True)
    copy_checks(runner, 'export', copy)
    template = clone_at(repository, commit, work / 'template')
    git(template, 'checkout', '-q', '--orphan', 'fresh')
    git(template, 'commit', '-q', '-m', TEMPLATE_MESSAGE, identity=True)
    git(template, 'branch', '-M', 'main')
    copy_checks(runner, 'template', template)
    populated_adopter.rehearse(runner, repository, prior, commit, work / 'populated', main_clone, migration)
    data['base'].update(finished=now(), results=runner.results, verdict=verdict(runner.results))
    save(work, data)
    print('base: ' + data['base']['verdict'] + '; evidence ' + str(work / EVIDENCE), flush=True)
    return 0 if data['base']['verdict'] == 'PASS' else 1


# --- delta -----------------------------------------------------------------------------------------------------------

SELECT = r'''
import json, sys
sys.path[:0] = ['governance/tools', '.']
from pathlib import Path
from governance.tools import checkpoint
from governance.tools.continuity import artifact_classification as ac
paths = json.loads(sys.argv[1])
tool = checkpoint.Checkpoint(Path('.').resolve())
name, profile = tool.select_profile(paths, ac.load_policy(tool.root), ac.load_profiles(tool.root), 'auto')
print(json.dumps({'profile': name, 'classification': profile['classification'],
                  'checks': [{'id': c['id'], 'argv': c['argv']} for c in profile['checks']]}))
'''


def carries(classification):
    """The base evidence carries over a delta whose every changed path is of class record or governance."""
    return all(value in CARRIED_CLASSES for value in classification.values())


def select(root, paths):
    """The checks that the checkpoint selector of the tree in `root` derives for the paths, with their classes."""
    result = subprocess.run([sys.executable, '-B', '-c', SELECT, json.dumps(paths)], cwd=str(root), capture_output=True,
                            env=environment())
    if result.returncode != 0:
        lines = result.stderr.decode('utf-8', 'replace').strip().splitlines()
        raise Refused('the checkpoint selector refused the changed paths: ' + (lines[-1] if lines else 'no message'))
    return json.loads(result.stdout.decode('utf-8'))


def delta(args):
    work = Path(args.work).resolve()
    data = load(work)
    assert_interpreter(data)
    if data['base'].get('verdict') != 'PASS':
        raise Refused('the base step did not pass: fix the failure by a governed change and run `base` again')
    repository = Path(data['repository'])
    parent = git(repository, 'rev-parse', '--verify', args.parent + '^{commit}')
    tree = git(repository, 'rev-parse', '--verify', args.tree + '^{tree}')
    message = Path(args.message).read_bytes()
    number = len(data['deltas']) + 1
    root = free_folder(work, 'delta')
    # A preview tree belongs to no commit, so a clone does not receive it: the paths and the patch come from the
    # repository, whose object store holds it, and the patch is applied in the clone over the base commit.
    base_commit, base_tree = data['base']['commit'], data['base']['tree']
    # Exact output whatever the user's settings: no external diff, text conversion, color or changed prefixes.
    plain = ('diff', '--no-ext-diff', '--no-textconv', '--no-color', '--no-renames')
    paths = [p for p in git(repository, *plain, '--name-only', base_tree, tree).splitlines() if p]
    clone_at(repository, base_commit, root)
    if paths:
        patch = git_bytes(repository, *plain, '--src-prefix=a/', '--dst-prefix=b/', '--binary', '--full-index',
                          base_tree, tree)
        git(root, 'apply', '--index', '--binary', data=patch)
    if git(root, 'write-tree') != tree:
        raise Refused('the patch from the base tree did not reproduce the preview tree ' + tree + ' in ' + str(root))
    entry = {'number': number, 'folder': root.name, 'parent': parent, 'tree': tree, 'message_sha256': sha256(message),
             'from_tree': base_tree, 'paths': paths, 'started': now()}
    if not paths:
        selection = {'profile': None, 'classification': {}, 'checks': []}
    else:
        selection = select(root, paths)  # the new tree over the base commit, as a prepare sees it
    entry.update(classification=selection['classification'], profile=selection['profile'])
    if not carries(selection['classification']):
        reach = sorted(p for p, c in selection['classification'].items() if c not in CARRIED_CLASSES)
        raise Refused('the delta changes tooling or runtime paths (' + ', '.join(reach) + '): nothing carries; run '
                      '`base` again on the new commit in a new work folder')
    git(root, 'reset', '-q', '--soft', parent)
    if git(root, 'write-tree') != tree:
        raise Refused('the stand-in index does not hold the preview tree ' + tree)
    message_file = work / (root.name + '-message.txt')
    message_file.write_bytes(message)
    git(root, 'commit', '-q', '--no-verify', '--allow-empty', '--cleanup=verbatim', '-F', str(message_file),
        identity=True)
    entry['stand_in'] = git(root, 'rev-parse', 'HEAD')
    runner = Runner(work, root.name)
    print('delta %d: %d changed path(s) since the base tree; carrying the base evidence' % (number, len(paths)), flush=True)
    for check in selection['checks']:
        runner.run(check['id'], 'stand-in', check['argv'], root)
    entry.update(finished=now(), results=runner.results, verdict=verdict(runner.results))
    data['deltas'].append(entry)
    save(work, data)
    print('delta %d: %s; evidence %s' % (number, entry['verdict'], work / EVIDENCE), flush=True)
    return 0 if entry['verdict'] == 'PASS' else 1


# --- landed ----------------------------------------------------------------------------------------------------------

def commit_message(root, commit):
    raw = subprocess.run(['git', '-C', str(root), 'cat-file', 'commit', commit], capture_output=True, check=True,
                         env=environment()).stdout
    return raw.split(b'\n\n', 1)[1]


def bound_delta(data, parent, tree, message_hash):
    """The passed delta whose parent, tree and message the release commit has; None when none matches."""
    for entry in reversed(data['deltas']):
        if (entry.get('verdict') == 'PASS' and entry['parent'] == parent and entry['tree'] == tree
                and entry['message_sha256'] == message_hash):
            return entry
    return None


def landed(args):
    work = Path(args.work).resolve()
    data = load(work)
    assert_interpreter(data)
    repository = Path(data['repository'])
    commit = git(repository, 'rev-parse', '--verify', (args.commit or 'main') + '^{commit}')
    parent = git(repository, 'rev-parse', commit + '^')
    tree = git(repository, 'rev-parse', commit + '^{tree}')
    message_hash = sha256(commit_message(repository, commit))
    entry = bound_delta(data, parent, tree, message_hash)
    if entry is None:
        raise Refused('the release commit ' + commit + ' (parent ' + parent + ', tree ' + tree + ', message sha256 '
                      + message_hash + ') matches no passed delta: run `delta` on its preview first')
    root = clone_at(repository, commit, free_folder(work, 'landed'))
    runner = Runner(work, root.name)
    print('landed: %s is bound to delta %d' % (commit, entry['number']), flush=True)
    runner.run('continuity', 'release', CONTINUITY, root)
    runner.run('conformance', 'release', CONFORMANCE, root)
    runner.run('history', 'release', HISTORY, root)
    data['landed'] = {'commit': commit, 'parent': parent, 'tree': tree, 'message_sha256': message_hash,
                      'delta': entry['number'], 'finished': now(), 'results': runner.results, 'verdict': verdict(runner.results)}
    save(work, data)
    print('landed: %s; evidence %s' % (data['landed']['verdict'], work / EVIDENCE), flush=True)
    return 0 if data['landed']['verdict'] == 'PASS' else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--repo', default='.', help='the framework repository (default: the current folder)')
    sub = parser.add_subparsers(dest='step', required=True)
    one = sub.add_parser('base', help='the heavy checks once, on a commit (default main)')
    one.add_argument('--work', required=True)
    one.add_argument('--commit')
    one.add_argument('--prior', help='the release tag the adopter upgrades from (default: the latest tag before it)')
    one.add_argument('--migration', help='a Python script with the Migration-note steps, run in the adopter')
    two = sub.add_parser('delta', help='the checks a release preview\'s changes select, on a stand-in commit')
    two.add_argument('--work', required=True)
    for name in ('parent', 'tree', 'message'):
        two.add_argument('--' + name, required=True)
    three = sub.add_parser('landed', help='the binding of the release commit and the checks that read it')
    three.add_argument('--work', required=True)
    three.add_argument('--commit')
    args = parser.parse_args(argv)
    try:
        return {'base': base, 'delta': delta, 'landed': landed}[args.step](args)
    except Refused as error:
        print('REFUSED: ' + str(error), file=sys.stderr)
        return 2
