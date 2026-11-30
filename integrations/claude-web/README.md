# Claude Web via a remote Streamable HTTP MCP server

This repository ships `variants/http/tuya_http.py`, a stdlib-only Streamable
HTTP adapter that reuses the same tool logic as the stdio server.

## Security boundary

- Default bind `127.0.0.1`; non-loopback without a bearer token refuses to
  start.
- Token: `python variants/http/tuya_http.py --generate-token` (or set
  `TUYA_HTTP_TOKEN`).
- Store it in a file (mode 0600) and pass `--token-file` /
  `TUYA_HTTP_TOKEN_FILE`.
- `Origin` allowlist via `TUYA_HTTP_ALLOWED_ORIGINS`.
- `Host` check via `TUYA_HTTP_PUBLIC_HOST`.
- Body cap, timeout, concurrency and session TTL as in the other connectors.
- Tuya API key is never logged.

## Start locally

```bash
export TUYA_API_KEY=sk-...
export TUYA_HTTP_TOKEN_FILE=/secure/path/tuya.http.token
python variants/http/tuya_http.py --check
python variants/http/tuya_http.py
```

## Expose over HTTPS

Use a tunnel or reverse proxy (Cloudflare Tunnel example):

```bash
cloudflared tunnel --url http://127.0.0.1:8787
```

Set `TUYA_HTTP_PUBLIC_HOST` to the tunnel hostname.

## Connect in Claude Web

1. Settings -> Connectors -> Add custom connector.
2. URL: `https://<host>/mcp`
3. Request headers: `Authorization: Bearer <token>`.
4. Test with `tuya_status`.

## Removal

Remove the connector, stop the tunnel and HTTP process, delete the token file.

## Notes

- Live verification against Claude Web has not been performed here.
