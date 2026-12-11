# Bài báo CAV-SFR — khung LaTeX cho JIIS (Springer)

Tiêu đề: *Constraint-Aware Voting and Schema-Feedback Regeneration for Small Language Model Text-to-SQL*.

Bài có **hai phương pháp**, gộp thành framework `\ours` (CAV-SFR):

- **CAV (Constraint-Aware Voting)**, ở bước chọn: 3 cờ kiểm tra trên DB (degenerate, ungrounded, bad join); chỉ nhóm ít cờ nhất được bỏ phiếu.
- **SFR (Schema-Feedback Regeneration)**, ở bước sinh: 32 mẫu trên schema đầy đủ, tỉa schema theo các SQL chạy được, rồi 32 mẫu trên schema tỉa; gộp 64 mẫu và cho CAV chọn.

## Biên dịch trên Overleaf

1. Trên Overleaf, mở template chính thức **"Springer Nature LaTeX Template"**. Template này có sẵn `sn-jnl.cls` và các file `.bst`.
2. Xóa file `.tex` mẫu của template rồi upload toàn bộ thư mục `paper/` (gồm `main.tex`, `sections/`, `figures/`, `references.bib`).
3. Đặt `main.tex` làm main document. Compiler: pdfLaTeX.

Nếu biên dịch ở máy: tải bộ template Springer Nature, chép `sn-jnl.cls` và `bst/*.bst` vào thư mục này, rồi chạy `latexmk -pdf main.tex`.

## Cấu trúc

| File | Nội dung |
|---|---|
| `main.tex` | class, macro, tác giả, keywords, thứ tự các mục |
| `sections/00-abstract.tex` | Abstract (150–250 từ, 3 phần) |
| `sections/01-introduction.tex` | Introduction (4 đoạn, không chia mục con) |
| `sections/02-related-work.tex` | Related Work (3 chủ đề, chủ đề chính đặt cuối) |
| `sections/03-method.tex` | Hình framework, Preliminaries, 3.2 CAV, 3.3 SFR, Algorithm |
| `sections/04-experiments.tex` | 4.1 Setup, 4.2 kết quả chính (BIRD, McNemar, độ khó, Spider), 4.3 ablation, 4.4 phân tích cờ, 4.5 phân tích SFR, 4.6 case study, 4.7 chi phí |
| `sections/05-conclusion.tex` | Conclusion (2 đoạn, có limitation) |
| `sections/06-declarations.tex` | Funding, Competing interests, Data, Code, Author contributions |
| `references.bib` | 34 mục, 30 mục được trích dẫn (4 mục chưa dùng: zhong2020testsuite, scholak2021picard, lei2025spider2, huang2024cannotselfcorrect) |

Chỗ cần điền được đánh dấu bằng `\todo{...}` (hiện chữ đỏ trong PDF). Tìm hết bằng: `grep -rn "todo{" sections/`.

## Việc cần chốt

Đã xong:

- [x] Tên hai phương pháp và framework: *Constraint-Aware Voting* (CAV), *Schema-Feedback Regeneration* (SFR), `\ours` = CAV-SFR.
- [x] Số liệu BIRD đã đối chiếu với `reports/tong_hop_ket_qua_3_models.md`: CAV-3 1.5B = 67.34 (không phải 66.95), CAV-SFR = 62.39 / 64.67 / 67.67.
- [x] Spider đã chạy lại với CAV-3 và SFR 8+8 (mức thay đổi nhỏ, ≤ 1.6 điểm, đã viết thẳng trong bài).
- [x] Ví dụ định tính (bird_1139, bird_184, bird_863) đã đếm lại từ pool jsonl của 1.5B.
- [x] `references.bib` đủ ≥ 20 tài liệu (30 mục được trích dẫn).

Còn lại:

- [x] Vẽ hình framework bằng TikZ (`figures/framework.tex`, đã `\input` trong `03-method.tex`). Còn lại: biên dịch trên Overleaf và xem lại bố cục (chưa biên dịch thử được trên máy).
- [ ] Điền tác giả, đơn vị, Funding, Author contributions, link mã nguồn (`main.tex`, `06-declarations.tex`).
- [ ] Đối chiếu toàn bộ `references.bib` với Google Scholar/DBLP; mục arXiv nào đã có bản hội nghị/tạp chí thì thay.
- [ ] Nếu kịp: chạy thêm seed để báo cáo độ dao động; McNemar cho Spider.
- [ ] Hỏi ban biên tập JIIS: dùng `sn-jnl` hay `svjour3` (`smallcondensed`).
- [ ] Kiểu trích dẫn: `sn-basic` (tác giả–năm) hay kiểu đánh số.
- [ ] Biên dịch trên Overleaf, kiểm tra các bảng rộng (`tab:mcnemar`, `tab:flags`, `tab:case`) có tràn lề không.
- [ ] Trước khi nộp, xóa macro `\todo` và các comment hướng dẫn.
