"""Configuration-aware preflight checks without Streamlit or persistent credentials."""

import hashlib
from concurrent.futures import ThreadPoolExecutor

from core.service_errors import SERVICE_LABELS, safe_service_url


def service_signature(cfg, service: str, resolve_settings) -> str:
    settings = resolve_settings(cfg, service)
    payload = "\0".join((settings.api_key, settings.api_base, settings.model))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def test_result_key(service: str) -> str:
    return "api_test_result" if service == "main" else f"api_test_result_{service}"


def current_test_result(cfg, service: str, state, resolve_settings):
    result = state.get(test_result_key(service))
    if isinstance(result, dict) and result.get("signature") == service_signature(cfg, service, resolve_settings):
        return result
    return None


def required_services(needs_embedding: bool) -> tuple[str, ...]:
    return ("main", "embedding") if needs_embedding else ("main",)


def check_run_services(cfg, needs_embedding: bool, state, resolve_settings,
                       test_connection, force: bool = False) -> bool:
    """Probe only changed/untested services; NER remains explicitly degradable."""
    required = required_services(needs_embedding)
    services = (*required, "ner")
    pending = [service for service in services
               if force or current_test_result(cfg, service, state, resolve_settings) is None]

    def probe(service):
        ok, message = test_connection(cfg, service)
        return service, {
            "signature": service_signature(cfg, service, resolve_settings),
            "ok": ok, "message": message,
        }

    if pending:
        # No Streamlit state is accessed from a worker thread.
        with ThreadPoolExecutor(max_workers=len(pending)) as pool:
            results = list(pool.map(probe, pending))
        for service, result in results:
            state[test_result_key(service)] = result
    return all(current_test_result(cfg, service, state, resolve_settings)["ok"] for service in required)


def inherited_service_changes(before, after, resolve_settings) -> list[str]:
    """Report effective inherited changes without changing dedicated model choices."""
    changed = []
    for service in ("ner", "embedding", "detect"):
        old = resolve_settings(before, service)
        new = resolve_settings(after, service)
        if (old.api_key, old.api_base) != (new.api_key, new.api_base):
            changed.append(
                f"{SERVICE_LABELS[service]}：{safe_service_url(new.api_base)} · 模型 {new.model}"
            )
    return changed
