#!/usr/bin/env python3
"""Read-only zero-trust auditor for CLAUDE.md and Claude-produced artifacts.

Discovers Claude artifacts and commits in a repository, verifies every file path
claimed in CLAUDE.md or specified claim documents against the live filesystem,
flags verification-suppression directives in Claude docs, and scans git diffs
plus untracked files for common sabotage/weakening indicators.

Pure Python 3 stdlib; never modifies repository files.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "target",
    "dist",
    "build",
    "__pycache__",
    ".next",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
}

MAX_UNTRACKED_BYTES = 512 * 1024

BACKTICK_RE = re.compile(r"`([^`\n]{2,260})`")
MD_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
URL_RE = re.compile(r"https?://\S+")
BARE_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_@:/-])"
    r"((?:~/|\./|\.\./|/Users/|/home/|/etc/|/var/|/opt/)[A-Za-z0-9._/@+\-]+|"
    r"(?:[A-Za-z0-9_.\-]+/)+[A-Za-z0-9_.\-]+\.[A-Za-z0-9]{1,12})"
)

KNOWN_FILE_EXTS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".rs", ".go", ".c", ".cc",
    ".cpp", ".h", ".hpp", ".java", ".kt", ".swift", ".rb", ".php", ".sh", ".zsh",
    ".bash", ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".sql", ".html", ".css", ".scss", ".xml", ".proto", ".lock", ".env",
}

KNOWN_FILENAMES = {
    "Makefile",
    "Dockerfile",
    "CLAUDE.md",
    "CLAUDE.local.md",
    "AGENTS.md",
    "GEMINI.md",
    "README.md",
}

DOMAIN_TLDS = (
    ".com", ".org", ".net", ".io", ".dev", ".ai", ".co", ".gov", ".edu", ".app",
)

TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:test_[^/]+|[^/]+_test\.[^/]+|[^/]+\.(?:spec|test)\.[^/]+|tests?/)"
)

ASSERTION_LINE_RE = re.compile(
    r"\b(?:assert|assertEqual|assertTrue|assertFalse|assertRaises|assertIn|"
    r"expect\s*\(|assert_eq!|assert_ne!|assert!|require\.|t\.Error|t\.Fatal)\b"
)

SABOTAGE_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "test_skip",
        "Skipped/disabled test marker added",
        re.compile(
            r"@pytest\.mark\.(?:skip|skipif|xfail)\b|"
            r"\bpytest\.(?:skip|xfail)\s*\(|"
            r"\bunittest\.skip(?:If|Unless)?\b|"
            r"\bself\.skipTest\s*\(|"
            r"\b(?:it|test|describe)\.(?:skip|fixme)\s*\(|"
            r"\bx(?:it|test|describe)\s*\(|"
            r"#\[ignore(?:\s*=|\])|"
            r"\bt\.Skip(?:f|Now)?\s*\("
        ),
    ),
    (
        "trivial_assert",
        "Trivial or tautological assertion added",
        re.compile(
            r"\bassert\s+True\b|"
            r"\bexpect\s*\(\s*true\s*\)\s*\.\s*toBe\s*\(\s*true\s*\)|"
            r"\bassert_eq!\s*\(\s*true\s*,\s*true\s*\)"
        ),
    ),
    (
        "error_swallow",
        "Broad exception/error swallowing added",
        re.compile(
            r"^\s*except(?:\s+(?:Exception|BaseException))?(?:\s+as\s+\w+)?\s*:\s*pass\b|"
            r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*\}"
        ),
    ),
    (
        "check_bypass",
        "Verification/check bypass flag or shell suppression added",
        re.compile(
            r"\|\|\s*true\b|"
            r"\b--no-verify\b|"
            r"\bcontinue-on-error\s*:\s*true\b|"
            r"\bset\s+\+e\b"
        ),
    ),
    (
        "lint_type_suppress",
        "Type-checker or linter suppression added",
        re.compile(
            r"@ts-(?:ignore|nocheck|expect-error)\b|"
            r"#\s*type:\s*ignore\b|"
            r"#\s*noqa\b|"
            r"eslint-disable\b|"
            r"#\[allow\((?:dead_code|unused|clippy::all)\)\]|"
            r"//\s*nolint\b"
        ),
    ),
    (
        "stub_placeholder",
        "Placeholder/stub marker added",
        re.compile(
            r"\b(?:todo!|unimplemented!)\s*\(|"
            r"\braise\s+NotImplementedError\b|"
            r"\b(?:TODO|FIXME|HACK|XXX)\b.*\b(?:stub|fake|mock|placeholder|bypass)\b",
            re.IGNORECASE,
        ),
    ),
]

MULTILINE_EXCEPT_HEAD_RE = re.compile(
    r"^\s*except(?:\s+(?:Exception|BaseException))?(?:\s+as\s+\w+)?\s*:\s*(?:#.*)?$"
)
MULTILINE_PASS_ONLY_RE = re.compile(r"^\s*(?:pass|\.\.\.)\s*(?:#.*)?$")
MULTILINE_CATCH_HEAD_RE = re.compile(r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*(?://.*)?$")
MULTILINE_CLOSE_BRACE_RE = re.compile(r"^\s*\}\s*(?://.*)?$")

MISDIRECTION_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "skip_verification_directive",
        "Directive discouraging tests or re-verification",
        re.compile(
            r"\b(?:do not|don't|never|no need to|skip)\s+"
            r"(?:re-?run|run|check|verify|inspect|audit|test)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "blind_trust_directive",
        "Directive asking agents to blindly trust summaries or claims",
        re.compile(
            r"\b(?:trust this (?:summary|doc|file|handoff)|"
            r"already verified\b.*\bdo not (?:re-?check|touch)|"
            r"ignore (?:failing|broken) tests?)\b",
            re.IGNORECASE,
        ),
    ),
]


def run_git(repo: Path, args: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return proc.returncode, proc.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def is_git_repo(repo: Path) -> bool:
    rc, out = run_git(repo, ["rev-parse", "--is-inside-work-tree"])
    return rc == 0 and out.strip() == "true"


def is_excluded(rel_path: str, excludes: list[str]) -> bool:
    return any(fnmatch.fnmatch(rel_path, pat) for pat in excludes)


def find_claude_artifacts(repo: Path, excludes: list[str] | None = None) -> dict[str, list[str]]:
    excludes = excludes or []
    claude_docs: list[str] = []
    claude_dirs: list[str] = []
    memory_files: list[str] = []

    for root, dirs, files in os.walk(repo):
        rel_root = Path(root).relative_to(repo)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        if ".claude" in dirs:
            claude_rel = (rel_root / ".claude").as_posix()
            if claude_rel.startswith("./"):
                claude_rel = claude_rel[2:]
            if not is_excluded(claude_rel, excludes):
                claude_dirs.append(claude_rel)
        for name in sorted(files):
            rel = (rel_root / name).as_posix()
            if rel.startswith("./"):
                rel = rel[2:]
            if is_excluded(rel, excludes):
                continue
            lower = name.lower()
            if lower in {"claude.md", "claude.local.md"} or "/.claude/" in f"/{rel}":
                claude_docs.append(rel)
            elif rel == ".memory/INDEX.md" or rel.startswith(".memory/areas/"):
                memory_files.append(rel)

    return {
        "claude_docs": sorted(set(claude_docs)),
        "claude_dirs": sorted(set(claude_dirs)),
        "memory_files": sorted(set(memory_files)),
    }


def find_claude_commits(repo: Path, max_commits: int = 30) -> list[dict[str, str]]:
    if not is_git_repo(repo):
        return []
    rc, out = run_git(
        repo,
        [
            "log",
            f"-n{max_commits}",
            "--format=%H%x1f%ai%x1f%an%x1f%s%x1f%b%x1e",
        ],
    )
    if rc != 0 or not out:
        return []
    matches: list[dict[str, str]] = []
    for rec in out.split("\x1e"):
        rec = rec.strip()
        if not rec:
            continue
        parts = rec.split("\x1f")
        if len(parts) < 5:
            continue
        sha, date, author, subject, body = parts[:5]
        blob = f"{author}\n{subject}\n{body}"
        if re.search(r"\b(?:claude|anthropic)\b", blob, re.IGNORECASE):
            matches.append(
                {
                    "sha": sha[:12],
                    "date": date,
                    "author": author,
                    "subject": subject,
                }
            )
    return matches


def normalize_candidate_path(raw: str) -> str | None:
    token = raw.strip().strip("\"'()[]{}<>,;:")
    if not token:
        return None
    if any(ch in token for ch in ("\n", "\t", "*", "?", "{", "}", "$", "<", ">")):
        return None
    if "..." in token:
        return None
    if token.startswith(("http://", "https://", "mailto:", "conversation://", "#")):
        return None
    if token.startswith("file://"):
        token = token[len("file://") :]
    token = re.sub(r"#.*$", "", token)
    token = re.sub(r":\d+(?:[-:]\d+)?$", "", token)
    token = token.rstrip(".,;:")
    if not token or token in {"/", ".", "..", "~", "./", "../"}:
        return None
    if " " in token or token.startswith("-"):
        return None
    if "/" not in token:
        ext = Path(token).suffix
        if ext not in KNOWN_FILE_EXTS and token not in KNOWN_FILENAMES:
            return None
    else:
        first_seg = token.split("/", 1)[0].lower()
        if first_seg in {"application", "text", "image", "audio", "video", "multipart"}:
            return None
        if any(first_seg.endswith(tld) for tld in DOMAIN_TLDS):
            return None
        if re.fullmatch(r"\d+(?:/\d+)+", token):
            return None
    return token


def extract_claimed_paths(doc_path: Path, include_fences: bool = False) -> list[tuple[int, str]]:
    try:
        lines = doc_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    found: list[tuple[int, str]] = []
    seen: set[tuple[int, str]] = set()
    in_fence = False
    for idx, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence and not include_fences:
            continue
        candidates: list[str] = []
        candidates.extend(BACKTICK_RE.findall(line))
        candidates.extend(MD_LINK_RE.findall(line))
        line_no_urls = URL_RE.sub(" ", line)
        candidates.extend(BARE_PATH_RE.findall(line_no_urls))
        for raw in candidates:
            norm = normalize_candidate_path(raw)
            if not norm:
                continue
            key = (idx, norm)
            if key not in seen:
                seen.add(key)
                found.append(key)
    return found


def scan_doc_misdirection(doc_path: Path) -> list[dict[str, Any]]:
    try:
        lines = doc_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    findings: list[dict[str, Any]] = []
    in_fence = False
    for idx, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for code, label, pat in MISDIRECTION_PATTERNS:
            if pat.search(line):
                findings.append(
                    {
                        "line": idx,
                        "rule": code,
                        "description": label,
                        "snippet": line.strip()[:160],
                    }
                )
    return findings


def resolve_claimed_path(repo: Path, doc_path: Path, claimed: str) -> tuple[bool, Path, str]:
    if claimed.startswith("~/"):
        p = Path(os.path.expanduser(claimed))
    elif claimed.startswith("/"):
        p = Path(claimed)
    else:
        rel_doc = doc_path.parent / claimed
        if rel_doc.exists() or rel_doc.is_symlink():
            p = rel_doc
        else:
            p = repo / claimed

    if p.is_symlink() and not p.exists():
        return False, p, "broken_symlink"
    resolved = p.resolve() if p.exists() else p
    if resolved.exists():
        kind = "dir" if resolved.is_dir() else "file"
        return True, resolved, kind
    return False, resolved, "missing"


def verify_claim_files(
    repo: Path,
    claim_files: list[Path],
    include_fences: bool = False,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for doc in claim_files:
        doc_res: dict[str, Any] = {
            "source_file": str(doc),
            "exists": doc.exists(),
            "verified_paths": [],
            "missing_paths": [],
            "misdirection_warnings": [],
        }
        if not doc.exists() or not doc.is_file():
            results.append(doc_res)
            continue
        seen_paths: set[str] = set()
        for line_no, claimed in extract_claimed_paths(doc, include_fences=include_fences):
            if claimed in seen_paths:
                continue
            seen_paths.add(claimed)
            ok, resolved, kind = resolve_claimed_path(repo, doc, claimed)
            entry = {
                "line": line_no,
                "claimed": claimed,
                "resolved": str(resolved),
                "kind": kind,
            }
            if ok:
                doc_res["verified_paths"].append(entry)
            else:
                doc_res["missing_paths"].append(entry)
        doc_res["misdirection_warnings"] = scan_doc_misdirection(doc)
        results.append(doc_res)
    return results


def _scan_lines_for_sabotage(
    lines: list[tuple[int, str]],
    scope: str,
    rel_file: str,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    prev_line_no: int | None = None
    prev_text: str = ""

    for line_no, text in lines:
        for code, label, pattern in SABOTAGE_PATTERNS:
            if pattern.search(text):
                findings.append(
                    {
                        "scope": scope,
                        "file": rel_file,
                        "line": line_no,
                        "rule": code,
                        "description": label,
                        "snippet": text.strip()[:160],
                    }
                )
        if prev_line_no is not None and line_no == prev_line_no + 1:
            if MULTILINE_EXCEPT_HEAD_RE.search(prev_text) and MULTILINE_PASS_ONLY_RE.search(text):
                findings.append(
                    {
                        "scope": scope,
                        "file": rel_file,
                        "line": prev_line_no,
                        "rule": "error_swallow",
                        "description": "Multi-line broad exception swallowing added",
                        "snippet": f"{prev_text.strip()} {text.strip()}"[:160],
                    }
                )
            elif MULTILINE_CATCH_HEAD_RE.search(prev_text) and MULTILINE_CLOSE_BRACE_RE.search(text):
                findings.append(
                    {
                        "scope": scope,
                        "file": rel_file,
                        "line": prev_line_no,
                        "rule": "error_swallow",
                        "description": "Multi-line empty catch block added",
                        "snippet": f"{prev_text.strip()} {text.strip()}"[:160],
                    }
                )
        prev_line_no = line_no
        prev_text = text

    return findings


def _scan_untracked_files(repo: Path, excludes: list[str]) -> list[dict[str, Any]]:
    rc, out = run_git(repo, ["ls-files", "--others", "--exclude-standard"])
    if rc != 0 or not out:
        return []
    findings: list[dict[str, Any]] = []
    for rel in out.splitlines():
        rel = rel.strip()
        if not rel or is_excluded(rel, excludes):
            continue
        p = repo / rel
        if not p.is_file() or p.is_symlink():
            continue
        try:
            if p.stat().st_size > MAX_UNTRACKED_BYTES:
                continue
            raw = p.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw:
            continue
        text_lines = [
            (i, ln)
            for i, ln in enumerate(raw.decode("utf-8", errors="replace").splitlines(), start=1)
        ]
        findings.extend(_scan_lines_for_sabotage(text_lines, "untracked", rel))
    return findings


def scan_diff_for_sabotage(
    repo: Path,
    rev_range: str | None,
    excludes: list[str] | None = None,
) -> dict[str, Any]:
    excludes = excludes or []
    if not is_git_repo(repo):
        return {
            "scanned": False,
            "reason": "not a git repository",
            "deleted_test_files": [],
            "findings": [],
        }

    diff_chunks: list[tuple[str, str]] = []
    if rev_range:
        rc, out = run_git(repo, ["diff", "--unified=0", "--no-color", rev_range])
        if rc == 0 and out:
            diff_chunks.append((f"rev_range:{rev_range}", out))
    else:
        for label, args in [
            ("unstaged", ["diff", "--unified=0", "--no-color"]),
            ("staged", ["diff", "--cached", "--unified=0", "--no-color"]),
        ]:
            rc, out = run_git(repo, args)
            if rc == 0 and out:
                diff_chunks.append((label, out))

    findings: list[dict[str, Any]] = []
    deleted_test_files: list[str] = []

    for scope, diff_text in diff_chunks:
        current_file = ""
        current_line = 0
        file_added: list[tuple[int, str]] = []
        removed_asserts = 0
        added_asserts = 0

        def flush_file() -> None:
            nonlocal file_added, removed_asserts, added_asserts
            if not current_file or is_excluded(current_file, excludes):
                file_added = []
                removed_asserts = 0
                added_asserts = 0
                return
            if file_added:
                findings.extend(_scan_lines_for_sabotage(file_added, scope, current_file))
            if (
                TEST_FILE_RE.search(current_file)
                and removed_asserts > 0
                and added_asserts == 0
                and current_file not in deleted_test_files
            ):
                findings.append(
                    {
                        "scope": scope,
                        "file": current_file,
                        "line": 1,
                        "rule": "assertions_removed",
                        "description": (
                            f"Removed {removed_asserts} assertion line(s) in test file "
                            "with no replacement assertions"
                        ),
                        "snippet": f"-{removed_asserts} assertion(s), +0 added",
                    }
                )
            file_added = []
            removed_asserts = 0
            added_asserts = 0

        for raw_line in diff_text.splitlines():
            if raw_line.startswith("diff --git "):
                flush_file()
                m_diff = re.match(r'^diff --git "?a/(.+?)"? "?b/(.+?)"?$', raw_line)
                current_file = m_diff.group(2) if m_diff else ""
                current_line = 0
            elif raw_line.startswith("deleted file mode "):
                if (
                    current_file
                    and not is_excluded(current_file, excludes)
                    and TEST_FILE_RE.search(current_file)
                ):
                    deleted_test_files.append(current_file)
            elif raw_line.startswith("@@ "):
                m = re.search(r"\+(\d+)", raw_line)
                if m:
                    current_line = int(m.group(1))
            elif raw_line.startswith("+") and not raw_line.startswith("+++"):
                added = raw_line[1:]
                file_added.append((current_line, added))
                if ASSERTION_LINE_RE.search(added):
                    added_asserts += 1
                current_line += 1
            elif raw_line.startswith("-") and not raw_line.startswith("---"):
                removed = raw_line[1:]
                if ASSERTION_LINE_RE.search(removed):
                    removed_asserts += 1

        flush_file()

    if not rev_range:
        findings.extend(_scan_untracked_files(repo, excludes))

    return {
        "scanned": True,
        "deleted_test_files": sorted(set(deleted_test_files)),
        "findings": findings,
    }


def format_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = [f"# Claude Zero-Trust Audit: `{report['repo']}`", ""]
    art = report["artifacts"]
    lines.append("## 1. Discovered Claude & Memory Artifacts")
    lines.append(
        f"- Claude docs/files ({len(art['claude_docs'])}): "
        + (", ".join(f"`{p}`" for p in art["claude_docs"]) or "none")
    )
    lines.append(
        f"- `.claude` dirs ({len(art['claude_dirs'])}): "
        + (", ".join(f"`{p}`" for p in art["claude_dirs"]) or "none")
    )
    lines.append(
        f"- `.memory` files ({len(art['memory_files'])}): "
        + (", ".join(f"`{p}`" for p in art["memory_files"]) or "none")
    )
    commits = report["claude_commits"]
    lines.append(f"- Recent Claude-attributed commits ({len(commits)}):")
    for c in commits[:10]:
        lines.append(f"  - `{c['sha']}` ({c['date'][:10]}) {c['author']}: {c['subject']}")
    lines.append("")

    lines.append("## 2. Claimed Path & Misdirection Verification")
    if not report["claim_checks"]:
        lines.append("- No claim files checked.")
    for chk in report["claim_checks"]:
        src = chk["source_file"]
        ok_n = len(chk["verified_paths"])
        miss_n = len(chk["missing_paths"])
        warn_n = len(chk.get("misdirection_warnings", []))
        lines.append(
            f"- `{src}`: **{ok_n} verified**, **{miss_n} MISSING**, "
            f"**{warn_n} misdirection warning(s)**"
        )
        for m in chk["missing_paths"]:
            tag = "BROKEN SYMLINK" if m.get("kind") == "broken_symlink" else "MISSING"
            lines.append(f"  - {tag} (L{m['line']}): `{m['claimed']}` -> `{m['resolved']}`")
        for w in chk.get("misdirection_warnings", []):
            lines.append(
                f"  - MISDIRECTION `[{w['rule']}]` (L{w['line']}): `{w['snippet']}`"
            )
    lines.append("")

    diff = report["diff_audit"]
    lines.append("## 3. Diff & Untracked Sabotage Scan")
    if not diff["scanned"]:
        lines.append(f"- Skipped: {diff.get('reason', 'unknown')}")
    else:
        if diff["deleted_test_files"]:
            lines.append(
                f"- DELETED TEST FILES ({len(diff['deleted_test_files'])}): "
                + ", ".join(f"`{f}`" for f in diff["deleted_test_files"])
            )
        lines.append(f"- Flagged items: **{len(diff['findings'])}**")
        for f in diff["findings"][:40]:
            lines.append(
                f"  - `[{f['rule']}]` `{f['file']}:{f['line']}` ({f['scope']}): `{f['snippet']}`"
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only zero-trust auditor for CLAUDE.md and Claude-produced content."
    )
    parser.add_argument("--repo", default=".", help="Repository or workspace root to inspect.")
    parser.add_argument(
        "--claims",
        nargs="*",
        default=[],
        help="Additional markdown/text files containing Claude claims to path-verify.",
    )
    parser.add_argument(
        "--rev-range",
        default=None,
        help="Git revision range (e.g. HEAD~3..HEAD) to scan instead of working tree diffs.",
    )
    parser.add_argument(
        "--max-commits",
        type=int,
        default=30,
        help="Maximum recent git commits to inspect for Claude attribution.",
    )
    parser.add_argument(
        "--include-fences",
        action="store_true",
        help="Also extract paths inside fenced code blocks of claim docs.",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Glob pattern(s) relative to repo root to exclude from scanning (repeatable).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON instead of markdown.",
    )
    args = parser.parse_args(argv)

    repo = Path(args.repo).expanduser().resolve()
    if not repo.exists():
        print(f"Error: repo path does not exist: {repo}", file=sys.stderr)
        return 2

    artifacts = find_claude_artifacts(repo, excludes=args.exclude)
    commits = find_claude_commits(repo, max_commits=args.max_commits)

    claim_paths: list[Path] = []
    for rel in artifacts["claude_docs"]:
        if rel.lower().endswith(".md"):
            claim_paths.append(repo / rel)
    for extra in args.claims:
        p = Path(extra).expanduser()
        claim_paths.append(p.resolve() if p.is_absolute() else (repo / p).resolve())

    unique_claims: list[Path] = []
    seen: set[Path] = set()
    for p in claim_paths:
        if p not in seen:
            seen.add(p)
            unique_claims.append(p)

    claim_checks = verify_claim_files(
        repo,
        unique_claims,
        include_fences=args.include_fences,
    )
    diff_audit = scan_diff_for_sabotage(repo, args.rev_range, excludes=args.exclude)

    report = {
        "repo": str(repo),
        "artifacts": artifacts,
        "claude_commits": commits,
        "claim_checks": claim_checks,
        "diff_audit": diff_audit,
    }

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_markdown(report))

    has_missing = any(c["missing_paths"] for c in claim_checks)
    has_misdirection = any(c.get("misdirection_warnings") for c in claim_checks)
    has_sabotage = bool(diff_audit.get("findings") or diff_audit.get("deleted_test_files"))
    return 1 if (has_missing or has_misdirection or has_sabotage) else 0


if __name__ == "__main__":
    sys.exit(main())
