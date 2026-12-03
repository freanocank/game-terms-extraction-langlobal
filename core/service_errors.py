"""Actionable API errors shared by connection checks and the native pipeline."""

from urllib.parse import urlsplit, urlunsplit


SERVICE_LABELS = {
    "main": "主生成服务",
    "ner": "人名/地名预识别（NER）服务",
    "embedding": "术语相似度匹配（Embedding）服务",
    "detect": "表头识别服务",
}


def safe_service_url(base_url: str) -> str:
    """Show the endpoint without URL credentials, query parameters or fragments."""
    try:
        parts = urlsplit(base_url.strip())
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return "未设置有效的 HTTP(S) 地址"
        host = parts.hostname
        if ":" in host:
            host = f"[{host}]"
        port = f":{parts.port}" if parts.port else ""
        return urlunsplit((parts.scheme, host + port, parts.path.rstrip("/"), "", ""))
    except ValueError:
        return "未设置有效的 HTTP(S) 地址"


def format_service_error(service: str, base_url: str, model: str,
                         error: Exception, secrets=()) -> str:
    status = getattr(error, "status_code", None)
    status_text = f"；HTTP {status}" if status else ""
    detail = f"{type(error).__name__}: {error}"
    if base_url:
        detail = detail.replace(base_url, safe_service_url(base_url))
    if status in {401, 403}:
        action = "请核对该服务的 API 密钥与访问权限。"
    elif service == "embedding":
        action = "请在设置的辅助 API 服务中配置支持此向量模型的地址和对应密钥，再测试连接。"
    else:
        action = "请核对该服务的地址和模型 ID，确认供应商支持该模型后重新测试。"
    message = (
        f"{SERVICE_LABELS[service]}请求失败"
        f"（地址：{safe_service_url(base_url)}；模型：{model or '未设置'}{status_text}）。"
        f"{action}\n原始错误：{detail}"
    )
    for secret in secrets:
        if secret:
            message = message.replace(secret, "***")
    return message


class ServiceRequestError(RuntimeError):
    def __init__(self, service: str, base_url: str, model: str,
                 error: Exception, secrets=()):
        self.service = service
        self.status_code = getattr(error, "status_code", None)
        super().__init__(format_service_error(service, base_url, model, error, secrets))
