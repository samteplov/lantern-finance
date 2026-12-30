"""Project metadata stays in step (ROADMAP ENG-8)."""
import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_pyproject_dependencies_match_requirements_in():
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text())
    requirements = [line.split("#")[0].strip() for line in (REPO / "requirements.in").read_text().splitlines()]
    assert sorted(pyproject["project"]["dependencies"]) == sorted(r for r in requirements if r)


def test_every_pinned_requirement_is_in_the_lockfile():
    lock = (REPO / "requirements.txt").read_text().lower()
    for line in (REPO / "requirements.in").read_text().splitlines():
        name = re.split(r"[<>=\[ ]", line.strip(), maxsplit=1)[0].lower()
        if name:
            assert re.search(rf"^{re.escape(name)}(\[[^]]*\])?==", lock, re.M), f"{name} missing from requirements.txt"


def test_license_is_mit():
    assert tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["license"] == "MIT"
    assert (REPO / "LICENSE").read_text().startswith("MIT License")


def test_readme_release_badge_reads_the_public_repos_tags():
    """The repo is public, so shields.io reads the newest tag itself: no badge to bump."""
    readme = (REPO / "README.md").read_text()
    assert "img.shields.io/github/v/tag/samteplov/lantern-finance?sort=semver" in readme
    assert "img.shields.io/badge/release-" not in readme
