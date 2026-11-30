# ChatGPT Web via the official OpenAI Secure MCP Tunnel

The Tuya stdio server (`variants/mcp/tuya_mcp.py`) is the tunnel target.

## Prerequisites

- ChatGPT plan with custom MCP connectors.
- `tunnel-client` installed.
- `CONTROL_PLANE_API_KEY` and `CONTROL_PLANE_TUNNEL_ID`.
- `TUYA_API_KEY` (and optional `TUYA_REGION`) working locally.

## Setup

```bash
tunnel-client init \
  --sample sample_mcp_stdio_local \
  --profile tuya \
  --tunnel-id tunnel_<32 characters> \
  --mcp-command "python /absolute/path/to/tuya-home-connector/variants/mcp/tuya_mcp.py"

export CONTROL_PLANE_API_KEY=sk-...
export CONTROL_PLANE_TUNNEL_ID=tunnel_<32 characters>
export TUYA_API_KEY=sk-...
# export TUYA_REGION=eu-c

tunnel-client doctor --profile tuya --explain
tunnel-client run --profile tuya
```

## Verification / removal

- Doctor reports a healthy target; ChatGPT Web lists Tuya tools and a
  read-only call (`tuya_status`) succeeds.
- Stop the tunnel, delete the profile, remove the connector.

## Notes

- Live verification against ChatGPT Web has not been performed here.
- Never put the Tuya API key in the tunnel profile; keep it in the stdio
  process environment.
