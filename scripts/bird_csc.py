"""Chấm BIRD dev: SC + CSC merge của bài báo so với vote CAV-3 + sinh 2 vòng (schema rút gọn), cùng 64 mẫu.

Độ đo bám evaluation.py tác giả công bố cho BIRD (csc_sql/src/cscsql/service/eval/evaluation.py):
  * mỗi SQL chạy bằng sqlite3 (text_factory mặc định), fetchall, quá 30 s hoặc lỗi = sai;
  * đúng khi set(dòng dự đoán) == set(dòng gold): không xét thứ tự dòng, dòng trùng; CÓ xét thứ tự cột;
    rỗng == rỗng là đúng; gold lỗi thì câu đó sai;
  * độ chính xác chia theo simple / moderate / challenging.
  Thay vì giữ cả tập kết quả, mỗi kết quả được lưu bằng sha1 của tập repr(dòng) đã sắp xếp (giá trị float
  nguyên được đổi sang int trước, vì trong Python 1 == 1.0 nên set của tác giả coi hai dòng đó bằng nhau).
  Hai kết quả có cùng mã băm khi và chỉ khi set(dòng) bằng nhau (bỏ qua va chạm sha1).

Phương pháp (infer_utils.major_voting2 của tác giả):
  * SC: gom mẫu thành cụm theo set kết quả, cụm nhiều phiếu nhất (hoà: cụm xuất hiện trước) thắng,
    SQL đại diện là mẫu đầu tiên của cụm;
  * CSC: hai cụm đầu (top-2) đưa cho mô hình merge, 8 mẫu, bầu phiếu trên 8 mẫu đó.
Bảng "công bằng" sửa hai chỗ trong pipeline tác giả làm điểm thấp đi mà không phải phương pháp:
  1. top-2 hoà phiếu: mã tác giả lấy cùng một cụm cho cả top-1 và top-2 nên bỏ qua merge;
     ở đây top-2 là cụm khác có nhiều phiếu nhất;
  2. cả 8 mẫu merge đều lỗi: mã tác giả lấy ngẫu nhiên một mẫu lỗi (sai); ở đây giữ đáp án SC.
Bảng "đúng mã tác giả" giữ nguyên cả hai (và bộ lọc cặp: hai SQL >= 10 ký tự, bắt đầu bằng SELECT),
chấm bằng evaluation.py như trên: đây là con số so trực tiếp với bài báo.
Bảng "kiểu 1.5B" (csc_old) chấm CSC đúng như evaluation.merge_study đã dùng cho SLM-SQL-1.5B (65.12):
cặp = cụm thắng + cụm đối thủ lớn nhất, bầu trên 8 mẫu merge; cụm thắng của SC nằm trong số cụm merge
nhiều phiếu nhất thì giữ SC; merge lỗi hết thì giữ SC.
Cột "nội bộ" (sc_internal / csc_internal, chỉ trong results.json) dùng run_eval_major_vote của tác giả:
gold rỗng luôn tính sai.
--tune bird_dev200.json (import_bird.py --sample 200, seed 42, như bản 1.5B): báo thêm cột giữ lại
(1334 câu không nằm trong tập tune), cùng tập giữ lại mà ensemble_study / merge_study đã báo cho 1.5B.

    python bird_csc.py --r1 r1.jsonl --r2 r2.jsonl --model 0.6b-rl --output study --pairs-out pairs.jsonl
    # ... chạy evaluation.vllm_merge run --pairs pairs.jsonl ...
    python bird_csc.py --r1 r1.jsonl --r2 r2.jsonl --model 0.6b-rl --output study --merge 'merge/*/merge.jsonl'
"""
import argparse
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

