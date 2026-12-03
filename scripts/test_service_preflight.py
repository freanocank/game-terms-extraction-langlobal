#!/usr/bin/env python3
"""Offline fault-isolation checks for preflight, service errors and column review."""

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import httpx
import pandas as pd
from openai import OpenAI

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.embed_store import EmbedStore
from core.service_errors import ServiceRequestError, format_service_error
from ui.column_checks import reference_needs_embedding, review_column_mapping
from ui.service_checks import (
    check_run_services, current_test_result, inherited_service_changes,
    service_signature, test_result_key,
)
from ui.ui_backend import RunConfig, resolve_service_settings, test_api_connection


class ServicePreflightTests(unittest.TestCase):
    def setUp(self):
        self.cfg = RunConfig(api_key="fixture-main-key", api_base="https://primary.example/v1", model="main-model")
        self.calls = []
        self.outcomes = {"main": True, "embedding": True, "ner": True}
        self.state = {}

    def probe(self, cfg, service):
        self.calls.append(service)
        return self.outcomes[service], f"{service} fixture result"

    def run_checks(self, needs_embedding=False, force=False):
        return check_run_services(self.cfg, needs_embedding, self.state,
                                  resolve_service_settings, self.probe, force=force)

    def test_only_needed_services_are_probed_and_successes_are_reused(self):
        self.assertTrue(self.run_checks())
        self.assertCountEqual(self.calls, ["main", "ner"])
        self.assertTrue(self.run_checks())
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(self.run_checks(needs_embedding=True))
        self.assertEqual(self.calls.count("embedding"), 1)
        self.assertEqual(self.calls.count("main"), 1)

    def test_failed_embedding_is_required_only_for_a_task_that_uses_it(self):
        self.outcomes["embedding"] = False
        self.assertFalse(self.run_checks(needs_embedding=True))
        self.assertTrue(self.run_checks(needs_embedding=False))
        self.assertFalse(self.run_checks(needs_embedding=True))
        self.assertEqual(self.calls.count("embedding"), 1)
        self.outcomes["embedding"] = True
        self.assertTrue(self.run_checks(needs_embedding=True, force=True))

    def test_main_failure_blocks_but_ner_keeps_its_existing_degradation_contract(self):
        self.outcomes["ner"] = False
        self.assertTrue(self.run_checks())
        self.assertFalse(self.state[test_result_key("ner")]["ok"])
        self.outcomes["main"] = False
        self.assertFalse(self.run_checks(force=True))

    def test_config_changes_invalidate_prior_tests_without_persisting_credentials(self):
        self.assertTrue(self.run_checks(needs_embedding=True))
        self.assertNotIn(self.cfg.api_key, json.dumps(self.state))
        for attribute, value in (("api_key", "changed-key"), ("api_base", "https://changed.example/v1"), ("model", "changed-model")):
            setattr(self.cfg, attribute, value)
            self.assertIsNone(current_test_result(self.cfg, "main", self.state, resolve_service_settings))
            self.assertTrue(self.run_checks(needs_embedding=True))
        self.cfg.embedding_model = "changed-embedding"
        self.assertIsNone(current_test_result(self.cfg, "embedding", self.state, resolve_service_settings))

    def test_independent_embedding_credentials_do_not_invalidate_with_main_key(self):
        self.cfg.embedding_use_main = False
        self.cfg.embedding_api_key = "independent-key"
        self.cfg.embedding_api_base = "https://embedding.example/v1"
        before = service_signature(self.cfg, "embedding", resolve_service_settings)
        self.cfg.api_key = "new-main-key"
        self.assertEqual(before, service_signature(self.cfg, "embedding", resolve_service_settings))

    def test_inherited_change_notice_respects_independent_services_and_has_no_secrets(self):
        self.cfg.embedding_use_main = False
        self.cfg.embedding_api_key = "independent-key"
        self.cfg.embedding_api_base = "https://embedding.example/v1"
        after = replace(self.cfg, api_base="https://api.deepseek.com")
        changes = inherited_service_changes(self.cfg, after, resolve_service_settings)
        self.assertEqual(len(changes), 2)
        self.assertTrue(all("Embedding" not in change for change in changes))
        self.assertNotIn(self.cfg.api_key, str(changes))

    def test_native_embedding_error_names_the_service_endpoint_model_and_status(self):
        secret = "fixture-secret-must-be-redacted"
        raw_url = f"https://user:password@embedding.example/v1?token={secret}"

        def reject(request):
            return httpx.Response(404, json={"error": {"message": f"not found {secret} {raw_url}"}})

        client = OpenAI(api_key=secret, base_url="https://embedding.example/v1", max_retries=0,
                        http_client=httpx.Client(transport=httpx.MockTransport(reject)))
        with tempfile.TemporaryDirectory() as temporary:
            store = EmbedStore(str(Path(temporary) / "vectors.db"), secret, raw_url, "text-embedding-3-large")
            with patch.object(store, "_client", return_value=client):
                with self.assertRaises(ServiceRequestError) as captured:
                    store.sync(["Moonkeep"], workers=1)
        message = str(captured.exception)
        for required in ("Embedding", "https://embedding.example/v1", "text-embedding-3-large", "HTTP 404"):
            self.assertIn(required, message)
        for forbidden in (secret, "user:password", "?token="):
            self.assertNotIn(forbidden, message)
        self.assertTrue(client.is_closed())

    def test_connection_check_and_native_error_share_actionable_format(self):
        cfg = replace(self.cfg, embedding_model="text-embedding-3-large")
        real_client = OpenAI

        def factory(**kwargs):
            kwargs["http_client"] = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(404)))
            return real_client(**kwargs)

        with patch("openai.OpenAI", factory):
            ok, message = test_api_connection(cfg, "embedding")
        self.assertFalse(ok)
        self.assertIn("Embedding", message)
        self.assertIn("HTTP 404", message)
        self.assertIn(cfg.api_base, message)

    def test_deepseek_connection_check_disables_thinking_for_a_short_probe(self):
        cfg = replace(self.cfg, model="deepseek-flash")
        bodies = []

        def respond(request):
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"terms": []}'}}]})

        def factory(**kwargs):
            kwargs["http_client"] = httpx.Client(transport=httpx.MockTransport(respond))
            return OpenAI(**kwargs)

        with patch("openai.OpenAI", factory):
            ok, message = test_api_connection(cfg)
        self.assertTrue(ok, message)
        self.assertEqual(bodies[0]["thinking"], {"type": "disabled"})

    def test_authentication_errors_explain_permissions_and_redact_keys(self):
        response = httpx.Response(401, request=httpx.Request("POST", "https://api.example/v1/embeddings"))
        from openai import AuthenticationError
        error = AuthenticationError("rejected fixture-main-key", response=response, body=None)
        message = format_service_error("embedding", self.cfg.api_base, self.cfg.embedding_model, error, (self.cfg.api_key,))
        self.assertIn("HTTP 401", message)
        self.assertIn("权限", message)
        self.assertNotIn(self.cfg.api_key, message)


