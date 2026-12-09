"""客户端 IP 提取：Nginx 反代场景下 request.client.host 是容器网桥 IP，
必须从 X-Forwarded-For / X-Real-IP 读取真实来源，否则审计日志全部失真。

API 仅绑定 127.0.0.1 且由同机 Nginx 反代，这两个头由 Nginx 覆盖写入，可信。
"""
from fastapi import Request

_FORWARDED_FALLBACK = ""


def client_ip(request: Request | None) -> str:
    if request is None or request.client is None:
        return _FORWARDED_FALLBACK
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        first = xff.split(",", 1)[0].strip()
        if first:
            return first[:64]
    real = request.headers.get("x-real-ip", "").strip()
    if real:
        return real[:64]
    return (request.client.host or "")[:64]
