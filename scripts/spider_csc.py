"""Chấm Spider dev theo cách của CSC-SQL (SC + CSC merge), cho các biến thể CAV-3 / hai vòng.

Độ đo bám mã của tác giả (csc_sql, infer_utils.major_voting2):
  * mỗi SQL chạy bằng sqlite3, fetchall, quá 30 s hoặc lỗi = sai;
  * đúng khi frozenset(dòng dự đoán) == frozenset(dòng gold): không xét thứ tự dòng và dòng trùng,
    nhưng CÓ xét thứ tự cột (khác test-suite của Spider);
  * SC: gom mẫu thành cụm theo frozenset kết quả, cụm nhiều phiếu nhất (hoà: cụm xuất hiện trước) thắng,
    SQL đại diện là mẫu đầu tiên của cụm;
  * CSC: hai cụm đầu (top-2) đưa cho mô hình merge, 8 mẫu, bầu phiếu trên 8 mẫu đó.

Bảng chính ("công bằng") sửa ba chỗ trong mã tác giả làm điểm thấp đi mà không phải phương pháp:
  1. gold rỗng: mã tác giả `if gold_query_result and ...` coi mọi câu có gold rỗng là sai;
     ở đây rỗng == rỗng là đúng (như evaluation.py tác giả công bố cho BIRD);
  2. top-2 hoà phiếu: mã tác giả lấy cùng một cụm cho cả top-1 và top-2 nên bỏ qua merge;
     ở đây top-2 là cụm khác có nhiều phiếu nhất;
  3. cả 8 mẫu merge đều lỗi: mã tác giả lấy ngẫu nhiên một mẫu lỗi (sai); ở đây giữ đáp án SC.
Bảng "đúng mã tác giả" giữ nguyên cả ba (và bộ lọc cặp: hai SQL >= 10 ký tự, bắt đầu bằng SELECT),
để so trực tiếp với số trong bài báo.

Cột "Spider" (sc_spider / csc_spider) chấm đáp án SC / CSC của bảng công bằng bằng luật test-suite của Spider
(evaluation.metrics._column_permutation_match, như correct_spider của evaluation.paper_compare): không xét
thứ tự cột, so dòng như multiset, xét thứ tự dòng khi gold có ORDER BY, chuẩn hoá giá trị; kết quả quá
50.000 dòng là sai. Cách gom cụm và chọn cặp merge (phương pháp) vẫn theo frozenset như tác giả.

    python spider_csc.py --r1 r1.jsonl --r2 r2.jsonl --samples 16 --round1 8 --round2 8 --model sft-rl-1.5b --output study --pairs-out pairs.jsonl
    # ... chạy evaluation.vllm_merge run --pairs pairs.jsonl ...
    python spider_csc.py --r1 r1.jsonl --r2 r2.jsonl --model sft-rl-1.5b --output study --merge merge.jsonl
"""
import argparse
from collections import Counter
import csv
import glob
import hashlib
import json
import math
from multiprocessing import Pool
import os
from pathlib import Path
import pickle
import random
import sqlite3
import sys
import time

import numpy as np

sys.path.insert(0, os.getcwd())  # chạy từ thư mục gốc của repo: core.*, evaluation.*
MAX_ROWS = 50000  # như PAPER_EXECUTION của evaluation.run_sweep
WEIGHTS = [0.5, 0.75, 1.0, 1.5, 2.0]
# (tên, nhãn, dùng vòng 2, CAV-3, trọng số vòng 2); "w=CV" tính từ lưới WEIGHTS
VARIANTS = [
    ("base", "Base (16 mẫu)", False, False, 1.0),
    ("cav3", "CAV-3", False, True, 1.0),
    ("2r w=1", "Sinh 2 vòng (8+8), w=1", True, False, 1.0),
    ("cav3+2r w=1", "CAV-3 + sinh 2 vòng (8+8), w=1", True, True, 1.0),
    ("cav3+2r w=2", "CAV-3 + sinh 2 vòng (8+8), w=2", True, True, 2.0),
]
CV_NAME, CV_LABEL = "cav3+2r w=CV", "CAV-3 + sinh 2 vòng (8+8), w=CV"
_checkers = {}


def result_text(rows: list) -> str:
    """normal_execute_result của CSC-SQL: tối đa 20 dòng, 1000 ký tự."""
    rows = [tuple(row) for row in rows]
    if len(rows) > 20:
        head = str(rows[:20])
        head = head[:1000] + "...]" if len(head) > 1000 else head
        text = f"The execution results of the first twenty columns are: {head}"
    else:
        text = str(rows)
    return text[:1000] + "..." if len(text) > 1000 else text


