# Bài báo CAV-SFR — khung LaTeX cho JIIS (Springer)

Tiêu đề: *Constraint-Aware Voting and Schema-Feedback Regeneration for Small Language Model Text-to-SQL*.

Bài có **hai phương pháp**, gộp thành framework CAV-SFR:

- **CAV (Constraint-Aware Voting)**, ở bước chọn: 3 cờ kiểm tra trên DB (degenerate, ungrounded, bad join); chỉ nhóm ít cờ nhất được bỏ phiếu.
- **SFR (Schema-Feedback Regeneration)**, ở bước sinh: 32 mẫu trên schema đầy đủ, tỉa schema theo các SQL chạy được, rồi 32 mẫu trên schema tỉa; gộp 64 mẫu và cho CAV chọn.

## Biên dịch

Bản này theo đúng bản thầy đã sửa (`HTTM_262_CAV_SFR/main.pdf`): toàn bộ bài nằm trong một file `main.tex`, hai hình là PDF có sẵn, `sn-jnl.cls` và `sn-basic.bst` đã kèm trong thư mục.

- Overleaf: upload cả thư mục `paper/`, đặt `main.tex` làm main document, compiler pdfLaTeX.
- Ở máy: `latexmk -pdf main.tex` (cần pdflatex và bibtex).

## Cấu trúc

| File | Nội dung |
|---|---|
| `main.tex` | Toàn bộ bài: tác giả, abstract, 5 mục, declarations, 9 bảng, 1 thuật toán |
| `fig1.pdf` | Hình 1, framework CAV-SFR |
| `fig2.pdf` | Hình 2, EX theo số mẫu mỗi câu hỏi $N$ |
| `references.bib` | 39 mục, đều được trích dẫn (khóa theo bản của thầy, ví dụ `sheng2025slm`, `sheng2025csc`) |
| `sn-jnl.cls`, `sn-basic.bst` | Template Springer Nature, kiểu trích dẫn tác giả–năm |

Các bảng: `tab:bird` (1), `tab:published` (2), `tab:paired` (3), `tab:difficulty` (4), `tab:spider` (5), `tab:ablation` (6), `tab:checks` (7), `tab:cases` (8), `tab:cost` (9).

## Việc còn lại

- [ ] Biên dịch và so với `main.pdf` của thầy (chưa biên dịch thử được trên máy vì thiếu pdflatex).
- [ ] Đối chiếu `references.bib` với Google Scholar/DBLP; mục arXiv nào đã có bản hội nghị/tạp chí thì thay.
- [ ] Kiểm tra các bảng rộng (`tab:cases`, `tab:checks`) có tràn lề không.
