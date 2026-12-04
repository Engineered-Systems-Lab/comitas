"""The core passes its own tests with the extensions removed: the slow part of the extension removal test.

In a scratch copy with every extension and the layer removed (test_extension_removal.py checks the removal itself), the
tests of the areas most likely to depend on an extension run, each through the repository's own runner and all at once:

- the classification table, its golden pin and the real rows (every tracked file needs a row, the names in a row exist);
- the continuity checker on the copy (links, reachability, devlog settings);
- the checkpoint scope selector, which selects checks from the real table, policy and profiles;
- the shared repository paths and the commit-metadata vocabulary read from the real profiles;
- the modes of the shipped scripts, link retargeting, the agent pointer and the local Job helper, including its brief.

After each extension's removal alone, the first three areas run the same way. A full-suite run would be far too slow for a
test; these are the modules that read the real configuration, which is where a hidden dependency shows: a core test or
tool that fails once an extension is gone without naming it.

It takes minutes, so `continuity-regressions` leaves it out with `--exclude` and its own check, `extension-removal`, runs it
when the removal can be affected: the removal script, an extension's manifest, the policy, the profiles and these test files.
The full suite and release readiness discover it like any other module. It skips when there is no usable Git checkout or no
extension layer to remove, and it never runs itself in the copy, so it cannot recurse."""
import sys
import unittest

from .extension_removal import AREAS, SCRIPT, RemovalCase, run


class AreasTest(RemovalCase):
    def test_the_core_passes_its_tests_with_every_extension_and_the_layer_removed(self):
        run([sys.executable, '-B', SCRIPT, '--all'], self.root)
        self.repository()
        self.core_tests(AREAS)

    def test_the_core_passes_its_first_areas_with_each_extension_removed(self):
        source = self.root
        for manifest in self.manifests:
            with self.subTest(extension=manifest['name']):
                self.root = self.copy_for(manifest)
                run([sys.executable, '-B', SCRIPT, manifest['name']], self.root)
                self.repository()
                self.core_tests(AREAS[:3])
            self.root = source


if __name__ == '__main__':
    unittest.main()
