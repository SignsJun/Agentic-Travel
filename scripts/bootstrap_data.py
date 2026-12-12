"""Download/check the official sandbox and prepare an explicitly development-only set."""

from pathlib import Path
import hashlib
import json
import sys
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from travel_agent.tasks import load_tasks
from travel_agent.serialization import dumps

RESOURCES = [
    ("LAMDA-NeSy/ChinaTravel-Sandbox", "raw/ChinaTravel_sandbox_zh.zip", "42d95ff7b8f96574d0ee972ca77599258e4854a219617868caeb462b79c715bd"),
    ("LAMDA-NeSy/ChinaTravel", "easy.csv", "cb0b7940defa8a9b260bac12bee3fb3254678883b40371c3ca8f33c5f37153e3"),
    ("LAMDA-NeSy/ChinaTravel", "human.csv", "2f0d61e37665a345bd428732ace6e1ce9d6de2af8d292047bcf5cc1c4f9cfc78"),
]


def main():
    raw = ROOT / "data/raw"
    raw.mkdir(parents=True, exist_ok=True)
    records = []
    for repo, path, expected in RESOURCES:
        dest = raw / Path(path).name
        url = f"https://huggingface.co/datasets/{repo}/resolve/main/{path}?download=true"
        if not dest.is_file():
            request = urllib.request.Request(url, headers={"User-Agent": "AgenticTravel/0.1"})
            dest.write_bytes(urllib.request.urlopen(request, timeout=90).read())
        actual = hashlib.sha256(dest.read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"Official artifact checksum mismatch: {path}")
        records.append({"repo": repo, "path": path, "url": url, "bytes": dest.stat().st_size, "sha256": actual})
    with zipfile.ZipFile(raw / "ChinaTravel_sandbox_zh.zip") as archive:
        base = ROOT / "vendor/ChinaTravel/chinatravel/environment"
        for member in archive.namelist():
            if not (base / member).resolve().is_relative_to(base.resolve()):
                raise ValueError("Unsafe archive member")
        archive.extractall(base)
    easy = load_tasks(raw / "easy.csv")
    selected = [easy[0], easy[1], next(t for t in easy if t["days"] == 2)]
    demo = ROOT / "data/demo"
    demo.mkdir(parents=True, exist_ok=True)
    (demo / "tasks.jsonl").write_text("".join(dumps(t) + "\n" for t in selected), encoding="utf-8")
    manifest = {"purpose": "development smoke/demo; not a held-out benchmark or training split",
                "task_ids": [t["uid"] for t in selected], "count": len(selected),
                "selection": "first two official easy rows, plus first official easy row with days=2",
                "normalization": "parse CSV list cells, decode literal backslash-n DSL line breaks; no constraint edits",
                "resources": records, "dataset_license": "CC-BY-4.0"}
    (demo / "manifest.json").write_text(dumps(manifest, pretty=True) + "\n")
    (raw / "downloads.json").write_text(dumps(records, pretty=True) + "\n")
    print("Verified official sandbox and prepared 3 development tasks.")


if __name__ == "__main__":
    main()
