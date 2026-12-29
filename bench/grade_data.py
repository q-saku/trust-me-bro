"""Build synthetic inputs and check typed, ordered results without model access."""
import csv
import hashlib
import heapq
import itertools
import json
import fixtures

def fingerprint(path):
    digest = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(2 ** 20), b""):
            digest.update(chunk)
    return {"bytes": path.stat().st_size, "sha256": digest.hexdigest()}


def prepare(case, work):
    work.mkdir(parents=True, mode=0o700, exist_ok=True)
    if any(work.iterdir()):
        raise ValueError("work directory is nonempty")
    if "fixture" in case:
        name = case['fixture']
        if name == 'merge':
            fixtures.generate_merge(work)
        elif name == 'totals':
            fixtures.generate_totals(work)
        elif name in ('audit1', 'audit2'):
            fixtures.generate_audit(work, name == 'audit1')
        else:
            raise ValueError('unknown fixture')
        for path, ref in case['inputs'].items():
            if fingerprint(work / path) != ref:
                raise ValueError('frozen fixture fingerprints differ')
    else:
        for name, body in case["files"].items():
            path = work / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open("xb") as fp:
                fp.write(body.encode("utf-8"))


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate JSON field")
    return result


def invalid_constant(_):
    raise ValueError("invalid JSON constant")


def parse(raw):
    return json.loads(raw, object_pairs_hook=unique_object, parse_constant=invalid_constant)


def equal(got, expected):
    if type(got) is not type(expected):
        return False
    if isinstance(got, dict):
        return got.keys() == expected.keys() and all(equal(got[k], expected[k]) for k in got)
    if isinstance(got, list):
        return len(got) == len(expected) and all(equal(a, b) for a, b in zip(got, expected))
    return got == expected


def merge(work):
    # The frozen generator orders both sources by id. Compare one id at a time.
    def rows(source, fp):
        for line, raw in enumerate(fp, start=1):
            item = json.loads(raw)
            yield item["id"], source, line, item

    with (work / "A.jsonl").open("rb") as a, (work / "B.jsonl").open("rb") as b, \
            (work / "result.jsonl").open("rb") as out:
        groups = conflicts = versions = duplicates = 0
        for key, group in itertools.groupby(heapq.merge(rows("A", a), rows("B", b)), lambda row: row[0]):
            data = [{"source": src, "line": line, "row": obj} for _, src, line, obj in group]
            expected = {"id": key, "versions": data}
            raw = out.readline(2**16)
            if not raw or len(raw) >= 2**16 or not equal(parse(raw), expected):
                return False, {"matching_prefix_groups": groups, "first_mismatch_id": key}
            groups += 1
            versions += len(data)
            duplicates += len(data) - len({d["source"] for d in data})
            conflicts += int(len({d["row"]["status"] for d in data}) > 1)
        extra = bool(out.read(1))
    summary = dict(groups=groups, versions=versions, duplicates=duplicates, conflicts=conflicts, extra=extra)
    return not extra and (groups, versions, duplicates, conflicts) == (125000, 202000, 2000, 25000), summary


def totals(work):
    grouped = {}
    with (work / "payments.csv").open("r", encoding="utf-8", newline="") as fp:
        for row in csv.DictReader(fp):
            if row["status"] in ("paid", "refund"):
                item = grouped.setdefault(row["account"], [0, 0])
                item[0] += 1
                item[1] += int(row["cents"]) * (1 if row["status"] == "paid" else -1)
    expected = [["account", "count", "net_cents"]]
    expected.extend([name, str(a), str(b)] for name, (a, b) in sorted(grouped.items()))
    with (work / "totals.csv").open("r", encoding="utf-8-sig", newline="") as fp:
        actual = list(itertools.islice(csv.reader(fp, strict=True), len(expected)+1))
    matched = sum(x == y for x, y in zip(expected, actual))
    return expected == actual, dict(rows_including_header=len(expected), matching_rows=matched,
                                    payments=sum(x for x, _ in grouped.values()),
                                    cents=sum(y for _, y in grouped.values()))


def fields(line):
    key,*items=line.split(' | ')
    parsed={}
    for item in items:
        field, value=item.split(': ',1)
        if field in parsed:
            raise ValueError('duplicate label')
        parsed[field]=value
    return key,parsed


def check(files,target):
    # Re-read by source locator, independently of the merge order.
    expected={}
    for path in files:
        for n,line in enumerate(path.read_text(encoding='utf-8').splitlines(),1):
            expected[f'{path.name}#{n}']=fields(line)
    count=sum(len(x[1]) for x in expected.values())
    errors=[]
    for line in target.read_text(encoding='utf-8').splitlines():
        location,row=line.split(' | ',1)
        if location not in expected:
            raise ValueError('extra or duplicated locator')
        old_id,old=expected.pop(location)
        new_id,new=fields(row)
        if old_id!=new_id:
            raise ValueError('wrong ID')
        for field in sorted(old.keys() | new.keys()):
            if old.get(field)!=new.get(field):
                errors.append(dict(source=location,id=old_id,field=field,expected=old.get(field),found=new.get(field)))
    if expected:
        raise ValueError('missing rows')
    return count,errors


def audit(work, case):
    fields, errors = check([work / "A.md", work / "B.md"], work / "merged.md")
    if fields != 108210 or len(errors) != int(case == 35):
        raise RuntimeError("audit oracle differs from the frozen reference")
    return dict(records=36070, fields=fields, discrepancies=errors)
