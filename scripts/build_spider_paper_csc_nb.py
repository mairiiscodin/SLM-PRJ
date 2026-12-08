"""Sinh notebooks/kaggle_spider_paper_csc.ipynb: gộp 5 notebook Spider trong notebooks/paper/
(0.5B, 0.6B, 1B, 1.3B, 1.5B; base / SFT / SFT+RL) thành một, thêm CSC merge và chấm bằng luật Spider."""
import json
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
cells = []


def md(text):
    cells.append({"cell_type": "markdown", "metadata": {}, "source": text.strip("\n").splitlines(True)})


def code(text):
    cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                  "source": text.strip("\n").splitlines(True)})


md("""
# Spider dev: SLM-SQL base / SFT / SFT+RL, 16 mẫu sinh + CSC merge 8 mẫu, chấm luật Spider

Gộp 5 notebook Spider trong `notebooks/paper/` (0.5B, 0.6B, 1B, 1.3B, 1.5B) thành một và thêm bước
**CSC merge**. Có 14 mô hình: mỗi cỡ có base, SFT và SFT+RL; riêng 1B không có SFT+RL vì tác giả chưa công bố.

Mỗi mô hình chạy như notebook paper:
1. Vòng 1: 16 mẫu, schema đầy đủ.
2. `schema_keep`: giữ các cột mà 8 SQL đầu chạy được của vòng 1 đã dùng.
3. Vòng 2: 8 mẫu trên schema rút gọn.

Sau đó notebook chạy thêm:
- `spider_csc.py` lập các cặp top-2.
- Mô hình merge `cycloneboy/CscSQL-Merge-Qwen2.5-Coder-0.5B-Instruct` sinh 8 mẫu cho mỗi cặp.
- `spider_csc.py` chấm SC và CSC.

Nhiệt độ 0.8, fp16, mỗi GPU một shard.

**Ba cách chấm** (cùng một bộ đáp án):
- **Luật Spider** (bảng chính, như `correct_spider` của `paper_compare`): không xét thứ tự cột; so dòng
  như multiset; gold có ORDER BY thì xét thứ tự dòng; chuẩn hoá giá trị; kết quả quá 50.000 dòng là sai.
- **Frozenset**: như mã CSC-SQL của tác giả, nhưng sửa ba lỗi:
  - gold rỗng bị tính sai;
  - top-2 hoà phiếu thì bỏ merge;
  - 8 mẫu merge đều lỗi thì lấy ngẫu nhiên một mẫu lỗi.
- **Mã tác giả**: giữ nguyên ba lỗi đó, để so trực tiếp với số trong bài báo.

Cách gom cụm và chọn cặp merge (phần thuộc phương pháp) luôn theo frozenset như tác giả.

**Add Input** trước khi chạy:
1. Dataset code `adaptive-slm-sql/`, kèm sẵn Spider dev. Nếu không có, notebook tìm Spider 1.0
   (`dev.json`, `tables.json`, `database/`) trong Input.
2. (Nên làm) Output của các notebook `notebooks/paper/spider-dev_*`: các pool
   `results/spider-dev-*/shard*/pool.jsonl` và `results/spider-dev-*-prune8/...` dùng lại được ngay,
   khỏi sinh lại vòng 1 và vòng 2.
3. (Tuỳ chọn) Output của version trước của notebook này, để chạy tiếp.

Accelerator: **GPU T4 x2**. Mỗi phiên Kaggle tối đa 12 giờ. Sinh lại từ đầu cả 14 mô hình mất khoảng
20–30 giờ. Sau `STOP_AFTER_HOURS`, notebook tự dừng rồi nén kết quả. Khi đó Save Version, Add Input output
vừa lưu và Run All lại: mọi bước chạy tiếp từ chỗ dừng.
""")

code("!nvidia-smi")

