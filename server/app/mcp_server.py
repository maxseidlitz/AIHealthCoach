"""MCP server built from the tool registry (brief §12.3, docs/loop/m3-plan.md).

One MCP tool per registry ``Tool`` (registry JSON schema + description). Served over
Streamable HTTP (mounted at ``/mcp`` by ``app.main``, behind ``McpAuthMiddleware``) or over
stdio (``python -m app.mcp_server --stdio``).

SDK notes (``mcp`` 2.x; FastMCP of 1.x was renamed ``MCPServer``, see the migration guide
https://py.sdk.modelcontextprotocol.io/v2/migration/#fastmcp-renamed-to-mcpserver).
The registry already owns schemas and validation, and the tool list must change per request
(``mcp_write_tools``), so this module uses the SDK's low-level ``Server`` with
``on_list_tools`` / ``on_call_tool`` instead of the decorator-based ``MCPServer``:

* ``Server.streamable_http_app(...)`` returns a Starlette app whose lifespan runs
  ``session_manager.run()``; ``StreamableHTTPSessionManager.run()`` may be called only once
  per instance, so every start builds a fresh server (``McpApp.run``).
* ``stateless_http=True`` + ``json_response=True``: no session state, plain JSON replies.
* DNS-rebinding protection (``TransportSecuritySettings``: ``enable_dns_rebinding_protection``,
  ``allowed_hosts``, ``allowed_origins``, checked against the Host/Origin headers) is OFF by
  default: a rebinding attack makes a victim's browser talk to the server under an attacker
  host name, but the browser cannot know the bearer token, and every request without it is
  answered 401 before the SDK sees it, so the default is safe. Setting ``MCP_ALLOWED_HOSTS``
  (comma-separated Host values, ``host`` or ``host:*``) adds the SDK check as defence in depth:
  only these Host headers are served; requests with an ``Origin`` header (browsers) are refused
  because ``allowed_origins`` stays empty (MCP clients such as Claude Desktop send none).
* ``stdio_server()`` + ``Server.run(...)`` for stdio.
Source: https://py.sdk.modelcontextprotocol.io/ and the installed package
(``mcp/server/lowlevel/server.py``, ``mcp/server/streamable_http_manager.py``).

Error texts returned to the client are only ``ToolError`` messages; any other exception is
reduced to a generic text (type name goes to the log, never its message or any values).
"""

from __future__ import annotations

import argparse
import contextlib
import hmac
import json
import logging
from collections.abc import AsyncIterator, Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import anyio
import anyio.to_thread
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.server.transport_security import RequestBodyLimitMiddleware, TransportSecuritySettings
from mcp_types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
)
from mcp_types import Tool as McpTool
from pydantic import SecretStr
from sqlalchemy.orm import Session
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import get_settings, parse_csv
from app.db import session as db_session
from app.tools.registry import REGISTRY, ToolError, call_tool, list_tools
from app.tools.settings import flag_enabled

logger = logging.getLogger(__name__)

SERVER_NAME = "baseline"
MAX_BODY_BYTES = 256 * 1024  # tool arguments are tiny; plan items cap at ~60 entries
MIN_TOKEN_LENGTH = 32  # shorter MCP_TOKEN values count as unset
SessionFactory = Callable[[], Session]


def _default_session_factory() -> Session:
    # Looked up at call time so tests/patches of ``app.db.session.SessionLocal`` apply.
    return db_session.SessionLocal()


def _write_tools_enabled(session: Session) -> bool:
    # Fail closed: anything but a stored True (or the True default) disables write tools.
    return flag_enabled(session, "mcp_write_tools")


def _error_result(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


def _list_tools_sync(factory: SessionFactory) -> list[McpTool]:
    with factory() as session:
        allow_writes = _write_tools_enabled(session)  # evaluated per request
    return [
        McpTool(name=t.name, description=t.description, input_schema=t.json_schema())
        for t in list_tools(include_writes=allow_writes)
    ]


def _call_tool_sync(
    factory: SessionFactory, name: str, arguments: dict[str, Any]
) -> CallToolResult:
    tool = REGISTRY.get(name)
    try:
        with factory() as session:  # fresh session per call
            allow_writes = _write_tools_enabled(session)
            result = call_tool(session, name, arguments, datetime.now(UTC), allow_writes)
            if tool is not None and tool.writes:
                session.commit()  # only write tools commit
    except ToolError as exc:
        return _error_result(str(exc))
    except Exception as exc:
        # Never leak details (may contain health values); type name only.
        logger.error("MCP tool %s failed: %s", name[:64], type(exc).__name__)
        return _error_result("Interner Fehler beim Ausführen des Tools.")
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
        structured_content=result,
    )


def build_server(session_factory: SessionFactory | None = None) -> Server[Any]:
    """Low-level MCP server whose tools come from the registry."""
    factory = session_factory or _default_session_factory

    async def on_list_tools(_ctx: Any, _params: PaginatedRequestParams | None) -> ListToolsResult:
        tools = await anyio.to_thread.run_sync(_list_tools_sync, factory)
        return ListToolsResult(tools=tools)

    async def on_call_tool(_ctx: Any, params: CallToolRequestParams) -> CallToolResult:
        return await anyio.to_thread.run_sync(
            _call_tool_sync, factory, params.name, dict(params.arguments or {})
        )

    return Server(SERVER_NAME, on_list_tools=on_list_tools, on_call_tool=on_call_tool)