sys.path.insert(0, os.getcwd())  # chạy từ thư mục gốc của repo: core.*
LEVELS = ("simple", "moderate", "challenging")
WEIGHTS = [0.5, 0.75, 1.0, 1.5, 2.0]
# (tên, nhãn, dùng vòng 2, CAV-3, trọng số vòng 2); "w=CV" tính từ lưới WEIGHTS
VARIANTS = [
    ("base", "Bài báo: vote {k} mẫu", False, False, 1.0),
    ("cav3", "CAV-3, {k} mẫu", False, True, 1.0),
    ("2r w=1", "Sinh 2 vòng ({k1}+{k2}), w=1", True, False, 1.0),
    ("cav3+2r w=1", "Của tôi: CAV-3 + sinh 2 vòng ({k1}+{k2}), w=1", True, True, 1.0),
    ("cav3+2r w=2", "CAV-3 + sinh 2 vòng ({k1}+{k2}), w=2", True, True, 2.0),
]
METRICS = ("sc", "csc", "sc_author", "csc_author", "sc_internal", "csc_internal", "csc_old")
METHOD_A, METHOD_B = "base", "cav3+2r w=1"  # A: SC + CSC của bài báo; B: vote CAV-3 + 2 vòng (không merge)
CV_NAME, CV_LABEL = "cav3+2r w=CV", "CAV-3 + sinh 2 vòng ({k1}+{k2}), w=CV"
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


def _canon(value):
    return int(value) if isinstance(value, float) and value.is_integer() else value


def result_key(rows) -> bytes:
    """Mã băm ổn định của set(rows): bằng nhau khi và chỉ khi set(rows) bằng nhau."""
    items = sorted({repr(tuple(_canon(v) for v in row)) for row in rows})
    digest = hashlib.sha1()
    for item in items:
        digest.update(item.encode("utf-8", "surrogatepass"))
        digest.update(b"\x00")
    return digest.digest() + (b"E" if not items else b"R")


def is_empty(key) -> bool:
    return key is not None and key.endswith(b"E")


def _execute(task):
    """(db, sql, có tính cờ CAV-3, giây) -> (valid, mã kết quả | None, preview, flags)."""
    db, sql, want_flags, seconds = task
    if not sql or not sql.strip():
        return False, None, None, None  # sqlite chạy chuỗi rỗng ra [] "hợp lệ"; không có SQL là lỗi
    try:
        connection = sqlite3.connect(Path(db).as_uri() + "?mode=ro", uri=True)
        deadline = time.monotonic() + seconds
        connection.set_progress_handler(lambda: time.monotonic() > deadline, 10000)
        try:
            rows = connection.execute(sql).fetchall()
        finally:
            connection.close()
        key = result_key(rows)
    except Exception:
        return False, None, None, None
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
    return True, key, result_text(rows), flags


