"""Validates Antigravity + Codex skill schema, links, and repo hygiene."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO_ROOT / "skills" / "dont-trust-claude-md"
SKILL_MD = SKILL_DIR / "SKILL.md"
OPENAI_YAML = SKILL_DIR / "agents" / "openai.yaml"


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    match = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.DOTALL)
    if not match:
        raise AssertionError("SKILL.md missing valid YAML frontmatter block")
    raw_fm, body = match.group(1), match.group(2)
    data: dict[str, str] = {}
    current_key: str | None = None
    buf: list[str] = []

    def flush() -> None:
        if current_key is not None:
            data[current_key] = " ".join(s.strip() for s in buf if s.strip())

    for line in raw_fm.splitlines():
        if not line.startswith((" ", "\t")) and ":" in line:
            flush()
            key, val = line.split(":", 1)
            current_key = key.strip()
            val = val.strip()
            buf = [] if val in {">", ">-", "|", "|-"} else [val.strip("\"'")]
        elif current_key is not None:
            buf.append(line)
    flush()
    return data, body


class TestSkillSpecAndHygiene(unittest.TestCase):
    def test_skill_frontmatter_meets_antigravity_and_codex_rules(self) -> None:
        self.assertTrue(SKILL_MD.is_file())
        fm, body = parse_frontmatter(SKILL_MD.read_text(encoding="utf-8"))

        self.assertEqual(set(fm.keys()), {"name", "description"})
        name = fm["name"]
        self.assertEqual(name, "dont-trust-claude-md")
        self.assertRegex(name, r"^[a-z0-9-]+$")
        self.assertFalse(name.startswith("-") or name.endswith("-") or "--" in name)
        self.assertLessEqual(len(name), 64)

        desc = fm["description"]
        self.assertTrue(desc)
        self.assertLessEqual(len(desc), 1024)
        self.assertNotIn("<", desc)
        self.assertNotIn(">", desc)
        self.assertIn("Antigravity", desc)
        self.assertIn("Codex", desc)
        self.assertIn("CLAUDE.md", desc)
        self.assertNotIn("[TODO:", body)

    def test_relative_markdown_links_in_skill_resolve(self) -> None:
        text = SKILL_MD.read_text(encoding="utf-8")
        links = re.findall(r"\[[^\]]+\]\((\./[^)]+)\)", text)
        self.assertGreaterEqual(len(links), 2)
        for rel in links:
            target = (SKILL_DIR / rel).resolve()
            self.assertTrue(target.exists(), f"Broken link in SKILL.md: {rel}")

    def test_openai_yaml_fields_and_constraints(self) -> None:
        self.assertTrue(OPENAI_YAML.is_file())
        raw = OPENAI_YAML.read_text(encoding="utf-8")
        m_name = re.search(r'display_name:\s*"([^"]+)"', raw)
        m_short = re.search(r'short_description:\s*"([^"]+)"', raw)
        m_prompt = re.search(r'default_prompt:\s*"([^"]+)"', raw)
        self.assertIsNotNone(m_name)
        self.assertIsNotNone(m_short)
        self.assertIsNotNone(m_prompt)
        assert m_name and m_short and m_prompt

        self.assertEqual(m_name.group(1), "Don't Trust Claude.md")
        self.assertGreaterEqual(len(m_short.group(1)), 25)
        self.assertLessEqual(len(m_short.group(1)), 64)
        self.assertIn("$dont-trust-claude-md", m_prompt.group(1))
        self.assertRegex(raw, r"allow_implicit_invocation:\s*true\b")

    def test_no_private_local_user_paths_in_repository(self) -> None:
        private_path_re = re.compile(r"/Users/[A-Za-z0-9._-]+/")
        for path in REPO_ROOT.rglob("*"):
            if ".git" in path.parts or "__pycache__" in path.parts or not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            self.assertIsNone(
                private_path_re.search(text),
                f"Private local path leaked in {path.relative_to(REPO_ROOT)}",
            )


if __name__ == "__main__":
    unittest.main()
