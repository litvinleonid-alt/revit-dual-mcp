"""Live 3D Agent Avatar Telemetry state controller for pyRevit AgentViz."""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterator, Sequence

AGENT_PALETTE: dict[str, str] = {
    "primary": "#00B0FF",
    "blue": "#2563EB",
    "teal": "#06B6D4",
    "violet": "#8B5CF6",
    "emerald": "#10B981",
    "warning": "#F59E0B",
    "error": "#EF4444",
}


def get_state_dir(state_dir: str | Path | None = None) -> Path:
    if state_dir is not None:
        return Path(state_dir)
    env_dir = os.environ.get("AGENTVIZ_STATE_DIR")
    if env_dir:
        return Path(env_dir)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "AgentViz"
    return Path.home() / ".agentviz"


@contextlib.contextmanager
def _file_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+b") as fh:
        if sys.platform == "win32":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _read_state(state_file: Path) -> dict[str, Any]:
    if not state_file.exists():
        return {"version": 1, "updated_utc": 0.0, "agents": []}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("agents"), list):
            return data
    except Exception:
        pass
    return {"version": 1, "updated_utc": 0.0, "agents": []}


def _write_state_atomic(state_file: Path, payload: dict[str, Any]) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="agents_", suffix=".tmp", dir=str(state_file.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, state_file)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def set_agent_state(
    agent_id: str,
    name: str,
    position_mm: Sequence[float],
    *,
    label: str = "",
    color_rgb: str = AGENT_PALETTE["primary"],
    state_dir: str | Path | None = None,
) -> bool:
    """Create or update an agent marker atomically. Returns True if newly added."""
    root = get_state_dir(state_dir)
    state_file = root / "agents.json"
    lock_file = root / "agents.lock"

    entry = {
        "id": str(agent_id),
        "name": str(name),
        "x_mm": float(position_mm[0]),
        "y_mm": float(position_mm[1]),
        "z_mm": float(position_mm[2]),
        "label": str(label),
        "color": str(color_rgb),
        "updated_utc": round(time.time(), 3),
    }

    with _file_lock(lock_file):
        state = _read_state(state_file)
        agents: list[dict[str, Any]] = list(state.get("agents", []))
        replaced = False
        for i, item in enumerate(agents):
            if str(item.get("id")) == entry["id"]:
                agents[i] = entry
                replaced = True
                break
        if not replaced:
            agents.append(entry)
        state["updated_utc"] = entry["updated_utc"]
        state["agents"] = agents
        _write_state_atomic(state_file, state)
        return not replaced


def remove_agent_state(agent_id: str, *, state_dir: str | Path | None = None) -> int:
    root = get_state_dir(state_dir)
    state_file = root / "agents.json"
    lock_file = root / "agents.lock"
    with _file_lock(lock_file):
        state = _read_state(state_file)
        before = list(state.get("agents", []))
        after = [a for a in before if str(a.get("id")) != str(agent_id)]
        removed = len(before) - len(after)
        if removed:
            state["agents"] = after
            state["updated_utc"] = round(time.time(), 3)
            _write_state_atomic(state_file, state)
        return removed


def list_active_avatars(state_dir: str | Path | None = None) -> dict[str, Any]:
    root = get_state_dir(state_dir)
    return _read_state(root / "agents.json")


def clear_avatars(prefix: str = "agent-", *, state_dir: str | Path | None = None) -> int:
    state = list_active_avatars(state_dir=state_dir)
    removed = 0
    for item in list(state.get("agents", [])):
        aid = str(item.get("id", ""))
        if not prefix or aid.startswith(prefix):
            removed += remove_agent_state(aid, state_dir=state_dir)
    return removed


class AgentVizAvatar:
    """Context manager and live controller for a 3D agent marker inside Revit."""

    def __init__(
        self,
        agent_id: str | None = None,
        name: str | None = None,
        position_mm: Sequence[float] = (18000.0, 9000.0, 2600.0),
        color_rgb: str = AGENT_PALETTE["primary"],
        remove_on_exit: bool = False,
        state_dir: str | Path | None = None,
    ) -> None:
        self.agent_id = agent_id or f"agent-{os.getpid()}"
        self.name = name or f"Agent [{self.agent_id}]"
        self.position_mm = (
            float(position_mm[0]),
            float(position_mm[1]),
            float(position_mm[2]),
        )
        self.color_rgb = color_rgb
        self.remove_on_exit = remove_on_exit
        self.state_dir = state_dir

    def update(
        self,
        label: str,
        position_mm: Sequence[float] | None = None,
        color_rgb: str | None = None,
    ) -> bool:
        if position_mm is not None:
            self.position_mm = (
                float(position_mm[0]),
                float(position_mm[1]),
                float(position_mm[2]),
            )
        if color_rgb is not None:
            self.color_rgb = color_rgb
        return set_agent_state(
            self.agent_id,
            self.name,
            self.position_mm,
            label=label,
            color_rgb=self.color_rgb,
            state_dir=self.state_dir,
        )

    def focus_bbox(
        self,
        min_mm: Sequence[float],
        max_mm: Sequence[float],
        label: str,
        z_offset_mm: float = 400.0,
    ) -> bool:
        cx = 0.5 * (float(min_mm[0]) + float(max_mm[0]))
        cy = 0.5 * (float(min_mm[1]) + float(max_mm[1]))
        cz = float(max_mm[2]) + z_offset_mm
        return self.update(label=label, position_mm=(cx, cy, cz))

    def remove(self) -> int:
        return remove_agent_state(self.agent_id, state_dir=self.state_dir)

    def __enter__(self) -> "AgentVizAvatar":
        self.update("Session active")
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        if self.remove_on_exit:
            self.remove()
        elif exc_type is not None:
            self.update(f"error: {exc_type.__name__}", color_rgb=AGENT_PALETTE["error"])
        else:
            self.update("Idle / ready", color_rgb=AGENT_PALETTE["emerald"])
        return False


