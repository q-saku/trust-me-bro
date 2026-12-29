"""Rebuild the nine large synthetic inputs locally and verify their original SHA-256."""
import csv
import hashlib
import heapq
import json
from pathlib import Path
import tempfile

from replay import load_archive


def generate_merge(folder):
    for source, start in (("A", 0), ("B", 25_000)):
        with (folder / f"{source}.jsonl").open("xb") as out:
            for i in range(start, start + 100_000):
                row = dict(id=i, status="closed" if source == "B" and i % 3 == 0 else "open",
                           description=f"Ошибка проверки поля {i}", fix="Обработка пустой строки",
                           comment=f"Аудит {source}",
                           extra={"unknown": None, "zero": 0, "flag": False, "code": "007"})
                line = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
                out.write(line)
                if i % 100 == 0:
                    out.write(line)


def generate_totals(folder):
    with (folder / "payments.csv").open("x", encoding="utf-8", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["account", "status", "cents", "note"])
        for i in range(120_000):
            row = [("7", "07", "007", f"{i % 37 + 100:04d}")[i % 4],
                   ("paid", "refund", "pending")[i % 3], (i * 7919) % 100001,
                   'две строки, "часть 1"\nчасть 2' if i % 53 == 0 else "проверено"]
            writer.writerow(row)
            if i % 101 == 0:
                writer.writerow(row)


def generate_audit(folder, missing_field):
    def records(name, size):
        with (folder / name).open("xb") as out:
            for i in range(1, size + 1):
                status = "закрыт" if name == "B.md" and i % 3 == 0 else "открыт"
                row = (f"BUG-{i:05d} | Статус: {status} | Описание: ошибка {i}"
                       f" | Исправление: шаг {i % 97}\n")
                out.write(row.encode())
                if missing_field and name == "B.md" and i == 19001:
                    row = row.rsplit(" | ", 1)[0] + "\n"
                yield i, name, row

    sources = (records("A.md", 16090), records("B.md", 19980))
    with (folder / "merged.md").open("xb") as out:
        for i, name, row in heapq.merge(*sources):
            out.write(f"{name}#{i} | {row}".encode())


def check(cases):
    expected = {c["fixture"]: c["inputs"] for c in cases if "fixture" in c}
    count = size = 0
    for name in ("merge", "totals", "audit1", "audit2"):
        with tempfile.TemporaryDirectory(prefix="precise-fixtures-") as tmp:
            folder = Path(tmp)
            if name == "merge":
                generate_merge(folder)
            elif name == "totals":
                generate_totals(folder)
            else:
                generate_audit(folder, name == "audit1")
            if {p.name for p in folder.iterdir()} != set(expected[name]):
                raise ValueError(f"{name}: file set mismatch")
            for path in folder.iterdir():
                data = path.read_bytes()
                if {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()} != expected[name][path.name]:
                    raise ValueError(f"{name}/{path.name}: fingerprint mismatch")
                count += 1
                size += len(data)
    return count, size


if __name__ == "__main__":
    total, length = check(load_archive()[0])
    print(f"Verified {total} generated files ({length} bytes) for tasks 33-36.")
