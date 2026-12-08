"""Regression checks for incomplete/resumed BIRD rescores (no GPU needed)."""
import contextlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts.prepare_bird_rescore import prepare
from scripts import bird_csc


class RescoreValidation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "example.sqlite"
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            conn.execute("CREATE TABLE t (value INTEGER)")
            conn.execute("INSERT INTO t VALUES (1)")
            conn.commit()
        self.dataset = self.root / "dataset.json"
        self.questions = [dict(id=f"bird_{i}", db_id="example", db_path="example.sqlite",
                               question=f"question {i}", evidence="", gold_sql="SELECT value FROM t",
                               difficulty="simple") for i in range(2)]
        self.dataset.write_text(json.dumps(self.questions))
        self.run = "bird-dev-1.5b-rl"
        self.input = self.root / "input"
        self.output = self.root / "output"

    def row(self, q, count):
        return {k: v for k, v in q.items() if k not in ("db_id", "db_path")} | {
            "db": "C:\\old\\example.sqlite", "pool": [{"sql": "SELECT value FROM t"}] * count}

    def write(self, run, rows, root=None):
        path = (root or self.input) / run / "shard0" / "pool.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return path

    def install(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return prepare(self.input, self.output, self.run, self.dataset)

    def test_original_pools_and_own_output_can_resume_with_current_database(self):
        self.write("bird-dev-vllm-64", [self.row(q, 64) for q in self.questions])
        self.write("bird-dev-prune32", [self.row(q, 32) for q in self.questions])
        manifest = self.install()
        for item in manifest["installed"]:
            rows = [json.loads(line) for line in Path(item["path"]).read_text().splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(row["db"] == str(self.db) for row in rows))
        # A later Kaggle version can attach only the notebook's renamed output.
        with contextlib.redirect_stdout(io.StringIO()):
            again = prepare(self.output, self.root / "next", self.run, self.dataset)
        self.assertEqual(again["installed"][0]["sha256"], manifest["installed"][0]["sha256"])

    def test_missing_id_and_gold_mismatch_stop_import(self):
        self.write("bird-dev-vllm-64", [self.row(q, 64) for q in self.questions])
        self.write("bird-dev-prune32", [self.row(self.questions[0], 32)])
        with self.assertRaisesRegex(ValueError, "thiếu"):
            self.install()
        bad = self.row(self.questions[1], 32) | {"gold_sql": "SELECT 123"}
        self.write("bird-dev-prune32", [self.row(self.questions[0], 32), bad])
        with self.assertRaisesRegex(ValueError, "gold_sql"):
            self.install()

    def test_legacy_16_plus_48_requires_exact_sizes(self):
        self.write("bird-dev-vllm", [self.row(q, 15) for q in self.questions])
        self.write("bird-dev-vllm-extra48", [self.row(q, 49) for q in self.questions])
        self.write("bird-dev-prune32", [self.row(q, 32) for q in self.questions])
        with self.assertRaisesRegex(ValueError, "16 \\+ 48"):
            self.install()
        self.write("bird-dev-vllm", [self.row(q, 16) for q in self.questions])
        self.write("bird-dev-vllm-extra48", [self.row(q, 48) for q in self.questions])
        self.assertEqual(self.install()["installed"][0]["samples"], 64)

    def test_conflicting_sql_pools_stop_import(self):
        self.write("bird-dev-vllm-64", [self.row(q, 64) for q in self.questions])
        changed = self.row(self.questions[0], 64)
        changed["pool"] = [{"sql": "SELECT 2"}] * 64
        self.write(self.run, [changed])
        with self.assertRaisesRegex(ValueError, "xung đột"):
            self.install()

    def score(self, r1, r2, *extra):
        args = ["bird_csc", "--r1", str(r1), "--r2", str(r2), "--model", "fixture",
                "--output", str(self.root / "study"), "--samples", "2", "--round1", "1",
                "--round2", "1", "--folds", "2", "--repeats", "1", *extra]
        with patch("sys.argv", args), patch.object(bird_csc.os, "cpu_count", return_value=1), contextlib.redirect_stdout(io.StringIO()):
            bird_csc.main()

    def score_pools(self):
        rows = [self.row(q, 2) | {"db": str(self.db), "pool": [
            {"sql": "SELECT value FROM t"}, {"sql": "SELECT value + 1 FROM t"}]} for q in self.questions]
        return self.write("r1", rows), self.write("r2", rows)

    def test_scorer_rejects_different_question_sets_and_wrong_expected_size(self):
        r1, r2 = self.score_pools()
        with self.assertRaisesRegex(ValueError, "Cần 1534"):
            self.score(r1, r2, "--expected-questions", "1534")
        self.write("r2", [json.loads(r2.read_text().splitlines()[0])])
        with self.assertRaisesRegex(ValueError, "cùng ID"):
            self.score(r1, r2)

    def test_complete_merge_required_before_publishing_csc(self):
        r1, r2 = self.score_pools()
        pairs = self.root / "pairs.jsonl"
        self.score(r1, r2, "--expected-questions", "2", "--pairs-out", str(pairs))
        entries = [json.loads(line) for line in pairs.read_text().splitlines()]
        self.assertGreater(len(entries), 0)
        merge = self.root / "merge.jsonl"
        merge.write_text("")
        with self.assertRaisesRegex(ValueError, "CSC chưa hoàn tất"):
            self.score(r1, r2, "--merge", str(merge), "--require-complete-merge")
        for count in (7, 8):
            merge.write_text("".join(json.dumps({"key": e["key"], "draws": [
                {"sql": "SELECT value FROM t"}] * count}) + "\n" for e in entries))
            if count == 7:
                with self.assertRaisesRegex(ValueError, "CSC chưa hoàn tất"):
                    self.score(r1, r2, "--merge", str(merge), "--require-complete-merge")
            else:
                self.score(r1, r2, "--expected-questions", "2", "--merge", str(merge), "--require-complete-merge")
        result = json.loads((self.root / "study/results.json").read_text())
        self.assertEqual(result["missing_pairs"], 0)
        self.assertEqual(result["questions"], 2)
        self.assertTrue(result["validation"]["require_complete_merge"])


if __name__ == "__main__":
    unittest.main()
