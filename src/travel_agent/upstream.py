"""Locate the pinned, unmodified benchmark source."""

from pathlib import Path
import hashlib
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
UPSTREAM = Path(os.environ.get("CHINATRAVEL_ROOT", ROOT / "vendor/ChinaTravel")).resolve()
UPSTREAM_COMMIT = "f445e0011f42594fcc29b8c752ece06ded9a8218"


def activate():
    if not (UPSTREAM / "chinatravel/environment/world_env.py").is_file():
        raise RuntimeError("Pinned ChinaTravel source is missing; run scripts/setup.sh")
    if str(UPSTREAM) not in sys.path:
        sys.path.insert(0, str(UPSTREAM))
    return UPSTREAM


activate()


def repository_state():
    """Record the checkout used to sample a trajectory; Git remains optional."""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL, text=True).strip()
    try:
        return {"commit": git("rev-parse", "HEAD"), "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
                "dirty": bool(git("status", "--porcelain"))}
    except (OSError, subprocess.CalledProcessError):
        return None


def sandbox_fingerprint(lang="zh"):
    directory = UPSTREAM / "chinatravel/environment" / ("database_en" if lang == "en" else "database")
    if not directory.is_dir():
        raise RuntimeError("Official sandbox is missing; run scripts/bootstrap_data.py")
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            digest.update(str(path.relative_to(directory)).encode())
            digest.update(b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()
