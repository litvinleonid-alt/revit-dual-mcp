"""revit-dual-mcp: Dual-bridge Python SDK & 3D AgentViz controller for Autodesk Revit MCP."""
from .agentviz import (
    AGENT_PALETTE,
    AgentVizAvatar,
    clear_avatars,
    list_active_avatars,
    run_swarm_orbit_demo,
)
from .client import (
    AbPipeRevitBridge,
    RevitBridgeError,
    RevitDualClient,
    TcpRevitBridge,
)
from .launcher import (
    ensure_revit_ready,
    list_running_revit_processes,
    probe_all_bridges,
)

__version__ = "1.0.0"

__all__ = [
    "AGENT_PALETTE",
    "AbPipeRevitBridge",
    "AgentVizAvatar",
    "RevitBridgeError",
    "RevitDualClient",
    "TcpRevitBridge",
    "clear_avatars",
    "ensure_revit_ready",
    "list_active_avatars",
    "list_running_revit_processes",
    "probe_all_bridges",
    "run_swarm_orbit_demo",
    "__version__",
]
