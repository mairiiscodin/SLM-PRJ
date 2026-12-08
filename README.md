# CAV-SFR: Bỏ phiếu có ràng buộc và sinh lại theo schema cho Text-to-SQL bằng mô hình ngôn ngữ nhỏ

**Constraint-Aware Voting and Schema-Feedback Regeneration for Small Language Model Text-to-SQL**

Repo này chứa mã nguồn, notebook Kaggle và kết quả thực nghiệm của bản thảo bài báo về **CAV-SFR**. CAV-SFR là một khung chọn và sinh câu SQL **không cần huấn luyện thêm**, dùng cho các mô hình Text-to-SQL cỡ nhỏ (0.6B–1.5B tham số) của họ SLM-SQL.

| BIRD dev, EX (%) | SLM-SQL-0.6B | SLM-SQL-1.3B | SLM-SQL-1.5B |
|---|---:|---:|---:|
| SLM-SQL + bỏ phiếu đa số (SC) | 53.85 | 56.71 | 62.26 |
| SLM-SQL + SC + CSC (tái lập trên cùng bộ mẫu) | 58.41 | 61.28 | 66.69 |
| **SLM-SQL + CAV-SFR (của chúng tôi)** | **62.39** | **64.67** | **67.67** |
| Mức tăng so với SC | +8.54 | +7.96 | +5.41 |
| Mức tăng so với SC + CSC | +3.98 | +3.39 | +0.98 |

---

## Mục lục