md("## 1. Cài vLLM trong venv Python 3.12")
code('''
import glob, os, shutil, subprocess, sys, json, time
START = time.time()
VENV = "/tmp/vllm-env"
PY = f"{VENV}/bin/python"
def sh(cmd):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if r.returncode:
        print(r.stdout[-3000:], r.stderr[-3000:])
        raise RuntimeError(f"Lỗi khi chạy: {cmd}")
    return r.stdout
if not os.path.exists(PY):
    sh(f"{sys.executable} -m pip install -q uv")
    sh(f"{sys.executable} -m uv venv -q --python 3.12 {VENV}")
    sh(f'{sys.executable} -m uv pip install -q --python {PY} --exclude-newer 2025-05-15 "vllm==0.8.5.post1" "sqlglot==26.16.4" "PyYAML==6.0.2"')
print(sh(f"{PY} -c 'import vllm, sqlglot; print(vllm.__version__, sqlglot.__version__)'"))
''')

md("## 2. Chép code và chuẩn bị Spider dev")
code('''
# Các file notebook này gọi; bản code thiếu một trong số này là bản cũ (trước 17/11/2026).
NEED = ["scripts/import_spider.py", "scripts/import_vitext2sql.py", "evaluation/vllm_collect.py",
        "evaluation/vllm_merge.py", "evaluation/schema_keep.py", "evaluation/metrics.py", "core/consistency_checks.py"]
found = [os.path.dirname(p) for p in glob.glob("/kaggle/input/**/adaptive-slm-sql/config.yaml", recursive=True)
         if not os.path.islink(os.path.join(os.path.dirname(p), "data", "external"))]
for s in found:
    missing = [f for f in NEED if not os.path.isfile(f"{s}/{f}")]
    bundled = os.path.isfile(f"{s}/data/benchmarks/spider_dev.json") and os.path.isdir(f"{s}/data/external/spider")
    print(s, "| Spider kèm sẵn" if bundled else "| không kèm Spider", "| thiếu: " + ", ".join(missing) if missing else "| đủ code")
ok = [s for s in found if all(os.path.isfile(f"{s}/{f}") for f in NEED)]
assert ok, ("Không có bản adaptive-slm-sql/ nào đủ code (xem danh sách trên). Hãy Add Input dataset code mà "
            "5 notebook paper đang dùng (slmsql-spider-dev), hoặc chạy scripts/pack_kaggle.py --dataset "
            "data/benchmarks/spider_dev.json rồi upload thành version mới của dataset.")
# Ưu tiên bản có kèm Spider dev, khỏi phải dựng lại từ Spider gốc.
ok.sort(key=lambda s: not os.path.isdir(f"{s}/data/external/spider"))
src = ok[0]
print("Dùng code:", src)
work = "/tmp/adaptive-slm-sql"  # ngoài /kaggle/working để Output chỉ có kết quả
# /tmp còn sót bản chép từ lần chạy trước (có thể từ bản code khác hoặc chép dở) thì chép lại từ đầu.
marker = f"{work}/.copied-from"
if os.path.exists(work) and not (os.path.exists(marker) and open(marker).read() == src
                                 and all(os.path.isfile(f"{work}/{f}") for f in NEED)):
    print("Xoá bản chép cũ trong", work)
    shutil.rmtree(work)
if not os.path.exists(work):
    shutil.copytree(src, work, ignore=shutil.ignore_patterns("external"))
    open(marker, "w").write(src)
    if os.path.isdir(f"{src}/data/external/spider"):  # Spider dev đóng gói kèm code (~100 MB)
        shutil.copytree(f"{src}/data/external/spider", f"{work}/data/external/spider")
os.chdir(work)
print(os.getcwd())
''')
code('''
DATASET = "data/benchmarks/spider_dev.json"
if os.path.exists(DATASET) and os.path.isdir("data/external/spider"):
    print("Spider dev đóng gói sẵn:", len(json.load(open(DATASET))), "câu")
else:
    # Tìm thư mục Spider trong Input: có dev.json, tables.json và database/
    roots = [os.path.dirname(p) for p in glob.glob("/kaggle/input/**/tables.json", recursive=True)
             if os.path.exists(os.path.join(os.path.dirname(p), "dev.json"))
             and os.path.isdir(os.path.join(os.path.dirname(p), "database"))]
    assert roots, "Không thấy Spider (dev.json + tables.json + database/) trong /kaggle/input"
    spider_src, SPIDER = roots[0], "/tmp/spider"
    print("Spider:", spider_src)
    if not os.path.exists(SPIDER):
        # Chỉ chép 20 database của tập dev, ra ổ ghi được.
        os.makedirs(f"{SPIDER}/database")
        for name in ("dev.json", "tables.json"):
            shutil.copy(f"{spider_src}/{name}", SPIDER)
        for db in sorted({item["db_id"] for item in json.load(open(f"{SPIDER}/dev.json"))}):
            shutil.copytree(f"{spider_src}/database/{db}", f"{SPIDER}/database/{db}")
    print(sh(f"{PY} scripts/import_spider.py --spider-root {SPIDER} --split dev.json --output {DATASET}"))
''')

