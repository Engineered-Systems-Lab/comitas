# Comitas

*A governance framework for AI-assisted Git repositories.*

> Governed work for AI agents, landed only on your sealed approval.

Comitas is a framework of rules and tools for Git repositories where several AI agents work together. A Coordinator agent keeps the queue and hands each Job to a worker, which does it in a worktree of its own, following the same process every time: an explicit scope, the checks chosen from what changed, and a sealed candidate. One person, the lead developer, approves every change, and how much approval it takes depends on how sensitive the change is: a less sensitive change can land on a single go, while the most sensitive changes, such as to the approval machinery, always need a second, sealed approval.

Comitas is Latin for courtesy and friendliness: the spirit in which people and AI agents work together here.

It is reusable: the process, the rules and the tooling, with no project in it:

- a **checkpoint workflow**: explicit scope, a preview of the change before anything is staged (required by default when any path is not a record; the lead developer may [waive it](governance/ROLE-WORKER.md#the-preview-waiver) or ask for one), a sealed transaction, validation chosen from what changed, and a commit only after the lead developer approves the exact candidate. The classification table grades [how sensitive](governance/ARTIFACT-CLASSIFICATION.md#approval-sensitive-paths) each path is: low, medium or high. When every path is within the sensitivity the project's feature switch allows (low, or low and medium; none when the switch is off), a go at the preview approves that exact candidate, if the sealed result is identical and every check passes ([early conditional approval](governance/CHECKPOINT-WORKFLOW.md#early-conditional-approval)). Otherwise, and always for a high-sensitivity path or a change without a preview, the lead developer approves the sealed candidate after its checks have passed;
- **transaction-owned Git worktrees**, so several workers can run in parallel without sharing a checkout or an index, with guarded integration;
- **local job coordination**: JSON records of the work in flight, hand-offs between workers, an execution status that shows overlaps before they collide, and a read-only [lookup](governance/LOCAL-COORDINATION.md#finding-the-work-of-a-job) from a Job handle to its live work, the history of its previews and the review findings and responses of each;
- **one classification table**, in two files read as one (the framework's rows in `governance/ARTIFACT-CLASSIFICATION.md`, yours in `project-governance/ARTIFACT-CLASSIFICATION.md`), that says what every path is, which validation a change to it needs and how sensitive that change is to approval, read by every tool;
- a **continuity and recovery chain**: a deterministic check of the documents, links and logs, and a versioned way for a fresh agent to reconstruct the project state from the repository alone;
- an **agent entry and three roles**: every agent starts at the [agent orientation](governance/AGENT-ORIENTATION.md) and acts as the Coordinator, a worker or a read-only [reviewer](governance/ROLE-REVIEWER.md), with a [reading map](governance/READING-MAP.md) for each step and a list of known traps ([worker hazards](governance/WORKER-HAZARDS.md));
- an optional **[review step](governance/REVIEW-STEP.md)** at the go: the go is asked with `Go`, `Review with Codex` and `Review with Claude`, as buttons in one dialog or, where the host has no dialog that holds three, as replies to type. On the lead developer's choice the worker has that reviewer read the exact candidate (by one command, or a brief the lead developer pastes) and shows its numbered findings, which are data, never an approval. By default the worker does not wait: it gives each finding an outcome (fixed, fixed differently, rejected with a reason, or postponed to a follow-up, the default for a minor finding or a note) and acts on it. The lead developer can override any outcome or ask the worker to wait before it fixes anything, a fix is a new preview with a fresh go, and a review stops after two rounds unless the lead developer asks for another;
- **Mission Control**, an optional [extension](governance/extensions/mission_control/README.md): a read-only local terminal over the decisions, rationale, logs, documents and commits;
- the **diff viewer**, an optional [extension](governance/extensions/diff_viewer/README.md): one readable HTML page of the exact candidate (file tree, changes side by side), linked beside each preview and sealed review (or a notice when it cannot be rendered) so you can read what you approve in a browser, and able to compare the rounds of a mission that was previewed more than once; it grants no approval;
- the **decision registry and rationale** for each of these rules, so you know why they are there before you change them.

**What approval guarantees, and its limits.** Human approval binds to the exact reviewed transaction: its candidate and its validation evidence. A go at the preview binds the previewed candidate, and holds only if the sealed result is identical and every check passes. A change that invalidates either binding requires a fresh approval, except through the optional guarded carry. When enabled, the guarded carry preserves an approval after main advances only when all its conditions hold: the change merges cleanly, the approved change and commit message are preserved under the documented comparison rules, the validation selection (framework and project checks alike) remains unchanged, and every selected check passes again. The same switch carries a go to a moved main before the commit only when the previewed change and message merge cleanly and unchanged, the facts derived on the new main equal the previewed ones and the go is still eligible there; every check then runs at the seal ([go carry](governance/CHECKPOINT-TOOL-CARRY.md#the-go-carry)). This verifies preservation and passing checks; it does not prove that the combined result is semantically correct or that parallel changes are independent ([approval](governance/CHECKPOINT-WORKFLOW.md#exact-approval-and-execution), [guarded carry](governance/CHECKPOINT-TOOL-CARRY.md#the-carry)).

The documents are written as rules: the requirement keywords of RFC 2119 mark what is required, the lead developer is the person who holds final approval, and the Coordinator is the role that plans the work and hands out Jobs.

## Layout

`governance/` is the framework: do not edit it, because an upgrade replaces it wholesale. `project-governance/` is yours: the files the tools read beside the framework's, listed in [Project governance files](governance/PROJECT-GOVERNANCE.md); an upgrade never touches it. The project's own files are `AGENTS.md`, `docs/` and `devlog/`; every agent starts at `governance/AGENT-ORIENTATION.md`, which `AGENTS.md` points to.

| Folder | What it holds | Yours to edit? |
| --- | --- | --- |
| `AGENTS.md` | the project's own guidance: a pointer to the framework entry, what the project is and its authority map | yes |
| `governance/` | the rules, workflow, decisions and rationale, with the folders below inside it | no: it is the framework, and an upgrade replaces it; your own rules and decisions go in `project-governance/` |
| `governance/tools/` | the commands (checkpoint, worktree guard, local jobs, review step, approval words, worker context, continuity, classification explainer, timing record, test runner, runtime guard and the adoption helper, each a script at this level) with their implementation in the packages `lifecycle/`, `worktrees/`, `coordination/`, `support/` and `continuity/` | no: this is what you update from Comitas |
| `governance/tests/` | the tests of the tools, in folders named like the packages they test (`lifecycle/`, `worktrees/`, `coordination/`, `support/`, `continuity/`) | no: they come with the tools |
| `governance/extensions/` | the optional pieces of the framework, each in its own folder (today Mission Control, a read-only local terminal, and the diff viewer, a readable page of the exact candidate for each review), with the script that removes one; the core never depends on them | no: remove an extension you do not want with `python -B governance/extensions/remove_extension.py <name>` |
| `governance/tests/extensions/` | the tests of the extensions, one folder each | no: they come with the extensions |
| `governance/config/` | what the framework tells the tools: policy, profiles, the framework's classification golden pin, the framework part of the reconstruction contract, the append-only lists, and the conformance tests that pin that content (`conformance/`); framework content only | no: it comes with the framework |
| `project-governance/` | your side of the governance: your classification table and its golden pin, your rules, decisions and rationale, your feature switches, the commit-history declaration, commit citations, devlog settings, Mission Control inputs and port and your part of the reconstruction contract, each with a starter from Comitas; and, only when you need them, additions to the policy and profiles, your own append-only lists, declared workers of historical commits, a frozen manifest and selector expectations, for which Comitas ships no file. [Project governance files](governance/PROJECT-GOVERNANCE.md) lists them all with their keys and defaults | yes: it is yours, and an upgrade never touches it |
| `docs/` | your architecture, plan and progress (placeholders here) | yes |
| `devlog/` | the historical record of project-state transitions: your conventions (the style of an entry, yours to rewrite) and the index, no entries yet; the folder name and the date format are settings | yes |
| `governance/scripts/` | the thin shell entry point for the claims commands (status, watch, clear, doctor; committed executable, mode 100755) | rarely |
| `governance/VERSION`, `governance/CHANGELOG.md` | the Comitas version and what changed in it | no: they come with Comitas |

"Yours" in this README, and "the project's" or "owns" in the governance documents, say who maintains a file. They do not say who holds the rights in it: every file Comitas ships, the starter files included, is licensed material ([License](#license)).

Python 3.13 or later and Git are the only requirements of the tools; Node.js is needed only for the Mission Control terminal checks. On Windows run the shell commands from Git Bash.

## Adopting and running a project

[Project lifecycle](governance/PROJECT-LIFECYCLE.md) is the one page for the lead developer, in six phases, each with the commands you run yourself and links to the sections that own the details:

1. **Adopt.** Either click "Use this template" on GitHub (leave "Include all branches" off) and clone the new repository, which needs no adoption helper, or export the tracked files of `main` into a new empty folder (do not copy Comitas, which would take its `.git` history), run `git init -b main` and `git add -A`, run the adoption helper `python -B governance/tools/adopt.py` once, and make the first commit. After either route, initialize `project-governance/config/commit-history.json` following [Commit history](governance/PROJECT-GOVERNANCE.md#commit-history).
2. **Set up.** Make the files yours (`AGENTS.md`, `docs/`, this README and `project-governance/`), run the continuity check and the test suite, and claim the Coordinator role with `local_jobs.py claim-coordinator`.
3. **Run.** Give orders to the Coordinator, watch the work with `governance/scripts/claims.sh` and Mission Control, give the go (or choose a review) and, when one is needed, the Approve in the workers' own sessions, and push.
4. **Repair.** Clear stale claims, check the claims database and remove a stale lock.
5. **Change.** Turn a feature switch off or remove an extension.
6. **Upgrade.** Replace `governance/` with a new release, read the Migration notes of the [changelog](governance/CHANGELOG.md) and run the checks.

This README is yours to rewrite and an upgrade never replaces it, so the steps are kept in that page and not here. The export carries `LICENSE` and `governance/NOTICE`; keep both ([License](#license)).

## Contributions

External contributions are not accepted at this time. Please do not submit code or patches. Questions and bug reports are welcome through Issues.

## License

Comitas is licensed under the PolyForm Noncommercial License 1.0.0, with the Required Notice in the first line of [LICENSE](LICENSE). This summary does not replace the license text:

- **Permitted purposes.** You may use, copy, change and distribute Comitas, and make new works based on it, for a permitted purpose: any noncommercial purpose; personal use for research, experiment and testing for the benefit of public knowledge, personal study, private entertainment, hobby projects, amateur pursuits or religious observance, without any anticipated commercial application; and use by a charitable organization, an educational institution, a public research organization, a public safety or health organization, an environmental protection organization or a government institution, whatever the source of its funding.
- **Other uses** need a separate permission from the licensor. The license gives none, and this repository makes no offer of one.
- **Notices.** Anyone who gets a copy of any part of Comitas from you must also get the license terms or their URL, and every `Required Notice:` line. `LICENSE` carries both for the whole of Comitas, and [governance/NOTICE](governance/NOTICE) carries them for a copy of `governance/` or of any part of it, an extension included.
- **Your project.** These terms do not cover material you write yourself. They keep covering what you retain from Comitas, whether or not you changed it, and owning your project does not change that.
- **The rest of the license** includes a patent license that ends if you make a written claim that the software infringes a patent, no right to sublicense, a 32-day period to come into compliance after a first written notice of a violation, and no warranty and no liability as far as the law allows.
- **What the license does not say.** It licenses the rights the licensor holds in the material. It does not protect the governance method or the ideas, it is not a statement that every part of the material is protected by copyright (parts were written with AI tools, as the [contribution record](governance/CONTRIBUTION-RECORD.md) says), and it is not a statement that the material is free of third-party rights. Third-party material would keep its own license and notice; none has been identified ([contribution register](governance/CONTRIBUTION-REGISTER.md)).

How contributions to the framework are handled is in [Contributing](governance/CONTRIBUTING.md). The framework was extracted from an earlier private project of the licensor.

## What was left out

Comitas carries the governance framework only: it holds no project logs, services, datasets, design or plan documents, component validation gates or service scripts, and nothing machine-local. Those are yours to add. The framework's decisions are numbered with the prefix G, and the numbers that are not listed in its decisions document were retired before release; your project's decisions are D decisions in `project-governance/DECISIONS.md`.
