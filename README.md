# revit-dual-mcp

[![CI](https://github.com/litvinleonid-alt/revit-dual-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/litvinleonid-alt/revit-dual-mcp/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/revit-dual-mcp.svg)](https://pypi.org/project/revit-dual-mcp/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-zero%20(stdlib)-brightgreen.svg)]()
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Zero-dependency Python SDK, CLI, launcher, and live 3D AgentViz telemetry controller for orchestrating **Autodesk Revit** over dual Model Context Protocol (MCP) bridges:

1. **`TcpRevitBridge`** — JSON-RPC 2.0 client over TCP (`127.0.0.1:18080`) for `mcp-servers-for-revit` (`RevitMCPPlugin`), including dynamic Roslyn C# execution (`send_code_to_revit`) and a built-in **modal-dialog safety guard** that prevents freezing the Revit UI thread.
2. **`AbPipeRevitBridge`** — Windows Named Pipe client (`\\.\pipe\AB.RevitMcp.Bridge.<version>.<pid>`) using 4-byte little-endian length-prefixed UTF-8 JSON framing with automatic live-PID endpoint discovery and `WaitNamedPipeW` readiness waits.
3. **`AgentVizAvatar`** — Atomic, cross-process JSON state tracker (`agents.json` with file locking) that renders live 3D agent cursors and status badges inside Revit via pyRevit AgentViz.
4. **`revit-mcp-launcher`** — Autonomous readiness gate and process launcher that verifies open `.rvt` document windows (distinguishing the Revit Home screen from an active model view) before dispatching API calls.

## Installation

```bash
pip install revit-dual-mcp
```

From source:

```bash
git clone https://github.com/litvinleonid-alt/revit-dual-mcp.git
cd revit-dual-mcp
pip install -e ".[dev]"
pytest
```

## Quick Start

### Python SDK

```python
from revit_dual_mcp import RevitDualClient

client = RevitDualClient(track_avatar=True)

# Probe both bridges simultaneously
status = client.full_status()
print(status)

# Call structured metric tool via Named Pipe bridge
levels = client.ab_call("revit_list_levels")

# Call JSON-RPC TCP bridge (e.g. active view or dynamic Roslyn C#)
view = client.tcp_call("get_current_view_info")
```

### Live 3D Agent Telemetry

```python
from revit_dual_mcp import AgentVizAvatar

with AgentVizAvatar(agent_id="bim-auditor", name="BIM Auditor") as avatar:
    avatar.focus_bbox(
        min_mm=(0, 0, 0),
        max_mm=(12000, 8000, 3200),
        label="Auditing Level 1 structural walls",
    )
```

### CLI Tools

```bash
# Check both bridges + open document state
revit-dual-mcp status

# Invoke a TCP JSON-RPC method
revit-dual-mcp tcp get_current_view_info '{}'

# Invoke a Named-Pipe tool
revit-dual-mcp ab revit_get_model_info '{}'

# Execute a C# snippet or .cs file via send_code_to_revit
revit-dual-mcp csharp ./scripts/audit_walls.cs

# Probe or ensure Revit + bridges are ready
revit-mcp-launcher probe
revit-mcp-launcher ensure --rvt ./models/sample.rvt --timeout 180

# Control 3D AgentViz avatars
revit-agentviz list
revit-agentviz set --id agent-1 --label "Checking clash set" --x 15000 --y 8000 --z 3000
```

## Configuration (Environment Variables)

| Variable | Default | Purpose |
|---|---|---|
| `REVIT_MCP_HOST` | `127.0.0.1` | TCP JSON-RPC host |
| `REVIT_MCP_PORT` | `18080` | TCP JSON-RPC port |
| `AB_REVITMCP_PIPE` | auto-discovered | Explicit Named Pipe name |
| `AB_REVITMCP_DATA_ROOT` | `%LOCALAPPDATA%/ABRevitMcp` | Directory containing `endpoints/revit-*.json` |
| `REVIT_VERSION` | `2020` | Target Revit major version for endpoint discovery |
| `REVIT_EXE` | `C:\Program Files\Autodesk\Revit <VER>\Revit.exe` | Revit executable path for launcher |
| `AGENTVIZ_STATE_DIR` | `%APPDATA%/AgentViz` (or `~/.agentviz`) | Directory for `agents.json` 3D avatar state |

## Safety Features

- **Modal-dialog guard:** `say_hello` is blocked by default (`allow_modal=False`) because it triggers a blocking Revit `TaskDialog` that stalls external automation threads.
- **Home-screen detection:** Distinguishes Revit Home screen windows (`- [Home]` / `- [Главная]`) from open `.rvt`/`.rfa` documents so bridges do not time out waiting for an inactive ExternalEvent pump.
- **Frame bounds check:** Enforces an 8 MiB ceiling on length-prefixed pipe frames to prevent malformed payloads from exhausting memory.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

MIT — see [LICENSE](LICENSE).
