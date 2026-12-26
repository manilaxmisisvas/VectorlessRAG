"""Private entry point for the Vercel gateway. Local runs use main:app."""

import os
import re
from hmac import compare_digest

from core import data, workspace
from main import app as local_app, initialize_workspace
from starlette.responses import Response

token = os.environ["VLRAG_GATEWAY_TOKEN"].encode()
if not token:
    raise RuntimeError("Missing gateway token")

initialized = set()


async def app(scope, receive, send):
    if scope["type"] != "http":
        return await local_app(scope, receive, send)
    headers = dict(scope["headers"])
    if not compare_digest(headers.pop(b"x-vlrag-token", b""), token):
        return await Response(status_code=403)(scope, receive, send)
    # The gateway verifies the browser origin and supplies the visitor ID.
    headers[b"host"] = b"localhost"
    scope = {**scope, "headers": list(headers.items())}
    visitor = headers.pop(b"x-vlrag-visitor", b"")
    if not visitor and scope["path"] == "/api/health" and scope["method"] == "GET":
        return await local_app(scope, receive, send)
    if not re.fullmatch(rb"[a-f0-9]{64}", visitor):
        return await Response(status_code=403)(scope, receive, send)

    folder = data / visitor.decode()
    if folder not in initialized and not folder.exists():
        # First visits can read the empty cloud template without allocating
        # a database on the drive until a visitor actually creates content.
        if scope["method"] in ("GET", "HEAD"):
            return await local_app(scope, receive, send)
        folder.mkdir()
    current = workspace.set(folder)
    try:
        if folder not in initialized:
            initialize_workspace()
            initialized.add(folder)
        await local_app(scope, receive, send)
    finally:
        workspace.reset(current)
