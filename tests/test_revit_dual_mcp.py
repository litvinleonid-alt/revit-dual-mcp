"""Cross-platform unit & loopback-socket integration tests for revit-dual-mcp."""
from __future__ import annotations

import io
import json
import os
import socket
import threading
from pathlib import Path

import pytest

from revit_dual_mcp import (
    AbPipeRevitBridge,
    AgentVizAvatar,
    RevitBridgeError,
    RevitDualClient,
    TcpRevitBridge,
    clear_avatars,
    list_active_avatars,
)
from revit_dual_mcp.client import decode_pipe_frame, encode_pipe_frame, is_pid_alive
from revit_dual_mcp.launcher import has_open_document_window


class _LoopbackJsonRpcServer:
    """Real TCP loopback JSON-RPC 2.0 server for end-to-end TcpRevitBridge tests."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(5)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)

    def _serve(self) -> None:
        self._sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                raw = conn.recv(65536)
                if not raw:
                    continue
                req = json.loads(raw.decode("utf-8"))
                method = req.get("method")
                if method == "get_current_view_info":
                    resp = {"jsonrpc": "2.0", "id": req["id"], "result": json.dumps({"viewName": "Level 1", "id": 101})}
                elif method == "trigger_error":
                    resp = {"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32000, "message": "boom"}}
                else:
                    resp = {"jsonrpc": "2.0", "id": req["id"], "result": {"echo": method, "params": req.get("params")}}
                conn.sendall(json.dumps(resp).encode("utf-8"))


def test_tcp_bridge_roundtrip_and_modal_guard() -> None:
    srv = _LoopbackJsonRpcServer()
    srv.start()
    try:
        bridge = TcpRevitBridge(host="127.0.0.1", port=srv.port, timeout_sec=5.0)
        assert bridge.is_listening() is True

        # Nested JSON string inside result is automatically parsed
        info = bridge.get_current_view_info()
        assert info == {"viewName": "Level 1", "id": 101}

        # Modal safety guard blocks say_hello by default
        with pytest.raises(RevitBridgeError, match="modal-dialog safety guard"):
            bridge.call("say_hello")

        # Explicit override works
        ok = bridge.call("say_hello", allow_modal=True)
        assert ok["echo"] == "say_hello"

        # Server JSON-RPC error propagates as RevitBridgeError
        with pytest.raises(RevitBridgeError, match="boom"):
            bridge.call("trigger_error")
    finally:
        srv.stop()


def test_pipe_frame_encode_decode_and_bounds() -> None:
    payload = {"v": 1, "id": "abc", "tool": "revit_list_levels", "args": {"unit": "mm"}}
    frame = encode_pipe_frame(payload)
    decoded = decode_pipe_frame(io.BytesIO(frame))
    assert decoded == payload

    with pytest.raises(RevitBridgeError, match="exceeds"):
        encode_pipe_frame(payload, max_bytes=10)

    # Truncated mid-frame raises clear error
    with pytest.raises(RevitBridgeError, match="Unexpected EOF"):
        decode_pipe_frame(io.BytesIO(frame[:-3]))


def test_ab_endpoint_discovery(tmp_path: Path) -> None:
    live_pid = os.getpid()
    assert is_pid_alive(live_pid) is True

    (tmp_path / "revit-live.json").write_text(
        json.dumps(
            {
                "processId": live_pid,
                "revitVersion": "2020",
                "pipeName": "AB.RevitMcp.Bridge.2020.live",
                "startedUtc": "2026-12-31T10:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "revit-other-ver.json").write_text(
        json.dumps(
            {
                "processId": live_pid,
                "revitVersion": "2024",
                "pipeName": "AB.RevitMcp.Bridge.2024.other",
                "startedUtc": "2026-12-31T11:00:00Z",
            }
        ),
        encoding="utf-8",
    )

    ab = AbPipeRevitBridge(revit_version="2020", endpoints_dir=tmp_path)
    eps = ab.discover_endpoints(verify_pid=True)
    assert len(eps) == 1
    assert eps[0]["pipeName"] == "AB.RevitMcp.Bridge.2020.live"
    assert ab.resolve_pipe_path() == r"\\.\pipe\AB.RevitMcp.Bridge.2020.live"

    # Auto mode scans Revit 2020-2026 and prioritizes the newest version first
    ab_auto = AbPipeRevitBridge(revit_version="auto", endpoints_dir=tmp_path)
    auto_eps = ab_auto.discover_endpoints(verify_pid=True)
    assert len(auto_eps) == 2
    assert auto_eps[0]["revitVersion"] == "2024"
    assert ab_auto.resolve_pipe_path() == r"\\.\pipe\AB.RevitMcp.Bridge.2024.other"


def test_agentviz_avatar_lifecycle_and_dual_client(tmp_path: Path) -> None:
    with AgentVizAvatar(agent_id="agent-test", name="Tester", state_dir=tmp_path) as av:
        av.focus_bbox((0, 0, 0), (10000, 4000, 3000), label="Inspecting slab")
        state = list_active_avatars(state_dir=tmp_path)
        assert len(state["agents"]) == 1
        assert state["agents"][0]["x_mm"] == 5000.0
        assert state["agents"][0]["y_mm"] == 2000.0
        assert state["agents"][0]["z_mm"] == 3400.0

    # After context exit, status transitions to idle
    after = list_active_avatars(state_dir=tmp_path)
    assert after["agents"][0]["label"] == "Idle / ready"
    assert clear_avatars(prefix="agent-", state_dir=tmp_path) == 1
    assert list_active_avatars(state_dir=tmp_path)["agents"] == []

    # DualClient updates avatar around TCP call
    srv = _LoopbackJsonRpcServer()
    srv.start()
    try:
        client = RevitDualClient(
            tcp=TcpRevitBridge(host="127.0.0.1", port=srv.port),
            ab=AbPipeRevitBridge(endpoints_dir=tmp_path),
            track_avatar=True,
            avatar_id="agent-dual",
            state_dir=tmp_path,
        )
        res = client.tcp_call("get_current_view_info")
        assert res["viewName"] == "Level 1"
        state = list_active_avatars(state_dir=tmp_path)
        assert state["agents"][0]["label"] == "OK: get_current_view_info"
    finally:
        srv.stop()


def test_has_open_document_window() -> None:
    assert has_open_document_window([{"MainWindowTitle": "Autodesk Revit 2020 - [Home]"}]) is False
    assert has_open_document_window([{"MainWindowTitle": "Autodesk Revit 2020 - [Главная]"}]) is False
    assert (
        has_open_document_window(
            [{"MainWindowTitle": "Autodesk Revit 2020 - [Tower_A.rvt - Floor Plan: Level 1]"}]
        )
        is True
    )
