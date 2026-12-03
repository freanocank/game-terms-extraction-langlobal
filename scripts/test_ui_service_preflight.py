#!/usr/bin/env python3
"""Exercise provider switching, blocked startup and checkpoint resume in the UI."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import core.header_detect as headers
import ui.ui_backend as backend


def workbook(frame):
    output = BytesIO()
    frame.to_excel(output, index=False)
    return output.getvalue()


class FakeTask:
    calls = []

    def __init__(self):
        self.done = False
        self.error = None
        self.results = []
        self.info = ""
        self.output_dir = ""
        self.output_files = None
        self.source_path = ""
        self.stage = "starting"
        self.stage_done = 0
        self.stage_total = 1
        self._cancelling = False

    @property
    def is_running(self):
        return False

    def start(self, source_path, glossary_path, cfg, **kwargs):
        self.source_path = source_path
        self.calls.append({"source_path": source_path, "glossary_path": glossary_path,
                           "target_language": cfg.target_language, "no_translate": cfg.no_translate, **kwargs})


class UIServicePreflightTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.directory = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        for name in ("profiles", "assets"):
            (self.directory / name).symlink_to(ROOT / name, target_is_directory=True)
        self.config = self.directory / "config.json"
        self.config.write_text(json.dumps({
            "model": "gemini-3.1-flash-lite", "profile": "xiuxiu", "api_base": "https://fixture.example/v1",
            "source_language": "en", "target_language": "zh-Hans",
            "ner_use_main": True, "embedding_use_main": True, "detect_use_main": True,
        }))
        models = self.directory / "models.json"
        models.write_text(json.dumps({"custom": ["deepseek-v4-flash"], "disabled_presets": []}))
        self.stack.enter_context(patch.multiple(backend, ROOT=self.directory, CONFIG_FILE=self.config,
                                                MODELS_FILE=models, ProcessingTask=FakeTask,
                                                test_api_connection=self.probe))
        self.stack.enter_context(patch.object(headers, "CACHE_FILE", self.directory / "headers.json"))
        self.stack.enter_context(patch.object(headers, "_ai_detect", side_effect=headers.HeaderDetectionError(
            "http_400", "表头识别服务返回 HTTP 400")))
        self.stack.enter_context(patch.dict(os.environ, {"OPENAI_API_KEY": "ui-preflight-fixture-key"}))
        self.api_calls = []
        FakeTask.calls = []
        self.source = workbook(pd.DataFrame({"EN": ["Moonkeep welcomes the traveler."]}))
        self.glossary = workbook(pd.DataFrame({"Date": ["2026-11-10"], "EN": ["Moonkeep"], "FR": ["Fort-de-Lune"]}))

    def tearDown(self):
        for call in FakeTask.calls:
            source = Path(call["source_path"])
            if self.directory not in source.parents:
                shutil.rmtree(source.parent, ignore_errors=True)

    def probe(self, cfg, service="main"):
        settings = backend.resolve_service_settings(cfg, service)
        self.api_calls.append(service)
        bad_embedding = service == "embedding" and settings.api_base == "https://api.deepseek.com"
        bad_ner = service == "ner" and settings.api_base == "https://api.deepseek.com" and settings.model.startswith("gemini-")
        if bad_embedding or bad_ner:
            return False, f"{backend.SERVICE_LABELS[service]}请求失败（HTTP 404；模型：{settings.model}；地址：{settings.api_base}）"
        return True, f"{backend.SERVICE_LABELS[service]}连接成功"

    def app(self):
        source = (ROOT / "ui" / "app.py").read_text().replace(
            "ROOT = Path(__file__).parent.parent", f"ROOT = Path({str(self.directory)!r})", 1)
        return AppTest.from_string(source, default_timeout=15).run()

    @staticmethod
    def button(at, label=None, key=None):
        return next(item for item in at.button if (item.label == label if key is None else item.key == key))

    def switch_to_deepseek(self, at):
        at.radio[0].set_value("设置").run()
        next(item for item in at.text_input if item.label == "API 服务地址（Base URL）").set_value("https://api.deepseek.com")
        next(item for item in at.selectbox if item.label == "当前使用的模型").set_value("deepseek-v4-flash")
        at.run()

    def upload(self, at, glossary=True):
        at.radio[0].set_value("提取术语").run()
        at.file_uploader[0].upload("source_EN.xlsx", self.source, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").run()
        if glossary:
            at.file_uploader[1].upload("glossary_EN-FR.xlsx", self.glossary, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").run()

    def select_reference_columns(self, at):
        next(item for item in at.selectbox if item.label == "英语术语原文列").set_value(1)
        next(item for item in at.selectbox if item.label == "简体中文术语译文列").set_value(2)
        at.run()

    def test_provider_change_is_visible_and_chat_model_can_be_reused(self):
        at = self.app()
        self.switch_to_deepseek(at)
        self.assertTrue(any("辅助模型仍保持" in item.value for item in at.warning))
        self.assertTrue(next(item for item in at.expander if item.label == "辅助 API 服务（可分别配置）").proto.expanded)
        self.assertEqual(at.session_state["cfg"].embedding_model, "text-embedding-3-large")
        self.button(at, key="use_main_model_ner").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["cfg"].ner_model, "deepseek-v4-flash")

    def test_failed_preflight_prevents_worker_and_corrected_config_can_start(self):
        at = self.app()
        self.switch_to_deepseek(at)
        self.button(at, "测试主生成服务连接").click().run()
        self.assertEqual(self.api_calls, ["main"])
        self.button(at, "测试术语相似度匹配（Embedding）连接").click().run()
        self.upload(at)
        self.assertTrue(any("日期或时间" in item.value for item in at.warning))
        self.select_reference_columns(at)
        self.assertTrue(any("法语" in item.value and "简体中文" in item.value for item in at.warning))
        self.assertTrue(self.button(at, "开始提取术语").disabled)
        self.assertFalse(FakeTask.calls)

        # An untested bad configuration must also be caught on the first Start.
        at.session_state["api_test_result_embedding"] = None
        at.run()
        self.assertFalse(self.button(at, "开始提取术语").disabled)
        self.button(at, "开始提取术语").click().run()
        self.assertFalse(at.exception)
        self.assertTrue(self.button(at, "开始提取术语").disabled)
        self.assertFalse(FakeTask.calls)
        self.assertTrue(any("Embedding" in item.value and "HTTP 404" in item.value for item in at.error))

        at.radio[0].set_value("设置").run()
        next(item for item in at.checkbox if item.key == "embedding_use_main_widget").set_value(False).run()
        next(item for item in at.text_input if item.key == "embedding_api_base_widget").set_value("https://embedding-fixture.example/v1")
        next(item for item in at.text_input if item.key == "embedding_api_key_widget").set_value("ui-independent-fixture-key")
        at.run()
        self.button(at, key="use_main_model_ner").click().run()
        at.radio[0].set_value("提取术语").run()
        self.assertFalse(self.button(at, "开始提取术语").disabled)
        self.button(at, "重新检查所需服务").click().run()
        checked = len(self.api_calls)
        self.button(at, "开始提取术语").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(len(FakeTask.calls), 1)
        self.assertEqual(len(self.api_calls), checked, "Successful checks must not be charged repeatedly")
        self.assertEqual(FakeTask.calls[0]["gl_cn_col"], 1)
        self.assertEqual(FakeTask.calls[0]["gl_en_col"], 2)

    def test_source_only_does_not_require_embedding_or_successful_optional_ner(self):
        at = self.app()
        self.switch_to_deepseek(at)
        self.button(at, "测试术语相似度匹配（Embedding）连接").click().run()
        self.upload(at, glossary=False)
        self.assertFalse(self.button(at, "开始提取术语").disabled)
        embedding_checks = self.api_calls.count("embedding")
        self.button(at, "开始提取术语").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(len(FakeTask.calls), 1)
        self.assertEqual(self.api_calls.count("embedding"), embedding_checks)
        self.assertTrue(any("NER 预识别服务不可用" in item.value for item in at.warning))

    def test_manual_columns_survive_settings_and_failed_detection_after_key_change(self):
        at = self.app()
        self.switch_to_deepseek(at)
        self.upload(at)
        self.select_reference_columns(at)
        at.radio[0].set_value("设置").run()
        next(item for item in at.text_input if item.label == "API 密钥").set_value("changed-fixture-key").run()
        at.radio[0].set_value("提取术语").run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["_gl_cn_col"], 1)
        self.assertEqual(at.session_state["_gl_en_col"], 2)
        self.assertTrue(any("已保留你的手动选择" in item.value for item in at.warning))

        # A new file must not inherit the prior file's column indices.
        at.radio[0].set_value("设置").run()
        next(item for item in at.text_input if item.label == "API 密钥").set_value("another-fixture-key").run()
        at.radio[0].set_value("提取术语").run()
        changed = workbook(pd.DataFrame({"FR": ["Fort-de-Lune"], "Date": ["2026-11-10"], "EN": ["Moonkeep"]}))
        at.file_uploader[1].upload("different_reference.xlsx", changed, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").run()
        self.assertEqual(at.session_state["_gl_cn_col"], 0)
        self.assertEqual(at.session_state["_gl_en_col"], 1)

    def test_no_translate_and_empty_reference_do_not_require_embedding(self):
        at = self.app()
        self.switch_to_deepseek(at)
        self.button(at, "测试术语相似度匹配（Embedding）连接").click().run()
        self.upload(at, glossary=False)
        empty = workbook(pd.DataFrame(columns=["EN", "FR"]))
        at.file_uploader[1].upload("empty.xlsx", empty, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").run()
        self.assertFalse(self.button(at, "开始提取术语").disabled)
        at.file_uploader[1].upload("paired.xlsx", self.glossary, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").run()
        self.select_reference_columns(at)
        self.assertTrue(self.button(at, "开始提取术语").disabled)
        next(item for item in at.checkbox if item.key == "_no_translate").set_value(True).run()
        self.assertFalse(self.button(at, "开始提取术语").disabled)
        embedding_checks = self.api_calls.count("embedding")
        self.button(at, "开始提取术语").click().run()
        self.assertEqual(len(FakeTask.calls), 1)
        self.assertEqual(self.api_calls.count("embedding"), embedding_checks)

    def test_identical_reference_columns_are_blocked(self):
        at = self.app()
        self.upload(at)
        next(item for item in at.selectbox if item.label == "英语术语原文列").set_value(1)
        next(item for item in at.selectbox if item.label == "简体中文术语译文列").set_value(1)
        at.run()
        self.assertTrue(any("不能选择同一列" in item.value for item in at.error))
        self.assertTrue(self.button(at, "开始提取术语").disabled)

    def test_resume_runs_required_checks_before_starting_a_worker(self):
        data = json.loads(self.config.read_text())
        data.update({"api_base": "https://api.deepseek.com", "model": "deepseek-v4-flash"})
        self.config.write_text(json.dumps(data))
        checkpoint = self.directory / "output" / "_checkpoints" / "resume_fixture"
        checkpoint.mkdir(parents=True)
        (checkpoint / "checkpoint.json").write_text(json.dumps({"chunk_idx": 1, "total_chunks": 2, "terms": []}))
        metadata = {"profile": "xiuxiu", "model": "deepseek-v4-flash", "source_language": "en", "target_language": "fr",
                    "src_col": 0, "gl_cn_col": 1, "gl_en_col": 2, "no_translate": False}
        (checkpoint / "run_meta.json").write_text(json.dumps(metadata))
        (checkpoint / "source.xlsx").write_bytes(self.source)
        (checkpoint / "glossary.xlsx").write_bytes(self.glossary)
        at = self.app()
        self.button(at, "继续任务").click().run()
        self.assertFalse(at.exception)
        self.assertIn("embedding", self.api_calls)
        self.assertFalse(FakeTask.calls)
        self.assertTrue(any("Embedding" in item.value for item in at.error))
        metadata["no_translate"] = True
        (checkpoint / "run_meta.json").write_text(json.dumps(metadata))
        at.run()
        embedding_checks = self.api_calls.count("embedding")
        self.button(at, "继续任务").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(len(FakeTask.calls), 1)
        self.assertEqual(self.api_calls.count("embedding"), embedding_checks)
        self.assertTrue(FakeTask.calls[0]["no_translate"])

        # Old invalid checkpoint mappings cannot bypass the new column guard.
        metadata["gl_en_col"] = metadata["gl_cn_col"]
        (checkpoint / "run_meta.json").write_text(json.dumps(metadata))
        at.run()
        self.button(at, "继续任务").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(len(FakeTask.calls), 1)
        self.assertTrue(any("不能选择同一列" in item.value for item in at.error))


if __name__ == "__main__":
    unittest.main()
