"""Prüft die archivierten Messreihen offline mit der Python-Standardbibliothek."""
import json
from hashlib import sha256
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def check_hash(path, expected):
    if sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"{path}: SHA-256 stimmt nicht überein")


def manifest(path, count):
    entries = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            digest, name = line.split(maxsplit=1)
            check_hash(ROOT / name, digest)
            entries.add(name)
    if len(entries) != count:
        raise ValueError(f"{path}: {count} Einträge erwartet")


def check_run(run, version, repetitions):
    meta = json.loads((run / "meta.json").read_bytes())
    tasks = json.loads((run / "tasks.json").read_bytes())
    digest = sha256(json.dumps(tasks, sort_keys=True).encode()).hexdigest()
    if digest != meta["tasks_sha256"] or set(tasks) != set(meta["tasks"]):
        raise ValueError(f"{run}: Aufgaben weichen von den Metadaten ab")
    if repetitions != meta["reps"]:
        raise ValueError(f"{run}: falsche Wiederholungszahl")
    expected = set(product(tasks, ("mcp", "utcp", "hybrid"), range(repetitions)))
    with (run / "trials.jsonl").open(encoding="utf-8") as data:
        for i, line in enumerate(data, 1):
            t = json.loads(line)
            key = t["task"], t["variant"], t["rep"]
            if key not in expected:
                raise ValueError(f"{run}, Zeile {i}: doppelt oder unerwartet {key}")
            expected.remove(key)
    if expected:
        raise ValueError(f"{run}: {len(expected)} Versuche fehlen")
    if version == 3:
        manifest(run / "SHA256SUMS", 7)
        archive = ROOT / "laufstand-v3"
        check_hash(archive / "PREREGISTRATION_V3.md", meta["preregistration_sha256"])
        for name, digest in meta["sources_sha256"].items():
            base = archive if name == "bench_agent_v3.py" else ROOT
            check_hash(base / name, digest)
    return meta["config"]["model"]


def main():
    manifest(ROOT / "eval-results/source_hashes.txt", 17)
    print("V1: 17 Prüfsummen bestätigt")
    for version, pattern, count, reps in [
        (2, "20261213T20*", 4, 10),
        (3, "20261213T213405Z_*", 8, 5),
    ]:
        runs = sorted((ROOT / f"eval-results-v{version}").glob(pattern))
        models = {check_run(run, version, reps) for run in runs}
        if len(runs) != count or len(models) != count:
            raise ValueError(f"V{version}: {count} verschiedene Modellläufe erwartet")
        print(f"V{version}: {count} vollständige Modellläufe bestätigt")


if __name__ == "__main__":
    main()
