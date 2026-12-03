#!/usr/bin/env python3
import asyncio
import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path

from openai import AsyncOpenAI
from config import EXTRACTOR_CONFIG, get_token_param_name, is_deepseek_chat_model
from config_template import DEFAULT_API_BASE
from core.request_cache import RequestCache, fingerprint
from core.responses import chat_content, json_object, response_usage, validate_terms
from core.retry import retry_async
from core.voting import collect_llm_votes, normalize_response_terms


class LLMExtractor:
    CACHE_SCHEMA = 5

    def __init__(self, api_key: str, base_url: str = DEFAULT_API_BASE,
                 base_dir: str = "output", cache_dir: str = "", validation_retries: int = 0):
        self.async_client = AsyncOpenAI(
            api_key=api_key, base_url=base_url,
            timeout=EXTRACTOR_CONFIG["timeout"], max_retries=0,
        )
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        session_ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self._exchange_log_file = self.base_dir / f"api_log_{session_ts}.jsonl"
        self._log_fh = self._exchange_log_file.open("a", encoding="utf-8")
        self._log_lock = threading.Lock()
        self._cache = RequestCache(cache_dir, "extraction")
        self.validation_retries = max(0, int(validation_retries))
        self._runner = asyncio.Runner()
        self.logger = logging.getLogger("pipeline")

    def run_sync(self, coroutine):
        return self._runner.run(coroutine)

    def close(self):
        try:
            self._runner.run(self.async_client.close())
        finally:
            self._runner.close()
            self._log_fh.close()

    def _log_exchange(self, custom_id, messages, raw_content, usage, model, error=""):
        entry = {
            "timestamp": datetime.now().isoformat(), "custom_id": custom_id,
            "model": model, "messages": messages, "response": raw_content,
            "usage": usage, "error": error,
        }
        with self._log_lock:
            serialized = json.dumps(entry, ensure_ascii=False)
            self._log_fh.write((serialized.replace(self._api_key, "***") if self._api_key else serialized) + "\n")
            self._log_fh.flush()

    async def _process_single_text_async(self, text, custom_id, semaphore, system_prompt,
                                         user_prompt, model, temperature, max_tokens, source_file, records=None):
        params = self._build_api_params(system_prompt, user_prompt, model, temperature, max_tokens)
        key = fingerprint({"schema": self.CACHE_SCHEMA, "provider": self.base_url, "text": text, "params": params})
        cached = self._cache.load(key)
        if isinstance(cached, dict) and not cached.get("error"):
            try:
                validate_terms(cached.get("extracted_terms"))
                if records is not None:
                    cached = normalize_response_terms(
                        {**cached, "source_file": source_file}, records,
                        repair_rows=True, drop_unmatched=True,
                    )
                    collect_llm_votes([[cached]], {source_file: records})
            except ValueError:
                pass
            else:
                self.logger.info("[%s] cache hit", custom_id)
                return {**cached, "custom_id": custom_id, "source_file": source_file}
        async with semaphore:
            validation_retries = 0
            network_fallback = False
            json_mode_fallback = False
            while True:
                async def request():
                    return await self.async_client.chat.completions.create(**params)
                try:
                    response = await retry_async(request, max_attempts=5, initial_delay=2, tag=f"[{custom_id}]")
                except Exception as exc:
                    if self._is_json_mode_unsupported(exc) and not json_mode_fallback:
                        json_mode_fallback = True
                        params = {key: value for key, value in params.items() if key != "response_format"}
                        key = fingerprint({
                            "schema": self.CACHE_SCHEMA,
                            "provider": self.base_url,
                            "text": text,
                            "params": params,
                        })
                        self.logger.warning(
                            "[%s] provider rejected response_format; retrying once without JSON mode",
                            custom_id,
                        )
                        continue
                    if temperature != 0 and not network_fallback:
                        network_fallback = True
                        params = {**params, "temperature": 0}
                        fallback_key = fingerprint({
                            "schema": self.CACHE_SCHEMA,
                            "provider": self.base_url,
                            "text": text,
                            "params": params,
                        })
                        key = fallback_key
                        fallback = self._cache.load(fallback_key)
                        if isinstance(fallback, dict) and not fallback.get("error"):
                            try:
                                validate_terms(fallback.get("extracted_terms"))
                                if records is not None:
                                    fallback = normalize_response_terms(
                                        {**fallback, "source_file": source_file}, records,
                                        repair_rows=True, drop_unmatched=True,
                                    )
                                    collect_llm_votes([[fallback]], {source_file: records})
                            except ValueError:
                                fallback = None
                            else:
                                self.logger.warning("[%s] network failure; reusing validated temperature-0 cache", custom_id)
                                return {**fallback, "custom_id": custom_id, "source_file": source_file}
                        self.logger.warning("[%s] network failure; retrying at temperature 0", custom_id)
                        continue
                    result = self._create_error_result(custom_id, model, source_file, f"{type(exc).__name__}: {exc}")
                    self._log_exchange(custom_id, params["messages"], "", {}, model, result["error"])
                    return result
                result = self._process_api_response(response, custom_id, model, source_file)
                validation_error = result.get("error", "")
                if records is not None and not result.get("error"):
                    try:
                        result = normalize_response_terms(
                            result, records, repair_rows=True, drop_unmatched=True,
                        )
                        if result.get("row_repairs"):
                            self.logger.warning(
                                "[%s] repaired %s source row bindings deterministically",
                                custom_id, len(result["row_repairs"]),
                            )
                        if result.get("row_drops"):
                            self.logger.warning(
                                "[%s] dropped %s terms without an exact source span",
                                custom_id, len(result["row_drops"]),
                            )
                        collect_llm_votes([[result]], {source_file: records})
                    except ValueError as exc:
                        validation_error = str(exc)
                        result["error"] = validation_error.replace(self._api_key, "***") if self._api_key else validation_error
                raw = str(response)
                if getattr(response, "choices", None):
                    raw = getattr(getattr(response.choices[0], "message", None), "content", raw)
                self._log_exchange(custom_id, params["messages"], raw, result["usage"], model, result.get("error", ""))
                if not result.get("error"):
                    self._cache.save(key, result)
                    return result
                if validation_error and validation_retries < self.validation_retries:
                    validation_retries += 1
                    retry_reason = (
                        "上一版回复不是合法 JSON；字符串中的双引号必须按 JSON 规则转义，"
                        "source_quote 必须只填写与 term 完全相同的文本，不要附带上下文引号。"
                        if result.get("extracted_terms") is None
                        else "上一版输出包含无法在对应 source_index 的原文中逐字命中的术语。"
                    )
                    params = self._build_api_params(
                        system_prompt,
                        user_prompt + f"\n\n【输出校验重试】{retry_reason}"
                        f"这是第 {validation_retries} 次校正；term 和 source_quote 必须来自同一 source_index 的连续原文片段，"
                        "不得改写、拆分、推断或拼接；无法逐字命中的候选请直接省略。只输出完整 JSON。",
                        model, temperature, max_tokens,
                    )
                    self.logger.warning(
                        "[%s] source-grounding validation failed; retrying (%s/%s)",
                        custom_id, validation_retries, self.validation_retries,
                    )
                    continue
                return result

    def _build_api_params(self, system_prompt, user_prompt, model, temperature, max_tokens):
        params = {
            "model": model,
            "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            "temperature": temperature, get_token_param_name(model): max_tokens,
            "response_format": {"type": "json_object"},
        }
        if is_deepseek_chat_model(model):
            params["extra_body"] = {"thinking": {"type": "disabled"}}
        return params

    @staticmethod
    def _is_json_mode_unsupported(exc):
        """Detect a provider rejecting response_format without retrying the same request."""
        status = getattr(exc, "status_code", None)
        message = str(exc).lower()
        return status in (400, 404, 422) and "response_format" in message

    def _process_api_response(self, response, custom_id, model, source_file):
        try:
            terms = self._parse_json_response(chat_content(response))
            return {
                "custom_id": custom_id, "extracted_terms": terms, "usage": response_usage(response),
                "model": getattr(response, "model", model), "source_file": source_file,
                "created": int(time.time()),
            }
        except ValueError as exc:
            self.logger.error("[%s] invalid response: %s", custom_id, exc)
            return self._create_error_result(
                custom_id, model, source_file, str(exc), usage=response_usage(response),
            )

    def _parse_json_response(self, content):
        return validate_terms(json_object(content))

    def _create_error_result(self, custom_id, model, source_file, error_msg, usage=None):
        if self._api_key:
            error_msg = error_msg.replace(self._api_key, "***")
        return {
            "custom_id": custom_id, "error": error_msg, "extracted_terms": None,
            "usage": usage or {"total_tokens": 0}, "model": model, "source_file": source_file,
            "created": int(time.time()),
        }

    async def run_batch_async(self, texts, system_prompt, user_prompts, model, temperature,
                              max_tokens, max_concurrent, source_files, batch_id="", progress=None,
                              semaphore=None, records=None):
        if max_concurrent < 1:
            raise ValueError("并发数必须大于 0")
        semaphore = semaphore if semaphore is not None else asyncio.Semaphore(max_concurrent)
        tasks = [
            asyncio.create_task(self._process_single_text_async(
                text, f"{batch_id}_t{i}" if batch_id else f"term-extraction-{i + 1}",
                semaphore, system_prompt, user_prompts[i], model, temperature, max_tokens,
                source_files[i] if source_files else "",
                records[i] if records is not None else None,
            ))
            for i, text in enumerate(texts)
        ]
        results = []
        try:
            for done, coro in enumerate(asyncio.as_completed(tasks), 1):
                results.append(await coro)
                if progress:
                    progress(done, len(tasks))
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        return results

    def process_batch_concurrent(self, texts, system_prompt=None, user_prompts=None,
                                 model="gpt-4-turbo-preview", temperature=0.1, max_tokens=4096,
                                 max_concurrent=10, source_files=None, batch_id=""):
        if not texts:
            return []
        try:
            results = self.run_sync(self.run_batch_async(
                texts, system_prompt, user_prompts or [""] * len(texts), model, temperature,
                max_tokens, max_concurrent, source_files or [], batch_id,
            ))
            return sorted(results, key=lambda item: item["custom_id"])
        finally:
            self.close()
