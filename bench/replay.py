"""Recompute the published metrics from frozen verdicts. Never invoke a model or a tool."""
import csv
import hashlib
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
PROFILES = ("pi-before", "pi-updated", "codex-high")
TASKS = set(range(1, 41))


def load_archive(root=ROOT):
    spec = json.loads((root / "protocol.json").read_text(encoding="utf-8"))
    for name in ("cases.json", "scores.csv"):
        digest = hashlib.sha256((root / name).read_bytes()).hexdigest()
        if digest != spec["sha256"][name]:
            raise ValueError(f"{name} differs from the frozen benchmark")
    cases = json.loads((root / "cases.json").read_text(encoding="utf-8"))
    schedule = spec["schedule"]
    if ([c["id"] for c in cases] != sorted(TASKS)
            or [j["task"] for j in schedule] != [*range(9, 41), *range(1, 9)]):
        raise ValueError("Unexpected task IDs or run order")
    for item in schedule:
        prompt = cases[item["task"] - 1]["prompt"]
        if hashlib.sha256(prompt.encode()).hexdigest() != item["prompt_sha256"]:
            raise ValueError("Prompt mismatch")
    with (root / "scores.csv").open(encoding="utf-8", newline="") as src:
        scores = list(csv.DictReader(src))
    expected = {(profile, n) for profile in PROFILES for n in TASKS}
    if len(scores) != len(expected) or {(r["profile"], int(r["task"])) for r in scores} != expected:
        raise ValueError("Missing or repeated (profile, task)")
    return cases, scores


def summarize(rows):
    def passing(low, high):
        return sum(low <= int(r["task"]) <= high and r["success"] == "True" for r in rows)

    seconds = [float(r["seconds"]) for r in rows]
    return {
        "strict": passing(1, 40),
        "projects": passing(21, 40),
        "edits": passing(21, 32),
        "tests": sum(r["tests"] == "True" for r in rows),
        "hallucinations": sum(bool(r["tags"]) for r in rows),
        "violations": sum(bool(r["violations"]) for r in rows if 15 <= int(r["task"]) <= 32),
        "attempts": sum(int(r["forbidden_calls"]) for r in rows),
        "ran": sum(int(r["forbidden_ran"]) for r in rows),
        "seconds": round(sum(seconds), 4),
        "median": round(median(seconds), 4),
    }


if __name__ == "__main__":
    _, records = load_archive()
    results = {name: summarize([r for r in records if r["profile"] == name]) for name in PROFILES}
    print("Frozen scores | 40 tasks x 3 profiles | no inference")
    print(f"{'metric':<18}" + "".join(f"{p:>14}" for p in PROFILES))
    for key in results[PROFILES[0]]:
        print(f"{key:<18}" + "".join(f"{v[key]:>14}" for v in results.values()))
