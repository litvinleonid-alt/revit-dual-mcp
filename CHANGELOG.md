# Changelog

## [1.0.0] - 2026-12-31

### Added
- `TcpRevitBridge`: JSON-RPC 2.0 TCP client with incremental UTF-8 framing and modal-dialog safety guard.
- `AbPipeRevitBridge`: 4-byte LE length-prefixed Named Pipe client with live-PID endpoint discovery.
- `AgentVizAvatar`: Atomic cross-process `agents.json` state controller with OS file locking (`msvcrt` / `fcntl`).
- `revit-mcp-launcher`: Process probe and readiness gate with multi-language Revit Home screen detection.
- Cross-platform `pytest` test suite and GitHub Actions CI.
