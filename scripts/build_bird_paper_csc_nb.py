"""Sinh notebooks/kaggle_bird_csc_<cỡ>.ipynb (SLM-SQL-0.6B, SLM-SQL-1.3B) và notebooks/colab_bird_csc_0.6b.ipynb trên BIRD dev, so hai phương pháp
cùng 64 mẫu sinh:
  A. bài báo: vote 64 mẫu (SC) + CSC merge 8 mẫu;
  B. của tôi: vote CAV-3 trên 32 mẫu đầu vòng 1 + 32 mẫu vòng 2 (schema rút gọn), không merge.
Code nhúng sẵn trong notebook; notebook tự tải BIRD dev (Input hoặc bird-bench), mô hình (Hugging Face),
và chấm bằng scripts/bird_csc.py (bám evaluation.py của tác giả)."""
import json
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
BIRD_URL = "https://bird-bench.oss-cn-beijing.aliyuncs.com/dev.zip"
NOTEBOOKS = {  # tag -> (mô hình, CSC bài báo Bảng 2, ghi chú thời gian)
    "0.6b-rl": ("cycloneboy/SLM-SQL-0.6B", 59.52,
                "Qwen3 sinh dài (thinking): vòng 1 khoảng 11 giờ, vòng 2 khoảng 5 giờ, tổng 2 version."),
    "1.3b-rl": ("cycloneboy/SLM-SQL-1.3B", 62.19,
                "deepseek-coder 1.3B (16 KV head) chậm: tổng 24–36 giờ, khoảng 3 version."),
    "1.5b-rl": ("cycloneboy/SLM-SQL-1.5B", 67.08,
                "Sinh mới toàn bộ pool; thời gian phụ thuộc GPU. Lưu Output mỗi phiên để chạy tiếp."),
}


RESCORE = {  # tag -> (mô hình, CSC bài báo, mô hình merge): chấm lại pool cũ, không sinh mẫu
    "1.5b-rl": ("cycloneboy/SLM-SQL-1.5B", 67.08, "cycloneboy/CscSQL-Merge-Qwen2.5-Coder-1.5B-Instruct"),
}
MERGE_05B = "cycloneboy/CscSQL-Merge-Qwen2.5-Coder-0.5B-Instruct"  # bài báo: 0.5B cho 0.6B / 1B / 1.3B


COLAB = ["0.6b-rl"]  # bản Google Colab: 1 GPU, kết quả ghi lên Google Drive
COLAB_TIMING = ("Ước tính với 1 GPU T4: vòng 1 khoảng 20–24 giờ, vòng 2 khoảng 10 giờ, merge khoảng 1 giờ, tức "
                "3–4 phiên Colab miễn phí (tối đa khoảng 12 giờ mỗi phiên). L4 hoặc A100 (Colab Pro) nhanh hơn nhiều.")


ENTRY = ["scripts/import_bird.py", "evaluation/vllm_collect.py", "evaluation/vllm_merge.py",
         "evaluation/schema_keep.py", "core/consistency_checks.py", "core/omnisql_prompt.py", "scripts/bird_csc.py",
         "scripts/prepare_bird_rescore.py"]


