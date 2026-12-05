"""Which checks run which test files: covered checks, the excluded conformance module and test files no check runs.

Three guards on the real policy, profiles and table. A check the policy declares covered by another runs none of its tests
that the other does not run (the declaration is proved here by discovering both commands). The one conformance module that
`continuity-regressions` excludes runs in its own check and in every broad command. And every classified test file is run,
whole, by a check that its own row selects, so a new test file cannot be left out of every prepare."""
import ast
from fnmatch import fnmatchcase
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import unittest

import checkpoint as c
from governance.tests import run_tests as runner
from governance.tools.continuity import artifact_classification as ac
import repo_paths as rp
from .test_checkpoint_scope import runner_options

REPO = rp.ROOT
RUNNER = 'governance/tools/run_tests.py'
SLOW = 'test_extension_removal_areas.py'
LAYER = 'governance/extensions/remove_extension.py'
DISCOVERED = {}


def options_of(argv):
    """The runner options of a policy command, or None when the command is not a run of the test runner."""
    return runner_options(argv[len(ac.RUNNER_HEAD):]) if ac.runs_test_runner(argv) else None


def discovered(starts, pattern):
    """What the runner discovers in these start folders with this pattern, from the repository root: one (file, test,
    id) for each test, the file resolved, the test its class and method, the id as the runner names it."""
    key = (tuple(starts), pattern)
    if key not in DISCOVERED:
        found = set()
        for test in runner.walk(runner.discover_all(runner.make_loader([]), [str(REPO / s) for s in starts], pattern)):
            module = sys.modules.get(type(test).__module__)
            source = getattr(module, '__file__', None)
            if source:  # a module that fails to import has no file and runs no test of it
                found.add((str(Path(source).resolve()), type(test).__qualname__ + '.' + test._testMethodName, test.id()))
        DISCOVERED[key] = found
    return DISCOVERED[key]


def test_ids(argv):
    """The tests a policy command runs, as (file, test): discovery, then its `--exclude` and `-k` filters as the runner
    applies them."""
    options = options_of(argv)
    filters = [k if '*' in k else '*' + k + '*' for k in options.k]
    return {(source, test) for source, test, name in discovered(options.start, options.pattern)
            if not any(fnmatchcase(Path(source).name, item) for item in options.exclude)
            and (not filters or any(fnmatchcase(name, k) for k in filters))}


def file_tests(path):
    """The tests of the test file `path`, as (file, test), discovered from its own folder."""
    folder = PurePosixPath(path)
    return {(source, test) for source, test, _ in discovered([str(folder.parent)], folder.name)}


def script_names(script):
    """The strings a Python script hands on: those in the arguments of a call or in the iterable of a for loop (the
    command lines it runs one after another), nested lists included. Not its docstrings, comments or unused constants."""
    tree = ast.parse(script.read_text(encoding='utf-8'))
    roots = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            roots += [*node.args, *(keyword.value for keyword in node.keywords)]
        elif isinstance(node, ast.For):
            roots.append(node.iter)
    return {item.value for root in roots for item in ast.walk(root)
            if isinstance(item, ast.Constant) and isinstance(item.value, str)}


def runs_whole(check, path):
    """True when the check runs every test of the test file `path`.

    A run of the test runner counts when every test that discovery finds in the file is among the tests it runs. A check
    that is not a run of the test runner counts when a script it runs names the module by its dotted name in a string."""
    options = options_of(check['argv'])
    if options is None:
        dotted = '.'.join(PurePosixPath(path).with_suffix('').parts)
        scripts = [REPO / item for item in check['argv'] if item.endswith('.py') and (REPO / item).is_file()]
        return any(dotted in script_names(script) for script in scripts)
    tests = file_tests(path)
    return bool(tests) and tests <= test_ids(check['argv'])


