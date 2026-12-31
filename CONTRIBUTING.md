# Contributing to revit-dual-mcp

Contributions for additional Revit versions (2021–2026), bridge adapters, and AgentViz renderers are welcome!

## Development Setup

```bash
git clone https://github.com/litvinleonid-alt/revit-dual-mcp.git
cd revit-dual-mcp
pip install -e ".[dev]"
pytest
```

Please keep core runtime dependencies at zero (Python standard library only) so the SDK remains easy to embed inside isolated CAD/BIM automation environments.