def code_files():
    """ENTRY + mọi module trong repo mà chúng import (bắc cầu) + config.yaml."""
    import ast

    def resolve(module):
        path = Path(*module.split("."))
        for cand in (path.with_suffix(".py"), path / "__init__.py"):
            if (ROOT / cand).is_file():
                return cand.as_posix()

    seen, todo = set(), list(ENTRY)
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        for node in ast.walk(ast.parse((ROOT / name).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                modules = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            else:
                continue
            for module in modules:
                parts = module.split(".")
                for i in range(1, len(parts) + 1):
                    found = resolve(".".join(parts[:i]))
                    if found:
                        todo.append(found)
    seen.discard("scripts/bird_csc.py")  # ghi riêng ở gốc
    return sorted(seen) + ["config.yaml"]


def build(tag, model, paper_csc, timing, platform="kaggle", merge_model=MERGE_05B, rescore=False):
    """rescore=True: không sinh mẫu; lấy pool 64 mẫu + vòng 2 cũ (bird-dev-vllm-64 / bird-dev-prune32) từ Input."""
    colab = platform == "colab"
    cells = []

    def md(text):
        cells.append({"cell_type": "markdown", "metadata": {}, "source": text.strip("\n").splitlines(True)})

    def code(text):
        cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                      "source": text.strip("\n").splitlines(True)})

    size = tag.split("-")[0].upper()
    if colab:
        run_note = f"""
**Tự tải tài nguyên**:
- **code**: nhúng sẵn trong notebook (không cần GitHub);
- **BIRD dev**: tải `{BIRD_URL}` một lần vào Google Drive (khoảng 1 GB) rồi giải nén ra đĩa máy Colab mỗi phiên;
- **mô hình**: tải từ Hugging Face.

**Cách chạy trên Colab**:
1. *Runtime → Change runtime type → T4 GPU* (hoặc L4/A100 nếu có Colab Pro).
2. *Runtime → Run all*, cho phép notebook truy cập Google Drive.
3. Kết quả, cache chấm và `dev.zip` nằm ở `MyDrive/slm-sql/bird-csc-{tag}/`. Khi phiên bị ngắt (hết giờ, rời máy
   quá lâu), chỉ cần mở lại notebook và *Run all*: bước nào xong thì bỏ qua, vòng sinh đang dở chạy tiếp từ chunk
   cuối đã ghi. Để tab trình duyệt mở trong lúc chạy.
4. (Tuỳ chọn) Đã có pool từ Kaggle (notebook paper hoặc `kaggle_bird_csc_{tag.split("-")[0]}`): giải nén output đó vào
   `MyDrive/slm-sql/bird-csc-{tag}/input/`, notebook dùng lại pool thay vì sinh lại, kể cả khi bản cũ chạy 2 GPU.

{timing}
"""
    elif rescore:
        run_note = f"""
**Chấm lại pool cũ, không sinh mẫu.** Cần bật **Internet** trong Settings và chọn Accelerator **GPU T4 x2**
(GPU chỉ dùng cho bước merge).

**Add Input** (một hoặc nhiều output/dataset Kaggle) chứa pool cũ của {model}:
- vòng 1, 64 mẫu: `bird-dev-vllm-64/pool.jsonl`, hoặc 2 phần `bird-dev-vllm/` (16 mẫu) + `bird-dev-vllm-extra48/` (48 mẫu,
  seed offset 100000), notebook tự nối 16 + 48 theo thứ tự như `scripts/merge_pools.py`;
- vòng 2, 32 mẫu trên schema rút gọn: `bird-dev-prune32/` (có thể lồng `bird-dev-prune32/results/bird-dev-prune32/shard*/`).
- chạy tiếp từ output đã lưu của chính notebook này: `results/bird-dev-1.5b-rl/` và
  `results/bird-dev-1.5b-rl-prune32/`; gắn output gần nhất bằng Add Input.

Thiếu pool thì notebook dừng ngay, không tự sinh lại. Code nhúng sẵn, BIRD dev và mô hình merge tự tải.
Notebook kiểm tra đúng 1534 ID, gold/question/evidence/difficulty, đúng 64/32 mẫu và đổi đường dẫn DB sang bản hiện tại.
Input phải thuộc cùng model và cùng run sinh; notebook phát hiện các pool SQL trùng ID nhưng xung đột.
Không dùng lại được `bird-dev-merge` cũ: cặp được khoá theo SQL chứ không theo kết quả, nên phải merge lại 8 mẫu cho mỗi cặp.
"""
    else:
        run_note = f"""
**Tự tải tài nguyên** (cần bật **Internet** trong Settings):
- **code**: nhúng sẵn trong notebook (không cần GitHub hay Input);
- **BIRD dev**: lấy từ Input nếu có (`dev.json`, `dev_tables.json`, `dev_databases/`), không thì tải
  `{BIRD_URL}`;
- **mô hình**: tải từ Hugging Face.

**Nên Add Input** output của notebook `notebooks/paper/bird-dev_SLM-SQL-{size}_64mau_2vong` (run
`bird-dev-{tag}`, `bird-dev-{tag}-prune32`). Pool của nó dùng lại được ngay, khỏi sinh lại.

Accelerator: **GPU T4 x2**. Sinh từ đầu: {timing} Sau `STOP_AFTER_HOURS`, notebook tự dừng rồi nén kết quả.
Khi đó Save Version, Add Input output vừa lưu và Run All lại: mọi bước (sinh mẫu, merge, cache chấm) chạy tiếp
từ chỗ dừng.
"""
    if tag == "1.5b-rl" and not rescore:
        run_note += """
**Chạy mới khi đã mất pool cũ:** lần đầu không cần Add Input. Notebook tự tải model và BIRD dev,
sinh 64 mẫu vòng 1, tạo schema rút gọn từ 32 mẫu đầu, sinh 32 mẫu vòng 2 và merge CSC.
Ở các phiên sau, chỉ Add Input output của chính lần chạy mới này. Không gắn cache/pool của run lịch sử.
Lưu cả file ZIP và Output mỗi version; bảng chính lấy w=1, w=2 chỉ là phân tích bổ sung.
"""
    md(("# Chấm lại 1.5B cũ bằng bộ chấm chung\n\n" if rescore else "") + f"""
# BIRD dev, {model}: SC + CSC của bài báo so với vote CAV-3 + sinh 2 vòng (cùng 64 mẫu)

Bài báo (Bảng 2, BIRD dev, 64 mẫu + CSC): **{paper_csc:.2f}**.

Hai phương pháp được so trên cùng một bộ mẫu:
- **A. Bài báo**: vòng 1 sinh 64 mẫu với schema đầy đủ, bầu phiếu theo kết quả thực thi (SC). Hai cụm
  nhiều phiếu nhất đưa cho mô hình merge `{merge_model}`, mô hình này sinh 8 mẫu,
  rồi bầu phiếu trên 8 mẫu đó (CSC).
- **B. Của tôi**: lấy 32 mẫu đầu của vòng 1. `schema_keep` giữ các cột mà các SQL chạy được trong 32 mẫu đầu dùng
  (không nhìn gold). Vòng 2 sinh 32 mẫu trên schema rút gọn. Cuối cùng bầu phiếu CAV-3 trên 64 mẫu
  (chỉ giữ các ứng viên ít cờ degenerate / ungrounded / bad_join nhất). B không merge.

Cả hai đều dùng nhiệt độ 0.8, tối đa 1024 token, prompt OmniSQL + think của tác giả, fp16, mỗi GPU một shard.

**Cách chấm** (`bird_csc.py`), bám `evaluation.py` mà tác giả công bố cho BIRD:
- `set(dòng dự đoán) == set(dòng gold)`; rỗng == rỗng là đúng;
- lỗi hoặc quá 30 s là sai;
- chia theo simple / moderate / challenging.

Có hai cách tính cho phương pháp A:
- **"mã tác giả"**: giữ nguyên `major_voting2`. Top-2 hoà phiếu thì bỏ merge; 8 mẫu merge đều lỗi thì
  câu đó sai; chỉ merge khi cả hai SQL dài từ 10 ký tự và bắt đầu bằng SELECT. Đây là con số so với bài báo.
- **"công bằng"** (A'): sửa hai chỗ đầu.
- **"kiểu 1.5B"** (A''): đúng luật `merge_study` đã dùng cho 1.5B. Mẫu merge đều lỗi thì giữ SC; SC nằm
  trong các cụm nhiều phiếu nhất của 8 mẫu thì giữ SC; còn lại lấy cụm nhiều phiếu nhất.

Phương pháp B có hai dòng:
- **B** với w=1;
- **B2** với w=2, tức phiếu vòng 2 nhân 2. Giá trị w=2 đã chọn từ 1.5B và giữ cố định, không chỉnh lại trên model này.

Mọi số đều báo trên cả 1534 câu và trên **1334 câu giữ lại**. 1334 câu này là dev trừ `bird_dev200.json`
(200 câu, seed 42), tức tập dùng để chọn w và gate cho 1.5B. Mỗi cặp so sánh có kiểm định McNemar.
Bài báo lấy trung bình 3 lần chạy, còn ở đây chỉ chạy 1 lần, nên chênh dưới khoảng 1 điểm có thể chỉ là nhiễu do seed.
{run_note}""")
    code("!nvidia-smi")

    if colab:
        where = f'''
from google.colab import drive
drive.mount("/content/drive")
WORKDIR = "/content/drive/MyDrive/slm-sql/bird-csc-{tag}"  # kết quả + cache + dev.zip, còn lại khi phiên bị ngắt
INPUT = f"{{WORKDIR}}/input"  # (tuỳ chọn) giải nén output Kaggle cũ vào đây để dùng lại pool
os.makedirs(INPUT, exist_ok=True)
'''
    else:
        where = '''
WORKDIR = "/kaggle/working"  # Output của version
INPUT = "/kaggle/input"      # output version trước / notebook paper (Add Input)
'''
    md("## 1. Cài vLLM trong venv Python 3.12" + (" và gắn Google Drive" if colab else ""))
    code('''
import glob, os, shutil, subprocess, sys, json, time
START = time.time()
''' + where.strip("\n") + '''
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

    md("""
## 2. Ghi code vào /tmp/adaptive-slm-sql

Code được nhúng sẵn trong ô dưới, chụp từ máy lúc chạy `scripts/build_bird_paper_csc_nb.py`. Vì vậy notebook
không cần `git clone` và không cần dataset code trong Input. Sửa code thì chạy lại builder để sinh notebook mới.
""")
    files = {name: (ROOT / name).read_text(encoding="utf-8") for name in code_files()}
    files["bird_csc.py"] = (HERE / "bird_csc.py").read_text(encoding="utf-8")  # ở gốc để import được core/
    code(f'''
CODE = json.loads({json.dumps(json.dumps(files, ensure_ascii=False), ensure_ascii=False)})
work = "/tmp/adaptive-slm-sql"  # ngoài /kaggle/working để Output chỉ có kết quả
for name, text in CODE.items():
    path = os.path.join(work, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
os.chdir(work)
print(len(CODE), "file code ->", os.getcwd())
''')

    md(f"""
## 3. Tải BIRD dev

Đặt ở `data/external/bird/dev_20240627/` (đúng đường dẫn `db` trong pool của notebook paper), rồi dựng
`data/benchmarks/bird_dev.json` bằng `scripts/import_bird.py`. Thứ tự tìm: bản kèm code → `{"MyDrive/…/input" if colab else "/kaggle/input"}` →
tải `{BIRD_URL}` (khoảng 1 GB; trong zip có `dev_databases.zip` lồng bên trong){"; file zip giữ trên Drive cho các phiên sau" if colab else ""}.
""")
    code(f'''
BIRD = "data/external/bird/dev_20240627"
DATASET = "data/benchmarks/bird_dev.json"
TUNE = "data/benchmarks/bird_dev200.json"  # 200 câu (seed 42) như lúc chọn w=2 / gate cho 1.5B; báo cáo thêm 1334 câu còn lại
BIRD_URL = "{BIRD_URL}"
BIRD_ZIP = {'f"{WORKDIR}/bird_dev.zip"' if colab else '"/tmp/bird_dev.zip"'}


def db_root(path):
    """Thư mục chứa <db>/<db>.sqlite (BIRD dev có california_schools), hoặc None."""
    hits = glob.glob(f"{{path}}/**/california_schools/california_schools.sqlite", recursive=True)
    return os.path.dirname(os.path.dirname(hits[0])) if hits else None


def unzip(archive, target):
    sh(f"unzip -q -o '{{archive}}' -d '{{target}}'")


def install_bird(src):
    """src có dev.json + dev_tables.json + (dev_databases/ hoặc dev_databases.zip) -> BIRD."""
    os.makedirs(BIRD, exist_ok=True)
    for name in ("dev.json", "dev_tables.json", "dev.sql"):
        if os.path.exists(f"{{src}}/{{name}}"):
            shutil.copy(f"{{src}}/{{name}}", BIRD)
    root = db_root(src)
    if root is None and os.path.exists(f"{{src}}/dev_databases.zip"):
        unzip(f"{{src}}/dev_databases.zip", "/tmp/bird-db")
        root = db_root("/tmp/bird-db")
    assert root, f"Không thấy dev_databases trong {{src}}"
    if os.path.exists(f"{{BIRD}}/dev_databases"):
        shutil.rmtree(f"{{BIRD}}/dev_databases")
    (shutil.move if root.startswith("/tmp/") else shutil.copytree)(root, f"{{BIRD}}/dev_databases")


if db_root(BIRD) is None or not os.path.exists(f"{{BIRD}}/dev_tables.json"):
    roots = [os.path.dirname(p) for p in glob.glob(f"{{INPUT}}/**/dev_tables.json", recursive=True)
             if os.path.exists(os.path.join(os.path.dirname(p), "dev.json"))
             and (db_root(os.path.dirname(p)) or os.path.exists(os.path.join(os.path.dirname(p), "dev_databases.zip")))]
    if roots:
        print("BIRD dev từ Input:", roots[0])
        install_bird(roots[0])
    else:
        print("Tải", BIRD_URL)
        if not os.path.exists(f"{{BIRD_ZIP}}.done"):
            sh(f"curl -L --fail --retry 5 --retry-delay 10 -C - -o '{{BIRD_ZIP}}' '{{BIRD_URL}}'")
            open(f"{{BIRD_ZIP}}.done", "w").close()
        unzip(BIRD_ZIP, "/tmp/bird-zip")
        top = [os.path.dirname(p) for p in glob.glob("/tmp/bird-zip/**/dev_tables.json", recursive=True)
               if "__MACOSX" not in p]
        assert top, "dev.zip không có dev_tables.json"
        install_bird(top[0])
        if BIRD_ZIP.startswith("/tmp/"):
            os.remove(BIRD_ZIP); os.remove(f"{{BIRD_ZIP}}.done")
assert db_root(BIRD) == os.path.abspath(f"{{BIRD}}/dev_databases") or db_root(BIRD) == f"{{BIRD}}/dev_databases"
print(len(os.listdir(f"{{BIRD}}/dev_databases")), "database")
if not os.path.exists(DATASET):
    print(sh(f"{{PY}} scripts/import_bird.py --questions {{BIRD}}/dev.json --database-root {{BIRD}}/dev_databases "
             f"--tables {{BIRD}}/dev_tables.json --output {{DATASET}}"))
if not os.path.exists(TUNE):
    print(sh(f"{{PY}} scripts/import_bird.py --questions {{BIRD}}/dev.json --database-root {{BIRD}}/dev_databases "
             f"--tables {{BIRD}}/dev_tables.json --sample 200 --output {{TUNE}}"))
print(DATASET, len(json.load(open(DATASET))), "câu;", TUNE, len(json.load(open(TUNE))), "câu")
''')

    md(f"""
## 4. Cấu hình

Tên run `bird-dev-{tag}` và `bird-dev-{tag}-prune32` trùng với notebook paper, nên pool của nó dùng lại được ngay.
""")
    code(f'''
TAG = "{tag}"
MODEL = "{model}"
PAPER_CSC = {paper_csc}           # bài báo Bảng 2, BIRD dev, 64 mẫu + CSC
{"STOP_AFTER_HOURS = 100         # Colab tự ngắt phiên; kết quả đã nằm trên Drive nên không cần dừng sớm" if colab else
   "STOP_AFTER_HOURS = 11.3        # dừng trước giới hạn 12 giờ để kịp nén kết quả"}
GPUS = len(sh("nvidia-smi -L").strip().splitlines())  # mỗi GPU một tiến trình, chia câu theo --shard i/n
POOL = 64                      # vòng 1, schema đầy đủ (bài báo: 64)
ROUND1, ROUND2 = 32, 32        # phương pháp B: 32 mẫu đầu vòng 1 + 32 mẫu vòng 2 (cùng ngân sách 64)
TEMPERATURE = 0.8
ROUND2_SEED_OFFSET = 300000    # vòng 2 rút mẫu khác vòng 1 (ROUND2_SEED của notebook paper)
MERGE_MODEL = "{merge_model}"
MERGE_SAMPLES = 8
MERGE_VARIANTS = "base,cav3+2r w=1"  # biến thể cần merge ('all' = mọi biến thể, merge lâu hơn)
TIMEOUT = 30                   # giây mỗi SQL, như meta_time_out của evaluation.py
LIMIT = None                   # ví dụ 50 để chạy thử nhanh
OUTPUT = f"{{WORKDIR}}/results"
CACHE = f"{{WORKDIR}}/exec-cache"  # cache kết quả SQL: giữ qua các {"phiên" if colab else "version"}, không nén vào zip
RUN = f"bird-dev-{{TAG}}"
RESCORE = {rescore}  # True: dùng pool cũ trong Input, không sinh mẫu
NOT_DONE = "{"CHƯA XONG: mở lại notebook và Run all để chạy tiếp (kết quả đã nằm trên Drive)." if colab else
             "CHƯA XONG: Save Version, Add Input output của version này rồi Run All lại để chạy tiếp."}"
os.makedirs(OUTPUT, exist_ok=True)
os.makedirs(CACHE, exist_ok=True)
for old in glob.glob(f"{{INPUT}}/**/exec-cache/{{TAG}}.pkl", recursive=True)[:1]:
    if not os.path.exists(f"{{CACHE}}/{{TAG}}.pkl"):
        shutil.copy(old, f"{{CACHE}}/{{TAG}}.pkl"); print("Cache chấm từ", old)
N_QUESTIONS = len(json.load(open(DATASET))[:LIMIT])
assert LIMIT is not None or N_QUESTIONS == 1534, f"BIRD dev phải có 1534 câu, nhận {{N_QUESTIONS}}"
from hashlib import sha256
manifest = {{
    "model": MODEL, "merge_model": MERGE_MODEL, "rescore_only": RESCORE,
    "questions": N_QUESTIONS, "samples": POOL, "round1": ROUND1, "round2": ROUND2,
    "temperature": TEMPERATURE, "top_p": 1.0, "max_new_tokens": 1024,
    "base_seed": 42, "round1_seed_offset": 0, "round2_seed_offset": ROUND2_SEED_OFFSET,
    "generation_seed_formula": "base_seed + offset + dataset_index",
    "merge_seed_formula": "base_seed + pair_index", "dtype": "half", "retrieval": "paper",
    "max_model_len": 8192, "max_input_tokens": 7000, "chunk": 32,
    "merge_samples": MERGE_SAMPLES, "merge_variants": MERGE_VARIANTS, "timeout": TIMEOUT,
    "dataset_sha256": sha256(open(DATASET, "rb").read()).hexdigest(),
    "code_sha256": {{name: sha256(text.encode()).hexdigest() for name, text in CODE.items()}},
    "python": sh(f"{{PY}} --version").strip(),
}}
with open(f"{{OUTPUT}}/run_manifest_{{TAG}}.json", "w", encoding="utf-8") as handle:
    json.dump(manifest, handle, ensure_ascii=False, indent=2)
print(N_QUESTIONS, "câu;", GPUS, "GPU;", MODEL)
''')

    if rescore:
        md("""
## 4b. Lấy pool cũ từ Input

Pool được chép vào `results/bird-dev-{tag}/` và `results/bird-dev-{tag}-prune32/`, nên các bước sau thấy đủ và bỏ qua phần sinh.
""".replace("{tag}", tag))
        code('''
from scripts.prepare_bird_rescore import prepare

prepare(INPUT, OUTPUT, RUN, DATASET, samples=POOL, round1=ROUND1, round2=ROUND2, limit=LIMIT)
''')

    md("## 5. Hàm chạy vLLM trên các GPU (chạy tiếp được sau khi hết giờ)")
    code('''
def lines_in(path):
    return sum(1 for line in open(path, encoding="utf-8", errors="replace") if line.strip())


def valid(line):
    try:
        json.loads(line); return True
    except json.JSONDecodeError:
        return False  # dòng cuối bị cắt khi phiên dừng giữa chừng


def repair(path):
    """Bỏ các dòng JSON hỏng (bị cắt khi phiên dừng) để vllm_collect / vllm_merge đọc lại được."""
    lines = [line for line in open(path, encoding="utf-8", errors="replace") if line.strip()]
    good = [line.rstrip("\\n") + "\\n" for line in lines if valid(line)]
    if len(good) < len(lines):
        with open(path, "w", encoding="utf-8") as handle:
            handle.writelines(good)
        print(f"{path}: bỏ {len(lines) - len(good)} dòng hỏng")


def restore(run, name="pool.jsonl"):
    """Chép kết quả dở từ INPUT (phiên trước / notebook paper). Mỗi shard cũ lấy bản nhiều dòng nhất, rồi gộp
    mọi shard cũ vào từng shard mới: số GPU đổi giữa hai lần chạy vẫn chạy tiếp được (bỏ qua id đã có)."""
    olds = {}
    for path in glob.glob(f"{INPUT}/**/results/{run}/shard*/{name}", recursive=True):
        shard = os.path.basename(os.path.dirname(path))
        if shard not in olds or lines_in(path) > lines_in(olds[shard]):
            olds[shard] = path
    for shard in range(GPUS) if olds else ():
        out = f"{OUTPUT}/{run}/shard{shard}"
        if os.path.exists(f"{out}/{name}"):
            continue
        os.makedirs(out, exist_ok=True)
        with open(f"{out}/{name}", "w", encoding="utf-8") as handle:
            for path in sorted(olds.values()):
                handle.writelines(line.rstrip("\\n") + "\\n" for line in open(path, encoding="utf-8", errors="replace")
                                  if line.strip() and valid(line))
        print("Chạy tiếp từ", ", ".join(sorted(olds.values())), "->", out)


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
    for path in glob.glob(f"{root}/shard*/{name}"):
        repair(path)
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


def collect(run, pool, seed_offset=0, keep=None):
    def make_cmd(shard, out):
        cmd = [PY, "-u", "-m", "evaluation.vllm_collect", "--dataset", DATASET, "--output", out,
               "--pool", str(pool), "--chunk", "32", "--dtype", "half", "--seed-offset", str(seed_offset),
               "--shard", f"{shard}/{GPUS}", "--temperature", str(TEMPERATURE), "--retrieval", "paper", "--model", MODEL]
        if keep: cmd += ["--keep-schema", keep]
        if LIMIT: cmd += ["--limit", str(LIMIT)]
        return cmd
    return launch(run, make_cmd, total=N_QUESTIONS)


def merge(run, pairs):
    total = lines_in(pairs)
    def make_cmd(shard, out):
        return [PY, "-u", "-m", "evaluation.vllm_merge", "run", "--dataset", DATASET, "--pairs", pairs,
                "--output", out, "--model", MERGE_MODEL, "--samples", str(MERGE_SAMPLES), "--dtype", "half",
                "--shard", f"{shard}/{GPUS}"]
    return launch(run, make_cmd, name="merge.jsonl", key="key", total=total)


def make_keep(run, r1):
    """Schema từ các SQL chạy được trong 32 mẫu đầu vòng 1 (không dùng gold)."""
    keep = f"{OUTPUT}/{run}-prune{ROUND1}/keep.json"
    if not os.path.exists(keep):
        old = glob.glob(f"{INPUT}/**/results/{run}-prune{ROUND1}/keep.json", recursive=True)
        os.makedirs(os.path.dirname(keep), exist_ok=True)
        if old:
            shutil.copy(old[0], keep)
        else:
            print(sh(f"{PY} -m evaluation.schema_keep {r1} {DATASET} --samples {ROUND1} --mode columns --output {keep}")[-500:])
    return keep


def score(r1, r2, extra):
    study = f"{OUTPUT}/study-{TAG}"
    return sh(f"{PY} bird_csc.py --r1 {r1} --r2 {r2} --samples {POOL} --round1 {ROUND1} --round2 {ROUND2} "
              f"--model {TAG} --output {study} --cache {CACHE}/{TAG}.pkl --timeout {TIMEOUT} "
              f"--expected-questions {N_QUESTIONS} --merge-samples {MERGE_SAMPLES} "
              f"--merge-variants '{MERGE_VARIANTS}' --tune {TUNE} {extra}")
''')

    md("""
## 6. Sinh mẫu, merge CSC và chấm

Các bước:
1. Vòng 1 (64 mẫu).
2. `keep.json`.
3. Vòng 2 (32 mẫu, schema rút gọn).
4. Chạy mọi SQL (song song trên CPU, có cache) và lập các cặp top-2.
5. Merge 8 mẫu cho mỗi cặp.
6. Chấm.

Bước nào đã có đủ trong kết quả (hoặc trong INPUT) thì bỏ qua.
""")
    code('''
def pipeline():
    if RESCORE:
        # Pool đã được kiểm tra và chuẩn hoá; tuyệt đối không gọi bước sinh mẫu.
        r1 = f"{OUTPUT}/{RUN}/shard0/pool.jsonl"
        r2 = f"{OUTPUT}/{RUN}-prune{ROUND1}/shard0/pool.jsonl"
    else:
        r1 = collect(RUN, POOL)
        if r1 is None: return False
        keep = make_keep(RUN, r1)
        r2 = collect(f"{RUN}-prune{ROUND1}", ROUND2, seed_offset=ROUND2_SEED_OFFSET, keep=keep)
    if r2 is None or out_of_time(): return False
    pairs = f"{OUTPUT}/study-{TAG}/pairs.jsonl"
    print(score(r1, r2, f"--pairs-out {pairs}")[-1500:])
    merge_path = merge(f"{RUN}-merge", pairs)
    if merge_path is None or out_of_time(): return False
    print(score(r1, r2, f"--merge {merge_path} --require-complete-merge"))
    return True


done = pipeline()
print(f"Tổng {(time.time() - START) / 3600:.1f} giờ")
if not done:
    print(NOT_DONE)
''')

    md("## 7. Bảng tổng hợp")
    code('''
from IPython.display import Markdown, display
path = f"{OUTPUT}/study-{TAG}/results.json"
if os.path.exists(path) and done:
    s = json.load(open(path))
    h = s["head"]
    def cells(d): return " | ".join(f"{d[x]:.2f}" if x in d else "" for x in ("simple", "moderate", "challenging", "all", "held_out"))
    lines = [f"**BIRD dev, {MODEL}, 64 mẫu** ({s['questions']} câu: " +
             ", ".join(f"{k} {v}" for k, v in s["levels"].items()) + ")", "",
             "| Phương pháp | simple | moderate | challenging | Tổng | Giữ lại |", "|---|---|---|---|---|---|",
             f"| *Bài báo: SC + CSC (Bảng 2)* | | | | *{PAPER_CSC:.2f}* | |",
             f"| A0. SC 64 mẫu | {cells(h['A_sc']['levels'])} |",
             f"| **A. SC + CSC merge (mã tác giả)** | {cells(h['A']['levels'])} |",
             f"| A'. SC + CSC merge (sửa hoà / merge lỗi) | {cells(h['A_fair']['levels'])} |",
             f"| A''. SC + CSC merge (luật merge_study như 1.5B) | {cells(h['A_old']['levels'])} |",
             f"| **B. Vote CAV-3 + sinh 2 vòng 32+32 (w=1)** | {cells(h['B']['levels'])} |",
             f"| B2. Như B, phiếu vòng 2 x2 (w=2 cố định từ 1.5B) | {cells(h['B_w2']['levels'])} |", "",
             f"B so với A: thua {h['B_vs_A'][0]}, thắng {h['B_vs_A'][1]} câu (McNemar p = {h['B_vs_A'][2]:.3f}). "
             f"B so với A'': thua {h['B_vs_A_old'][0]}, thắng {h['B_vs_A_old'][1]} (p = {h['B_vs_A_old'][2]:.3f}). "
             f"B2 so với A: thua {h['B_w2_vs_A'][0]}, thắng {h['B_w2_vs_A'][1]} (p = {h['B_w2_vs_A'][2]:.3f}). "
             + (f"Trên {h['held_out']} câu giữ lại: B so với A thua {h['B_vs_A_held_out'][0]}, thắng {h['B_vs_A_held_out'][1]} "
                f"(p = {h['B_vs_A_held_out'][2]:.3f}). " if h.get("held_out") else "") +
             f"Oracle 64 mẫu vòng 1: {s['oracle']:.2f}%; oracle 32+32: {s['oracle_two_rounds']:.2f}%. "
             f"Gold rỗng {s['empty_gold']}, gold lỗi {s['bad_gold']}; {s['pairs']} cặp merge (thiếu {s['missing_pairs']})."]
    report = "\\n".join(lines)
    open(f"{OUTPUT}/bird_csc_summary_{TAG}.md", "w").write(report + "\\n\\n" + open(path.replace(".json", ".md")).read())
    display(Markdown(report))
    display(Markdown(open(path.replace(".json", ".md")).read()))
else:
    print("Chưa có kết quả hoàn tất; kết quả tạm chưa đủ merge không được dùng làm điểm CSC. Chạy tiếp ở lần sau.")
''')

    md("## 8. Nén kết quả để tải về")
    code(f'''
ZIP = "bird-csc-{tag}-results"
shutil.make_archive(f"{{WORKDIR}}/{{ZIP}}", "zip", WORKDIR, "results")
print(os.path.getsize(f"{{WORKDIR}}/{{ZIP}}.zip") // 2**20, "MB")
''')
    if colab:
        md("""## 9. Tải file nén về máy

File zip cũng nằm sẵn trong Google Drive (`MyDrive/slm-sql/bird-csc-...`), nên không tải cũng không mất.""")
        code('''
from google.colab import files
files.download(f"{WORKDIR}/{ZIP}.zip")
''')
    else:
        md("""## 9. Tải file nén về máy

Bấm vào link bên dưới để tải. Link chỉ bấm được khi notebook đang mở ở chế độ Edit (phiên tương tác). Với bản đã
Save Version, tải file ở tab **Output** của version đó.""")
        code('''
from IPython.display import FileLink, HTML
os.chdir("/kaggle/working")  # FileLink cần đường dẫn tương đối so với thư mục làm việc của kernel
display(FileLink(f"{ZIP}.zip", result_html_prefix="Tải về: "))
display(HTML(f'<a href="{ZIP}.zip" download>{ZIP}.zip (link dự phòng)</a>'))
''')

    meta = {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python"}}
    if colab:
        meta.update(accelerator="GPU", colab={"gpuType": "T4", "provenance": []})
    nb = {"cells": cells, "metadata": meta, "nbformat": 4, "nbformat_minor": 5}
    out = ROOT / "notebooks" / f"{platform}_bird_{'rescore' if rescore else 'csc'}_{tag.split('-')[0]}.ipynb"
    out.write_text(json.dumps(nb, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(out, len(cells), "cells")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rescore-only", action="store_true", help="chỉ dựng notebook chấm lại 1.5B")
    parser.add_argument("--model-size", choices=("0.6b", "1.3b", "1.5b"),
                        help="chỉ dựng notebook cho cỡ model đã chọn")
    args = parser.parse_args()
    if not args.rescore_only:
        for tag, (model, paper_csc, timing) in NOTEBOOKS.items():
            if args.model_size and not tag.startswith(args.model_size + "-"):
                continue
            merge_model = RESCORE[tag][2] if tag in RESCORE else MERGE_05B
            build(tag, model, paper_csc, timing, merge_model=merge_model)
        for tag in COLAB:
            if not args.model_size or tag.startswith(args.model_size + "-"):
                build(tag, *NOTEBOOKS[tag][:2], COLAB_TIMING, platform="colab")
    for tag, (model, paper_csc, merge_model) in RESCORE.items():
        if not args.model_size or tag.startswith(args.model_size + "-"):
            build(tag, model, paper_csc, "", merge_model=merge_model, rescore=True)
