"""CORS for the public chat API: any origin may ask (preflight is answered for all), the real
check is per request against the bot key's allowed_origins (see chat.resolve_key)."""

ALLOW_HEADERS = "content-type, accept, x-bot-key, x-session-token"


class PublicCORS:
    def __init__(self, app, prefix: str = "/api/v1/"):
        self.app, self.prefix = app, prefix

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith(self.prefix):
            return await self.app(scope, receive, send)
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        origin = headers.get("origin")
        if scope["method"] == "OPTIONS" and origin and "access-control-request-method" in headers:
            await send({"type": "http.response.start", "status": 204, "headers": [
                (b"access-control-allow-origin", origin.encode()), (b"access-control-allow-methods", b"GET, POST, OPTIONS"),
                (b"access-control-allow-headers", ALLOW_HEADERS.encode()), (b"access-control-max-age", b"600"), (b"vary", b"Origin")]})
            await send({"type": "http.response.body", "body": b""})
            return

        async def wrapped(message):
            if message["type"] == "http.response.start" and origin:
                hs = [(k, v) for k, v in message.get("headers", []) if k.lower() not in (b"access-control-allow-origin", b"vary")]
                hs += [(b"access-control-allow-origin", origin.encode()), (b"vary", b"Origin")]
                message = {**message, "headers": hs}
            await send(message)

        await self.app(scope, receive, wrapped)
