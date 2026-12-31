"""Direct Dual-Bridge Python Client for Autodesk Revit MCP (TCP JSON-RPC 2.0 + Win32 Named Pipe)."""
from __future__ import annotations

import argparse
import codecs
import json
import os
import socket
import struct
import sys
import uuid
from pathlib import Path
from typing import Any, BinaryIO

from .agentviz import AGENT_PALETTE, AgentVizAvatar

DEFAULT_TCP_HOST = "127.0.0.1"
DEFAULT_TCP_PORT = 18080
MAX_FRAME_BYTES = 8 * 1024 * 1024

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _WaitNamedPipeW = _kernel32.WaitNamedPipeW
    _WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    _WaitNamedPipeW.restype = wintypes.BOOL
else:  # pragma: no cover
    _kernel32 = None
    _WaitNamedPipeW = None


class RevitBridgeError(RuntimeError):
    """Raised when either Revit MCP bridge returns an error or cannot connect."""


def default_ab_endpoints_dir() -> Path:
    data_root = os.environ.get("AB_REVITMCP_DATA_ROOT")
    if data_root:
        return Path(data_root) / "endpoints"
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        return Path(local_app) / "ABRevitMcp" / "endpoints"
    return Path.home() / ".ab_revit_mcp" / "endpoints"