md("""
## 3. Cấu hình

Tên run `spider-dev-<cỡ>-<bản>` và `<run>-prune8` trùng với các notebook paper, nên pool của chúng
dùng lại được ngay. Cột bài báo lấy từ bảng Spider dev của SLM-SQL (16 mẫu sinh, merge 0.5B, 8 mẫu).
""")
code('''
MODELS = {   # tag -> mô hình HF, theo thứ tự trong bảng
    "0.5b-base": "Qwen/Qwen2.5-Coder-0.5B-Instruct",
    "0.5b-sft": "cycloneboy/SLM-SQL-Base-0.5B",
    "0.5b-rl": "cycloneboy/SLM-SQL-0.5B",
    "0.6b-base": "Qwen/Qwen3-0.6B",              # mặc định bật thinking: một số mẫu bị cắt ở 1024 token
    "0.6b-sft": "cycloneboy/SLM-SQL-Base-0.6B",
    "0.6b-rl": "cycloneboy/SLM-SQL-0.6B",
    "1b-base": "unsloth/Llama-3.2-1B-Instruct",
    "1b-sft": "cycloneboy/SLM-SQL-Base-1B",      # 1B SFT+RL chưa được công bố
    "1.3b-base": "deepseek-ai/deepseek-coder-1.3b-instruct",
    "1.3b-sft": "cycloneboy/SLM-SQL-Base-1.3B",
    "1.3b-rl": "cycloneboy/SLM-SQL-1.3B",
    "1.5b-base": "Qwen/Qwen2.5-Coder-1.5B-Instruct",
    "1.5b-sft": "cycloneboy/SLM-SQL-Base-1.5B",
    "1.5b-rl": "cycloneboy/SLM-SQL-1.5B",
}
STAGES = {"base": "Base", "sft": "SFT", "rl": "SFT+RL"}
def size_of(tag): return tag.split("-")[0].upper()
def stage_of(tag): return STAGES[tag.split("-")[1]]
# Bài báo (Spider dev): SC / CSC
PAPER = {
    "0.5b-base": (42.13, 44.07), "0.5b-sft": (65.31, 68.28), "0.5b-rl": (70.60, 72.08),
    "0.6b-base": (63.19, 65.15), "0.6b-sft": (68.02, 70.05), "0.6b-rl": (72.05, 72.99),
    "1b-base": (30.79, 32.72), "1b-sft": (63.77, 66.18), "1b-rl": (67.63, 69.12),
    "1.3b-base": (48.23, 49.94), "1.3b-sft": (72.86, 74.31), "1.3b-rl": (75.47, 76.11),
    "1.5b-base": (63.54, 65.99), "1.5b-sft": (74.53, 76.66), "1.5b-rl": (75.15, 76.72),
}
RUN_MODELS = list(MODELS)      # chạy lần lượt; đã xong (có trong Input) thì bỏ qua
STOP_AFTER_HOURS = 11.3        # dừng trước giới hạn 12 giờ để kịp nén kết quả
GPUS = 2                       # mỗi GPU một tiến trình, chia câu theo --shard i/n (như notebook paper)
POOL = 16                      # mẫu vòng 1, schema đầy đủ (bài báo: 16)
ROUND1, ROUND2 = 8, 8          # hai vòng: 8 mẫu đầu vòng 1 + 8 mẫu vòng 2 (cùng ngân sách 16)
TEMPERATURE = 0.8
ROUND2_SEED_OFFSET = 300000    # vòng 2 rút mẫu khác vòng 1 (ROUND2_SEED của notebook paper)
MERGE_MODEL = "cycloneboy/CscSQL-Merge-Qwen2.5-Coder-0.5B-Instruct"
MERGE_SAMPLES = 8
LIMIT = None                   # ví dụ 50 để chạy thử nhanh
OUTPUT = "/kaggle/working/results"
CACHE = "/tmp/exec-cache"      # cache kết quả SQL, không đưa vào Output
os.makedirs(OUTPUT, exist_ok=True)
N_QUESTIONS = len(json.load(open(DATASET))[:LIMIT])
print(N_QUESTIONS, "câu;", len(RUN_MODELS), "mô hình")
''')