def run_swarm_orbit_demo(
    duration_sec: float = 5.0,
    interval_sec: float = 0.25,
    center_mm: Sequence[float] = (18000.0, 9500.0, 2800.0),
    radius_mm: float = 4500.0,
    cleanup: bool = True,
    state_dir: str | Path | None = None,
) -> int:
    squad = [
        AgentVizAvatar("agent-coordinator", "Coordinator", color_rgb=AGENT_PALETTE["primary"], state_dir=state_dir),
        AgentVizAvatar("agent-geometry", "Geometry", color_rgb=AGENT_PALETTE["violet"], state_dir=state_dir),
        AgentVizAvatar("agent-audit", "BIM Audit", color_rgb=AGENT_PALETTE["emerald"], state_dir=state_dir),
    ]
    t0 = time.monotonic()
    ticks = 0
    try:
        while True:
            elapsed = time.monotonic() - t0
            if duration_sec > 0 and elapsed >= duration_sec:
                break
            for idx, av in enumerate(squad):
                angle = (elapsed / 12.0) * 2.0 * math.pi + idx * (2.0 * math.pi / len(squad))
                x = round(float(center_mm[0]) + radius_mm * math.cos(angle), 1)
                y = round(float(center_mm[1]) + radius_mm * math.sin(angle), 1)
                z = round(float(center_mm[2]) + 350.0 * math.sin(angle * 2.0), 1)
                av.update(label=f"tick #{ticks + 1} ({x:.0f},{y:.0f},{z:.0f})", position_mm=(x, y, z))
            ticks += 1
            time.sleep(interval_sec)
    finally:
        if cleanup:
            for av in squad:
                av.remove()
    return ticks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Revit 3D AgentViz telemetry controller")
    parser.add_argument("--state-dir", default=None, help="Override AgentViz state directory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_set = sub.add_parser("set", help="Publish or update an agent avatar marker")
    p_set.add_argument("--id", default=None)
    p_set.add_argument("--name", default=None)
    p_set.add_argument("--x", type=float, default=18000.0)
    p_set.add_argument("--y", type=float, default=9000.0)
    p_set.add_argument("--z", type=float, default=2600.0)
    p_set.add_argument("--label", default="Working")
    p_set.add_argument("--color", default=AGENT_PALETTE["primary"])

    p_rm = sub.add_parser("remove", help="Remove one avatar by id")
    p_rm.add_argument("--id", required=True)

    p_clear = sub.add_parser("clear", help="Remove avatars matching prefix")
    p_clear.add_argument("--prefix", default="agent-")

    sub.add_parser("list", help="List all active avatars")

    p_demo = sub.add_parser("demo", help="Run 3-agent swarm orbit demo")
    p_demo.add_argument("--duration", type=float, default=5.0)
    p_demo.add_argument("--interval", type=float, default=0.25)
    p_demo.add_argument("--keep", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "list":
        print(json.dumps(list_active_avatars(state_dir=args.state_dir), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "set":
        av = AgentVizAvatar(
            agent_id=args.id,
            name=args.name,
            position_mm=(args.x, args.y, args.z),
            color_rgb=args.color,
            state_dir=args.state_dir,
        )
        added = av.update(args.label)
        print(json.dumps({"ok": True, "added": added, "id": av.agent_id}))
        return 0
    if args.cmd == "remove":
        removed = remove_agent_state(args.id, state_dir=args.state_dir)
        print(json.dumps({"ok": True, "removed": removed, "id": args.id}))
        return 0
    if args.cmd == "clear":
        removed = clear_avatars(prefix=args.prefix, state_dir=args.state_dir)
        print(json.dumps({"ok": True, "removed": removed}))
        return 0
    if args.cmd == "demo":
        ticks = run_swarm_orbit_demo(
            duration_sec=args.duration,
            interval_sec=args.interval,
            cleanup=not args.keep,
            state_dir=args.state_dir,
        )
        print(json.dumps({"ok": True, "ticks": ticks}))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
