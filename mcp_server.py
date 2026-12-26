#!/usr/bin/env python3
"""VRAM Guard — Universal Zero-Dependency MCP Server (stdio JSON-RPC 2.0).

Apache-2.0 License | Author: super_loong
Works out-of-the-box with ZERO `pip install` dependencies on Python 3.9+ across
Windows, Linux, and macOS. Compatible with any MCP-compliant host:
Cursor, Claude Desktop, Claude Code, Antigravity, Windsurf, Cline, Cherry Studio, etc.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable, Dict, List

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.isolation import run_hetero_isolation_benchmark  # noqa: E402
from core.probe import _probe_cpu_topology, probe_resources  # noqa: E402
from core.relay import run_egpu_relay  # noqa: E402
from core.router import plan_compute_route  # noqa: E402
from core.vectorless_kb import search_zero_vram_kb  # noqa: E402

SERVER_NAME = "vram-guard-mcp"
SERVER_VERSION = "1.1.0"
PROTOCOL_VERSION = "2024-11-05"


def _apply_process_affinity(pid: int, cpus: List[int], tier: str) -> Dict[str, Any]:
    """Bind a child process to P-Core or E-Core logical CPUs using OS-native APIs."""
    sys_name = platform.system()
    if not cpus:
        return {"applied": False, "api": "none"}

    if sys_name == "Windows":
        try:
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            PROCESS_SET_INFORMATION = 0x0200
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
            k32.SetProcessAffinityMask.restype = wintypes.BOOL
            k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k32.SetPriorityClass.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL

            mask = 0
            for c in cpus:
                if 0 <= c < 64:
                    mask |= 1 << c
            h = k32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                return {"applied": False, "api": "Win32 OpenProcess failed"}
            try:
                ok_aff = bool(k32.SetProcessAffinityMask(h, ctypes.c_size_t(mask)))
                prio = 0x00008000 if tier == "p_core" else 0x00004000
                k32.SetPriorityClass(h, prio)
                return {
                    "applied": ok_aff,
                    "mask_hex": hex(mask),
                    "api": "Win32 SetProcessAffinityMask + SetPriorityClass",
                }
            finally:
                k32.CloseHandle(h)
        except Exception as exc:
            return {"applied": False, "api": f"Win32 error: {exc}"}

    if sys_name == "Linux":
        try:
            os.sched_setaffinity(pid, set(cpus))
            return {"applied": True, "api": "Linux os.sched_setaffinity"}
        except Exception as exc:
            return {"applied": False, "api": f"Linux error: {exc}"}

    return {"applied": False, "api": f"{sys_name} fallback"}


def _tool_probe_hardware(args: Dict[str, Any]) -> Dict[str, Any]:
    return probe_resources(
        simulate_vram_pressure=bool(args.get("simulate_vram_pressure", False)),
        simulated_used_pct=float(args.get("simulated_used_pct", 92.0)),
        simulated_total_mb=int(args.get("simulated_total_mb", 16384)),
    )


def _tool_plan_vram_route(args: Dict[str, Any]) -> Dict[str, Any]:
    return plan_compute_route(
        task_name=str(args.get("task_name") or "local-llm-inference"),
        required_vram_mb=int(args.get("required_vram_mb", 8192)),
        allow_quant_downgrade=bool(args.get("allow_quant_downgrade", True)),
        prefer_p_core_relay=bool(args.get("prefer_p_core_relay", True)),
        allow_cloud_fallback=bool(args.get("allow_cloud_fallback", True)),
        simulate_vram_pressure=bool(args.get("simulate_vram_pressure", False)),
        simulated_used_pct=float(args.get("simulated_used_pct", 92.0)),
        simulated_total_mb=int(args.get("simulated_total_mb", 16384)),
    )


def _tool_benchmark_hetero_isolation(args: Dict[str, Any]) -> Dict[str, Any]:
    return run_hetero_isolation_benchmark(
        noise_workers=int(args.get("noise_workers", 8)),
        rounds=int(args.get("rounds", 5)),
        workload_iters=int(args.get("workload_iters", 50000)),
    )


def _tool_run_with_core_affinity(args: Dict[str, Any]) -> Dict[str, Any]:
    command = str(args.get("command") or "").strip()
    if not command:
        raise ValueError("Missing required parameter: command")
    tier = "e_core" if str(args.get("tier", "p_core")).lower().startswith("e") else "p_core"
    cwd = str(args.get("cwd") or "").strip() or None
    timeout_sec = max(5, min(600, int(args.get("timeout_sec", 120))))

    cpu = _probe_cpu_topology()
    cpus = cpu.get("e_core_list" if tier == "e_core" else "p_core_list") or []
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        command,
        shell=True,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    aff_info = _apply_process_affinity(proc.pid, cpus, tier)
    try:
        stdout, stderr = proc.communicate(timeout=timeout_sec)
        exit_code = proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        exit_code = -1
        timed_out = True

    return {
        "ok": exit_code == 0 and not timed_out,
        "tier": tier,
        "pinned_cores": cpus,
        "affinity": aff_info,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "stdout": stdout[-4000:],
        "stderr": stderr[-2000:],
    }


def _tool_simulate_egpu_relay(args: Dict[str, Any]) -> Dict[str, Any]:
    return run_egpu_relay(
        scenario=str(args.get("scenario") or "sudden_detach"),
        active_model=str(args.get("active_model") or "Qwen3-30B-A3B-Q3_K_M"),
        kv_tokens=int(args.get("kv_tokens", 2048)),
        p_cores=str(args.get("p_cores") or "0-5"),
    )


def _tool_zero_vram_search(args: Dict[str, Any]) -> Dict[str, Any]:
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("Missing required parameter: query")
    docs_dir = str(args.get("docs_dir") or "").strip() or None
    top_k = int(args.get("top_k", 3))
    return search_zero_vram_kb(query=query, docs_dir=docs_dir, top_k=top_k)


TOOL_DEFS: List[Dict[str, Any]] = [
    {
        "name": "probe_hardware",
        "description": "Probe real-time NVIDIA GPU VRAM, system RAM, P-Core/E-Core CPU topology, per-core utilization, and optional Linux ForgeOS-Kit daemons. Gracefully degrades when no discrete GPU is present.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "simulate_vram_pressure": {"type": "boolean", "description": "Enable deterministic VRAM pressure simulation", "default": False},
                "simulated_used_pct": {"type": "number", "description": "Simulated VRAM usage percentage", "default": 92.0},
                "simulated_total_mb": {"type": "integer", "description": "Simulated total VRAM in MB", "default": 16384},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "plan_vram_route",
        "description": "Pre-flight OOM policy router before launching heavy local LLMs, image generators, or 3D workloads. Reserves 1024 MB safety headroom and decides ALLOW_GPU / DOWNGRADE_QUANT / RELAY_TO_CPU_PCORE / FALLBACK_CLOUD / REJECT_OOM_RISK.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_name": {"type": "string", "description": "Workload name, e.g. 'Qwen3-30B-A3B' or 'ComfyUI Flux'"},
                "required_vram_mb": {"type": "integer", "description": "Estimated required VRAM in MB", "default": 8192},
                "allow_quant_downgrade": {"type": "boolean", "default": True},
                "prefer_p_core_relay": {"type": "boolean", "default": True},
                "allow_cloud_fallback": {"type": "boolean", "default": True},
                "simulate_vram_pressure": {"type": "boolean", "default": False},
                "simulated_used_pct": {"type": "number", "default": 92.0},
                "simulated_total_mb": {"type": "integer", "default": 16384},
            },
            "required": ["task_name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "benchmark_hetero_isolation",
        "description": "Run a live side-by-side P-Core vs E-Core heterogeneous CPU isolation benchmark using OS-native thread affinity APIs (Win32 SetThreadAffinityMask / Linux os.sched_setaffinity).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "noise_workers": {"type": "integer", "description": "Concurrent background noise workers (2-16)", "default": 8},
                "rounds": {"type": "integer", "description": "Sample rounds per phase (3-10)", "default": 5},
                "workload_iters": {"type": "integer", "description": "Compute iterations per round", "default": 50000},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "run_with_core_affinity",
        "description": "Execute a local shell command pinned to P-Cores (high priority, for heavy builds/rendering/inference) or E-Cores (below-normal priority, for background indexing/packaging without lagging foreground apps).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Shell command to run"},
                "tier": {"type": "string", "enum": ["p_core", "e_core"], "description": "Target CPU tier", "default": "p_core"},
                "cwd": {"type": "string", "description": "Optional working directory", "default": ""},
                "timeout_sec": {"type": "integer", "description": "Timeout in seconds (5-600)", "default": 120},
            },
            "required": ["command"],
            "additionalProperties": False,
        },
    },
    {
        "name": "simulate_egpu_relay",
        "description": "Run the USB4 eGPU 4-step failover / safe-detach relay verification pipeline (<1000 ms SLA).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scenario": {"type": "string", "enum": ["sudden_detach", "safe_detach"], "default": "sudden_detach"},
                "active_model": {"type": "string", "default": "Qwen3-30B-A3B-Q3_K_M"},
                "kv_tokens": {"type": "integer", "default": 2048},
                "p_cores": {"type": "string", "default": "0-5"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "zero_vram_search",
        "description": "Strict 0 MB VRAM local knowledge search using 3-tier directory tree routing + synonym expansion + BM25 scoring with exact file/line citations. Supports any local .md/.txt/.docx directory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query (Chinese/English)"},
                "docs_dir": {"type": "string", "description": "Optional local directory path to search (defaults to built-in playbooks)", "default": ""},
                "top_k": {"type": "integer", "description": "Max citations to return (1-10)", "default": 3},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
]

TOOL_HANDLERS: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {
    "probe_hardware": _tool_probe_hardware,
    "plan_vram_route": _tool_plan_vram_route,
    "benchmark_hetero_isolation": _tool_benchmark_hetero_isolation,
    "run_with_core_affinity": _tool_run_with_core_affinity,
    "simulate_egpu_relay": _tool_simulate_egpu_relay,
    "zero_vram_search": _tool_zero_vram_search,
}


def _send(msg: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _handle_request(req: Dict[str, Any]) -> None:
    method = req.get("method", "")
    req_id = req.get("id")
    params = req.get("params") or {}

    if req_id is None:
        return

    if method == "initialize":
        _send(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            }
        )
        return

    if method == "ping":
        _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        return

    if method == "tools/list":
        _send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFS}})
        return

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        handler = TOOL_HANDLERS.get(tool_name)
        if handler is None:
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
                }
            )
            return
        try:
            data = handler(arguments if isinstance(arguments, dict) else {})
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
                        "isError": False,
                    },
                }
            )
        except Exception as exc:
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)}],
                        "isError": True,
                    },
                }
            )
        return

    _send(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    )


def main() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            _send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}})
            continue
        if isinstance(req, dict):
            _handle_request(req)


if __name__ == "__main__":
    main()
