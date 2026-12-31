"""Autonomous Autodesk Revit launcher & dual-bridge readiness gate."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .client import SUPPORTED_REVIT_VERSIONS, AbPipeRevitBridge, TcpRevitBridge


def resolve_revit_exe(revit_version: str | None = None) -> Path:
    explicit = os.environ.get("REVIT_EXE")
    if explicit:
        return Path(explicit)
    ver = revit_version or os.environ.get("REVIT_VERSION", "auto")
    if ver.lower() == "auto":
        for candidate_ver in SUPPORTED_REVIT_VERSIONS:
            candidate = Path(rf"C:\Program Files\Autodesk\Revit {candidate_ver}\Revit.exe")
            if candidate.exists():
                return candidate
        return Path(r"C:\Program Files\Autodesk\Revit 2024\Revit.exe")
    return Path(rf"C:\Program Files\Autodesk\Revit {ver}\Revit.exe")


def build_desktop_env(user_home: str | Path | None = None) -> dict[str, str]:
    """Build a clean desktop-profile environment so Revit add-ins resolve consistently."""
    env = os.environ.copy()
    home_raw = user_home or os.environ.get("REVIT_USER_HOME")
    if not home_raw:
        return env
    home = Path(home_raw)
    if home.exists():
        roaming = home / "AppData" / "Roaming"
        local = home / "AppData" / "Local"
        temp = local / "Temp"
        env["USERPROFILE"] = str(home)
        env["HOME"] = str(home)
        env["APPDATA"] = str(roaming)
        env["LOCALAPPDATA"] = str(local)
        env["TEMP"] = str(temp)
        env["TMP"] = str(temp)
        env.setdefault("AB_REVITMCP_DATA_ROOT", str(local / "ABRevitMcp"))
        env.setdefault("AGENTVIZ_STATE_DIR", str(roaming / "AgentViz"))
    return env


def list_running_revit_processes() -> list[dict[str, Any]]:
    if sys.platform != "win32":
        return []
    ps_cmd = (
        "Get-Process -Name 'Revit' -ErrorAction SilentlyContinue | "
        "Select-Object Id, ProcessName, MainWindowTitle, Responding | ConvertTo-Json -Compress"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    raw = (proc.stdout or "").strip()
    if not raw:
        return []
    parsed = json.loads(raw)
    return [parsed] if isinstance(parsed, dict) else list(parsed)


def has_open_document_window(procs: list[dict[str, Any]]) -> bool:
    """Detect whether at least one Revit window has an open .rvt/.rfa document (not Home screen)."""
    home_suffixes = ("- [Home]", "- [Главная]", "- [Start]", "- [Inicio]", "- [Accueil]")
    for p in procs:
        title = str(p.get("MainWindowTitle") or "").strip()
        if not title:
            continue
        if any(title.endswith(suffix) for suffix in home_suffixes):
            continue
        low = title.lower()
        if ".rvt" in low or ".rfa" in low or " - [" in title:
            return True
    return False


def probe_all_bridges(
    *,
    tcp: TcpRevitBridge | None = None,
    ab: AbPipeRevitBridge | None = None,
) -> dict[str, Any]:
    tcp_client = tcp or TcpRevitBridge(timeout_sec=8.0)
    ab_client = ab or AbPipeRevitBridge()
    procs = list_running_revit_processes()
    has_doc = has_open_document_window(procs)

    tcp_listening = tcp_client.is_listening()
    tcp_view = None
    tcp_err = None
    if tcp_listening and has_doc:
        try:
            tcp_view = tcp_client.get_current_view_info()
        except Exception as exc:
            tcp_err = str(exc)
    elif tcp_listening and not has_doc:
        tcp_err = "Revit is on the Home screen with no open .rvt document yet"

    ab_eps = ab_client.discover_endpoints()
    ab_status = None
    ab_model = None
    ab_err = None
    if ab_eps:
        try:
            ab_status = ab_client.status()
            if has_doc:
                ab_model = ab_client.call("revit_get_model_info", timeout_ms=10000)
            else:
                ab_err = "AB bridge is live, waiting for an .rvt document to be opened"
        except Exception as exc:
            ab_err = str(exc)

    return {
        "revit_processes": procs,
        "document_open_in_ui": has_doc,
        "tcp": {
            "host": tcp_client.host,
            "port": tcp_client.port,
            "listening": tcp_listening,
            "ready": tcp_listening and (tcp_view is not None if has_doc else True),
            "document_ready": tcp_listening and tcp_view is not None and tcp_err is None,
            "active_view": tcp_view,
            "note_or_error": tcp_err,
        },
        "ab_pipe": {
            "endpoints_count": len(ab_eps),
            "endpoints": ab_eps,
            "ready": len(ab_eps) > 0 and ab_status is not None,
            "document_ready": len(ab_eps) > 0 and ab_model is not None,
            "status": ab_status,
            "model_info": ab_model,
            "note_or_error": ab_err,
        },
    }


def ensure_revit_ready(
    rvt_path: str | Path | None = None,
    *,
    revit_exe: str | Path | None = None,
    timeout_sec: float = 180.0,
    poll_sec: float = 3.0,
) -> dict[str, Any]:
    """Ensure Autodesk Revit is running with both MCP bridges answering live requests."""
    exe = Path(revit_exe) if revit_exe else resolve_revit_exe()
    if not exe.exists():
        raise FileNotFoundError(f"Revit executable not found: {exe}")

    initial = probe_all_bridges()
    if initial["tcp"]["ready"] and initial["ab_pipe"]["ready"]:
        initial["launched_new_process"] = False
        return initial

    launched_pid = None
    if not initial["revit_processes"]:
        cmd = [str(exe)]
        if rvt_path is not None:
            rp = Path(rvt_path).resolve()
            if not rp.exists():
                raise FileNotFoundError(f"Target RVT model not found: {rp}")
            cmd.append(str(rp))

        creationflags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0
        proc = subprocess.Popen(
            cmd,
            env=build_desktop_env(),
            cwd=str(Path(rvt_path).resolve().parent) if rvt_path else str(Path.home()),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        launched_pid = proc.pid

    deadline = time.monotonic() + timeout_sec
    last_state: dict[str, Any] = initial
    while time.monotonic() < deadline:
        last_state = probe_all_bridges()
        tcp_ok = last_state["tcp"]["listening"] and (last_state["tcp"]["ready"] or rvt_path is None)
        ab_ok = last_state["ab_pipe"]["ready"]
        if rvt_path is not None:
            doc_open = bool(last_state["ab_pipe"].get("model_info")) and last_state["tcp"]["ready"]
            if tcp_ok and ab_ok and doc_open:
                break
        elif tcp_ok and ab_ok:
            break
        time.sleep(poll_sec)

    last_state["launched_new_process"] = launched_pid is not None
    last_state["launched_pid"] = launched_pid
    return last_state


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="Autodesk Revit MCP launcher & bridge probe")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("probe", help="Non-intrusive check of running Revit & both MCP bridges")

    p_start = sub.add_parser("ensure", help="Launch Revit (if needed) and wait for both MCP bridges")
    p_start.add_argument("--rvt", default=None, help="Optional .rvt model path to open")
    p_start.add_argument("--revit-exe", default=None, help="Override path to Revit.exe")
    p_start.add_argument("--timeout", type=float, default=180.0)

    args = parser.parse_args(argv)
    if args.cmd == "probe":
        state = probe_all_bridges()
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return 0 if (state["tcp"]["listening"] and state["ab_pipe"]["ready"]) else 1

    if args.cmd == "ensure":
        state = ensure_revit_ready(rvt_path=args.rvt, revit_exe=args.revit_exe, timeout_sec=args.timeout)
        print(json.dumps(state, ensure_ascii=False, indent=2))
        ok = state["tcp"]["listening"] and state["ab_pipe"]["ready"]
        if args.rvt:
            ok = ok and state["tcp"]["ready"] and bool(state["ab_pipe"].get("model_info"))
        return 0 if ok else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