md("## 4. Hàm chạy vLLM trên các GPU (chạy tiếp được sau khi hết giờ)")
code('''
def lines_in(path):
    return sum(1 for line in open(path, encoding="utf-8", errors="replace") if line.strip())


def restore(run, name="pool.jsonl"):
    """Chép kết quả dở của phiên trước / notebook paper từ /kaggle/input (bản có nhiều dòng nhất)."""
    for shard in range(GPUS):
        out = f"{OUTPUT}/{run}/shard{shard}"
        old = glob.glob(f"/kaggle/input/**/results/{run}/shard{shard}/{name}", recursive=True)
        if old and not os.path.exists(f"{out}/{name}"):
            best = max(old, key=lines_in)
            os.makedirs(out, exist_ok=True); shutil.copy(best, f"{out}/{name}"); print("Chạy tiếp từ", best)


def merged(run, name="pool.jsonl", key="id"):
    """Gộp file kết quả của các shard thành {OUTPUT}/{run}.jsonl (giữ bản cuối của mỗi khoá)."""
    rows = {}
    for path in sorted(glob.glob(f"{OUTPUT}/{run}/shard*/{name}")):
        for line in open(path, encoding="utf-8"):
            if line.strip():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue  # dòng cuối bị cắt khi phiên dừng giữa chừng
                rows[row[key]] = row
    path = f"{OUTPUT}/{run}.jsonl"
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows.values():
            handle.write(json.dumps(row, ensure_ascii=False) + "\\n")
    return path, len(rows)


def out_of_time():
    return time.time() - START > STOP_AFTER_HOURS * 3600


def launch(run, make_cmd, name="pool.jsonl", key="id", total=None):
    """Mỗi GPU một tiến trình make_cmd(shard, out). Trả đường dẫn file gộp, hoặc None nếu hết giờ."""
    root = f"{OUTPUT}/{run}"
    restore(run, name)
    if total is not None and merged(run, name, key)[1] >= total:
        print(f"{run}: đã đủ {total}, bỏ qua"); return merged(run, name, key)[0]
    if out_of_time():
        return None
    procs = []
    os.makedirs(root, exist_ok=True)
    for shard in range(GPUS):
        env = dict(os.environ, VLLM_USE_V1="0", CUDA_VISIBLE_DEVICES=str(shard))
        log = f"{root}/shard{shard}.log"
        with open(log, "a") as handle:
            procs.append((shard, log, subprocess.Popen(make_cmd(shard, f"{root}/shard{shard}"), stdout=handle,
                                                      stderr=subprocess.STDOUT, env=env)))
    seen = [0] * GPUS
    while True:
        running = any(proc.poll() is None for _, _, proc in procs)
        for shard, log, _ in procs:
            with open(log, encoding="utf-8", errors="replace") as handle:
                lines = handle.readlines()
            for line in lines[seen[shard]:]:
                if line.strip() and (not line.startswith(("INFO", "WARNING", "Capturing", "Loading", "(")) or "Error" in line):
                    print(f"[{run} GPU {shard}]", line, end="")
            seen[shard] = len(lines)
        if not running:
            break
        if out_of_time():
            # Mỗi chunk đã xong đều nằm trên đĩa: dừng để còn kịp nén, version sau chạy tiếp.
            print(f"Đã quá {STOP_AFTER_HOURS} giờ: dừng {run}.", flush=True)
            for _, _, proc in procs:
                proc.terminate()
            for _, _, proc in procs:
                proc.wait()
            merged(run, name, key)
            return None
        time.sleep(60)
    codes = [proc.returncode for _, _, proc in procs]
    assert not any(codes), f"{run}: exit code {codes}, xem {root}/shard*.log"
    path, count = merged(run, name, key)
    print(f"{run}: {count}" + (f"/{total}" if total else ""))
    return path


def collect(model, run, pool, seed_offset=0, keep=None):
    def make_cmd(shard, out):
        cmd = [PY, "-u", "-m", "evaluation.vllm_collect", "--dataset", DATASET, "--output", out,
               "--pool", str(pool), "--chunk", "32", "--dtype", "half", "--seed-offset", str(seed_offset),
               "--shard", f"{shard}/{GPUS}", "--temperature", str(TEMPERATURE), "--retrieval", "paper", "--model", model]
        if keep: cmd += ["--keep-schema", keep]
        if LIMIT: cmd += ["--limit", str(LIMIT)]
        return cmd
    return launch(run, make_cmd, total=N_QUESTIONS)


def merge(run, pairs):
    total = sum(1 for line in open(pairs) if line.strip())
    def make_cmd(shard, out):
        return [PY, "-u", "-m", "evaluation.vllm_merge", "run", "--dataset", DATASET, "--pairs", pairs,
                "--output", out, "--model", MERGE_MODEL, "--samples", str(MERGE_SAMPLES), "--dtype", "half",
                "--shard", f"{shard}/{GPUS}"]
    return launch(run, make_cmd, name="merge.jsonl", key="key", total=total)


def make_keep(run, r1):
    """Schema vòng 2 từ 8 SQL đầu chạy được của vòng 1 (không dùng gold); cùng chỗ với notebook paper."""
    keep = f"{OUTPUT}/{run}-prune{ROUND1}/keep.json"
    if not os.path.exists(keep):
        old = glob.glob(f"/kaggle/input/**/results/{run}-prune{ROUND1}/keep.json", recursive=True)
        os.makedirs(os.path.dirname(keep), exist_ok=True)
        if old:
            shutil.copy(old[0], keep)
        else:
            print(sh(f"{PY} -m evaluation.schema_keep {r1} {DATASET} --samples {ROUND1} --mode columns --output {keep}")[-500:])
    return keep


def score(tag, r1, r2, extra):
    study = f"{OUTPUT}/study-{tag}"
    return sh(f"{PY} spider_csc.py --r1 {r1} --r2 {r2} --samples {POOL} --round1 {ROUND1} --round2 {ROUND2} "
              f"--model {tag} --output {study} --cache {CACHE}/{tag}.pkl {extra}")
''')