def is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32" and _kernel32 is not None:
        from ctypes import byref, wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            if _kernel32.GetExitCodeProcess(handle, byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return True
        finally:
            _kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def encode_pipe_frame(payload: dict[str, Any], *, max_bytes: int = MAX_FRAME_BYTES) -> bytes:
    """Encode a dictionary as a 4-byte little-endian length-prefixed UTF-8 JSON frame."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > max_bytes:
        raise RevitBridgeError(f"Frame size {len(body)} exceeds {max_bytes} bytes")
    return struct.pack("<I", len(body)) + body


def decode_pipe_frame(stream: BinaryIO, *, max_bytes: int = MAX_FRAME_BYTES) -> dict[str, Any]:
    """Read and decode one 4-byte LE length-prefixed UTF-8 JSON frame from a binary stream."""
    hdr = _read_exact(stream, 4)
    if not hdr:
        raise RevitBridgeError("Stream closed before 4-byte frame header")
    (resp_len,) = struct.unpack("<I", hdr)
    if resp_len > max_bytes:
        raise RevitBridgeError(f"Frame length {resp_len} exceeds {max_bytes} bytes")
    body = _read_exact(stream, resp_len) if resp_len > 0 else b"{}"
    return json.loads(body.decode("utf-8"))


def _read_exact(stream: BinaryIO, count: int) -> bytes:
    buf = bytearray()
    while len(buf) < count:
        chunk = stream.read(count - len(buf))
        if not chunk:
            if len(buf) == 0:
                return b""
            raise RevitBridgeError(f"Unexpected EOF mid-frame ({len(buf)}/{count} bytes)")
        buf.extend(chunk)
    return bytes(buf)


class TcpRevitBridge:
    """Direct JSON-RPC 2.0 client to RevitMCPPlugin (default 127.0.0.1:18080)."""

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        timeout_sec: float = 120.0,
    ) -> None:
        self.host = host or os.environ.get("REVIT_MCP_HOST", DEFAULT_TCP_HOST)
        self.port = int(port if port is not None else os.environ.get("REVIT_MCP_PORT", str(DEFAULT_TCP_PORT)))
        self.timeout_sec = float(timeout_sec)

    def is_listening(self) -> bool:
        try:
            with socket.create_connection((self.host, self.port), timeout=0.6):
                return True
        except OSError:
            return False

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        allow_modal: bool = False,
        timeout_sec: float | None = None,
    ) -> Any:
        if method == "say_hello" and not allow_modal:
            raise RevitBridgeError(
                "say_hello blocked by modal-dialog safety guard: it opens a modal TaskDialog in Revit "
                "that stalls external automation threads. Use get_current_view_info instead or pass allow_modal=True."
            )

        req_id = uuid.uuid4().hex
        payload = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params if params is not None else {},
            "id": req_id,
        }
        raw_req = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

        eff_timeout = self.timeout_sec if timeout_sec is None else float(timeout_sec)
        decoder = codecs.getincrementaldecoder("utf-8")()
        chunks: list[str] = []

        try:
            with socket.create_connection((self.host, self.port), timeout=min(5.0, eff_timeout)) as sock:
                sock.settimeout(eff_timeout)
                sock.sendall(raw_req)
                while True:
                    data = sock.recv(16384)
                    if not data:
                        break
                    chunks.append(decoder.decode(data, final=False))
                    candidate = "".join(chunks).strip()
                    if not candidate:
                        continue
                    try:
                        parsed = json.loads(candidate)
                    except json.JSONDecodeError:
                        continue
                    return self._unwrap(method, parsed)
        except OSError as exc:
            raise RevitBridgeError(f"TCP bridge {self.host}:{self.port} failed on {method}: {exc}") from exc

        full = "".join(chunks).strip()
        if not full:
            raise RevitBridgeError(f"Revit closed TCP connection without replying to {method}")
        try:
            parsed = json.loads(full)
        except json.JSONDecodeError as exc:
            raise RevitBridgeError(
                f"Invalid JSON from TCP bridge on {method} ({len(full)} chars): {full[:300]}"
            ) from exc
        return self._unwrap(method, parsed)

    @staticmethod
    def _unwrap(method: str, response: dict[str, Any]) -> Any:
        err = response.get("error")
        if err is not None:
            raise RevitBridgeError(f"Revit TCP error on {method}: {json.dumps(err, ensure_ascii=False)}")
        res = response.get("result")
        if isinstance(res, str):
            trimmed = res.strip()
            if (trimmed.startswith("{") and trimmed.endswith("}")) or (
                trimmed.startswith("[") and trimmed.endswith("]")
            ):
                try:
                    return json.loads(trimmed)
                except json.JSONDecodeError:
                    return res
        return res

    def get_current_view_info(self) -> Any:
        return self.call("get_current_view_info", {})

    def analyze_model_statistics(self) -> Any:
        return self.call("analyze_model_statistics", {})

    def get_material_quantities(self) -> Any:
        return self.call("get_material_quantities", {})

    def export_room_data(self) -> Any:
        return self.call("export_room_data", {})

    def send_code_to_revit(self, code: str, parameters: list[Any] | None = None) -> Any:
        return self.call("send_code_to_revit", {"code": code, "parameters": parameters or []})


SUPPORTED_REVIT_VERSIONS = ("2026", "2025", "2024", "2023", "2022", "2021", "2020")


class AbPipeRevitBridge:
    """Direct Named-Pipe client to AB.RevitMcp (4-byte LE framed UTF-8 JSON)."""

    def __init__(
        self,
        pipe_name: str | None = None,
        revit_version: str | None = None,
        endpoints_dir: Path | None = None,
        client_name: str = "revit-dual-mcp",
    ) -> None:
        self.explicit_pipe = pipe_name or os.environ.get("AB_REVITMCP_PIPE")
        env_ver = os.environ.get("REVIT_VERSION", "auto")
        self.revit_version = env_ver if revit_version is None else str(revit_version)
        self.endpoints_dir = endpoints_dir or default_ab_endpoints_dir()
        self.client_name = client_name

    def discover_endpoints(self, *, verify_pid: bool = True) -> list[dict[str, Any]]:
        if not self.endpoints_dir.exists():
            return []
        auto_mode = not self.revit_version or self.revit_version.lower() == "auto"
        live: list[dict[str, Any]] = []
        for f in sorted(self.endpoints_dir.glob("revit-*.json")):
            try:
                ep = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            pid = int(ep.get("processId") or 0)
            if verify_pid and not is_pid_alive(pid):
                continue
            if not auto_mode and str(ep.get("revitVersion")) != str(self.revit_version):
                continue
            if ep.get("pipeName"):
                live.append(ep)

        def _sort_key(item: dict[str, Any]) -> tuple[int, str]:
            try:
                ver_num = int(str(item.get("revitVersion", "0")))
            except ValueError:
                ver_num = 0
            return (ver_num, str(item.get("startedUtc", "")))

        live.sort(key=_sort_key, reverse=True)
        return live

    def resolve_pipe_path(self) -> str:
        if self.explicit_pipe:
            name = self.explicit_pipe
        else:
            eps = self.discover_endpoints()
            if not eps:
                raise RevitBridgeError(f"No live AB.RevitMcp bridge endpoint found in {self.endpoints_dir}")
            name = str(eps[0]["pipeName"])
        return name if name.startswith(r"\\.\pipe\\") else rf"\\.\pipe\{name}"

    def call(
        self,
        tool: str,
        args: dict[str, Any] | None = None,
        *,
        timeout_ms: int = 30000,
    ) -> Any:
        pipe_path = self.resolve_pipe_path()
        req_obj = {
            "v": 1,
            "id": uuid.uuid4().hex,
            "tool": tool,
            "args": args if args is not None else {},
            "timeoutMs": int(timeout_ms),
            "client": self.client_name,
        }
        frame = encode_pipe_frame(req_obj)

        if _WaitNamedPipeW is not None:
            _WaitNamedPipeW(pipe_path, 3000)
        try:
            with open(pipe_path, "r+b", buffering=0) as pipe:
                pipe.write(frame)
                resp = decode_pipe_frame(pipe)
        except OSError as exc:
            raise RevitBridgeError(f"AB Named Pipe {pipe_path} failed on {tool}: {exc}") from exc

        if not resp.get("ok"):
            err = resp.get("error") or {}
            raise RevitBridgeError(
                f"AB.RevitMcp [{err.get('code', 'ERROR')}] on {tool}: {err.get('message', resp)}"
            )
        return resp.get("result")

    def ping(self) -> dict[str, Any]:
        return self.call("bridge/ping")

    def status(self) -> dict[str, Any]:
        return self.call("bridge/status")

    def describe(self) -> dict[str, Any]:
        return self.call("bridge/describe")


class RevitDualClient:
    """High-level orchestrator across both Revit MCP bridges + optional 3D AgentViz."""

    def __init__(
        self,
        *,
        tcp: TcpRevitBridge | None = None,
        ab: AbPipeRevitBridge | None = None,
        track_avatar: bool = True,
        avatar_id: str | None = None,
        state_dir: str | Path | None = None,
    ) -> None:
        self.tcp = tcp or TcpRevitBridge()
        self.ab = ab or AbPipeRevitBridge()
        self.avatar = AgentVizAvatar(agent_id=avatar_id, state_dir=state_dir) if track_avatar else None

    def tcp_call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if self.avatar:
            self.avatar.update(f"TCP -> {method}", color_rgb=AGENT_PALETTE["blue"])
        try:
            res = self.tcp.call(method, params)
            if self.avatar:
                self.avatar.update(f"OK: {method}", color_rgb=AGENT_PALETTE["emerald"])
            return res
        except Exception:
            if self.avatar:
                self.avatar.update(f"ERR: {method}", color_rgb=AGENT_PALETTE["error"])
            raise

    def ab_call(self, tool: str, args: dict[str, Any] | None = None, timeout_ms: int = 30000) -> Any:
        if self.avatar:
            self.avatar.update(f"AB -> {tool}", color_rgb=AGENT_PALETTE["primary"])
        try:
            res = self.ab.call(tool, args, timeout_ms=timeout_ms)
            if self.avatar:
                self.avatar.update(f"OK: {tool}", color_rgb=AGENT_PALETTE["emerald"])
            return res
        except Exception:
            if self.avatar:
                self.avatar.update(f"ERR: {tool}", color_rgb=AGENT_PALETTE["error"])
            raise

    def full_status(self) -> dict[str, Any]:
        report: dict[str, Any] = {
            "tcp": {"host": self.tcp.host, "port": self.tcp.port, "listening": self.tcp.is_listening()},
            "ab_pipe": {"endpoints": self.ab.discover_endpoints()},
        }
        if report["tcp"]["listening"]:
            try:
                report["tcp"]["active_view"] = self.tcp.get_current_view_info()
                report["tcp"]["ok"] = True
            except Exception as exc:
                report["tcp"]["ok"] = False
                report["tcp"]["error"] = str(exc)
        if report["ab_pipe"]["endpoints"]:
            try:
                report["ab_pipe"]["bridge_status"] = self.ab.status()
                report["ab_pipe"]["model_info"] = self.ab.call("revit_get_model_info")
                report["ab_pipe"]["ok"] = True
            except Exception as exc:
                report["ab_pipe"]["ok"] = False
                report["ab_pipe"]["error"] = str(exc)
        return report


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="Autodesk Revit Dual-Bridge MCP CLI")
    parser.add_argument("--no-avatar", action="store_true", help="Disable 3D AgentViz telemetry updates")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Probe both Revit MCP bridges (TCP + AB Named Pipe)")

    p_tcp = sub.add_parser("tcp", help="Call a revit-mcp TCP JSON-RPC method")
    p_tcp.add_argument("method")
    p_tcp.add_argument("params_json", nargs="?", default="{}")

    p_ab = sub.add_parser("ab", help="Call an ab-revit-mcp Named-Pipe tool")
    p_ab.add_argument("tool")
    p_ab.add_argument("args_json", nargs="?", default="{}")
    p_ab.add_argument("--timeout-ms", type=int, default=60000)

    p_cs = sub.add_parser("csharp", help="Execute C# snippet or .cs file via send_code_to_revit")
    p_cs.add_argument("source", help="Inline C# code or path to a .cs file")

    args = parser.parse_args(argv)
    client = RevitDualClient(track_avatar=not args.no_avatar)

    if args.cmd == "status":
        st = client.full_status()
        print(json.dumps(st, ensure_ascii=False, indent=2))
        both_ok = bool(st["tcp"].get("ok")) and bool(st["ab_pipe"].get("ok"))
        return 0 if both_ok else 1

    if args.cmd == "tcp":
        res = client.tcp_call(args.method, json.loads(args.params_json))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "ab":
        res = client.ab_call(args.tool, json.loads(args.args_json), timeout_ms=args.timeout_ms)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "csharp":
        src_path = Path(args.source)
        code = src_path.read_text(encoding="utf-8") if src_path.exists() else args.source
        res = client.tcp_call("send_code_to_revit", {"code": code, "parameters": []})
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
