import subprocess
from pathlib import Path

FORBIDDEN = {
    "STATE.md",
    "TODO.md",
    "PLAN.md",
    "NOTES.md",
    "SCRATCH.md",
    ".env",
    ".coverage",
}
FORBIDDEN_SUFFIXES = (".db", ".log", ".pyc", ".swp", ".swo")


def tracked_files() -> list[str]:
    root = Path(__file__).resolve().parents[1]
    out = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


def test_tracked_tree_has_no_internal_or_private_files() -> None:
    for path in tracked_files():
        name = Path(path).name
        assert name not in FORBIDDEN, path
        assert not name.endswith(FORBIDDEN_SUFFIXES), path
        assert "__pycache__" not in path, path
        assert ".venv" not in path, path


def test_gitignore_covers_required_patterns() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / ".gitignore").read_text()
    for pattern in [
        ".env",
        "*.log",
        "__pycache__/",
        ".pytest_cache/",
        ".coverage",
        "dist/",
        "build/",
        "*.egg-info/",
        ".venv/",
        ".DS_Store",
        "STATE.md",
        "TODO.md",
    ]:
        assert pattern in text, pattern
