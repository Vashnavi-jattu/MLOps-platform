"""Documentation stays in step with the code (MF-078)."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = [
    ROOT / "README.md",
    ROOT / "CONTRIBUTING.md",
    *sorted((ROOT / "docs").rglob("*.md")),
]
LINK = re.compile(r"\]\(([^)\s]+)\)")


def test_generated_reference_is_current():
    result = subprocess.run(
        [sys.executable, "scripts/gen_reference.py", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_relative_links_point_to_existing_files():
    broken = []
    for doc in DOCS:
        for target in LINK.findall(doc.read_text("utf-8")):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            path = target.split("#", 1)[0]
            if path and not (doc.parent / path).exists():
                broken.append(f"{doc.relative_to(ROOT)} -> {target}")
    assert not broken, "\n".join(broken)


def test_every_doc_is_reachable_from_the_readme_or_docs_index():
    index = (ROOT / "README.md").read_text("utf-8") + (
        ROOT / "docs" / "README.md"
    ).read_text("utf-8")
    missing = [
        doc.relative_to(ROOT / "docs").as_posix()
        for doc in sorted((ROOT / "docs").glob("*.md"))
        if doc.name != "README.md" and doc.name not in index
    ]
    assert not missing, missing