class Real(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads((REPO / c.POLICY).read_bytes())
        self.profiles = json.loads((REPO / c.PROFILES).read_bytes())
        self.tool = object.__new__(c.Checkpoint)
        self.tool.root = REPO
        # The covers that apply are HEAD's; these tests read the working policy as it will be once committed.
        self.tool.committed_policy = lambda: self.policy

    def select(self, paths):
        return self.tool.select_profile(paths, self.policy, self.profiles, 'auto')[1]

    def ids(self, paths):
        return {check['id'] for check in self.select(paths)['checks']}


class CoversTest(Real):
    def test_each_declared_cover_runs_every_test_of_the_check_it_covers(self):
        covers = ac.covers_of(self.policy)
        self.assertIn('governance-regressions', covers)
        for by, names in covers.items():
            broad = test_ids(self.policy['commands'][by])
            self.assertTrue(broad, by)
            for name in names:
                with self.subTest(by=by, covered=name):
                    self.assertIsNotNone(options_of(self.policy['commands'][name]), name + ' is not a test runner check')
                    narrow = test_ids(self.policy['commands'][name])
                    self.assertTrue(narrow, name + ' runs no test')
                    self.assertEqual(sorted(narrow - broad), [], name + ' runs tests that ' + by + ' does not')

    def test_each_covering_check_declares_every_check_whose_tests_it_runs(self):
        runners = ac.runner_checks(self.policy)
        for by, names in ac.covers_of(self.policy).items():
            broad = test_ids(self.policy['commands'][by])
            runs = {name for name in runners - {by}
                    if (tests := test_ids(self.policy['commands'][name])) and tests <= broad}
            with self.subTest(by=by):
                self.assertEqual(sorted(set(names)), sorted(runs))

    def test_the_whole_suite_covers_every_other_test_runner_check(self):
        suite = {name for name, argv in self.policy['commands'].items() if ac.runs_test_runner(argv)} - {'python-regressions'}
        self.assertEqual(set(self.policy['covers']['python-regressions']), suite)

    def test_a_manifest_that_selects_a_broad_check_does_not_run_the_focused_checks_it_covers(self):
        manifest = ['governance/tests/lifecycle/checkpoint_fixtures.py', c.POLICY]
        selected = self.select(manifest)
        ran = {check['id'] for check in selected['checks']}
        self.assertIn('governance-regressions', ran)
        self.assertIn(selected['covered']['checkpoint-selector'], {'continuity-regressions', 'governance-regressions'})
        self.assertEqual(selected['covered']['checkpoint-invariants'], 'governance-regressions')
        self.assertFalse(ran & set(selected['covered']))
        self.assertIn('continuity', ran)
        # The per-path impact still names every group, so the record says which invariant each covered check stood for.
        groups = {group for detail in selected['impact'].values() for group in detail['groups']}
        self.assertLessEqual(set(selected['covered']), groups | {'continuity-regressions'})

    def test_a_shared_helper_runs_every_test_file_of_the_whole_suite_in_narrower_checks(self):
        # The whole suite as one command outlasts the check limit, so whole-suite selects every check whose tests it runs
        # instead, and the covers decide which of them run; together they must still run, whole, every test file that
        # the whole suite runs.
        files = sorted({Path(source).relative_to(REPO).as_posix()
                        for source, _ in test_ids(self.policy['commands']['python-regressions'])})
        self.assertGreater(len(files), 50)
        for path in ('governance/tools/repo_paths.py', 'governance/tools/support/local_state.py', 'governance/tests/fake_git.py'):
            selected = self.select([path])
            checks = selected['checks']
            # Every test runner check of the whole suite is selected, so a covered one is named with the check that stands
            # for it. A check that is not a run of the test runner is named by no cover; the loop below proves the files
            # it runs, and the core names no extension's check.
            self.assertLessEqual(set(self.policy['covers']['python-regressions']),
                                 {check['id'] for check in checks} | set(selected.get('covered', {})))
            self.assertIn('continuity', {check['id'] for check in checks})
            self.assertNotIn('python-regressions', {check['id'] for check in checks})
            for test_file in files:
                with self.subTest(path=path, test_file=test_file):
                    self.assertTrue(any(runs_whole(check, test_file) for check in checks),
                                    test_file + ' is run whole by none of ' + ', '.join(check['id'] for check in checks))

    def test_a_cover_never_drops_a_required_check_or_a_runtime_gate_and_names_a_check_that_runs(self):
        commands = {name: ['{python}', '-B', RUNNER, '-p', name + '.py'] for name in ('all', 'mid', 'low', 'gate', 'continuity')}
        policy = {'commands': commands, 'required_checks': ['continuity'],
                  'covers': {'all': ['mid', 'gate', 'continuity'], 'mid': ['low']}}
        covers = ac.covers_of(policy)
        self.assertEqual(ac.covered_checks(['continuity', 'low', 'mid', 'all', 'gate'], covers, {'continuity', 'gate'}),
                         {'low': 'all', 'mid': 'all'})
        self.assertEqual(ac.covered_checks(['low', 'mid'], covers), {'low': 'mid'})
        self.assertEqual(ac.covered_checks(['low', 'all'], covers), {'low': 'all'})
        self.assertEqual(ac.covered_checks(['low'], covers), {})
        profiles = {'profiles': {'a': {'checks': [], 'runtime_checks': ['gate']}, 'b': {'checks': []}}}
        self.assertEqual(ac.uncoverable(policy, profiles), {'continuity', 'gate'})
        # A command that only passes the runner's path to another program is not a run of the runner.
        wrapped = ['{python}', '-B', 'other.py', RUNNER, '-p', 'test_x.py']
        for covers_value, message in (({'all': ['mid'], 'mid': ['all']}, 'cycle'), ({'all': ['all']}, 'itself'),
                                      ({'all': ['nowhere']}, 'does not hold'), ({'all': 'mid'}, 'list of checks'),
                                      ({'all': ['script']}, 'not a run of the test runner'),
                                      ({'all': ['wrapped']}, 'not a run of the test runner')):
            bad = dict(policy, covers=covers_value,
                       commands=dict(commands, script=['{python}', '-B', 'x.py'], wrapped=wrapped))
            with self.subTest(covers=covers_value), self.assertRaisesRegex(ValueError, message):
                ac.covers_of(bad)
        self.assertEqual(ac.covers_of({'commands': commands}), {})

    def test_only_the_committed_declaration_covers_and_only_while_both_commands_are_unchanged(self):
        commands = {name: ['{python}', '-B', RUNNER, '-p', name + '.py'] for name in ('all', 'mid', 'low')}
        head = {'commands': commands, 'covers': {'all': ['mid', 'low']}}
        self.assertEqual(ac.committed_covers(head, head), {'all': ['mid', 'low']})
        self.assertEqual(ac.committed_covers(head, None), {})
        # A cover the candidate adds is not applied until it is committed.
        self.assertEqual(ac.committed_covers(dict(head, covers={'all': ['mid', 'low'], 'mid': ['low']}), head),
                         {'all': ['mid', 'low']})
        self.assertEqual(ac.committed_covers(dict(head, covers={'low': ['all']}), {'commands': commands}), {})
        # A changed command drops the covers that name it, as covering or covered.
        changed = dict(head, commands=dict(commands, low=commands['low'] + ['-k', 'one']))
        self.assertEqual(ac.committed_covers(changed, head), {'all': ['mid']})
        changed = dict(head, commands=dict(commands, all=commands['all'] + ['-k', 'one']))
        self.assertEqual(ac.committed_covers(changed, head), {})
        # The candidate's own declaration is still checked for its shape.
        with self.assertRaisesRegex(ValueError, 'cycle'):
            ac.committed_covers(dict(head, covers={'all': ['mid'], 'mid': ['all']}), head)

    def test_a_check_that_is_not_a_test_runner_run_is_never_covered_in_the_real_selection(self):
        runners = ac.runner_checks(self.policy)
        for by, names in ac.covers_of(self.policy).items():
            self.assertLessEqual({by, *names}, runners)
        fixed = ac.uncoverable(self.policy, self.profiles)
        self.assertIn('continuity', fixed)
        self.assertFalse(fixed & {name for names in self.policy['covers'].values() for name in names})


class ScriptCheckTest(unittest.TestCase):
    def test_a_script_runs_a_module_only_when_it_hands_its_name_to_a_call(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / 'check.py'
            script.write_text('"""Runs governance.tests.a.test_doc."""\nUNUSED = "governance.tests.a.test_unused"\n'
                              'import unittest\nunittest.main(module=None, argv=["x", "governance.tests.a.test_list"])\n'
                              'loader.loadTestsFromName("governance.tests.a.test_call")\n', encoding='utf-8')
            names = script_names(script)
        self.assertLessEqual({'governance.tests.a.test_list', 'governance.tests.a.test_call'}, names)
        self.assertFalse({'governance.tests.a.test_doc', 'governance.tests.a.test_unused', 'Runs governance.tests.a.test_doc.'} & names)


class ExcludedModuleTest(Real):
    def test_only_the_conformance_check_excludes_and_only_the_slow_removal_module(self):
        excluding = {name: options_of(argv).exclude for name, argv in self.policy['commands'].items()
                     if options_of(argv) is not None and options_of(argv).exclude}
        self.assertEqual(excluding, {'continuity-regressions': [SLOW]})
        for profile in self.profiles['profiles'].values():
            for check in profile['checks']:
                self.assertEqual(check['argv'], self.policy['commands'][check['id']])

    def test_the_excluded_module_runs_in_its_own_check_the_whole_suite_and_readiness(self):
        path = 'governance/config/conformance/' + SLOW
        self.assertTrue((REPO / path).is_file())
        self.assertIn('extension-removal', self.ids([path]))
        for name in ('extension-removal', 'python-regressions'):
            with self.subTest(check=name):
                self.assertTrue(runs_whole({'id': name, 'argv': self.policy['commands'][name]}, path))
        self.assertFalse(runs_whole({'id': 'x', 'argv': self.policy['commands']['continuity-regressions']}, path))
        from governance.tools.support import release_check
        self.assertEqual(release_check.FULL_SUITE, 'python-regressions')
        self.assertTrue(runs_whole({'id': 'readiness', 'argv': release_check.CONFORMANCE}, path))

    def test_the_slow_check_runs_when_the_removal_can_be_affected(self):
        # The manifests are found, not named: the core names no extension, and a project without them has none.
        manifests = sorted(p.relative_to(REPO).as_posix() for p in (REPO / 'governance/extensions').glob('*/extension.json'))
        # Once the extension layer is removed, its script is gone and nothing names it.
        layer = [LAYER] if (REPO / LAYER).is_file() else []
        for path in (*layer, *manifests, c.POLICY, c.PROFILES,
                     'governance/config/conformance/extension_removal.py',
                     'governance/config/conformance/test_extension_removal.py'):
            with self.subTest(path=path):
                self.assertIn('extension-removal', self.ids([path]))
        for path in (c.TABLE, 'governance/config/artifact-classification-golden.json', 'governance/DECISIONS.md',
                     'governance/extensions/README.md', 'governance/tools/worktree.py'):
            if not (REPO / path).is_file():  # the layer's README, once the layer is removed
                continue
            with self.subTest(path=path):
                self.assertNotIn('extension-removal', self.ids([path]))


class EveryTestFileRunsTest(Real):
    def test_every_classified_test_file_is_run_whole_by_a_check_its_row_selects(self):
        listed = subprocess.run(['git', '-C', str(REPO), 'ls-files', '-z', '--', 'governance'], capture_output=True)
        self.assertEqual(listed.returncode, 0)
        files = sorted(f for f in listed.stdout.decode('utf-8').split(chr(0))
                       if PurePosixPath(f).name.startswith('test_') and f.endswith('.py') and (REPO / f).is_file())
        self.assertGreater(len(files), 50)
        table = self.tool.table(self.policy, self.profiles)
        for path in files:
            if table.resolve(path) is None:
                continue
            with self.subTest(path=path):
                checks = self.select([path])['checks']
                self.assertTrue(any(runs_whole(check, path) for check in checks),
                                path + ' is run whole by none of ' + ', '.join(check['id'] for check in checks))

    def test_the_tools_select_the_checks_of_the_tests_that_test_them(self):
        expected = {
            'governance/tools/review_step.py': ('review-step-tests', 'governance/tests/coordination/test_review_step.py'),
            'governance/tools/coordination/review_step.py': ('review-step-tests', 'governance/tests/coordination/test_review_step.py'),
            'governance/tools/local_jobs.py': ('review-step-tests', 'governance/tests/coordination/test_review_step.py'),
            'governance/extensions/remove_extension.py': ('extension-layer-tests', 'governance/tests/extensions/test_remove_extension.py'),
            'governance/tools/continuity/artifact_classification.py': ('checkpoint-overlay', 'governance/tests/lifecycle/test_checkpoint_overlay.py'),
            'governance/tools/worktree.py': ('continuity-regressions', 'governance/config/conformance/test_entry_points.py'),
        }
        for tool, (check, test) in expected.items():
            if not (REPO / tool).is_file():  # a tool of the extension layer, once the layer is removed
                continue
            with self.subTest(tool=tool):
                selected = self.select([tool])
                ran = {item['id']: item for item in selected['checks']}
                runner_id = selected.get('covered', {}).get(check, check)
                self.assertIn(runner_id, ran)
                self.assertTrue(runs_whole(ran[runner_id], test))


if __name__ == '__main__':
    unittest.main()
