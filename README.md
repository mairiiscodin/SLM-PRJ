# CAV-SFR: Constraint-Aware Voting and Schema-Feedback Regeneration for Small Language Model Text-to-SQL

This repository contains the source code, Kaggle notebooks, and experimental results for the **CAV-SFR** manuscript. CAV-SFR is a training-free framework for generating and selecting SQL queries with small Text-to-SQL models from the SLM-SQL family (0.6B–1.5B parameters).

| BIRD dev, EX (%) | SLM-SQL-0.6B | SLM-SQL-1.3B | SLM-SQL-1.5B |
|---|---:|---:|---:|
| SLM-SQL + majority voting (SC) | 53.85 | 56.71 | 62.26 |
| SLM-SQL + SC + CSC (reproduced on the same samples) | 58.41 | 61.28 | 66.69 |
| **SLM-SQL + CAV-SFR (ours)** | **62.39** | **64.67** | **67.67** |
| Gain over SC | +8.54 | +7.96 | +5.41 |
| Gain over SC + CSC | +3.98 | +3.39 | +0.98 |

---

## Contents

1. [Problem and Motivation](#1-problem-and-motivation)
2. [Method](#2-method)
3. [Results](#3-results)
4. [Experimental Setup](#4-experimental-setup)
5. [Repository Structure](#5-repository-structure)
6. [Demo App](#6-demo-app)
7. [Sources and Licenses](#7-sources-and-licenses)
8. [Reproducing the Evaluation](#8-reproducing-the-evaluation)

---

## 1. Problem and Motivation

Small language models (SLMs) make Text-to-SQL less expensive to deploy. A common approach generates several SQL candidates and selects one by **majority voting over execution results** (self-consistency, or SC). Both steps have limitations.

- **Repeated errors can win the vote.** With SLM-SQL-1.5B and 64 samples per question, the candidate pool contains a correct SQL query for more than **83%** of BIRD dev questions, yet majority voting reaches only **62.3%** execution accuracy (EX). Small models can repeat the same mistake often enough for the wrong result to win.
- **Irrelevant schema entries complicate generation.** Generating every candidate from the full BIRD schema exposes the model to many tables and columns unrelated to the question. The model can then choose the wrong table or column.

The SLM-SQL authors' CSC-SQL pipeline uses a separately trained merge model for selection. CAV-SFR addresses generation and selection at inference time using the database itself. The checks add a few milliseconds per candidate.

**Contributions**

1. **Constraint-Aware Voting (CAV)** uses three database checks to flag likely errors. Voting is limited to candidates with the fewest flags.
2. **Schema-Feedback Regeneration (SFR)** prunes the schema to the tables and columns used by first-round candidates. It uses half the sampling budget to generate again on the pruned schema, improving candidate accuracy at the same total sample count.
3. **CAV-SFR** combines the two methods. On BIRD dev, it improves over the CSC pipeline with a merge model by **3.4–4.0 percentage points** for the two smaller checkpoints. At 1.5B, CAV-SFR is 0.98 points higher. The McNemar p-value is 0.105, above 0.05.

## 2. Method

![Figure 1. CAV-SFR inference pipeline showing two-round SQL candidate generation and constraint-aware voting for final SQL selection](docs/images/cav-sfr-framework.png)

### 2.1 Constraint-Aware Voting (CAV)

CAV executes all SQL candidates and discards execution failures. It applies three database checks to each executable candidate. See [core/consistency_checks.py](core/consistency_checks.py) and `CHECKS = ("degenerate", "ungrounded", "bad_join")`.

| Flag | When it is set |
|---|---|
| **Degenerate result** (`degenerate`) | The result is empty or every result cell is `NULL`. |
| **Ungrounded literal** (`ungrounded`) | A string used with `=` or `IN` is absent from the corresponding column. Each column–value pair is checked with `SELECT 1 FROM t WHERE c = ? LIMIT 1`. The SQLite check is case-sensitive, and a SQL parser resolves aliases. The check covers equality and membership predicates only. |
| **Undeclared key join** (`bad_join`) | An equi-join connects two primary or foreign key columns that lack a declared foreign-key relationship. The check reads foreign key metadata through `PRAGMA`. |

Only the candidates with the fewest flags enter the vote. CAV groups them by execution result and selects a query from the cluster with the most votes. This keeps repeated errors, such as identical empty results, from dominating the vote when candidates with fewer flags are available.

### 2.2 Schema-Feedback Regeneration (SFR)

1. **Round 1.** Generate `N1` samples using the full schema `S`.
2. **Schema pruning.** The pruned schema `S'` contains the union of all tables and columns used by executable first-round queries, along with primary and foreign keys from retained tables. This preserves the keys needed for joins and keeps tables used by only a few candidates. If no first-round query executes or can be parsed, SFR falls back to the full schema `S`. See [evaluation/schema_keep.py](evaluation/schema_keep.py).
3. **Round 2.** Generate `N2` samples with the same prompt template, replacing `S` with `S'`, omitting example values, and applying a seed offset of `300000`.
4. **Pooled voting.** Vote over all `N1 + N2` candidates. Round-2 votes receive weight `w`, which defaults to `1`. The `w by CV` variant selects from `{0.5, 0.75, 1, 1.5, 2}` using five-fold cross-validation over 200 repetitions.

On BIRD dev, `S'` retains **21%** of columns on average and reduces the prompt to about **34%** of its original length. For SLM-SQL-1.5B, per-sample accuracy rises from **51.3%** with the full schema to **54.1%** with the pruned schema.

### 2.3 CAV-SFR

CAV-SFR generates candidates with SFR (32 + 32 samples on BIRD and 8 + 8 on Spider) and selects the final query with CAV. The total generation budget matches the original SLM-SQL paper at 64 samples on BIRD and 16 on Spider.

## 3. Results

### 3.1 Main Results on BIRD Dev

- Majority voting (SC) reaches 53.85 / 56.71 / 62.26. **CAV-SFR raises EX to 62.39 / 64.67 / 67.67**, gains of 8.54 / 7.96 / 5.41 points.
- **CAV** alone scores 60.76 / 63.30 / 67.34, and **SFR** alone scores 55.15 / 58.60 / 62.78. The combination performs best at all three model sizes among these configurations. See the [ablation study](#32-ablation-study-bird-dev).
- CAV-SFR also exceeds both the reproduced **SC + CSC** baseline on the same samples (58.41 / 61.28 / 66.69) and the published results (59.52 / 62.19 / 67.08). CAV-SFR selects candidates through database checks and voting. CSC uses a trained merge model for selection.

### 3.2 Ablation Study (BIRD Dev)

![Table 6. BIRD dev ablation of CAV-SFR showing EX and changes from the default configuration](docs/images/bird-dev-ablation.png)

The bold row is the default CAV-SFR configuration with `w = 1`. Each `ΔEX` column reports the change relative to that row.

- **The first block** uses 32 full-schema samples and 32 pruned-schema samples. It shows the effect of changing the second-round vote weight and applying the CSC merge model.
- **The second block** removes SFR, CAV, or both. Configurations without SFR use 64 full-schema samples.
- **Oracle rows** measure the share of questions with at least one correct SQL candidate in the pool.

- **CAV and SFR are complementary.** Adding CAV to SFR gains 7.24 / 6.06 / 4.89 points. Adding SFR to CAV gains 1.63 / 1.37 / 0.33 points.
- **The vote weight has a small effect.** At `w = 2`, the largest absolute change shown is 0.20 points. Cross-validation yields 62.43 / 64.49 / 67.45. The default `w = 1` gives a stable choice across checkpoints.
- **CSC adds little after CAV-SFR.** After majority voting, the merge model adds about 4.4–4.6 points. After CAV-SFR, it changes EX by +0.46 / +0.07 / −0.07 points. The McNemar p-values are 0.065 / 1.0 / 1.0, all above 0.05.
- **Candidate selection remains the bottleneck.** SFR raises oracle accuracy from 77.64 to 79.01, 80.51 to 81.36, and 83.25 to 83.31. The best variants without a merge model remain 15.6–16.7 points below the oracle.

### 3.3 Results by Difficulty (BIRD Dev)

- CAV-SFR scores higher than CSC in **all nine cells** across three difficulty levels and three model sizes.
- The largest gains are on **challenging** questions for the two smaller checkpoints. EX rises by 8.28 points for 0.6B (38.62 to 46.90) and 7.59 points for 1.3B (40.00 to 47.59).

### 3.4 Comparison with Published Models (BIRD Dev)

![Table 2. CAV-SFR and published Text-to-SQL results on BIRD dev by base model and parameter count](docs/images/bird-dev-comparison.png)

- CAV-SFR has the highest EX at each listed size in the group of models with at most 1.5B parameters.
- SLM-SQL-1.5B + CAV-SFR (**67.67**) exceeds the listed results for DTS-SQL (7B), CodeS (15B), CSC-SQL (3B), OmniSQL (7B), and SQL-R1 (7B). Arctic-Text2SQL-R1 (7B) is the only listed system with a higher score (**68.90**).
- The 0.6B checkpoint with CAV-SFR (**62.39**) exceeds the listed DTS-SQL 7B (**55.80**) and CodeS 15B (**58.47**) results.
- Published results are reference points because base models, prompts, and sample counts differ.

### 3.5 Spider Dev

![Table 5. Spider dev execution accuracy with SC and +CSC for the released SLM-SQL checkpoints](docs/images/spider-dev-results.png)

- Spider schemas are typically smaller and cleaner than BIRD schemas, leaving less room to improve. Relative to SC, CAV-SFR at `w = 1` changes EX by −0.29 to +1.55 points.
- The largest gain is at 1.5B. CAV-SFR reaches **81.24** under SC, compared with **79.69** for the SC baseline, and **81.33** with `w = 2` and CSC.
- At 0.6B, CAV alone performs best (76.21 / 76.31). At 1.3B, SFR alone performs best in the SC column (79.50).
- The table reports the strongest CAV-SFR configuration separately for each checkpoint and column across fixed weights and the cross-validated weight.

## 4. Experimental Setup

| | BIRD dev | Spider dev |
|---|---|---|
| Questions | 1534 (simple 925, moderate 464, challenging 145) | 1034 |
| Models | `cycloneboy/SLM-SQL-0.6B`, `SLM-SQL-1.3B`, `SLM-SQL-1.5B` | Same as BIRD (the notebook also runs base and SFT variants for additional analysis) |
| Samples per question | 64 (CAV-SFR: 32 + 32) | 16 (CAV-SFR: 8 + 8) |
| Temperature | 0.8 | 0.8 |
| CSC baseline | CSC-SQL's merge model, with 8 samples for each top-2 pair | `cycloneboy/CscSQL-Merge-Qwen2.5-Coder-0.5B-Instruct`, 8 samples |
| Metric | Execution accuracy (EX), with a 30-second timeout per SQL query | EX under Spider's scoring rules |
| Hardware | Kaggle, 2 × T4 16 GB, vLLM 0.8.5.post1 | Same as BIRD |

- Prompts, SQL extraction, and execution follow the SLM-SQL and CSC-SQL implementations.
- All methods use the same evaluation questions and SQL generation budget for each checkpoint. SC, CSC, and CAV reuse the full-schema candidates. SFR and CAV-SFR regenerate the second half on the pruned schema. Paired comparisons use per-question outcomes. McNemar test results are in `results.md`.

## 5. Repository Structure

```text
core/consistency_checks.py        Three CAV checks
evaluation/schema_keep.py         Prunes the schema to S' for SFR
evaluation/vllm_collect.py        Generates candidate pools with vLLM (rounds 1 and 2)
evaluation/vllm_merge.py          Runs the CSC-SQL merge model (baseline)
evaluation/metrics.py             Matches execution results
scripts/bird_csc.py               Scores BIRD (SC, CAV, SFR, CAV-SFR, CSC) and runs McNemar's test
scripts/spider_csc.py             Scores Spider
scripts/build_bird_paper_csc_nb.py, scripts/build_spider_paper_csc_nb.py
                                  Rebuild the Kaggle notebooks from the current source code
scripts/import_bird.py, scripts/import_spider.py
                                  Convert BIRD and Spider to the project format
scripts/pack_kaggle.py            Packages code and data as a Kaggle Dataset
notebooks/kaggle_bird_csc_{0.6b,1.3b,1.5b}.ipynb
                                  Full BIRD experiments (source code embedded in the notebooks)
notebooks/kaggle_spider_paper_csc.ipynb
                                  Spider experiments for 14 models
notebooks/paper/                  Notebooks that generate two-round candidate pools for each model
docs/images/                      Framework diagram and results tables for this README
docs/kaggle-so-sanh-bai-bao.md    Detailed notes on running the experiments on Kaggle
app.py, SETUP.md                  Streamlit demo app
tests/                            Tests (pytest)
```

## 6. Demo App

The repository includes a Streamlit app that runs locally. It converts questions in Vietnamese or English into SQL for SQLite. The app reads the schema, generates SQL with SLM-SQL (default: `SLM-SQL-1.5B`), checks and executes the queries, and selects a candidate. Use the `mock` backend to try the interface without downloading a model.

```bash
python -m pip install -r requirements.txt
python -m streamlit run app.py      # Windows: scripts\\run_demo.bat
```

See [SETUP.md](SETUP.md) for model downloads, CPU or GPU PyTorch installation, and troubleshooting.

## 7. Sources and Licenses

- Lei Sheng and Shuai-Shuai Xu (2025). *SLM-SQL: An Exploration of Small Language Models for Text-to-SQL*. Findings of IJCNLP-AACL. [Paper](https://aclanthology.org/2025.findings-ijcnlp.92.pdf).
- This project's source code was written independently. The SLM-SQL authors publish their repository under the Apache-2.0 license. [SLM-SQL repository](https://github.com/CycloneBoy/slm_sql)
- Check the license on each checkpoint's model card. The 0.5B checkpoint lists CC BY-NC 4.0, and the 1.5B checkpoint lists Apache-2.0. [0.5B model card](https://huggingface.co/cycloneboy/SLM-SQL-0.5B) · [1.5B model card](https://huggingface.co/cycloneboy/SLM-SQL-1.5B)
- Download BIRD and Spider from their official sources and follow the terms for each dataset. The datasets are **not bundled** with this repository.
- The demo app uses synthetic student data created for this project. It contains no information about real students.

## 8. Reproducing the Evaluation

First **(A) generate candidates on Kaggle** with a GPU, then **(B) score them** on Kaggle or locally using a CPU. Run all local commands **from the repository root**. The scripts use modules in `core/` and `evaluation/`, and the database paths in the pool files are relative.

### 8.1 Set Up the Scoring Environment

```bash
git clone https://github.com/mairiiscodin/SLM-PRJ.git
cd SLM-PRJ
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\\Scripts\\activate
python -m pip install -r requirements.txt
python -m pytest -q                # quick check
```

Scoring requires only a CPU and runs without PyTorch or vLLM. The Kaggle notebooks install vLLM automatically.

### 8.2 Prepare the Data

**BIRD dev.** Download [dev.zip](https://bird-bench.oss-cn-beijing.aliyuncs.com/dev.zip) (about 1 GB). Extract it so that `data/external/bird/dev_20240627/` exists. It contains a nested `dev_databases.zip` archive. Extract that archive in the same directory.

```text
data/external/bird/dev_20240627/
├── dev.json
├── dev_tables.json
└── dev_databases/<db_id>/<db_id>.sqlite
```

The BIRD notebook downloads and extracts the dataset automatically on Kaggle. Follow the steps above when rescoring locally.

**Spider dev.** Place the official Spider dataset in `data/external/spider/` with `dev.json`, `tables.json`, and `database/`. Then convert it to the project format and package it for Kaggle.

```bash
python scripts/import_spider.py --spider-root data/external/spider --output data/benchmarks/spider_dev.json
python scripts/pack_kaggle.py --dataset data/benchmarks/spider_dev.json --output dist/slmsql-spider-dev.zip
```

### 8.3 (A) Generate Candidates on Kaggle

**BIRD.** Use one notebook per model. The source code is embedded, so you can run the notebooks without a separate Kaggle Dataset. [0.6B notebook](notebooks/kaggle_bird_csc_0.6b.ipynb), [1.3B notebook](notebooks/kaggle_bird_csc_1.3b.ipynb), [1.5B notebook](notebooks/kaggle_bird_csc_1.5b.ipynb)

1. Import the notebook into Kaggle. Enable **GPU T4 × 2** and **Internet**.
2. Set `LIMIT = 50` in the configuration cell for a trial run. Use `LIMIT = None` for the full run.
3. Select **Save Version → Save & Run All**. The notebook runs round 1 (64 samples), saves the pruned schema S' to `keep.json`, runs round 2 (32 samples on S'), forms top-2 pairs, runs the CSC merge model, and scores the results.
4. At the 12-hour limit, the notebook prints `CHƯA XONG` (“not finished”). Add the previous version's output through **Add Input**, then select **Run All** again. The notebook skips completed steps.
5. Download `bird-csc-<tag>-results.zip` from the **Output** tab (for example, `bird-csc-1.5b-rl-results.zip`).

**Spider.** Use the same notebook for all 14 models. [Spider evaluation notebook](notebooks/kaggle_spider_paper_csc.ipynb)

1. Upload `dist/slmsql-spider-dev.zip` as a **Private** Kaggle Dataset. Use **Add Input** to add this dataset and the original Spider dataset (`dev.json`, `tables.json`, `database/`).
2. Enable GPU T4 × 2 and Internet, then select **Save & Run All**. The configuration cell lists the models in `MODELS`.
3. Download `spider-paper-csc-results.zip` from the **Output** tab.

After changing the source code, rebuild the notebooks with `python scripts/build_bird_paper_csc_nb.py` or `python scripts/build_spider_paper_csc_nb.py`.

### 8.4 (B) Rescore Locally from Result Files

Extract the ZIP archive into the repository root. The extracted files should be directly under `results/...`. If they are nested under `results/results/...`, move them up one level. For example, to rescore SLM-SQL-1.5B on BIRD, run the following commands.

```bash
unzip bird-csc-1.5b-rl-results.zip     # creates results/bird-dev-1.5b-rl*.jsonl and results/study-1.5b-rl/

python scripts/bird_csc.py \
  --r1 results/bird-dev-1.5b-rl.jsonl \
  --r2 results/bird-dev-1.5b-rl-prune32.jsonl \
  --samples 64 --round1 32 --round2 32 \
  --model 1.5b-rl \
  --expected-questions 1534 \
  --merge results/bird-dev-1.5b-rl-merge.jsonl \
  --output results/study-1.5b-rl-local
```

| Argument | Meaning |
|---|---|
| `--r1` | Round-1 pool (full schema, 64 samples). SC and CAV use all 64 samples. CAV-SFR uses the first 32. |
| `--r2` | Round-2 pool (schema S', 32 samples). Omit this argument to score only SC and CAV. |
| `--merge` | Merge-model output for scoring the additional CSC columns. This argument is optional when you only need CAV-SFR. |
| `--expected-questions` | Requires exactly 1534 questions so the script stops immediately if the input is incomplete or the count differs. |
| `--cache` | Execution-result cache (default: `OUTPUT/exec_cache.pkl`). Using it speeds up repeat runs. |
| `--timeout` | Maximum time in seconds per SQL query. The default is 30. |

Use `0.6b-rl` or `1.3b-rl` in place of `1.5b-rl` for the other models. Use the analogous command for Spider.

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

Run `python scripts/bird_csc.py --help` to list all arguments.

### 8.5 Read the Results

Each scoring run writes the following files to the `--output` directory.

| File | Contents |
|---|---|
| `results.md` | EX by difficulty for every variant (SC, CSC, CAV, SFR, and CAV-SFR with w = 1, 2, or CV), candidate-pool oracle scores, and McNemar's tests between methods. |
| `results.json` | The same results in JSON for generating tables or plots. |
| `per_question.jsonl` | Whether each method answered each question correctly, for error analysis and paired tests. |
| `exec_cache.pkl` | SQL execution-result cache. |

Match the report's labels to this README as follows.

- **“SC 64 mẫu”** (“SC with 64 samples”) corresponds to *SLM-SQL + SC*.
- **“SC + CSC merge (mã tác giả)”** (“SC + CSC merge, authors' code”) corresponds to *SC + CSC (reproduced)*.
- **“Vote CAV-3 + sinh 2 vòng 32+32 (w=1)”** (“CAV-3 vote with two rounds of 32 + 32 samples, w = 1”) corresponds to *CAV-SFR*.

For example, the 1.5B model gives SC 62.26, CSC 66.69, and CAV-SFR 67.67. [Section 3.1](#31-main-results-on-bird-dev)

The ablation table in [Section 3.2](#32-ablation-study-bird-dev) uses the **“Mọi biến thể”** (“All variants”) table in `results.md`. Take EX from the report's *SC* column for the rows below. Each ΔEX is the difference from the default *CAV-SFR (w = 1)* result for that checkpoint.

| Row in `results.md` | English gloss | Ablation table row |
|---|---|---|
| Bài báo: vote 64 mẫu | Paper's vote over 64 samples | w/o CAV and SFR |
| CAV-3, 64 mẫu | CAV-3 with 64 samples | w/o SFR |
| Sinh 2 vòng (32+32), w=1 | Two rounds of generation (32 + 32), w = 1 | w/o CAV |
| Của tôi: CAV-3 + sinh 2 vòng (32+32), w=1 | Our CAV-3 with two rounds of generation (32 + 32), w = 1 | CAV-SFR (w = 1) |
| CAV-3 + sinh 2 vòng (32+32), w=2 | CAV-3 with two rounds of generation (32 + 32), w = 2 | with w = 2 |
| CAV-3 + sinh 2 vòng (32+32), w=CV | CAV-3 with two rounds of generation (32 + 32), w by CV | with w by CV |

Take EX from the report's *CSC (mã tác giả)* (“CSC, authors' code”) column for the two CSC rows. The default configuration supplies *+ CSC* under CAV-SFR, and the 64-sample majority vote supplies *w/o CAV and SFR, + CSC*. The report also lists a 95% interval over 200 fold splits for the cross-validated weight.

The opening sentence of `results.md` lists the two oracle scores as “Oracle 64 mẫu vòng 1” (“oracle using 64 round-1 samples”) and “oracle 32+32 hai vòng” (“oracle using 32 + 32 samples across two rounds”).

**Comparison notes**

- The SLM-SQL paper reports aggregate scores. Paired significance tests require per-question outcomes on the same questions.
- Candidate pools generated by vLLM may vary slightly across GPUs. Rescoring locally from the same ZIP archive should reproduce the results exactly.