1. [Bài toán và động lực](#1-bài-toán-và-động-lực)
2. [Phương pháp](#2-phương-pháp)
3. [Kết quả](#3-kết-quả)
4. [Thiết lập thực nghiệm](#4-thiết-lập-thực-nghiệm)
5. [Cấu trúc repo](#5-cấu-trúc-repo)
6. [Ứng dụng demo](#6-ứng-dụng-demo)
7. [Nguồn và giấy phép](#7-nguồn-và-giấy-phép)
8. [Hướng dẫn đánh giá lại](#8-hướng-dẫn-đánh-giá-lại)

---

## 1. Bài toán và động lực

Các mô hình ngôn ngữ nhỏ (SLM) giúp triển khai Text-to-SQL với chi phí thấp. Bù lại, chúng thường phải sinh nhiều câu SQL ứng viên rồi chọn một câu bằng **bỏ phiếu đa số theo kết quả thực thi** (self-consistency, SC). Cả hai bước này đều có điểm yếu:

- **Chọn sai dù trong pool đã có đáp án đúng.** Với 64 mẫu mỗi câu hỏi, pool chứa ít nhất một SQL đúng ở hơn **83%** câu hỏi BIRD dev. Thế nhưng bỏ phiếu đa số với SLM-SQL-1.5B chỉ đạt **62.3%** EX. Lý do là mô hình nhỏ hay lặp lại cùng một lỗi, nên đáp án sai lại chiếm đa số phiếu.
- **Sinh trên schema nhiễu.** Mọi ứng viên đều được sinh từ schema đầy đủ. Schema BIRD có rất nhiều bảng và cột không liên quan đến câu hỏi, khiến mô hình dễ chọn nhầm cột hoặc nhầm bảng.

Pipeline CSC-SQL của tác giả SLM-SQL xử lý bước chọn bằng một **mô hình merge đã huấn luyện riêng**. CAV-SFR xử lý cả hai bước mà **không cần huấn luyện mô hình nào**: chỉ dùng chính database, thêm vài mili-giây kiểm tra cho mỗi ứng viên.

**Đóng góp**

1. **CAV (Constraint-Aware Voting):** ba kiểm tra dựa trên database. Chúng đánh dấu những ứng viên có dấu hiệu sai rõ ràng, và chỉ các ứng viên ít bị đánh dấu nhất được tham gia bỏ phiếu.
2. **SFR (Schema-Feedback Regeneration):** rút gọn schema theo các bảng và cột mà ứng viên vòng 1 đã dùng, rồi dành một nửa ngân sách mẫu để sinh lại trên schema rút gọn. Cách này cho ứng viên chính xác hơn mà không tăng tổng số mẫu.
3. **CAV-SFR:** kết hợp hai phương pháp trên. Trên BIRD dev, CAV-SFR vượt pipeline CSC (có mô hình merge) **3.4–4.0 điểm** với hai mô hình nhỏ hơn. Với mô hình 1.5B, hai pipeline ngang nhau: CAV-SFR cao hơn 0.98 điểm, nhưng chênh lệch chưa có ý nghĩa thống kê (McNemar p = 0.105).

## 2. Phương pháp

```mermaid
flowchart LR
    Q["Câu hỏi q, evidence e,<br/>schema đầy đủ S"] --> R1["Vòng 1<br/>N1 mẫu trên S"]
    R1 --> P["Rút gọn schema<br/>S' = bảng, cột đã dùng + khoá"]
    P --> R2["Vòng 2<br/>N2 mẫu trên S'<br/>(seed khác)"]
    R1 --> X["Thực thi + 3 kiểm tra CAV"]
    R2 --> X
    X --> V["Bỏ phiếu theo kết quả thực thi<br/>chỉ ứng viên ít cờ nhất,<br/>phiếu vòng 2 nhân trọng số w"]
    V --> A["SQL cuối cùng"]
```

### 2.1 CAV: bỏ phiếu có ràng buộc

Mọi ứng viên đều được thực thi trên database; ứng viên lỗi bị loại. Mỗi ứng viên chạy được sẽ qua ba kiểm tra (mã nguồn: [core/consistency_checks.py](core/consistency_checks.py), `CHECKS = ("degenerate", "ungrounded", "bad_join")`):

| Cờ | Ứng viên bị đánh dấu khi |
|---|---|
| **Kết quả suy biến** (`degenerate`) | Kết quả rỗng, hoặc mọi ô đều là NULL. |
| **Literal không có trong cột** (`ungrounded`) | So sánh một chuỗi với một cột qua `=` hoặc `IN`, trong khi giá trị đó không có trong cột. Mỗi cặp (cột, giá trị) được kiểm tra bằng một truy vấn `SELECT 1 FROM t WHERE c = ? LIMIT 1`. Phép so khớp phân biệt hoa thường như SQLite, và alias được giải bằng SQL parser. `LIKE` và các so sánh khoảng không bị kiểm tra. |
| **JOIN khoá không khai báo** (`bad_join`) | `JOIN ... ON` nối hai cột khoá (khoá chính hoặc khoá ngoại), trong khi database không khai báo quan hệ khoá ngoại nào giữa chúng (đọc qua `PRAGMA`). |

Sau đó, **chỉ các ứng viên có số cờ ít nhất** được bỏ phiếu. Các ứng viên này được gom thành cụm theo kết quả thực thi, và cụm có nhiều phiếu nhất là đáp án. Nhờ vậy, một lỗi lặp lại nhiều lần (ví dụ cùng trả về rỗng) không còn thắng phiếu được nữa.

### 2.2 SFR: sinh lại theo phản hồi schema

1. **Vòng 1:** sinh N1 mẫu trên schema đầy đủ S.
2. **Rút gọn schema:** S' gồm mọi bảng và cột được dùng bởi ít nhất một SQL chạy được của vòng 1, cộng với khoá chính và khoá ngoại của các bảng được giữ, để các phép JOIN cần thiết vẫn viết được. S' là phép hợp trên nhiều mẫu, nên một bảng dù chỉ số ít ứng viên dùng đến vẫn được giữ. Nếu không có SQL nào của vòng 1 chạy được, S' quay về S. Mã nguồn: [evaluation/schema_keep.py](evaluation/schema_keep.py).
3. **Vòng 2:** sinh N2 mẫu với cùng mẫu prompt, nhưng thay S bằng S', bỏ giá trị ví dụ, và dùng seed khác vòng 1 (lệch 300000).
4. **Bỏ phiếu chung** trên N1 + N2 ứng viên. Phiếu của vòng 2 có trọng số w, mặc định w = 1. Biến thể "w by CV" chọn w trong {0.5, 0.75, 1, 1.5, 2} bằng 5-fold cross-validation, lặp lại 200 lần.

Trên BIRD dev, S' giữ trung bình **21%** số cột và rút prompt còn khoảng **34%** độ dài ban đầu. Với SLM-SQL-1.5B, độ chính xác của từng mẫu tăng từ **51.3%** (schema đầy đủ) lên **54.1%** (schema rút gọn).

### 2.3 CAV-SFR

CAV-SFR sinh ứng viên theo SFR (BIRD: 32 + 32 mẫu, Spider: 8 + 8 mẫu) rồi chọn bằng CAV. Tổng số mẫu **bằng đúng** cấu hình gốc của bài báo SLM-SQL (64 trên BIRD, 16 trên Spider), nên so sánh là công bằng về ngân sách sinh.

## 3. Kết quả

### 3.1 Kết quả chính trên BIRD dev

![Bảng 1: EX trên BIRD dev, 64 mẫu mỗi câu](docs/images/bird_main.png)

- Bỏ phiếu thường (SC) đạt 53.85 / 56.71 / 62.26. **CAV-SFR nâng lên 62.39 / 64.67 / 67.67** (tăng 8.54 / 7.96 / 5.41 điểm).
- Đứng riêng, mỗi thành phần đều có ích: **CAV** đạt 60.76 / 63.30 / 67.34, **SFR** đạt 55.15 / 58.60 / 62.78. Kết hợp cả hai cho kết quả tốt nhất ở cả ba cỡ mô hình (phân tích chi tiết ở [mục 3.2](#32-ablation-study-bird-dev)).
- So với pipeline **SC + CSC** của tác giả, CAV-SFR cao hơn cả bản tái lập trên cùng bộ mẫu (58.41 / 61.28 / 66.69) lẫn số liệu được công bố (59.52 / 62.19 / 67.08), dù **không dùng mô hình merge**.

### 3.2 Ablation study (BIRD dev)

![Bảng 6: Ablation study trên BIRD dev](docs/images/bird_ablation.png)

Bảng này tách riêng đóng góp của từng phương pháp:
- **Khối trên** dùng 64 mẫu trên schema đầy đủ và thêm CAV vào bỏ phiếu đa số.
- **Khối giữa** thay 32 mẫu sau bằng 32 mẫu sinh trên schema rút gọn (SFR), rồi thêm CAV để thành CAV-SFR. Hai hàng cuối của khối là hai cách chọn trọng số w khác.
- **Oracle** là tỉ lệ câu hỏi có ít nhất một ứng viên đúng trong pool.

Hàng in đậm là cấu hình mặc định của CAV-SFR, không phải kết quả tốt nhất của mỗi cột. Dấu "–" đánh dấu biến thể chưa chạy mô hình merge CSC.

- **Hai phương pháp bổ trợ nhau.** Mỗi phương pháp đều tăng EX khi đứng riêng, và vẫn tăng khi đã có phương pháp kia. Trên nền SFR, CAV thêm 7.24 / 6.06 / 4.89 điểm. Trên nền CAV, SFR thêm 1.63 / 1.37 / 0.33 điểm.
- **Trọng số w gần như không ảnh hưởng.**
  - Với w = 2, CAV-SFR thay đổi nhiều nhất 0.19 điểm.
  - Chọn w bằng cross-validation cho trung bình 62.43 / 64.49 / 67.45.
  - Không cách nào tốt hơn w = 1 một cách ổn định, nên CAV-SFR giữ w = 1 và không cần tinh chỉnh.
- **Mô hình merge CSC gần như không còn tác dụng sau CAV-SFR.**
  - Đặt sau bỏ phiếu đa số, merge thêm 4.43–4.56 điểm.
  - Đặt sau CAV-SFR, merge chỉ thay đổi +0.46 / +0.07 / −0.07 điểm. Không thay đổi nào có ý nghĩa thống kê (p = 0.065 / 1.0 / 1.0).
  - Như vậy CAV-SFR đạt được mức cải thiện mà bước merge mang lại, mà không cần mô hình thứ hai.
- **Bước chọn ứng viên vẫn là nút thắt.** SFR nâng oracle của pool ở cả ba mô hình (77.64 → 79.01, 80.51 → 81.36, 83.25 → 83.31). Dù vậy, biến thể tốt nhất không dùng merge vẫn thấp hơn oracle 15.6–16.7 điểm.

### 3.3 Kết quả theo độ khó (BIRD dev)

![Bảng 4: EX theo độ khó, CSC so với CAV-SFR](docs/images/bird_by_difficulty.png)

- CAV-SFR thắng CSC ở **cả 9 ô** (3 mức độ khó × 3 cỡ mô hình).
- Mức tăng lớn nhất nằm ở câu **challenging** của các mô hình nhỏ: +8.28 điểm với 0.6B (38.62 → 46.90) và +7.59 điểm với 1.3B (40.00 → 47.59).

### 3.4 So sánh với các mô hình đã công bố (BIRD dev)

![Bảng 2: So sánh với các mô hình Text-to-SQL đã công bố](docs/images/bird_vs_published.png)

- Trong nhóm mô hình từ 1.5B tham số trở xuống, CAV-SFR đạt kết quả tốt nhất ở cả ba cỡ.
- SLM-SQL-1.5B + CAV-SFR (**67.67**) vượt nhiều hệ thống dùng mô hình 3B–15B: DTS-SQL 7B, CodeS 15B, CSC-SQL 3B, OmniSQL 7B và SQL-R1 7B. Trong bảng, chỉ Arctic-Text2SQL-R1 (7B, 68.90) cao hơn.
- Ngay cả bản 0.6B (62.39) cũng cao hơn DTS-SQL 7B (55.80) và CodeS 15B (58.47).
- Các số liệu đã công bố khác nhau về mô hình nền, prompt và số mẫu, nên bảng này chỉ mang tính tham khảo.

### 3.5 Spider dev

![Bảng 5: EX trên Spider dev, 16 mẫu mỗi câu](docs/images/spider_dev.png)

- Schema của Spider nhỏ và sạch hơn BIRD nhiều, nên dư địa cải thiện hẹp hơn. So với SLM-SQL, CAV-SFR (w = 1) thay đổi EX trong khoảng −0.29 đến +1.55 điểm.
- Mức tăng rõ nhất ở 1.5B: CAV-SFR đạt **81.24** khi dùng SC (so với 79.69 của SLM-SQL) và **81.33** khi dùng w = 2 kèm CSC.
- Với 0.6B, CAV riêng lẻ tốt nhất (76.21 / 76.31). Với 1.3B, SFR riêng lẻ tốt nhất ở cột SC (79.50).
- Hàng "reported" lấy từ bài báo SLM-SQL, vốn dùng cách chấm khác, nên chỉ để tham khảo.

## 4. Thiết lập thực nghiệm

| | BIRD dev | Spider dev |
|---|---|---|
| Số câu hỏi | 1534 (simple 925, moderate 464, challenging 145) | 1034 |
| Mô hình | `cycloneboy/SLM-SQL-0.6B`, `SLM-SQL-1.3B`, `SLM-SQL-1.5B` | Như BIRD (notebook chạy thêm các bản base / SFT cho phân tích phụ) |
| Số mẫu mỗi câu | 64 (CAV-SFR: 32 + 32) | 16 (CAV-SFR: 8 + 8) |
| Nhiệt độ | 0.8 | 0.8 |
| Baseline CSC | Mô hình merge của CSC-SQL, 8 mẫu cho mỗi cặp top-2 | `cycloneboy/CscSQL-Merge-Qwen2.5-Coder-0.5B-Instruct`, 8 mẫu |
| Độ đo | Execution accuracy (EX), timeout 30 giây mỗi SQL | EX theo luật chấm của Spider |
| Phần cứng | Kaggle, 2 × T4 16 GB, vLLM 0.8.5.post1 | như BIRD |

- Prompt, cách trích SQL và cách thực thi theo mã của SLM-SQL và CSC-SQL.
- Mọi phương pháp (SC, CSC, CAV, SFR, CAV-SFR) được chấm trên **cùng một bộ mẫu** sinh ra cho mỗi mô hình. Vì vậy hai phương pháp bất kỳ đều so sánh ghép cặp được theo từng câu (kiểm định McNemar có trong `results.md`).

## 5. Cấu trúc repo

```text
core/consistency_checks.py        Ba kiểm tra của CAV
evaluation/schema_keep.py         Rút gọn schema S' cho SFR
evaluation/vllm_collect.py        Sinh pool ứng viên bằng vLLM (vòng 1 và vòng 2)
evaluation/vllm_merge.py          Chạy mô hình merge của CSC-SQL (baseline)
evaluation/metrics.py             So khớp kết quả thực thi
scripts/bird_csc.py               Chấm BIRD: SC, CAV, SFR, CAV-SFR, CSC, McNemar
scripts/spider_csc.py             Chấm Spider
scripts/build_bird_paper_csc_nb.py, scripts/build_spider_paper_csc_nb.py
                                  Sinh lại các notebook Kaggle từ mã hiện tại
scripts/import_bird.py, scripts/import_spider.py
                                  Chuyển BIRD / Spider sang định dạng của project
scripts/pack_kaggle.py            Đóng gói code + dữ liệu thành Kaggle Dataset
notebooks/kaggle_bird_csc_{0.6b,1.3b,1.5b}.ipynb
                                  Thí nghiệm BIRD đầy đủ (mã được nhúng sẵn trong notebook)
notebooks/kaggle_spider_paper_csc.ipynb
                                  Thí nghiệm Spider cho 14 mô hình
notebooks/paper/                  Notebook sinh pool hai vòng cho từng mô hình
docs/images/                      Ảnh các bảng kết quả trong README
docs/kaggle-so-sanh-bai-bao.md    Ghi chú chi tiết khi chạy trên Kaggle
app.py, SETUP.md                  Ứng dụng demo Streamlit
tests/                            Kiểm thử (pytest)
```

## 6. Ứng dụng demo

Repo còn có một ứng dụng Streamlit chạy local. Ứng dụng chuyển câu hỏi tiếng Việt hoặc tiếng Anh thành SQL trên SQLite: đọc schema, sinh SQL bằng SLM-SQL (mặc định `SLM-SQL-1.5B`), kiểm tra, thực thi rồi chọn ứng viên. Backend `mock` cho phép thử giao diện mà không cần tải mô hình.

```bash
python -m pip install -r requirements.txt
python -m streamlit run app.py      # Windows: scripts\run_demo.bat
```

Cách tải mô hình, cài PyTorch cho CPU hoặc GPU và xử lý lỗi xem ở [SETUP.md](SETUP.md).

## 7. Nguồn và giấy phép

- Lei Sheng, Shuai-Shuai Xu (2025). *SLM-SQL: An Exploration of Small Language Models for Text-to-SQL*. Findings of IJCNLP-AACL. [Paper](https://aclanthology.org/2025.findings-ijcnlp.92.pdf).
- [Repository của tác giả SLM-SQL](https://github.com/CycloneBoy/slm_sql) công bố giấy phép Apache-2.0. Mã nguồn của project này được viết riêng.
- Trọng số mô hình SLM-SQL (ví dụ [model card 0.5B](https://huggingface.co/cycloneboy/SLM-SQL-0.5B)) dùng giấy phép **CC-BY-NC-4.0**. Giấy phép của repository không thay thế giấy phép của trọng số; hãy kiểm tra model card của từng mô hình.
- BIRD và Spider **không được đóng gói** trong repo này. Hãy tải từ nguồn chính thức và tuân thủ điều khoản của từng bộ dữ liệu.
- Dữ liệu sinh viên dùng cho ứng dụng demo được tự tạo cho project, không chứa thông tin sinh viên thật.

## 8. Hướng dẫn đánh giá lại

Quy trình gồm hai bước: **(A) sinh ứng viên trên Kaggle** (cần GPU), rồi **(B) chấm điểm** trên Kaggle hoặc tại máy (chỉ cần CPU). Mọi lệnh tại máy đều chạy **từ thư mục gốc của repo**, vì các script đọc module `core/` và `evaluation/` và đường dẫn database trong file pool là đường dẫn tương đối.

### 8.1 Cài đặt môi trường chấm điểm

```bash
git clone https://github.com/mairiiscodin/SLM-PRJ.git
cd SLM-PRJ
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
python -m pytest -q                # kiểm tra nhanh
```

Bước chấm điểm không cần GPU, PyTorch hay vLLM; các notebook Kaggle tự cài vLLM.

### 8.2 Chuẩn bị dữ liệu

**BIRD dev.** Tải [dev.zip](https://bird-bench.oss-cn-beijing.aliyuncs.com/dev.zip) (khoảng 1 GB). Giải nén sao cho có thư mục `data/external/bird/dev_20240627/`. Trong đó có `dev_databases.zip` lồng bên trong; giải nén tiếp file này tại chỗ:

```text
data/external/bird/dev_20240627/
├── dev.json
├── dev_tables.json
└── dev_databases/<db_id>/<db_id>.sqlite
```

Notebook BIRD tự tải và giải nén bước này trên Kaggle, nên bạn chỉ cần tự làm khi chấm lại tại máy.

**Spider dev.** Đặt bộ Spider chính thức vào `data/external/spider/` (gồm `dev.json`, `tables.json`, `database/`), rồi chuyển định dạng và đóng gói cho Kaggle:

```bash
python scripts/import_spider.py --spider-root data/external/spider --output data/benchmarks/spider_dev.json
python scripts/pack_kaggle.py --dataset data/benchmarks/spider_dev.json --output dist/slmsql-spider-dev.zip
```

### 8.3 (A) Sinh ứng viên trên Kaggle

**BIRD**, mỗi mô hình một notebook: [kaggle_bird_csc_0.6b](notebooks/kaggle_bird_csc_0.6b.ipynb), [kaggle_bird_csc_1.3b](notebooks/kaggle_bird_csc_1.3b.ipynb), [kaggle_bird_csc_1.5b](notebooks/kaggle_bird_csc_1.5b.ipynb). Mã nguồn đã được nhúng sẵn trong notebook, nên không cần Kaggle Dataset nào.

1. Import notebook vào Kaggle. Bật **GPU T4 × 2** và **Internet**.
2. Muốn chạy thử thì đặt `LIMIT = 50` ở ô cấu hình. Chạy thật thì để `LIMIT = None`.
3. Chọn **Save Version → Save & Run All**. Notebook chạy: vòng 1 (64 mẫu) → `keep.json` (schema S') → vòng 2 (32 mẫu trên S') → lập cặp top-2 → mô hình merge CSC → chấm điểm.
4. Nếu chạm giới hạn 12 giờ, notebook sẽ in `CHƯA XONG`. Khi đó, thêm Output của version vừa chạy vào **Add Input** rồi Run All lại; các bước đã xong sẽ được bỏ qua.
5. Tải `bird-csc-<tag>-results.zip` ở tab **Output** (ví dụ `bird-csc-1.5b-rl-results.zip`).

**Spider**, một notebook cho 14 mô hình: [kaggle_spider_paper_csc](notebooks/kaggle_spider_paper_csc.ipynb).

1. Upload `dist/slmsql-spider-dev.zip` thành Kaggle Dataset ở chế độ **Private**. Thêm dataset này và bộ Spider gốc (`dev.json`, `tables.json`, `database/`) vào **Add Input**.
2. Bật GPU T4 × 2 và Internet, rồi **Save & Run All**. Danh sách mô hình nằm trong `MODELS` ở ô cấu hình.
3. Tải `spider-paper-csc-results.zip` ở tab **Output**.

Nếu sửa mã nguồn, hãy sinh lại notebook bằng `python scripts/build_bird_paper_csc_nb.py` hoặc `python scripts/build_spider_paper_csc_nb.py`.

### 8.4 (B) Chấm lại tại máy từ file kết quả

Giải nén zip vào thư mục gốc của repo. Kiểm tra rằng file nằm ở `results/...` chứ không bị lồng thành `results/results/...`. Ví dụ với SLM-SQL-1.5B trên BIRD:

```bash
unzip bird-csc-1.5b-rl-results.zip     # tạo results/bird-dev-1.5b-rl*.jsonl, results/study-1.5b-rl/

python scripts/bird_csc.py \
  --r1 results/bird-dev-1.5b-rl.jsonl \
  --r2 results/bird-dev-1.5b-rl-prune32.jsonl \
  --samples 64 --round1 32 --round2 32 \
  --model 1.5b-rl \
  --expected-questions 1534 \
  --merge results/bird-dev-1.5b-rl-merge.jsonl \
  --output results/study-1.5b-rl-local
```

| Tham số | Ý nghĩa |
|---|---|
| `--r1` | Pool vòng 1 (schema đầy đủ, 64 mẫu). SC và CAV dùng cả 64 mẫu; CAV-SFR dùng 32 mẫu đầu. |
| `--r2` | Pool vòng 2 (schema S', 32 mẫu). Nếu bỏ tham số này, script chỉ chấm SC và CAV. |
| `--merge` | Đầu ra của mô hình merge, để chấm thêm các cột CSC. Có thể bỏ nếu chỉ cần CAV-SFR. |
| `--expected-questions` | Dừng ngay nếu số câu không đúng 1534 (tránh chấm thiếu). |
| `--cache` | File cache kết quả thực thi (mặc định `OUTPUT/exec_cache.pkl`); chạy lại sẽ nhanh hơn. |
| `--timeout` | Số giây tối đa cho mỗi SQL, mặc định 30. |

Đổi `1.5b-rl` thành `0.6b-rl` hoặc `1.3b-rl` cho các mô hình còn lại. Với Spider, lệnh tương tự:

```bash
unzip spider-paper-csc-results.zip

python scripts/spider_csc.py \
  --r1 results/spider-dev-1.5b-rl.jsonl \
  --r2 results/spider-dev-1.5b-rl-prune8.jsonl \
  --samples 16 --round1 8 --round2 8 \
  --model 1.5b-rl \
  --merge results/spider-dev-1.5b-rl-merge.jsonl \
  --output results/study-1.5b-rl-spider-local
```

Xem đầy đủ các tham số bằng `python scripts/bird_csc.py --help`.

### 8.5 Đọc kết quả

Mỗi lần chấm ghi ra thư mục `--output`:

| File | Nội dung |
|---|---|
| `results.md` | Bảng EX theo độ khó của mọi biến thể (SC, CSC, CAV, SFR, CAV-SFR với w = 1, 2, CV), oracle của pool và kiểm định McNemar giữa các phương pháp. |
| `results.json` | Cùng số liệu dưới dạng JSON, tiện cho việc vẽ bảng hoặc biểu đồ. |
| `per_question.jsonl` | Đúng hoặc sai của từng phương pháp trên từng câu hỏi, dùng cho phân tích lỗi và kiểm định ghép cặp. |
| `exec_cache.pkl` | Cache kết quả thực thi SQL. |

Đối chiếu với README:

- Dòng **"SC 64 mẫu"** ứng với hàng *SLM-SQL + SC*.
- Dòng **"SC + CSC merge (mã tác giả)"** ứng với *SC + CSC (reproduced)*.
- Dòng **"Vote CAV-3 + sinh 2 vòng 32+32 (w=1)"** ứng với *CAV-SFR*.

Ví dụ với 1.5B, bạn sẽ thấy SC 62.26, CSC 66.69 và CAV-SFR 67.67 như ở [mục 3.1](#31-kết-quả-chính-trên-bird-dev).

Bảng ablation ở [mục 3.2](#32-ablation-study-bird-dev) lấy từ bảng **"Mọi biến thể"** trong `results.md`. Cột *SC* ở đó ứng với cột SC của bảng, còn cột *CSC (mã tác giả)* ứng với cột +CSC:

| Dòng trong `results.md` | Hàng trong bảng ablation |
|---|---|
| Bài báo: vote 64 mẫu | Majority vote |
| CAV-3, 64 mẫu | + CAV |
| Sinh 2 vòng (32+32), w=1 | SFR, majority vote |
| Của tôi: CAV-3 + sinh 2 vòng (32+32), w=1 | + CAV (CAV-SFR, w = 1) |
| CAV-3 + sinh 2 vòng (32+32), w=2 | with w = 2 |
| CAV-3 + sinh 2 vòng (32+32), w=CV | with w by CV; khoảng 95% qua 200 lần chia fold nằm trong ngoặc vuông |

Hai hàng Oracle nằm ở câu mở đầu của `results.md`: "Oracle 64 mẫu vòng 1" và "oracle 32+32 hai vòng".

**Lưu ý khi so sánh**

- Bài báo SLM-SQL không công bố đáp án từng câu, nên chênh lệch với số liệu *reported* không kiểm định thống kê được. Phép so sánh ghép cặp chỉ có nghĩa giữa các phương pháp trên cùng một bộ mẫu.
- Sinh mẫu bằng vLLM trên GPU khác có thể cho pool hơi khác. Khi chấm lại tại máy từ cùng file zip, kết quả phải khớp chính xác.
