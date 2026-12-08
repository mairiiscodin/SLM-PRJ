"""Validate and install saved BIRD pools for a generation-free rescore.

Accept original 1.5B run names and the rescore notebook's own saved output.
Only SQL samples are reused; the evaluator recomputes execution results.
"""
import hashlib
import json
from pathlib import Path


def prepare(input_root, output_root, run, dataset_path, samples=64, round1=32, round2=32, limit=None):
    dataset_path = Path(dataset_path).resolve()
    questions = json.loads(dataset_path.read_text(encoding="utf-8"))[:limit]
    expected = {q["id"]: q for q in questions}
    if not questions or len(expected) != len(questions):
        raise ValueError("Dataset rỗng hoặc trùng ID")
    roots = [Path(input_root), Path(output_root)]
    sources = {}

    def normalize(row, source):
        qid = row["id"]
        if qid not in expected:
            return None
        q = expected[qid]
        for key in ("gold_sql", "question", "evidence", "difficulty"):
            if key not in row or str(row[key]).strip() != str(q.get(key, "")).strip():
                raise ValueError(f"{source}: {qid} có {key} khác dataset")
        db = (dataset_path.parent / q["db_path"]).resolve()
        old_name = str(row.get("db", "")).replace("\\", "/").rsplit("/", 1)[-1]
        if old_name != db.name or not db.is_file():
            raise ValueError(f"{source}: {qid} sai database hoặc không có file {db}")
        if not isinstance(row.get("pool"), list) or any(not isinstance(p, dict) or "sql" not in p for p in row["pool"]):
            raise ValueError(f"{source}: {qid} pool không hợp lệ")
        return dict(row, db=str(db))

    def read(names):
        paths = set()
        for root in roots:
            if root.exists():
                for name in names:
                    paths.update(root.glob(f"**/{name}/pool.jsonl"))
                    paths.update(root.glob(f"**/{name}/**/pool.jsonl"))
        rows = {}
        for path in sorted(paths):
            raw = path.read_bytes()
            sources[str(path.resolve())] = hashlib.sha256(raw).hexdigest()
            for number, line in enumerate(raw.decode("utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    row = normalize(json.loads(line), f"{path}:{number}")
                except (json.JSONDecodeError, KeyError) as error:
                    raise ValueError(f"{path}:{number}: bản ghi hỏng") from error
                if row is None:
                    continue
                qid = row["id"]
                if qid in rows:
                    a, b = rows[qid]["pool"], row["pool"]
                    n = min(len(a), len(b))
                    if [p["sql"] for p in a[:n]] != [p["sql"] for p in b[:n]]:
                        raise ValueError(f"{path}: {qid} có hai pool SQL xung đột; chỉ gắn Input cùng run")
                    if len(a) >= len(b):
                        continue
                rows[qid] = row
        return rows

    r1 = read([run, "bird-dev-vllm-64"])
    if any(q not in r1 or len(r1[q]["pool"]) < samples for q in expected):
        base, extra = read(["bird-dev-vllm"]), read(["bird-dev-vllm-extra48"])
        for qid in expected:
            if qid in r1 and len(r1[qid]["pool"]) >= samples:
                continue
            if qid in base and qid in extra:
                if len(base[qid]["pool"]) != 16 or len(extra[qid]["pool"]) != 48 or samples != 64:
                    raise ValueError(f"{qid}: ghép pool cũ cần đúng 16 + 48 mẫu")
                r1[qid] = dict(base[qid], pool=base[qid]["pool"] + extra[qid]["pool"])
    r2 = read([f"{run}-prune{round1}", f"bird-dev-prune{round1}"])
    installed = []
    # Validate both rounds before writing either one.
    for rows, name, need in ((r1, run, samples), (r2, f"{run}-prune{round1}", round2)):
        lack = [q for q in expected if q not in rows or len(rows[q]["pool"]) != need]
        if lack:
            raise ValueError(f"{name}: {len(lack)} câu thiếu hoặc không có đúng {need} mẫu: {lack[:3]}")
    for rows, name, need in ((r1, run, samples), (r2, f"{run}-prune{round1}", round2)):
        out = Path(output_root) / name / "shard0" / "pool.jsonl"
        out.parent.mkdir(parents=True, exist_ok=True)
        text = "".join(json.dumps(rows[q], ensure_ascii=False) + "\n" for q in expected)
        temporary = out.with_suffix(".tmp")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(out)
        installed.append({"run": name, "questions": len(expected), "samples": need,
                          "path": str(out), "sha256": hashlib.sha256(text.encode()).hexdigest()})
        print(f"{name}: {len(expected)} câu, đúng {need} mẫu mỗi câu")
    manifest = {"dataset": str(dataset_path),
                "dataset_sha256": hashlib.sha256(dataset_path.read_bytes()).hexdigest(),
                "sources_sha256": sources, "installed": installed}
    (Path(output_root) / "rescore_pool_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest
