# Dual-Bridge Setup Guide (Codex CLI & Claude Desktop)

`revit-dual-mcp` coordinates two complementary Autodesk Revit MCP bridges in parallel:

1. **AB.RevitMcp (Windows Named Pipe)** — deterministic structured metric BIM tools (walls, levels, grids, schedules, sheets, exports).
2. **revit-mcp (JSON-RPC 2.0 TCP `127.0.0.1:18080`)** — dynamic Roslyn C# execution (`send_code_to_revit`) and quick view queries.

## Quick Verification

```bash
# 1. Confirm both bridges are alive and a model (.rvt) is open (not the Home screen)
revit-mcp-launcher probe

# 2. Target a specific Revit version or auto-select the newest running instance (2020-2026)
REVIT_VERSION=auto revit-dual-mcp status
```

## Example Python Orchestration Pattern

```python
from revit_dual_mcp import RevitDualClient

client = RevitDualClient(track_avatar=True, avatar_id="agent-bim-qa")
levels = client.ab_call("revit_list_levels")
view = client.tcp_call("get_current_view_info")
print(f"Active view: {view} | Levels: {len(levels)}")
```

## Safety Checklist

- Always keep `allow_modal=False` (default) when calling TCP tools so `say_hello` cannot freeze Revit with a modal dialog.
- Only expose TCP `127.0.0.1:18080` on local loopback.
