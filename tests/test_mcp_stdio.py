#!/usr/bin/env python3
"""End-to-end stdio JSON-RPC 2.0 verification for VRAM Guard Universal MCP Server."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "mcp_server.py"


def main() -> None:
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "probe_hardware", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "plan_vram_route", "arguments": {"task_name": "Qwen3-30B-A3B", "required_vram_mb": 14500, "simulate_vram_pressure": True, "simulated_used_pct": 68.0}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "run_with_core_affinity", "arguments": {"command": "python -c \"print('affinity_ok')\"", "tier": "p_core"}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "zero_vram_search", "arguments": {"query": "外置显卡掉线 爆显存降级 零显存检索", "top_k": 3}}},
    ]

    payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n"
    proc = subprocess.Popen(
        [sys.executable, str(SERVER)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    out, err = proc.communicate(payload, timeout=15)
    assert proc.returncode == 0, f"MCP server exited with {proc.returncode}: {err}"
    responses = [json.loads(line) for line in out.splitlines() if line.strip()]
    assert len(responses) == 6, f"Expected 6 JSON-RPC responses, got {len(responses)}"

    init_res = responses[0]["result"]
    assert init_res["serverInfo"]["name"] == "vram-guard-mcp"
    print(f"[PASS] initialize: {init_res['serverInfo']} (protocol {init_res['protocolVersion']})")

    tools = [t["name"] for t in responses[1]["result"]["tools"]]
    assert len(tools) == 6, f"Expected 6 MCP tools, got {tools}"
    print(f"[PASS] tools/list ({len(tools)} tools): {tools}")

    probe = json.loads(responses[2]["result"]["content"][0]["text"])
    assert probe["ok"] is True
    print(f"[PASS] probe_hardware: mode={probe['mode']} | gpu={probe['gpu']['name']} | p_cores={probe['cpu']['p_cores']}")

    route = json.loads(responses[3]["result"]["content"][0]["text"])
    assert route["decision"] == "DOWNGRADE_QUANT"
    print(f"[PASS] plan_vram_route: decision={route['decision']} | quant={route['recommended_quant']}")

    aff = json.loads(responses[4]["result"]["content"][0]["text"])
    assert aff["ok"] is True and "affinity_ok" in aff["stdout"]
    print(f"[PASS] run_with_core_affinity(p_core): cores={aff['pinned_cores']} | api={aff['affinity']['api']}")

    kb = json.loads(responses[5]["result"]["content"][0]["text"])
    assert kb["vram_mb"] == 0 and len(kb["citations"]) >= 2
    print(f"[PASS] zero_vram_search: vram_mb={kb['vram_mb']} | ms={kb['retrieval_ms']} | hits={len(kb['citations'])}")
    print("[ALL MCP STDIO E2E CHECKS PASSED]")


if __name__ == "__main__":
    main()