class ColumnReviewTests(unittest.TestCase):
    def test_date_and_wrong_language_are_visible_without_guessing_unknown_headers(self):
        headers = ["Date", "EN", "FR"]
        errors, warnings = review_column_mapping(headers, 0, 2, "en", "zh-Hans")
        self.assertFalse(errors)
        self.assertTrue(any("日期" in message for message in warnings))
        self.assertTrue(any("法语" in message and "简体中文" in message for message in warnings))
        self.assertEqual(review_column_mapping(["Original", "Translation"], 0, 1, "en", "fr"), ([], []))

    def test_correct_columns_are_quiet_and_identical_columns_are_invalid(self):
        self.assertEqual(review_column_mapping(["Date", "EN", "FR"], 1, 2, "en", "fr"), ([], []))
        errors, _ = review_column_mapping(["EN", "FR"], 0, 0, "en", "fr")
        self.assertTrue(errors)

    def test_embedding_is_not_required_for_an_empty_or_unpaired_reference(self):
        def contents(frame):
            output = BytesIO()
            frame.to_excel(output, index=False)
            return output.getvalue()

        empty = contents(pd.DataFrame(columns=["EN", "FR"]))
        unpaired = contents(pd.DataFrame({"EN": ["Moonkeep"], "FR": [None]}))
        paired = contents(pd.DataFrame({"EN": ["Moonkeep"], "FR": ["Fort-de-Lune"]}))
        self.assertFalse(reference_needs_embedding(None, 0, 1, False))
        self.assertFalse(reference_needs_embedding(empty, 0, 1, False))
        self.assertFalse(reference_needs_embedding(unpaired, 0, 1, False))
        self.assertFalse(reference_needs_embedding(paired, 0, 1, True))
        self.assertTrue(reference_needs_embedding(paired, 0, 1, False))


if __name__ == "__main__":
    unittest.main()