md("""
## 5. Sinh mẫu, merge CSC và chấm từng mô hình

Mỗi mô hình chạy 6 bước:
1. Vòng 1 (16 mẫu).
2. `keep.json`.
3. Vòng 2 (8 mẫu, schema rút gọn).
4. Lập các cặp top-2 của mọi biến thể (gộp cặp trùng).
5. Merge 8 mẫu cho mỗi cặp.
6. Chấm.

Bước nào đã có đủ trong Input thì bỏ qua.
""")
code("%%writefile spider_csc.py\n" + (HERE / "spider_csc.py").read_text(encoding="utf-8"))
code('''
for tag in RUN_MODELS:
    model, run, start = MODELS[tag], f"spider-dev-{tag}", time.time()
    print(f"===== {tag}: {model} =====", flush=True)
    r1 = collect(model, run, POOL)
    if r1 is None: break
    keep = make_keep(run, r1)
    r2 = collect(model, f"{run}-prune{ROUND1}", ROUND2, seed_offset=ROUND2_SEED_OFFSET, keep=keep)
    if r2 is None: break
    pairs = f"{OUTPUT}/study-{tag}/pairs.jsonl"
    print(score(tag, r1, r2, f"--pairs-out {pairs}")[-800:])
    merge_path = merge(f"{run}-merge", pairs)
    if merge_path is None: break
    print(score(tag, r1, r2, f"--merge {merge_path}"))
    print(f"{tag}: {(time.time() - start) / 60:.0f} phút; tổng {(time.time() - START) / 3600:.1f} giờ", flush=True)
else:
    print("Đã chạy hết RUN_MODELS.")
if out_of_time():
    print("CHƯA XONG: Save Version, Add Input output của version này rồi Run All lại để chạy tiếp.")
''')

