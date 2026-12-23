"""Persistent state store for VRAM Guard (chat tools <-> frontend panel sync)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

STATE_DIR = Path.home() / ".qwenpaw" / "vram_guard"
STATE_FILE = STATE_DIR / "state.json"
MAX_HISTORY = 30

_LOCK = threading.Lock()


def _default_state() -> Dict[str, Any]:
    return {
        "version": 1,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "latest_probe": None,
        "latest_isolation": None,
        "latest_route": None,
        "latest_relay": None,
        "latest_search": None,
        "simulation": {
            "enabled": False,
            "simulated_gpu_name": "NVIDIA GeForce RTX 5060 Ti (16GB Simulated)",
            "simulated_total_mb": 16384,
            "simulated_used_pct": 92.0,
        },
        "history": [],
    }


def load_state() -> Dict[str, Any]:
    with _LOCK:
        if not STATE_FILE.exists():
            return _default_state()
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return _default_state()
            base = _default_state()
            base.update(data)
            return base
        except Exception:
            return _default_state()


def save_state(state: Dict[str, Any]) -> Dict[str, Any]:
    with _LOCK:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        state["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        tmp = STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(STATE_FILE)
        return state


def record_event(kind: str, summary: str, payload: Dict[str, Any], field_name: str) -> Dict[str, Any]:
    state = load_state()
    state[field_name] = payload
    history: List[Dict[str, Any]] = list(state.get("history") or [])
    history.insert(
        0,
        {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "kind": kind,
            "summary": summary,
        },
    )
    state["history"] = history[:MAX_HISTORY]
    return save_state(state)


def reset_state() -> Dict[str, Any]:
    return save_state(_default_state())
