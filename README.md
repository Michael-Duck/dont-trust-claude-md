# Don't Trust Claude.md

A zero-trust verification skill (`dont-trust-claude-md`) built specifically for **Antigravity** and **Codex**.

It trains both agents **never to automatically trust** `CLAUDE.md`, `.claude/` artifacts, handoff notes, commit messages, test claims, diffs, or memory entries produced or edited by Claude—and instead to independently audit every claimed path, file content, diff, and runtime behavior before adopting their own verified source of truth and updating persistent memory.

## Design Guarantees

- **Antigravity & Codex only:** Installed solely into Antigravity (`~/.gemini/config/skills/dont-trust-claude-md`) and Codex (`~/.codex/skills/dont-trust-claude-md`). Never installed into `~/.claude/`.
- **Zero global session injection:** Never modifies `GEMINI.md`, `AGENTS.md`, or `hooks.json`. Uses native progressive disclosure so only the short skill description is visible for trigger matching, and `SKILL.md` is loaded **only** when `CLAUDE.md`, `.claude/`, or Claude-authored content/claims are present.
- **Zero external runtime dependencies:** Both the read-only auditor (`audit_claude_claims.py`) and installer (`install.py`) use pure Python 3 standard library.

## Repository Layout

```text
dont-trust-claude-md/
├── install.py                                    # Antigravity & Codex installer (copy/symlink/status/uninstall)
├── skills/
│   └── dont-trust-claude-md/
│       ├── SKILL.md                              # 5-stage zero-trust verification workflow
│       ├── agents/
│       │   └── openai.yaml                       # Codex UI metadata & progressive invocation policy
│       ├── references/
│       │   └── sabotage-patterns.md              # Adversarial sabotage & failure audit checklist
│       └── scripts/
│           └── audit_claude_claims.py            # Read-only path, misdirection & diff sabotage auditor
└── tests/                                        # Unit, integration, installer & skill-spec test suite
```

## Installation

### Copy install (recommended for standalone clones)

```bash
git clone https://github.com/Michael-Duck/dont-trust-claude-md.git
cd dont-trust-claude-md
python3 install.py
```

### Symlink install (live sync from your local checkout)

```bash
python3 install.py --mode symlink
```

### Targeted install, status, and uninstall

```bash
python3 install.py --target antigravity
python3 install.py --target codex
python3 install.py --status
python3 install.py --uninstall
```

## What the Skill Enforces

1. **Inventory Claude artifacts & claims:** Finds `CLAUDE.md`, `CLAUDE.local.md`, `.claude/**`, `.memory/**`, and recent Claude-attributed git commits.
2. **Verify every path & content directly:** Checks every referenced path on disk (flagging missing paths and broken symlinks), reads live source files directly, and confirms real execution wiring rather than dead code.
3. **Adversarial diff & sabotage audit:** Scans staged, unstaged, revision-range, and untracked files for:
   - Skipped/neutered tests (`@pytest.mark.skip`, `pytest.skip`, `unittest.skip`, `it.skip`, `test.fixme`, `#[ignore]`, `t.Skip`)
   - Trivial/tautological assertions (`assert True`, `expect(true).toBe(true)`, `assert_eq!(true, true)`)
   - Deleted test files and test files with assertions removed without replacement
   - Single-line and multi-line swallowed errors (`except Exception:\n    pass`, empty `catch (...) {}`)
   - Verification bypasses (`|| true`, `--no-verify`, `continue-on-error: true`, `set +e`)
   - Type-checker / linter suppressions (`@ts-ignore`, `# type: ignore`, `# noqa`, `eslint-disable`, `//nolint`)
   - Production stubs (`todo!()`, `unimplemented!()`, `NotImplementedError`)
   - Verification-suppression / blind-trust directives inside `CLAUDE.md`
4. **Build your own source of truth:** Re-runs builds/tests/repros directly and classifies every claim as `VERIFIED`, `REFUTED`, or `UNVERIFIED`.
5. **Reconcile persistent memory:** Updates `.memory/` and session handoff notes strictly with independently verified facts and purges debunked Claude claims.

## Running the Auditor Directly

```bash
# Audit current repo (Markdown summary; exits 0 if clean, 1 if findings exist)
python3 skills/dont-trust-claude-md/scripts/audit_claude_claims.py --repo /path/to/repo

# Machine-readable JSON with extra Claude handoff file and commit range
python3 skills/dont-trust-claude-md/scripts/audit_claude_claims.py \
  --repo /path/to/repo \
  --claims HANDOFF.md \
  --rev-range HEAD~5..HEAD \
  --json
```

## Running the Test Suite

```bash
python3 -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
