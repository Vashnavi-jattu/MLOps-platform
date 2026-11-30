"""Fingerprints and environment metadata for reproducible runs (MF-014/018)."""

import hashlib
import importlib.metadata
import os
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

# Packages whose versions affect training results or model loading.
KEY_PACKAGES = (
    "mlops-platform",
    "scikit-learn",
    "numpy",
    "pandas",
    "scipy",
    "joblib",
    "mlflow",
    "pydantic",
)


def file_sha256(path: str | Path, chunk_size: int = 1 << 20) -> str:
    """Return the SHA256 of a file's bytes, read in chunks."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def package_versions(packages: tuple[str, ...] = KEY_PACKAGES) -> dict[str, str]:
    """Versions of key installed packages; missing ones are omitted."""
    versions: dict[str, str] = {}
    for name in packages:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
    return versions


def dependency_snapshot() -> list[str]:
    """Every installed distribution as ``name==version``, sorted.

    This is a ``pip freeze``-style record of the environment that trained a
    model, without shelling out to pip.
    """
    entries = {
        f"{dist.metadata['Name']}=={dist.version}"
        for dist in importlib.metadata.distributions()
        if dist.metadata["Name"]
    }
    return sorted(entries, key=str.lower)


def environment_metadata() -> dict[str, Any]:
    """Interpreter and platform details for a run."""
    return {
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "executable_prefix": Path(sys.prefix).name,
        "packages": package_versions(),
    }


def git_metadata(start: str | Path = ".") -> dict[str, str | bool]:
    """Current commit SHA and whether tracked files have uncommitted changes.

    Outside a Git checkout (for example in the training image), the values
    come from ``MLOPS_GIT_SHA`` and ``MLOPS_GIT_DIRTY`` when they are set;
    otherwise the result is empty.
    """
    try:
        sha = _git(start, "rev-parse", "HEAD")
        status = _git(start, "status", "--porcelain", "--untracked-files=no")
    except (OSError, subprocess.CalledProcessError):
        baked = os.environ.get("MLOPS_GIT_SHA", "")
        if re.fullmatch(r"[0-9a-f]{40}", baked):
            dirty = os.environ.get("MLOPS_GIT_DIRTY", "").lower() == "true"
            return {"git_sha": baked, "git_dirty": dirty}
        return {}
    return {"git_sha": sha, "git_dirty": bool(status)}


def _git(cwd: str | Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return result.stdout.strip()
