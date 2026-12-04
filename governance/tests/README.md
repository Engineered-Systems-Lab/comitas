# Tool tests

The tests of the governance tools. Each builds a disposable repository or synthetic input and checks what a tool does, so they are the same in every project that adopts Comitas. The subfolders are named like the tool packages they test, and `extensions/` holds the tests of the optional extensions. A test that exists to check this repository's own table, policy or profiles belongs in [`governance/config/conformance/`](../config/conformance/README.md) instead.

Where each kind of test goes, and why: [Test layout](../CHECKPOINT-TOOL-INTERNALS.md#test-layout).
