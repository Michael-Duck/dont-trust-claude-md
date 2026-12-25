#!/usr/bin/env python3
"""Installer for the Don't Trust Claude.md skill (Antigravity & Codex only).

Installs the skill using each agent's progressive-disclosure skills directory:
  - Antigravity: ~/.gemini/config/skills/dont-trust-claude-md
  - Codex:       ~/.codex/skills/dont-trust-claude-md

Never touches ~/.claude/, global rules (GEMINI.md / AGENTS.md), or hooks.json.
Pure Python 3 stdlib.
"""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
from pathlib import Path

SKILL_NAME = "dont-trust-claude-md"
REPO_ROOT = Path(__file__).resolve().parent
SKILL_SRC = REPO_ROOT / "skills" / SKILL_NAME


def target_paths(home: Path, target: str) -> dict[str, Path]:
    mapping = {
        "antigravity": home / ".gemini" / "config" / "skills" / SKILL_NAME,
        "codex": home / ".codex" / "skills" / SKILL_NAME,
    }
    if target == "both":
        return mapping
    return {target: mapping[target]}


def _remove_existing(dest: Path) -> None:
    if dest.is_symlink() or dest.is_file():
        dest.unlink()
    elif dest.is_dir():
        shutil.rmtree(dest)


def _ensure_script_executable(skill_dir: Path) -> None:
    script = skill_dir / "scripts" / "audit_claude_claims.py"
    if script.is_file() and not script.is_symlink():
        mode = script.stat().st_mode
        script.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def install_skill(
    targets: dict[str, Path],
    mode: str,
    dry_run: bool = False,
) -> list[str]:
    if not (SKILL_SRC / "SKILL.md").is_file():
        raise FileNotFoundError(f"Skill source missing SKILL.md: {SKILL_SRC}")

    actions: list[str] = []
    for agent, dest in targets.items():
        # Safety invariant: never write inside ~/.claude
        if ".claude" in dest.parts:
            raise ValueError(f"Refusing to install into Claude path: {dest}")

        if dry_run:
            actions.append(f"[dry-run] {agent}: would {mode} {SKILL_SRC} -> {dest}")
            continue

        dest.parent.mkdir(parents=True, exist_ok=True)
        _remove_existing(dest)

        if mode == "symlink":
            _ensure_script_executable(SKILL_SRC)
            os.symlink(SKILL_SRC, dest)
            actions.append(f"{agent}: symlinked {dest} -> {SKILL_SRC}")
        else:
            shutil.copytree(SKILL_SRC, dest)
            _ensure_script_executable(dest)
            actions.append(f"{agent}: copied to {dest}")
    return actions


def uninstall_skill(targets: dict[str, Path], dry_run: bool = False) -> list[str]:
    actions: list[str] = []
    for agent, dest in targets.items():
        if not dest.exists() and not dest.is_symlink():
            actions.append(f"{agent}: not installed ({dest})")
            continue
        if dry_run:
            actions.append(f"[dry-run] {agent}: would remove {dest}")
            continue
        _remove_existing(dest)
        actions.append(f"{agent}: removed {dest}")
    return actions


def status_skill(targets: dict[str, Path]) -> list[str]:
    lines: list[str] = []
    for agent, dest in targets.items():
        if dest.is_symlink():
            target = os.readlink(dest)
            state = "symlink" if dest.exists() else "broken-symlink"
            lines.append(f"{agent}: {state} ({dest} -> {target})")
        elif dest.is_dir() and (dest / "SKILL.md").is_file():
            lines.append(f"{agent}: installed ({dest})")
        elif dest.exists():
            lines.append(f"{agent}: incomplete ({dest})")
        else:
            lines.append(f"{agent}: not installed ({dest})")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install, inspect, or uninstall the Don't Trust Claude.md skill for Antigravity and Codex."
    )
    parser.add_argument(
        "--target",
        choices=("antigravity", "codex", "both"),
        default="both",
        help="Target agent(s) to manage (default: both).",
    )
    parser.add_argument(
        "--mode",
        choices=("copy", "symlink"),
        default="copy",
        help="Install mode: copy files (default, safe if clone moves) or symlink to this repo.",
    )
    parser.add_argument(
        "--home",
        default=None,
        help="Override home directory (primarily for testing or custom prefixes).",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Print installation status without making changes.",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="Remove the installed skill from the selected target(s).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show planned actions without modifying the filesystem.",
    )
    args = parser.parse_args(argv)

    home = Path(args.home).expanduser().resolve() if args.home else Path.home()
    targets = target_paths(home, args.target)

    if args.status:
        for line in status_skill(targets):
            print(line)
        return 0

    if args.uninstall:
        for line in uninstall_skill(targets, dry_run=args.dry_run):
            print(line)
        return 0

    for line in install_skill(targets, mode=args.mode, dry_run=args.dry_run):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
