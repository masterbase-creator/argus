"""A remote MCP server that requires an OAuth sign-in, for the tests. Runs in a thread on a free port.

It is its own authorization server: dynamic client registration, PKCE, refresh tokens. /authorize approves at once
and redirects straight back to the client with a code, the way a real provider does after you click Allow.
Access tokens last ACCESS_TTL seconds, so tests can see a refresh happen.
"""

from __future__ import annotations

import secrets
import socket
import threading
import time

from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams, RefreshToken,
                                      construct_redirect_uri)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.mcpserver import MCPServer
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken


class Provider:
    def __init__(self):
        self.clients: dict[str, OAuthClientInformationFull] = {}
        self.codes: dict[str, AuthorizationCode] = {}
        self.access: dict[str, AccessToken] = {}
        self.refresh: dict[str, RefreshToken] = {}
        self.access_ttl = 3600
        self.issued = 0
        self.refreshed = 0

    async def get_client(self, client_id):
        return self.clients.get(client_id)

    async def register_client(self, client_info):
        self.clients[client_info.client_id] = client_info

    async def authorize(self, client, params: AuthorizationParams) -> str:
        code = secrets.token_urlsafe(24)
        self.codes[code] = AuthorizationCode(code=code, scopes=params.scopes or ["read"], expires_at=time.time() + 300,
                                             client_id=client.client_id, code_challenge=params.code_challenge,
                                             redirect_uri=params.redirect_uri, resource=params.resource,
                                             redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly)
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)

    async def load_authorization_code(self, client, authorization_code):
        return self.codes.get(authorization_code)

    def _issue(self, client_id, scopes, resource) -> OAuthToken:
        self.issued += 1
        at, rt = "at_" + secrets.token_urlsafe(16), "rt_" + secrets.token_urlsafe(16)
        self.access[at] = AccessToken(token=at, client_id=client_id, scopes=scopes, resource=resource,
                                      expires_at=int(time.time() + self.access_ttl))
        self.refresh[rt] = RefreshToken(token=rt, client_id=client_id, scopes=scopes, resource=resource)
        return OAuthToken(access_token=at, expires_in=self.access_ttl, refresh_token=rt, scope=" ".join(scopes))

    async def exchange_authorization_code(self, client, authorization_code):
        self.codes.pop(authorization_code.code, None)
        return self._issue(client.client_id, authorization_code.scopes, authorization_code.resource)

    async def load_refresh_token(self, client, refresh_token):
        return self.refresh.get(refresh_token)

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        self.refresh.pop(refresh_token.token, None)
        self.refreshed += 1
        return self._issue(client.client_id, refresh_token.scopes, refresh_token.resource)

    async def load_access_token(self, token):
        t = self.access.get(token)
        if t and t.expires_at and t.expires_at < time.time():
            return None
        return t

    async def revoke_token(self, token):
        self.access.pop(getattr(token, "token", ""), None)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start():
    """Start the server; returns (url, provider, stop)."""
    import uvicorn

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    provider = Provider()
    server = MCPServer("oauth-fixture", auth_server_provider=provider, auth=AuthSettings(
        issuer_url=base, resource_server_url=f"{base}/mcp", validate_token_resource=False,
        client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=["read"], default_scopes=["read"]),
        required_scopes=["read"]))

    @server.tool(annotations={"readOnlyHint": True})
    def secret_number() -> str:
        """Return the number only signed-in users may see."""
        return "42"

    app = server.streamable_http_app()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)

    def stop():
        srv.should_exit = True

    return f"{base}/mcp", provider, stop