md("Chấm lại mọi mô hình đã có đủ dữ liệu trong Output hoặc Input (không cần GPU):")
code('''
for tag in MODELS:
    run = f"spider-dev-{tag}"
    for name, key, r in (("pool.jsonl", "id", run), ("pool.jsonl", "id", f"{run}-prune{ROUND1}"),
                         ("merge.jsonl", "key", f"{run}-merge")):
        restore(r, name)
    r1, n1 = merged(run)
    r2, n2 = merged(f"{run}-prune{ROUND1}")
    merge_path, n3 = merged(f"{run}-merge", "merge.jsonl", "key")
    if min(n1, n2) < N_QUESTIONS or not n3 or os.path.exists(f"{OUTPUT}/study-{tag}/results.json"):
        continue
    pairs = f"{OUTPUT}/study-{tag}/pairs.jsonl"
    score(tag, r1, r2, f"--pairs-out {pairs}")
    if n3 < lines_in(pairs):
        print(f"{tag}: merge mới có {n3}/{lines_in(pairs)} cặp, chạy tiếp ở mục 5"); continue
    print(score(tag, r1, r2, f"--merge {merge_path}")[-300:])
''')

md("## 6. Bảng tổng hợp: Spider dev, sampling 16 + CSC 8 sample merge")
code('''
from IPython.display import Markdown, display
studies = [json.load(open(p)) for p in glob.glob(f"{OUTPUT}/study-*/results.json")]
studies = [s for s in studies if s["model"] in MODELS]
studies.sort(key=lambda s: list(MODELS).index(s["model"]))


def overview():
    """Một dòng mỗi mô hình: phương pháp gốc (16 mẫu), cạnh số bài báo."""
    lines = ["**Tổng quan: 16 mẫu sinh + CSC merge 8 mẫu, so với bài báo**", "",
             "| Cỡ | Bản | Bài báo SC | Bài báo CSC | SC (Spider) | CSC (Spider) | SC frozenset | CSC frozenset "
             "| SC mã tác giả | CSC mã tác giả |", "|---|---|---|---|---|---|---|---|---|---|"]
    last = None
    for s in studies:
        tag, r = s["model"], s["rows"][0]
        a, b = PAPER.get(tag, (float("nan"), float("nan")))
        size = size_of(tag) if size_of(tag) != last else ""
        last = size_of(tag)
        lines.append(f"| {size} | {stage_of(tag)} | {a:.2f} | {b:.2f} | **{r['sc_spider']:.2f}** | **{r['csc_spider']:.2f}** "
                     f"| {r['sc']:.2f} | {r['csc']:.2f} | {r['sc_author']:.2f} | {r['csc_author']:.2f} |")
    return "\\n".join(lines)


def table(sc, csc, title, paper=False):
    lines = [f"**{title}**", "", "| Mô hình | Phương pháp | SC | CSC |", "|---|---|---|---|"]
    for s in studies:
        tag = s["model"]
        name = f"{size_of(tag)} {stage_of(tag)}"
        if paper and tag in PAPER:
            a, b = PAPER[tag]
            lines.append(f"| {name} | *bài báo* | *{a:.2f}* | *{b:.2f}* |")
        base = s["rows"][0]
        for i, r in enumerate(s["rows"]):
            def cell(m):
                text = f"{r[m]:.2f}"
                if i:
                    text += f" ({r[m] - base[m]:+.2f})"
                return text
            label = r["label"] if i else f"{stage_of(tag)}, 16 mẫu (gốc)"
            lines.append(f"| {name if i == 0 and not paper else ''} | {label} | {cell(sc)} | {cell(csc)} |")
    return "\\n".join(lines)


notes = "\\n".join(f"- {size_of(s['model'])} {stage_of(s['model'])}: {s['questions']} câu, gold rỗng {s['empty_gold']}, "
                    f"oracle@16 {s.get('oracle_spider', float('nan')):.2f}% (Spider) / {s['oracle']:.2f}% (frozenset), "
                    f"{s['pairs']} cặp merge (thiếu {s['missing_pairs']})"
                    for s in studies)
missing = [t for t in MODELS if t not in {s["model"] for s in studies}]
report = "\\n\\n".join([
    overview(),
    table("sc_spider", "csc_spider", "Spider dev EX, luật Spider (bảng chính)"),
    table("sc", "csc", "Cùng đáp án, frozenset (sửa gold rỗng / top-2 hoà / merge lỗi hết)"),
    table("sc_author", "csc_author", "Cùng dữ liệu, chấm đúng mã tác giả (để so với bài báo)", paper=True),
    notes + (f"\\n- Chưa có kết quả: {', '.join(missing)}" if missing else "")])
open(f"{OUTPUT}/spider_paper_csc_summary.md", "w").write(report + "\\n")
display(Markdown(report))
''')
code('''
for s in studies:
    display(Markdown(open(f"{OUTPUT}/study-{s['model']}/results.md").read()))
''')

md("## 7. Nén kết quả để tải về")
code('''
shutil.make_archive("/kaggle/working/spider-paper-csc-results", "zip", "/kaggle/working", "results")
print(os.path.getsize("/kaggle/working/spider-paper-csc-results.zip") // 2**20, "MB")
''')

md("""## 8. Tải file nén về máy

Bấm vào link hiện ra bên dưới để tải `spider-paper-csc-results.zip`. Link chỉ bấm được khi bạn đang mở notebook ở
chế độ Edit (phiên tương tác). Với bản đã Save Version, tải file ở tab **Output** của version đó.""")
code('''
from IPython.display import FileLink, HTML
os.chdir("/kaggle/working")  # FileLink cần đường dẫn tương đối so với thư mục làm việc của kernel
display(FileLink("spider-paper-csc-results.zip", result_html_prefix="Tải về: "))
display(HTML('<a href="spider-paper-csc-results.zip" download>spider-paper-csc-results.zip (link dự phòng)</a>'))
''')

nb = {"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                                   "language_info": {"name": "python"}}, "nbformat": 4, "nbformat_minor": 5}
out = ROOT / "notebooks" / "kaggle_spider_paper_csc.ipynb"
out.write_text(json.dumps(nb, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
print(out, len(cells), "cells")