def _execute(task):
    """(db, sql, có tính cờ CAV-3, giây) -> (valid, frozenset | None, preview, flags, dòng | None).
    dòng là list tuple theo thứ tự trả về (None khi quá MAX_ROWS), dùng cho luật chấm Spider."""
    db, sql, want_flags, seconds = task
    rows = None
    if not sql or not sql.strip():
        return False, None, None, None, None  # sqlite chạy chuỗi rỗng ra [] "hợp lệ"; không có SQL là lỗi
    try:
        connection = sqlite3.connect(Path(db).as_uri() + "?mode=ro", uri=True)
        connection.text_factory = lambda b: b.decode("utf-8", "replace")
        deadline = time.monotonic() + seconds
        connection.set_progress_handler(lambda: time.monotonic() > deadline, 10000)
        try:
            rows = connection.execute(sql).fetchall()
        finally:
            connection.close()
        result = frozenset(rows)
    except Exception:
        return False, None, None, None, None
    flags = None
    if want_flags:
        from core.consistency_checks import CHECKS, ConsistencyChecker
        try:
            if db not in _checkers:
                _checkers[db] = ConsistencyChecker(db)
            found = _checkers[db].check(sql, rows)
            flags = sum(bool(found.get(c)) for c in CHECKS)
        except Exception:
            flags = 0
    return True, result, result_text(rows), flags, (rows if len(rows) <= MAX_ROWS else None)


class Executor:
    """Chạy mỗi (db, sql) một lần, song song, cache bằng pickle (frozenset giữ nguyên kiểu giá trị)."""

    def __init__(self, path: Path, seconds: float):
        self.path, self.seconds = path, seconds
        self.cache = pickle.loads(path.read_bytes()) if path.exists() else {}

    def run(self, tasks):
        todo = sorted({(db, sql, flags) for db, sql, flags in tasks
                       if (db, sql) not in self.cache or len(self.cache[(db, sql)]) < 5  # cache cũ không có dòng
                       or (flags and self.cache[(db, sql)][3] is None and self.cache[(db, sql)][0])})
        if not todo:
            return
        started = time.time()
        with Pool(max(1, os.cpu_count() or 1)) as pool:
            jobs = [(db, sql, flags, self.seconds) for db, sql, flags in todo]
            for (db, sql, _), result in zip(todo, pool.imap(_execute, jobs, chunksize=8)):
                self.cache[(db, sql)] = result
        self.path.write_bytes(pickle.dumps(self.cache, protocol=pickle.HIGHEST_PROTOCOL))
        print(f"  chạy {len(todo)} SQL mới trong {time.time() - started:.0f}s", flush=True)

    def __call__(self, db, sql):
        return self.cache[(db, sql)]


def read_jsonl(path, key):
    rows = {}
    for name in sorted(glob.glob(str(path))):
        for line in Path(name).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                rows[row[key]] = row
    return rows


def db_path(row):
    path = Path(row["db"])
    return str(path if path.is_absolute() else (Path.cwd() / path).resolve())


def clusters(samples, run, cav):
    """samples: [(sql, trọng số)] theo thứ tự sinh. Trả các cụm theo thứ tự xuất hiện:
    [[frozenset, phiếu, SQL đầu tiên]]; cav=True chỉ giữ ứng viên ít cờ CAV-3 nhất."""
    ok = [(sql, w, run(sql)) for sql, w in samples if w > 0 and run(sql)[0]]
    if cav and ok:
        fewest = min(r[3] for _, _, r in ok)
        ok = [item for item in ok if item[2][3] == fewest]
    found = {}
    for sql, weight, result in ok:
        if result[1] in found:
            found[result[1]][1] += weight
        else:
            found[result[1]] = [result[1], weight, sql]
    return list(found.values())


def top1(groups):
    return max(groups, key=lambda g: g[1]) if groups else None  # max trả phần tử đầu tiên khi hoà


def pair_fair(groups):
    if len(groups) < 2:
        return None
    first = top1(groups)
    return first, top1([g for g in groups if g is not first])


def pair_author(groups):
    """Đúng vòng lặp top1/top2 của major_voting2 + bộ lọc của execute_batch_vote_sql_to_result."""
    if len(groups) < 2:
        return None
    votes = sorted((g[1] for g in groups), reverse=True)
    if votes[0] == votes[1]:
        return None  # top1_key == top2_key: chỉ còn một SQL, không merge
    first = top1(groups)
    second = next(g for g in groups if g[1] == votes[1])
    if any(len(g[2].strip()) < 10 or not g[2].strip().lower().startswith("select") for g in (first, second)):
        return None
    return first, second


