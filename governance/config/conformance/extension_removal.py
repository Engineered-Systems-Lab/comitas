"""Shared helpers of the two extension removal tests: the scratch copy, its repository and the commands run in it.

The quick test (test_extension_removal.py) removes the extensions from a copy and checks the copy on every change; the slow
test (test_extension_removal_areas.py) runs the core's own test areas in such a copy, in its own check. The name does not
start with `test_`, so discovery never runs this module."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

import repo_paths as rp
from governance.tools.continuity import artifact_classification as ac
from governance.tools.continuity.show_classification import head_reader

REPO = rp.ROOT
LAYER = 'governance/extensions'
SCRIPT = LAYER + '/remove_extension.py'
RUNNER = 'governance/tools/run_tests.py'
BOTH = ('governance/tests', 'governance/config')
# (test module, start folders): the areas that read the real table, policy, profiles or documents.
AREAS = (
    ('test_artifact_classification.py', BOTH),
    ('test_continuity.py', BOTH),
    ('test_checkpoint_scope.py', ('governance/config',)),
    ('test_repo_paths.py', ('governance/config',)),
    ('test_checkpoint_metadata.py', ('governance/tests',)),
    ('test_script_modes.py', ('governance/config',)),
    ('test_link_retarget.py', ('governance/tests',)),
    ('test_agent_pointer.py', ('governance/config',)),
    ('test_local_jobs.py', ('governance/tests',)),
    ('test_check_coverage.py', ('governance/config',)),
)
IDENTITY = {'GIT_AUTHOR_NAME': 'Scratch', 'GIT_COMMITTER_NAME': 'Scratch',
            'GIT_AUTHOR_EMAIL': 'noreply@example.invalid', 'GIT_COMMITTER_EMAIL': 'noreply@example.invalid'}
TIMEOUT = 300  # seconds per command, so a hang fails the test instead of the suite


def environment():
    return {**{k: v for k, v in os.environ.items() if not k.startswith('GIT_')}, **IDENTITY, 'PYTHONDONTWRITEBYTECODE': '1'}


def run(command, cwd, check=True):
    done = subprocess.run(command, cwd=cwd, env=environment(), capture_output=True, timeout=TIMEOUT)
    text = (done.stdout + done.stderr).decode('utf-8', 'replace')
    if check and done.returncode:
        raise AssertionError(' '.join(map(str, command)) + ' exited ' + str(done.returncode) + ':\n' + text[-3000:])
    return done.returncode, text


def indexed(root=REPO):
    """[(mode, path)] of the repository's index, or None when this is not a usable Git checkout."""
    try:
        out = subprocess.run(['git', '-C', str(root), 'ls-files', '-s', '-z'], capture_output=True, check=True,
                             env=environment()).stdout.decode('utf-8')
    except (OSError, subprocess.CalledProcessError):
        return None
    return [(entry.split('\t', 1)[0].split()[0], entry.split('\t', 1)[1]) for entry in out.split('\0') if entry]


def forget_read_only(function, path, error):
    os.chmod(path, stat.S_IWRITE)
    function(path)


