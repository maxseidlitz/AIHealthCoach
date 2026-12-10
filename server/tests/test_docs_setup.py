"""H5-H7 (plan M8): setup docs exist and are linked from the README, ADR 0007 exists, CI actions
are pinned to commit SHAs, Dependabot covers github-actions."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SETUP_PAGES = [
    "setup-server.md",
    "setup-login.md",
    "setup-health-auto-export.md",
    "setup-ios.md",
    "setup-push.md",
    "setup-checkin-shortcut.md",
    "setup-mcp.md",
    "setup-backup.md",
    "setup-ollama.md",
]


@pytest.mark.parametrize("page", SETUP_PAGES)
def test_setup_page_exists_and_is_linked_from_readme(page: str) -> None:
    assert (ROOT / "docs" / page).is_file()
    assert f"docs/{page}" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_adr_0007_exists() -> None:
    assert (ROOT / "docs" / "adr" / "0007-export-delete-restore.md").is_file()


@pytest.mark.parametrize("page", SETUP_PAGES)
def test_relative_links_resolve(page: str) -> None:
    text = (ROOT / "docs" / page).read_text(encoding="utf-8")
    for target in re.findall(r"\]\((?!https?:|#|mailto:)([^)#\s]+)", text):
        assert (ROOT / "docs" / target).exists(), f"{page}: broken link {target}"


@pytest.mark.parametrize("page", SETUP_PAGES)
def test_pages_contain_no_secret_shaped_values(page: str) -> None:
    text = (ROOT / "docs" / page).read_text(encoding="utf-8")
    assert not re.search(r"sk-ant-[A-Za-z0-9_-]{20,}|tk_[A-Za-z0-9]{20,}|[0-9a-f]{64}", text)


def test_all_workflow_actions_are_pinned_to_a_sha() -> None:
    uses = []
    for workflow in (ROOT / ".github" / "workflows").glob("*.y*ml"):
        for line in workflow.read_text(encoding="utf-8").splitlines():
            match = re.match(r"\s*-?\s*uses:\s*(\S+)", line)
            if match and not match.group(1).startswith("./"):
                uses.append(match.group(1))
    assert uses
    for ref in uses:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref), ref


def test_dependabot_updates_github_actions() -> None:
    text = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    for ecosystem in ("github-actions", "pip", "npm", "docker"):
        assert f"package-ecosystem: {ecosystem}" in text