def pair_key(qid, first, second):
    digest = hashlib.sha1(f"{first[2]}\x00{second[2]}".encode("utf-8")).hexdigest()[:16]
    return f"{qid}|{digest}"


def mcnemar(reference, result):
    lost = sum(a and not b for a, b in zip(reference, result))
    won = sum(b and not a for a, b in zip(reference, result))
    n = lost + won
    if n == 0:
        return lost, won, 1.0
    tail = sum(math.comb(n, i) for i in range(min(lost, won) + 1)) / 2 ** n
    return lost, won, min(1.0, 2 * tail)


def cross_validate(outcomes, folds, repeats, seed):
    """Mỗi lần lặp chia câu thành `folds` phần, chọn w tốt nhất trên phần còn lại (hoà: w gần 1),
    đo trên phần giữ lại. Trả (trung bình, CI2.5, CI97.5, số lần chọn mỗi w)."""
    n = len(next(iter(outcomes.values())))
    table = {w: np.asarray(v, dtype=float) for w, v in outcomes.items()}
    rng = random.Random(seed)
    scores, picked = [], {w: 0 for w in outcomes}
    for _ in range(repeats):
        order = list(range(n))
        rng.shuffle(order)
        fold_of = np.empty(n, dtype=int)
        fold_of[order] = np.arange(n) % folds
        correct = 0.0
        for fold in range(folds):
            train, test = fold_of != fold, fold_of == fold
            best = max(table, key=lambda w: (table[w][train].sum(), -abs(math.log(w))))
            picked[best] += 1
            correct += table[best][test].sum()
        scores.append(100 * correct / n)
    return float(np.mean(scores)), float(np.percentile(scores, 2.5)), float(np.percentile(scores, 97.5)), picked


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--r1", type=Path, required=True, help="pool vòng 1 (schema đầy đủ)")
    parser.add_argument("--r2", type=Path, required=True, help="pool vòng 2 (schema rút gọn)")
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=16, help="số mẫu vòng 1 cho base / CAV-3 (lấy các mẫu đầu)")
    parser.add_argument("--round1", type=int, default=8, help="hai vòng: số mẫu đầu của vòng 1")
    parser.add_argument("--round2", type=int, default=8, help="hai vòng: số mẫu vòng 2")
    parser.add_argument("--pairs-out", type=Path, help="ghi cặp top-2 cho evaluation.vllm_merge run")
    parser.add_argument("--merge", help="merge.jsonl (glob được, ví dụ 'dir/*/merge.jsonl')")
    parser.add_argument("--cache", type=Path, help="file cache kết quả SQL (mặc định OUTPUT/exec_cache.pkl)")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--repeats", type=int, default=200)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    k, k1, k2 = args.samples, args.round1, args.round2
    assert k1 <= k, "--round1 phải <= --samples"

    r1, r2 = read_jsonl(args.r1, "id"), read_jsonl(args.r2, "id")
    ids = [q for q in r1 if q in r2]
    short = [q for q in ids if len(r1[q]["pool"]) < k or len(r2[q]["pool"]) < k2]
    assert not short, f"{len(short)} câu thiếu mẫu ({k} vòng 1, {k2} vòng 2), ví dụ {short[:3]}"
    print(f"{args.model}: {len(ids)} câu có ở cả hai vòng (vòng 1 có {len(r1)}); base {k} mẫu, hai vòng {k1} + {k2}.")
    dbs = {q: db_path(r1[q]) for q in ids}
    samples1 = {q: [r["sql"] or "" for r in r1[q]["pool"][:k]] for q in ids}
    samples2 = {q: [r["sql"] or "" for r in r2[q]["pool"][:k2]] for q in ids}

    if args.cache:
        args.cache.parent.mkdir(parents=True, exist_ok=True)
    executor = Executor(args.cache or args.output / "exec_cache.pkl", args.timeout)
    tasks = [(dbs[q], r1[q]["gold_sql"], False) for q in ids]
    tasks += [(dbs[q], sql, True) for q in ids for sql in samples1[q] + samples2[q]]
    executor.run(tasks)
    gold = {q: executor(dbs[q], r1[q]["gold_sql"]) for q in ids}
    empty_gold = [q for q in ids if gold[q][0] and not gold[q][1]]
    bad_gold = [q for q in ids if not gold[q][0]]

    def fair_ok(q, result):
        return result is not None and gold[q][0] and result == gold[q][1]

    def author_ok(q, result):
        return result is not None and bool(gold[q][1]) and result == gold[q][1]

    from evaluation.metrics import _column_permutation_match

    def spider_ok(q, sql):
        """Luật test-suite của Spider trên dòng của SQL (đã chạy, có trong cache)."""
        if not sql or not gold[q][0] or gold[q][4] is None:
            return False
        valid, _, _, _, rows = executor(dbs[q], sql)
        return bool(valid and rows is not None and _column_permutation_match(
            rows, gold[q][4], "order by" in r1[q]["gold_sql"].lower()))

    configs = {(two, cav, w) for _, _, two, cav, w in VARIANTS} | {(True, True, w) for w in WEIGHTS}
    groups = {}
    for config in sorted(configs):
        two, cav, w = config
        for q in ids:
            run = lambda sql, q=q: executor(dbs[q], sql)
            mixed = ([(s, 1.0) for s in samples1[q][:k1]] + [(s, w) for s in samples2[q]]) if two \
                else [(s, 1.0) for s in samples1[q]]
            groups[config, q] = clusters(mixed, run, cav)

    pairs = {}
    for (config, q), found in groups.items():
        for chooser in (pair_fair, pair_author):
            pair = chooser(found)
            if pair:
                key = pair_key(q, *pair)
                entry = pairs.setdefault(key, {
                    "key": key, "id": q, "winner": "", "rival": "", "sources": [],
                    "sql1": pair[0][2], "res1": executor(dbs[q], pair[0][2])[2],
                    "sql2": pair[1][2], "res2": executor(dbs[q], pair[1][2])[2]})
                name = "/".join(map(str, config))
                if name not in entry["sources"]:
                    entry["sources"].append(name)
    if args.pairs_out:
        args.pairs_out.parent.mkdir(parents=True, exist_ok=True)
        with args.pairs_out.open("w", encoding="utf-8") as handle:
            for pair in pairs.values():
                handle.write(json.dumps(pair, ensure_ascii=False) + "\n")
        print(f"{len(pairs)} cặp top-2 khác nhau -> {args.pairs_out}")
    if not args.merge:
        return

    merged = read_jsonl(args.merge, "key")
    missing = [key for key in pairs if key not in merged]
    print(f"Merge: {len(merged)} cặp đã sinh, thiếu {len(missing)} / {len(pairs)} cặp cần dùng.")
    draws = {key: [d.get("sql") or "" for d in merged[key]["draws"]] for key in pairs if key in merged}
    executor.run([(dbs[pairs[key]["id"]], sql, False) for key, sqls in draws.items() for sql in sqls])

    def merge_answer(q, pair):
        """frozenset bầu từ các mẫu merge; None nếu không có mẫu hợp lệ; 'missing' nếu chưa sinh/quá dài."""
        sqls = draws.get(pair_key(q, *pair))
        if not sqls:
            return "missing"
        winner = top1(clusters([(s, 1.0) for s in sqls], lambda sql: executor(dbs[q], sql), False))
        return (winner[0], winner[2]) if winner else None

    outcome, details = {}, {q: {} for q in ids}
    for config in sorted(configs):
        sc_f, sc_a, csc_f, csc_a, sc_s, csc_s, used, failed = [], [], [], [], [], [], 0, 0
        for q in ids:
            found = groups[config, q]
            best = top1(found)
            sc_set, sc_sql = (best[0], best[2]) if best else (None, None)
            fair, author = (sc_set, sc_sql), sc_set
            pair = pair_fair(found)
            if pair:
                got = merge_answer(q, pair)
                if got not in ("missing", None):
                    fair, used = got, used + 1
                elif got is None:
                    failed += 1
            pair = pair_author(found)
            if pair:
                got = merge_answer(q, pair)
                if got != "missing":
                    author = got[0] if got else None  # lỗi hết: tác giả lấy ngẫu nhiên một mẫu lỗi
            sc_f.append(fair_ok(q, sc_set))
            sc_a.append(author_ok(q, sc_set))
            csc_f.append(fair_ok(q, fair[0]))
            csc_a.append(author_ok(q, author))
            sc_s.append(spider_ok(q, sc_sql))
            csc_s.append(spider_ok(q, fair[1]))
            details[q]["/".join(map(str, config))] = {"sc_sql": sc_sql, "csc_sql": fair[1],
                                                      "sc": int(sc_f[-1]), "csc": int(csc_f[-1]),
                                                      "sc_spider": int(sc_s[-1]), "csc_spider": int(csc_s[-1])}
        outcome[config] = {"sc": sc_f, "csc": csc_f, "sc_author": sc_a, "csc_author": csc_a,
                           "sc_spider": sc_s, "csc_spider": csc_s, "merged": used, "merge_all_invalid": failed}

    n = len(ids)
    base = outcome[VARIANTS[0][2:]]
    metrics = ("sc", "csc", "sc_author", "csc_author", "sc_spider", "csc_spider")
    rows = []
    for name, label, *config in VARIANTS:
        o = outcome[tuple(config)]
        lost, won, p = mcnemar(o["sc"], o["csc"])
        rows.append({"variant": name, "label": label,
                     **{m: 100 * sum(o[m]) / n for m in metrics},
                     "merged": o["merged"], "merge_all_invalid": o["merge_all_invalid"],
                     "csc_vs_sc": [lost, won, p], "sc_vs_base": list(mcnemar(base["sc"], o["sc"])),
                     "csc_vs_base": list(mcnemar(base["csc"], o["csc"])),
                     "csc_vs_sc_spider": list(mcnemar(o["sc_spider"], o["csc_spider"])),
                     "sc_vs_base_spider": list(mcnemar(base["sc_spider"], o["sc_spider"])),
                     "csc_vs_base_spider": list(mcnemar(base["csc_spider"], o["csc_spider"]))})
    cv = {"variant": CV_NAME, "label": CV_LABEL}
    for m in metrics:
        mean, low, high, picked = cross_validate({w: outcome[True, True, w][m] for w in WEIGHTS},
                                                 args.folds, args.repeats, args.seed)
        cv[m], cv[m + "_ci"], cv[m + "_picked"] = mean, [low, high], picked
    rows.append(cv)
    oracle = 100 * sum(any(fair_ok(q, executor(dbs[q], s)[1]) for s in samples1[q]) for q in ids) / n
    oracle_spider = 100 * sum(any(spider_ok(q, s) for s in samples1[q]) for q in ids) / n

    lines = [f"# Spider dev, {args.model}: {k} mẫu sinh (hai vòng: {k1} + {k2}) + CSC merge", "",
             f"{n} câu. Gold rỗng: {len(empty_gold)} câu; gold lỗi: {len(bad_gold)} câu. "
             f"Oracle {k} mẫu vòng 1: {oracle_spider:.2f}% (luật Spider), {oracle:.2f}% (frozenset).", "",
             "| Phương pháp | SC | CSC | CSC thua / thắng so với SC (p) | Câu merge "
             "| SC frozenset | CSC frozenset | SC mã tác giả | CSC mã tác giả |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        tail = f"{r['sc']:.2f} | {r['csc']:.2f} | {r['sc_author']:.2f} | {r['csc_author']:.2f} |"
        if r["variant"] == CV_NAME:
            pick = ", ".join(f"w={w}: {c}" for w, c in r["csc_spider_picked"].items() if c)
            lines.append(f"| {r['label']} | {r['sc_spider']:.2f} | {r['csc_spider']:.2f} | CV {args.folds}×{args.repeats}, "
                         f"w chọn cho CSC: {pick} | | {tail}")
        else:
            lost, won, p = r["csc_vs_sc_spider"]
            lines.append(f"| {r['label']} | {r['sc_spider']:.2f} | {r['csc_spider']:.2f} | {lost} / {won} ({p:.3f}) | "
                         f"{r['merged']} | {tail}")
    lines += ["", "SC / CSC: luật test-suite của Spider (không xét thứ tự cột, multiset, ORDER BY thì xét thứ tự dòng) "
              "trên đáp án của bảng công bằng. Frozenset: như tác giả nhưng sửa gold rỗng, top-2 hoà và merge lỗi hết. "
              "Mã tác giả: giữ nguyên ba chỗ đó."]
    (args.output / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (args.output / "results.json").write_text(json.dumps({
        "model": args.model, "questions": n, "samples": k, "round1": k1, "round2": k2, "empty_gold": len(empty_gold),
        "bad_gold": len(bad_gold), "oracle": oracle,
        "oracle_spider": oracle_spider, "pairs": len(pairs), "missing_pairs": len(missing),
        "rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    with open(args.output / "per_question.jsonl", "w", encoding="utf-8") as handle:
        for q in ids:
            handle.write(json.dumps({"id": q, "difficulty": r1[q].get("difficulty"), "gold_empty": q in empty_gold,
                                     "variants": details[q]}, ensure_ascii=False) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