class Executor:
    """Chạy mỗi (db, sql) một lần, song song, cache bằng pickle."""

    def __init__(self, path: Path, seconds: float):
        self.path, self.seconds = path, seconds
        self.cache = {}
        if path.exists():
            try:
                self.cache = {k: v for k, v in pickle.loads(path.read_bytes()).items() if len(v) == 4}
            except Exception as error:  # cache hỏng (ví dụ phiên bị ngắt khi đang ghi): chạy lại
                print(f"  bỏ cache {path}: {error}")

    def run(self, tasks):
        todo = sorted({(db, sql, flags) for db, sql, flags in tasks
                       if (db, sql) not in self.cache
                       or (flags and self.cache[(db, sql)][3] is None and self.cache[(db, sql)][0])})
        if not todo:
            return
        started = time.time()
        with Pool(max(1, os.cpu_count() or 1)) as pool:
            jobs = [(db, sql, flags, self.seconds) for db, sql, flags in todo]
            for i, ((db, sql, _), result) in enumerate(zip(todo, pool.imap(_execute, jobs, chunksize=8)), 1):
                self.cache[(db, sql)] = result
                if i % 20000 == 0:
                    print(f"  {i}/{len(todo)} SQL, {time.time() - started:.0f}s", flush=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_bytes(pickle.dumps(self.cache, protocol=pickle.HIGHEST_PROTOCOL))
        temp.replace(self.path)
        print(f"  chạy {len(todo)} SQL mới trong {time.time() - started:.0f}s", flush=True)

    def __call__(self, db, sql):
        return self.cache[(db, sql)]


def read_jsonl(path, key):
    rows = {}
    for name in sorted(glob.glob(str(path))):
        for line in Path(name).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                if row[key] in rows and rows[row[key]] != row:
                    raise ValueError(f"{name}: bản ghi trùng {key}={row[key]!r} nhưng nội dung khác nhau")
                rows[row[key]] = row
    return rows


def db_path(row):
    path = Path(row["db"])
    return str(path if path.is_absolute() else (Path.cwd() / path).resolve())


def clusters(samples, run, cav):
    """samples: [(sql, trọng số)] theo thứ tự sinh. Trả các cụm theo thứ tự xuất hiện:
    [[mã kết quả, phiếu, SQL đầu tiên]]; cav=True chỉ giữ ứng viên ít cờ CAV-3 nhất."""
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


def pct(values):
    return 100 * sum(values) / len(values) if values else float("nan")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--r1", type=Path, required=True, help="pool vòng 1 (schema đầy đủ)")
    parser.add_argument("--r2", type=Path, help="pool vòng 2 (schema rút gọn); thiếu thì chỉ chấm base / CAV-3")
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=64, help="số mẫu vòng 1 cho base / CAV-3 (lấy các mẫu đầu)")
    parser.add_argument("--round1", type=int, default=32, help="hai vòng: số mẫu đầu của vòng 1")
    parser.add_argument("--round2", type=int, default=32, help="hai vòng: số mẫu vòng 2")
    parser.add_argument("--pairs-out", type=Path, help="ghi cặp top-2 cho evaluation.vllm_merge run")
    parser.add_argument("--merge-variants", default=f"{METHOD_A},{METHOD_B}",
                        help="các biến thể cần merge (tên trong VARIANTS, cách nhau dấu phẩy, 'all' = tất cả)")
    parser.add_argument("--merge", help="merge.jsonl (glob được, ví dụ 'dir/*/merge.jsonl')")
    parser.add_argument("--expected-questions", type=int,
                        help="dừng nếu số ID không đúng kích thước benchmark (BIRD dev: 1534)")
    parser.add_argument("--require-complete-merge", action="store_true",
                        help="chỉ xuất kết quả khi mọi cặp cần dùng đã có đủ mẫu merge")
    parser.add_argument("--merge-samples", type=int, default=8,
                        help="số mẫu mỗi cặp khi dùng --require-complete-merge")
    parser.add_argument("--cache", type=Path, help="file cache kết quả SQL (mặc định OUTPUT/exec_cache.pkl)")
    parser.add_argument("--tune", type=Path,
                        help="bird_dev200.json: báo thêm độ chính xác trên các câu còn lại (giữ lại)")
    parser.add_argument("--timeout", type=float, default=30.0, help="giây cho mỗi SQL (meta_time_out của tác giả)")
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--repeats", type=int, default=200)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    k, k1, k2 = args.samples, args.round1, args.round2
    assert k1 <= k, "--round1 phải <= --samples"
    fmt = dict(k=k, k1=k1, k2=k2)

    r1 = read_jsonl(args.r1, "id")
    r2 = read_jsonl(args.r2, "id") if args.r2 else {}
    if not r1:
        raise ValueError("Pool vòng 1 rỗng hoặc đường dẫn không khớp file nào")
    if args.r2 and set(r1) != set(r2):
        raise ValueError(f"Hai vòng phải có cùng ID: thiếu vòng 2 {len(set(r1) - set(r2))}, "
                         f"thừa vòng 2 {len(set(r2) - set(r1))}")
    if args.expected_questions is not None and len(r1) != args.expected_questions:
        raise ValueError(f"Cần {args.expected_questions} câu, nhận {len(r1)} ID")
    for q in r2:
        if r1[q]["gold_sql"] != r2[q]["gold_sql"] or db_path(r1[q]) != db_path(r2[q]):
            raise ValueError(f"{q}: gold_sql hoặc database khác nhau giữa hai vòng")
    if args.require_complete_merge and not args.merge:
        raise ValueError("--require-complete-merge cần --merge; bỏ cờ này ở bước tạo pairs")
    two_rounds = bool(r2)
    variants = [v for v in VARIANTS if two_rounds or not v[2]]
    ids = [q for q in r1 if q in r2] if two_rounds else list(r1)
    short = [q for q in ids if len(r1[q]["pool"]) < k or (two_rounds and len(r2[q]["pool"]) < k2)]
    assert not short, f"{len(short)} câu thiếu mẫu ({k} vòng 1, {k2} vòng 2), ví dụ {short[:3]}"
    print(f"{args.model}: {len(ids)} câu (vòng 1 có {len(r1)}, vòng 2 có {len(r2)}); "
          f"base {k} mẫu" + (f", hai vòng {k1} + {k2}." if two_rounds else "."))
    tune = {item["id"] for item in json.loads(args.tune.read_text(encoding="utf-8"))} if args.tune else set()
    if args.tune:
        assert tune & set(ids), f"{args.tune}: không có id nào trùng với pool"
    dbs = {q: db_path(r1[q]) for q in ids}
    absent = [q for q in ids if not Path(dbs[q]).is_file()]
    if absent:
        raise ValueError(f"{len(absent)} câu có database không tồn tại, ví dụ {absent[:3]}")
    level = {q: r1[q].get("difficulty") or "?" for q in ids}
    samples1 = {q: [r["sql"] or "" for r in r1[q]["pool"][:k]] for q in ids}
    samples2 = {q: [r["sql"] or "" for r in r2[q]["pool"][:k2]] for q in ids} if two_rounds else {q: [] for q in ids}

    if args.cache:
        args.cache.parent.mkdir(parents=True, exist_ok=True)
    executor = Executor(args.cache or args.output / "exec_cache.pkl", args.timeout)
    tasks = [(dbs[q], r1[q]["gold_sql"], False) for q in ids]
    tasks += [(dbs[q], sql, True) for q in ids for sql in samples1[q] + samples2[q]]
    executor.run(tasks)
    gold = {q: executor(dbs[q], r1[q]["gold_sql"]) for q in ids}
    empty_gold = [q for q in ids if gold[q][0] and is_empty(gold[q][1])]
    bad_gold = [q for q in ids if not gold[q][0]]

    def eval_ok(q, key):
        """evaluation.py tác giả: set(pred) == set(gold), rỗng == rỗng đúng, gold lỗi = sai."""
        return key is not None and gold[q][0] and key == gold[q][1]

    def internal_ok(q, key):
        """run_eval_major_vote tác giả: gold rỗng luôn sai."""
        return eval_ok(q, key) and not is_empty(gold[q][1])

    configs = {tuple(v[2:]) for v in variants}
    if two_rounds:
        configs |= {(True, True, w) for w in WEIGHTS}
    names = {tuple(v[2:]): v[0] for v in variants}
    wanted = [v[0] for v in variants] if args.merge_variants == "all" else args.merge_variants.split(",")
    unknown = [w for w in wanted if w not in names.values()]
    assert not unknown or not two_rounds and set(unknown) <= {v[0] for v in VARIANTS}, f"không có biến thể {unknown}"
    merge_configs = {c for c, name in names.items() if name in wanted}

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
        if config not in merge_configs:
            continue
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
        print(f"{len(pairs)} cặp top-2 khác nhau ({', '.join(names[c] for c in sorted(merge_configs))}) "
              f"-> {args.pairs_out}")

    merged = read_jsonl(args.merge, "key") if args.merge else {}
    missing = [key for key in pairs if key not in merged]
    if args.merge:
        print(f"Merge: {len(merged)} cặp đã sinh, thiếu {len(missing)} / {len(pairs)} cặp cần dùng.")
    incomplete = [key for key in pairs if key in merged
                  and len(merged[key].get("draws", [])) != args.merge_samples]
    if args.require_complete_merge and (missing or incomplete):
        raise ValueError(f"CSC chưa hoàn tất: thiếu {len(missing)} cặp, "
                         f"{len(incomplete)} cặp không đủ đúng {args.merge_samples} mẫu")
    draws = {key: [d.get("sql") or "" for d in merged[key]["draws"]] for key in pairs if key in merged}
    executor.run([(dbs[pairs[key]["id"]], sql, False) for key, sqls in draws.items() for sql in sqls])

    def merge_answer(q, pair):
        """mã kết quả bầu từ các mẫu merge; None nếu không có mẫu hợp lệ; 'missing' nếu chưa sinh/quá dài."""
        sqls = draws.get(pair_key(q, *pair))
        if not sqls:
            return "missing"
        winner = top1(clusters([(s, 1.0) for s in sqls], lambda sql: executor(dbs[q], sql), False))
        return (winner[0], winner[2]) if winner else None

    def merge_answer_old(q, pair):
        """merge_study.overrule (bản 1.5B, gate 0): None = giữ SC."""
        sqls = draws.get(pair_key(q, *pair))
        if not sqls:
            return None
        found = clusters([(s, 1.0) for s in sqls], lambda sql: executor(dbs[q], sql), False)
        if not found:
            return None  # lỗi hết: giữ SC
        top = max(g[1] for g in found)
        if any(g[0] == pair[0][0] and g[1] == top for g in found):
            return None  # SC nằm trong số cụm nhiều phiếu nhất: giữ SC
        best = next(g for g in found if g[1] == top)
        return best[0], best[2]

    has_merge = bool(args.merge)
    outcome, details = {}, {q: {} for q in ids}
    for config in sorted(configs):
        merging = has_merge and config in merge_configs
        o = {m: [] for m in METRICS}
        used = failed = 0
        for q in ids:
            found = groups[config, q]
            best = top1(found)
            sc_key, sc_sql = (best[0], best[2]) if best else (None, None)
            fair, author, old = (sc_key, sc_sql), (sc_key, sc_sql), (sc_key, sc_sql)
            if merging:
                pair = pair_fair(found)
                if pair:
                    got = merge_answer(q, pair)
                    if got not in ("missing", None):
                        fair, used = got, used + 1
                    elif got is None:
                        failed += 1
                    old = merge_answer_old(q, pair) or old
                pair = pair_author(found)
                if pair:
                    got = merge_answer(q, pair)
                    if got != "missing":
                        author = got if got else (None, None)  # lỗi hết: tác giả lấy ngẫu nhiên một mẫu lỗi
            o["sc"].append(eval_ok(q, sc_key))
            o["sc_author"].append(eval_ok(q, sc_key))
            o["sc_internal"].append(internal_ok(q, sc_key))
            o["csc"].append(eval_ok(q, fair[0]))
            o["csc_author"].append(eval_ok(q, author[0]))
            o["csc_internal"].append(internal_ok(q, author[0]))
            o["csc_old"].append(eval_ok(q, old[0]))
            details[q]["/".join(map(str, config))] = {"sc_sql": sc_sql, "sc": int(o["sc"][-1]),
                                                      **({"csc_sql": fair[1], "csc": int(o["csc"][-1]),
                                                          "csc_author_sql": author[1],
                                                          "csc_author": int(o["csc_author"][-1]),
                                                          "csc_old": int(o["csc_old"][-1])}
                                                         if merging else {})}
        o.update(merged=used, merge_all_invalid=failed, merging=merging)
        outcome[config] = o

    n = len(ids)
    metrics = METRICS
    by_level = {lv: [i for i, q in enumerate(ids) if level[q] == lv] for lv in LEVELS}
    held = [i for i, q in enumerate(ids) if q not in tune] if tune else []

    def breakdown(values):
        out = {lv: pct([values[i] for i in idx]) for lv, idx in by_level.items()} | {"all": pct(values)}
        return out | ({"held_out": pct([values[i] for i in held])} if held else {})

    def mcnemar_held(reference, result):
        return list(mcnemar([reference[i] for i in held], [result[i] for i in held])) if held else None

    base = outcome[tuple(variants[0][2:])]
    rows = []
    for name, label, *config in variants:
        o = outcome[tuple(config)]
        row = {"variant": name, "label": label.format(**fmt), "merging": o["merging"],
               "merged": o["merged"], "merge_all_invalid": o["merge_all_invalid"]}
        for m in metrics:
            row[m] = pct(o[m])
            row[m + "_levels"] = breakdown(o[m])
        row["sc_vs_base_sc"] = list(mcnemar(base["sc"], o["sc"]))
        if o["merging"]:
            row["csc_vs_sc"] = list(mcnemar(o["sc"], o["csc"]))
            row["csc_author_vs_sc"] = list(mcnemar(o["sc"], o["csc_author"]))
        rows.append(row)
    if two_rounds:
        cv = {"variant": CV_NAME, "label": CV_LABEL.format(**fmt), "merging": False}
        for m in ("sc",):
            mean, low, high, picked = cross_validate({w: outcome[True, True, w][m] for w in WEIGHTS},
                                                     args.folds, args.repeats, args.seed)
            cv[m], cv[m + "_ci"], cv[m + "_picked"] = mean, [low, high], picked
        rows.append(cv)
    oracle = pct([any(eval_ok(q, executor(dbs[q], s)[1]) for s in samples1[q]) for q in ids])
    oracle2 = pct([any(eval_ok(q, executor(dbs[q], s)[1]) for s in samples1[q][:k1] + samples2[q])
                   for q in ids]) if two_rounds else None

    # So sánh chính: A = SC + CSC của bài báo (mã tác giả), B = vote CAV-3 + 2 vòng (không merge)
    head = {}
    a, b, b2 = outcome[tuple(VARIANTS[0][2:])], outcome.get((True, True, 1.0)), outcome.get((True, True, 2.0))
    if b is not None:
        a_key = "csc_author" if a["merging"] else "sc"
        fair_key, old_key = ("csc", "csc_old") if a["merging"] else ("sc", "sc")
        head = {"A": {"metric": a_key, "all": pct(a[a_key]), "levels": breakdown(a[a_key])},
                "A_fair": {"metric": fair_key, "levels": breakdown(a[fair_key])},
                "A_old": {"metric": old_key, "levels": breakdown(a[old_key])},
                "A_sc": {"levels": breakdown(a["sc"])},
                "B": {"metric": "sc", "all": pct(b["sc"]), "levels": breakdown(b["sc"])},
                "B_w2": {"metric": "sc", "levels": breakdown(b2["sc"])},
                "B_vs_A": list(mcnemar(a[a_key], b["sc"])),
                "B_vs_A_old": list(mcnemar(a[old_key], b["sc"])),
                "B_vs_A_sc": list(mcnemar(a["sc"], b["sc"])),
                "B_w2_vs_A": list(mcnemar(a[a_key], b2["sc"])),
                "held_out": len(held),
                "B_vs_A_held_out": mcnemar_held(a[a_key], b["sc"]),
                "B_vs_A_old_held_out": mcnemar_held(a[old_key], b["sc"])}

    cols = (*LEVELS, "all", *(("held_out",) if held else ()))

    def lv(d):
        return " | ".join(f"{d[x]:.2f}" for x in cols)

    def test(t):
        return f"thua {t[0]}, thắng {t[1]} (p = {t[2]:.3f})" if t else "—"

    counts = " / ".join(f"{lv_}: {len(idx)}" for lv_, idx in by_level.items())
    lines = [f"# BIRD dev, {args.model}: {k} mẫu" + (f" (hai vòng {k1} + {k2})" if two_rounds else "") + " + CSC merge",
             "", f"{n} câu ({counts}). Gold rỗng: {len(empty_gold)}; gold lỗi: {len(bad_gold)}. "
             f"Oracle {k} mẫu vòng 1: {oracle:.2f}%" + (f"; oracle {k1}+{k2} hai vòng: {oracle2:.2f}%." if two_rounds else "."),
             f"Cặp merge: {len(pairs)}, thiếu {len(missing)}.", ""]
    if head:
        lost, won, p = head["B_vs_A"]
        held_head = f" | Giữ lại ({len(held)})" if held else ""
        lines += ["## So sánh chính", "",
                  f"| Phương pháp | simple | moderate | challenging | Tổng ({n}){held_head} |",
                  "|---|---|---|---|---|" + ("---|" if held else ""),
                  f"| A0. SC {k} mẫu (bài báo, không merge) | {lv(head['A_sc']['levels'])} |",
                  f"| A. SC + CSC merge (bài báo, đúng mã tác giả) | {lv(head['A']['levels'])} |",
                  f"| A'. SC + CSC merge (sửa hoà / merge lỗi) | {lv(head['A_fair']['levels'])} |",
                  f"| A''. SC + CSC merge (luật merge_study như bản 1.5B) | {lv(head['A_old']['levels'])} |",
                  f"| B. Vote CAV-3 + sinh 2 vòng {k1}+{k2}, w=1 (của tôi) | {lv(head['B']['levels'])} |",
                  f"| B2. Vote CAV-3 + sinh 2 vòng {k1}+{k2}, w=2 (w cố định từ bản 1.5B) | {lv(head['B_w2']['levels'])} |", "",
                  f"B so với A: B thua {lost} câu, thắng {won} câu (McNemar p = {p:.3f}). "
                  f"B so với A'': {test(head['B_vs_A_old'])}. B so với A0: {test(head['B_vs_A_sc'])}. "
                  f"B2 so với A: {test(head['B_w2_vs_A'])}.",
                  *([f"Trên {len(held)} câu giữ lại: B so với A {test(head['B_vs_A_held_out'])}; "
                     f"B so với A'' {test(head['B_vs_A_old_held_out'])}."] if held else []), ""]
    lines += ["## Mọi biến thể (Tổng, %)", "",
              "| Phương pháp | SC | CSC (công bằng) | CSC (mã tác giả) | CSC thua / thắng so với SC (p) "
              "| Câu merge | SC thua / thắng so với base (p) |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["variant"] == CV_NAME:
            lo, hi = r["sc_ci"]
            pick = ", ".join(f"w={w}: {c}" for w, c in r["sc_picked"].items() if c)
            lines.append(f"| {r['label']} | {r['sc']:.2f} [{lo:.2f}, {hi:.2f}] | | | CV {args.folds}×{args.repeats}, "
                         f"w chọn: {pick} | | |")
            continue
        if r["merging"]:
            lost, won, p = r["csc_vs_sc"]
            merge = f"{r['csc']:.2f} | {r['csc_author']:.2f} | {lost} / {won} ({p:.3f}) | {r['merged']}"
        else:
            merge = "— | — | — | —"
        sl, sw, sp = r["sc_vs_base_sc"]
        lines.append(f"| {r['label']} | {r['sc']:.2f} | {merge} | {sl} / {sw} ({sp:.3f}) |")
    lines += ["", "## Theo độ khó (SC; CSC mã tác giả với biến thể có merge)", "",
              "| Phương pháp | simple | moderate | challenging | Tổng" + (" | Giữ lại" if held else "") + " |",
              "|---|---|---|---|---|" + ("---|" if held else "")]
    for r in rows:
        if r["variant"] == CV_NAME:
            continue
        lines.append(f"| {r['label']} — SC | {lv(r['sc_levels'])} |")
        if r["merging"]:
            lines.append(f"| {r['label']} — CSC | {lv(r['csc_author_levels'])} |")
    lines += ["", "Chấm như evaluation.py tác giả (set dòng, rỗng == rỗng đúng, lỗi / quá "
              f"{args.timeout:.0f} s = sai). CSC công bằng: sửa top-2 hoà phiếu và merge lỗi hết; "
              "CSC mã tác giả: giữ nguyên hai chỗ đó (so với bài báo)."]
    (args.output / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (args.output / "results.json").write_text(json.dumps({
        "model": args.model, "questions": n, "levels": {x: len(i) for x, i in by_level.items()},
        "held_out": len(held), "samples": k, "round1": k1, "round2": k2, "empty_gold": len(empty_gold), "bad_gold": len(bad_gold),
        "oracle": oracle, "oracle_two_rounds": oracle2, "pairs": len(pairs), "missing_pairs": len(missing),
        "validation": {"expected_questions": args.expected_questions,
                       "require_complete_merge": args.require_complete_merge,
                       "merge_samples": args.merge_samples, "incomplete_pairs": len(incomplete),
                       "merge_complete": bool(args.merge) and not missing and not incomplete},
        "head": head, "rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    with open(args.output / "per_question.jsonl", "w", encoding="utf-8") as handle:
        for q in ids:
            handle.write(json.dumps({"id": q, "difficulty": level[q], "gold_empty": q in empty_gold,
                                     "variants": details[q]}, ensure_ascii=False) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
