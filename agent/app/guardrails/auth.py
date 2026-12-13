"""Optional bearer-token authentication between the services.

When ``INTERNAL_AUTH_TOKEN`` is set, the A2A agents and MCP servers reject
requests without ``Authorization: Bearer <token>``, and every internal client
(API gateway, monitor, orchestrator, specialist agents) sends it. Health and
agent-card discovery endpoints stay public for container health checks.
"""
import hmac
import json
import os

PUBLIC_PATH_PREFIXES = ("/health", "/.well-known/")


def internal_token() -> str | None:
    return os.getenv("INTERNAL_AUTH_TOKEN") or None


def auth_headers() -> dict[str, str]:
    token = internal_token()
    return {"Authorization": f"Bearer {token}"} if token else {}


class InternalAuthMiddleware:
    """Pure ASGI middleware, so streaming MCP and A2A responses are untouched."""

    def __init__(self, app, token: str):
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path", "").startswith(PUBLIC_PATH_PREFIXES):
            await self.app(scope, receive, send)
            return
        provided = dict(scope.get("headers") or []).get(b"authorization", b"")
        if hmac.compare_digest(provided, self.expected):
            await self.app(scope, receive, send)
            return
        body = json.dumps({"error": "unauthorized"}).encode()
        await send({
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        })
        await send({"type": "http.response.body", "body": body})


def protect_app(app) -> None:
    """Require the internal token on ``app`` when one is configured."""
    token = internal_token()
    if token:
        app.add_middleware(InternalAuthMiddleware, token=token)
