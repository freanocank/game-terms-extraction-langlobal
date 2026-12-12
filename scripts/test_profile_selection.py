"""Offline checks for CSV/TSV sources and grounded, pre-vote selection."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import main
from core.candidate_selection import select_candidates
from core.checkpoint import load
from core.evaluation import replay_extraction
from core.header_detect import detect_source_column
from core.source_records import prepare_source_records
from core.source_table import read_source_table

PROFILE = {
    "term_categories": ["属性", "技能", "状态"],
    "candidate_selection": {
        "prefer_nouns_and_adjectives": True,
        "standalone_action_terms": ["暴击", "反击"],
        "verb_filter_categories": ["技能"],
    },
}
CSV = (
    'Key,Id,Shared Comments,Chinese (Simplified)(zh-CN),English(en)\r\n'
    '"暴击时增加暴击率,准备反击。\n沉痛反击施加冻结。",001,Battle1,'
    '"暴击时增加暴击率,准备反击。\n沉痛反击施加冻结。",\r\n'
    '准备,002,SkillCard1,准备,\r\n'
).encode("utf-8-sig")


def propose(term, category, index=0):
    return {"term": term, "category": category, "source_index": index, "source_quote": term}


class SelectionTests(unittest.TestCase):
    def test_unity_csv_mapping_and_tsv(self):
        df, _ = read_source_table(CSV, filename="demo.CSV")
        self.assertEqual(list(df.Id), ["001", "002"])
        self.assertEqual(df.shape, (2, 5))
        with patch("core.header_detect._ai_detect", side_effect=AssertionError("unexpected network")):
            result = detect_source_column(df)
            self.assertEqual([result[k] for k in ("text_col", "key_col", "en_col")], [0, 1, None])
            df.iloc[0, 4] = "Critical chance"
            self.assertEqual(detect_source_column(df)["en_col"], 4)
            df.iloc[0, 0] = "skill.description"
            self.assertEqual(detect_source_column(df)["text_col"], 3)
        tsv, _ = read_source_table(b"Key\tId\nNA\t0001\n", filename="a.tsv")
        self.assertEqual(tsv.iloc[0].tolist(), ["NA", "0001"])

    def test_scope_and_named_skills(self):
        df, _ = read_source_table(CSV, filename="a.csv")
        records = prepare_source_records(df, main.PipelineOpts(key_col=1))
        items = [{"term": "准备", "category": "技能", "row_id": r.row_id} for r in records]
        items += [{"term": "冻结", "category": "状态", "row_id": "row-2"},
                  {"term": "迅捷", "category": "技能", "row_id": "row-2"}]
        self.assertEqual(select_candidates(items, records, PROFILE, "zh-Hans"), items[1:])
        self.assertIs(select_candidates(items, records, PROFILE, "en"), items)
        self.assertIs(select_candidates(items, records, {}, "zh-Hans"), items)
        self.assertEqual(select_candidates([{"term": "暴击"}], records, PROFILE, "zh-Hans"), [])

    def test_filtered_votes_resumption_and_replay(self):
        returned = [propose("暴击", "属性"), propose("暴击率", "属性"),
                    propose("反击", "技能"), propose("沉痛反击", "技能"), propose("冻结", "状态"),
                    propose("准备", "技能"), propose("准备", "技能", 1)]
        votes = [[{"source_file": "c0", "extracted_terms": {"terms": returned}}] for _ in range(3)]
        with tempfile.TemporaryDirectory() as tmp, patch.object(main, "load_config", return_value=PROFILE), \
                patch.object(main, "_ner_scan", return_value=([], [])), \
                patch.object(main, "_run_batch_votes", return_value=votes) as model:
            root = Path(tmp)
            src, glossary = root / "fixture.csv", root / "glossary.xlsx"
            src.write_bytes(CSV)
            glossary.write_bytes(main.empty_glossary_bytes())
            opts = main.PipelineOpts(key_col=1, no_translate=True)
            ckpt, raw = root / "checkpoint", root / "raw"
            def extract(path):
                return main.run_pipeline(str(path), str(glossary), api_key="test-key",
                                         base_url="https://example.invalid/v1", model="fixture",
                                         output_dir=str(root / "output"), raw_dir=str(raw),
                                         checkpoint_dir=str(ckpt), opts=opts)
            result = extract(src)
            self.assertEqual((ckpt / "source.csv").read_bytes(), CSV)
            self.assertEqual(len(load(ckpt)["votes"]), 12)
            saved = json.loads((raw / "extraction/b0_v0_r0.json").read_text(encoding="utf-8"))
            self.assertEqual(len(saved["extracted_terms"]["terms"]), 7)
            resumed = extract(ckpt / "source.csv")
            model.assert_called_once()
            replayed = replay_extraction(raw / "extraction", src, glossary, "fixture", opts)
            for terms in (result, resumed, replayed):
                self.assertEqual({t["term"] for t in terms}, {"暴击率", "沉痛反击", "冻结", "准备"})
                title = next(t for t in terms if t["term"] == "准备")
                self.assertEqual(title["source_key"], "002")
                self.assertEqual(title["source_occurrences"][0]["resource_group"], "SkillCard1")


if __name__ == "__main__":
    unittest.main()