class McpAuthMiddleware:
    """Bearer ``MCP_TOKEN`` check before anything else touches the request.

    503 if the token is unset or shorter than ``MIN_TOKEN_LENGTH``, 401 (+ ``WWW-Authenticate``)
    if missing or wrong.
    Applies to every path below the mount; the token is read per request.
    """

    def __init__(self, app: ASGIApp, token_provider: Callable[[], SecretStr | None] | None = None):
        self.app = app
        self._token_provider = token_provider or (lambda: get_settings().mcp_token)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        secret = self._token_provider()
        token = secret.get_secret_value() if secret is not None else ""
        if len(token) < MIN_TOKEN_LENGTH:
            response: Response = JSONResponse({"detail": "MCP is not configured"}, status_code=503)
            await response(scope, receive, send)
            return
        header = Request(scope).headers.get("authorization", "")
        scheme, _, supplied = header.partition(" ")
        supplied = supplied.strip()
        if scheme.lower() != "bearer" or not hmac.compare_digest(supplied.encode(), token.encode()):
            # Metadata only: never log headers or the supplied token.
            client = scope.get("client")
            logger.warning(
                "MCP auth failed: client=%s path=%r",
                client[0] if client else "unknown",
                str(scope.get("path", ""))[:200],
            )
            response = JSONResponse(
                {"detail": "Unauthorized"},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="baseline-mcp"'},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


class _McpTransport:
    """Streamable HTTP transport; a fresh server/session manager per ``run()``."""

    def __init__(self, session_factory: SessionFactory | None) -> None:
        self._factory = session_factory
        self._inner: ASGIApp | None = None

    @contextlib.asynccontextmanager
    async def run(self) -> AsyncIterator[None]:
        server = build_server(self._factory)
        hosts = parse_csv(get_settings().mcp_allowed_hosts)
        security = (
            TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts)
            if hosts
            else TransportSecuritySettings(enable_dns_rebinding_protection=False)
        )
        starlette_app = server.streamable_http_app(
            streamable_http_path="/",
            stateless_http=True,
            json_response=True,
            max_request_body_size=MAX_BODY_BYTES,
            transport_security=security,
        )
        async with server.session_manager.run():
            self._inner = starlette_app
            try:
                yield
            finally:
                self._inner = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        inner = self._inner
        if inner is None:
            await JSONResponse({"detail": "MCP server not running"}, status_code=503)(
                scope, receive, send
            )
            return
        # Starlette Mount keeps the full path and sets root_path; the inner app serves "/".
        path = scope["path"]
        root = scope.get("root_path", "")
        rest = path[len(root) :] if root and path.startswith(root) else path
        if rest == "/mcp" or rest.startswith("/mcp/"):
            rest = rest[len("/mcp") :]
        inner_scope = dict(scope, path=rest or "/", root_path="")
        await inner(inner_scope, receive, send)


class McpApp:
    """ASGI app for ``/mcp``: auth -> body limit -> MCP Streamable HTTP.

    ``run()`` must be active while serving (``app.main`` enters it in its lifespan); the
    ASGI ``lifespan`` scope is also handled so the app can run standalone under uvicorn.
    """

    def __init__(
        self,
        session_factory: SessionFactory | None = None,
        token_provider: Callable[[], SecretStr | None] | None = None,
    ) -> None:
        self._transport = _McpTransport(session_factory)
        self._app: ASGIApp = McpAuthMiddleware(
            RequestBodyLimitMiddleware(self._transport, MAX_BODY_BYTES), token_provider
        )

    def run(self) -> contextlib.AbstractAsyncContextManager[None]:
        return self._transport.run()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
            return
        await self._app(scope, receive, send)

    async def _lifespan(self, receive: Receive, send: Send) -> None:
        message: Message = await receive()
        if message["type"] != "lifespan.startup":  # pragma: no cover
            return
        try:
            async with self.run():
                await send({"type": "lifespan.startup.complete"})
                await receive()  # lifespan.shutdown
        except Exception as exc:  # pragma: no cover
            await send({"type": "lifespan.startup.failed", "message": type(exc).__name__})
            return
        await send({"type": "lifespan.shutdown.complete"})


def create_mcp_app(
    session_factory: SessionFactory | None = None,
    token_provider: Callable[[], SecretStr | None] | None = None,
) -> McpApp:
    """ASGI app serving MCP over Streamable HTTP (mount at ``/mcp``)."""
    return McpApp(session_factory, token_provider)


async def _run_stdio(session_factory: SessionFactory | None) -> None:
    server = build_server(session_factory)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.mcp_server", description=__doc__)
    parser.add_argument("--stdio", action="store_true", help="serve MCP over stdin/stdout")
    args = parser.parse_args(argv)
    if not args.stdio:
        parser.error("only --stdio is supported here; HTTP is served at /mcp by the API")
    anyio.run(_run_stdio, None)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