def make_repository(source, root, entries):
    """Commit removal in `root` over source history, keeping candidate runtime bytes out of that commit.

    Source commits remain resolvable through an alternate object store. The scratch commit contains the removed
    extension's rows and profiles together, so HEAD-table readers see consistent configuration. Runtime paths, under
    either HEAD or candidate classification, keep their source-HEAD index entries for this commit only. Restore the
    whole candidate index afterwards, without changing working bytes, so continuity sees no invented runtime history
    and frozen-index/coverage checks still see the actual candidate. With no source HEAD, make one initial commit. An entry
    of mode 100755 is executable both in the index and on the disk."""
    run(['git', 'init', '-q', '-b', 'main'], root)
    code, head = run(['git', 'rev-parse', '--verify', '-q', 'HEAD^{commit}'], source, check=False)
    if code == 0:
        code, objects = run(['git', 'rev-parse', '--path-format=absolute', '--git-path', 'objects'], source)
        alternates = root / '.git/objects/info/alternates'
        alternates.parent.mkdir(parents=True, exist_ok=True)
        alternates.write_text(objects.strip() + '\n', encoding='utf-8', newline='\n')
        run(['git', 'reset', '-q', '--soft', head.strip()], root)
    executable = [path for mode, path in entries if mode == '100755' and (root / path).is_file()]
    for path in executable:  # the disk holds the tracked mode too, so a copy is clean where core.filemode is true (Windows ignores the bits)
        os.chmod(root / path, os.stat(root / path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    run(['git', 'add', '-A'], root)
    for start in range(0, len(executable), 50):
        run(['git', 'update-index', '--chmod=+x', '--', *executable[start:start + 50]], root)
    candidate = run(['git', 'write-tree'], root)[1].strip()
    if code == 0:
        tables = []
        for location in (source, root):
            if (location / ac.TABLE).is_file():
                tables.append(ac.load_table(location, ac.load_profiles(location)))
        read_head = head_reader(source)
        if read_head(ac.TABLE) is not None:
            tables.append(ac.table_from(read_head, ac.profiles_from(read_head)))
        names = {path for _, path in indexed(root)}
        names.update(run(['git', 'ls-tree', '-r', '--name-only', '-z', 'HEAD'], root)[1].split('\0'))
        runtime = sorted(path for path in names if path and any(table.in_boundary(path, 'runtime') for table in tables))
        for start in range(0, len(runtime), 50):
            run(['git', 'restore', '--source=HEAD', '--staged', '--', *runtime[start:start + 50]], root)
    run(['git', 'commit', '--allow-empty', '-q', '-m', 'Scratch copy'], root)
    run(['git', 'read-tree', candidate], root)


class RemovalCase(unittest.TestCase):
    """A scratch copy of the tracked tree in self.root, with the installed extension manifests in self.manifests."""

    def setUp(self):
        self.entries = indexed()
        if self.entries is None:
            self.skipTest('not a Git checkout')
        if not (REPO / SCRIPT).is_file():
            self.skipTest('no extension layer to remove')
        self.manifests = [json.loads(path.read_text(encoding='utf-8')) for path in sorted((REPO / LAYER).glob('*/extension.json'))]
        if not self.manifests:
            self.skipTest('no extension installed')
        # One parent holds the copy and the runner's `tmp` folder (which the runner puts next to the checkout).
        self.parent = Path(tempfile.mkdtemp(prefix='extension-removal-'))
        self.addCleanup(shutil.rmtree, self.parent, onexc=forget_read_only)
        self.root = self.parent / 'copy'
        for mode, path in self.entries:
            if (REPO / path).is_file():
                (self.root / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / path, self.root / path)

    def repository(self):
        make_repository(REPO, self.root, self.entries)

    def copy_for(self, manifest):
        """A copy of the untouched scratch tree for one extension's removal."""
        root = self.parent / manifest['name']
        shutil.copytree(self.root, root)
        return root

    def core_tests(self, patterns):
        """Run each area through the repository's own runner in the copy, all at once, and report every failing area."""
        root = self.root

        def area(item):
            pattern, starts = item
            command = [sys.executable, '-B', RUNNER] + [part for start in starts for part in ('-s', start)] + ['-p', pattern]
            started = time.monotonic()
            code, text = run(command, root, check=False)
            return pattern, code, round(time.monotonic() - started), text

        with ThreadPoolExecutor(len(patterns)) as pool:
            results = list(pool.map(area, patterns))
        for pattern, code, seconds, text in results:
            with self.subTest(area=pattern):
                self.assertEqual(code, 0, pattern + ' fails once the extensions are removed (' + str(seconds) + ' s):\n'
                                 + text[-3000:])
