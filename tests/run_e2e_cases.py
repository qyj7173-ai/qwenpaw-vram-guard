#!/usr/bin/env python3
"""End-to-end verification harness for VRAM Guard (QwenPaw v2.3.1 plugin)."""

from __future__ import annotations

import asyncio
import json
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]


def _install_qwenpaw_sdk_shim() -> None:
    """Install a faithful in-memory shim of qwenpaw.plugins.{apps,tools} for Linux CI verification."""
    qwenpaw_mod = types.ModuleType("qwenpaw")
    plugins_mod = types.ModuleType("qwenpaw.plugins")
    apps_mod = types.ModuleType("qwenpaw.plugins.apps")
    tools_mod = types.ModuleType("qwenpaw.plugins.tools")

    class HttpResponse:
        def __init__(self, body: Any, status: int = 200) -> None:
            self.body = body
            self.status = status

    class PawApp:
        def __init__(self, name: str, app_id: str) -> None:
            self.name = name
            self.app_id = app_id
            self.routes: Dict[Tuple[str, str], Callable[..., Any]] = {}

        def route(self, path: str, methods: Tuple[str, ...] = ("GET",)):
            def decorator(fn: Callable[..., Any]):
                for m in methods:
                    self.routes[(m.upper(), path)] = fn
                return fn

            return decorator

        def register(self, ctx: Any) -> None:
            ctx.register_app(self)

    @dataclass
    class ToolSpec:
        name: str
        description: str
        input_schema: Dict[str, Any]
        handler: Callable[..., Any]
        enabled: bool = True

    @dataclass
    class ToolContext:
        arguments: Dict[str, Any] = field(default_factory=dict)

    @dataclass
    class ToolResult:
        content: str
        metadata: Dict[str, Any] = field(default_factory=dict)

    apps_mod.HttpResponse = HttpResponse  # type: ignore[attr-defined]
    apps_mod.PawApp = PawApp  # type: ignore[attr-defined]
    tools_mod.ToolSpec = ToolSpec  # type: ignore[attr-defined]
    tools_mod.ToolContext = ToolContext  # type: ignore[attr-defined]
    tools_mod.ToolResult = ToolResult  # type: ignore[attr-defined]

    sys.modules["qwenpaw"] = qwenpaw_mod
    sys.modules["qwenpaw.plugins"] = plugins_mod
    sys.modules["qwenpaw.plugins.apps"] = apps_mod
    sys.modules["qwenpaw.plugins.tools"] = tools_mod


class _FakeRequest:
    def __init__(self, payload: Dict[str, Any] | None = None) -> None:
        self._payload = payload or {}

    def json(self) -> Dict[str, Any]:
        return self._payload


class _FakePluginContext:
    def __init__(self) -> None:
        self.tools: Dict[str, Any] = {}
        self.apps: List[Any] = []

    def register_tool(self, spec: Any) -> None:
        assert spec.enabled is True, f"Tool {spec.name} must have enabled=True"
        assert spec.input_schema.get("additionalProperties") is False, (
            f"Tool {spec.name} input_schema must set additionalProperties=False"
        )
        self.tools[spec.name] = spec

    def register_app(self, app: Any) -> None:
        self.apps.append(app)


async def main() -> None:
    # 1. Validate plugin.json
    manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["id"] == "vram-guard"
    assert manifest["type"] == "app"
    assert manifest["author"] == "super_loong"
    assert manifest["qwenpaw_version"]["min"] == "2.3.1"
    assert manifest["meta"]["license"] == "Apache-2.0"
    assert manifest["meta"]["pawapp"]["entry_page"] == "/apps/vram-guard"
    print("[PASS] plugin.json manifest schema validated")

    # 2. Load plugin.py with QwenPaw SDK shim
    _install_qwenpaw_sdk_shim()
    sys.path.insert(0, str(ROOT))
    import plugin as plugin_mod  # type: ignore

    ctx = _FakePluginContext()
    plugin_mod.plugin.register(ctx)
    assert len(ctx.tools) == 6, f"Expected 6 tools, got {len(ctx.tools)}"
    assert len(ctx.apps) == 1 and ctx.apps[0].app_id == "vram-guard"
    app = ctx.apps[0]
    print(f"[PASS] Registered {len(ctx.tools)} tools: {list(ctx.tools.keys())}")
    print(f"[PASS] Registered PawApp '{app.app_id}' with {len(app.routes)} routes")

    # Reset state before running cases
    await app.routes[("POST", "/reset")](ctx, _FakeRequest({}))

    # Case 1: P-Core / E-Core heterogeneous CPU isolation live benchmark + hardware probe
    r1_probe = await ctx.tools["vram_probe_resources"].handler(
        sys.modules["qwenpaw.plugins.tools"].ToolContext(),
        {"simulate_vram_pressure": False},
    )
    r1_iso = await ctx.tools["vram_benchmark_hetero_isolation"].handler(
        sys.modules["qwenpaw.plugins.tools"].ToolContext(),
        {"noise_workers": 8, "rounds": 5, "workload_iters": 50000},
    )
    print("\n=== CASE 1A: 跨平台硬件与大小核拓扑探针 ===")
    print(json.dumps(r1_probe.metadata, ensure_ascii=False, indent=2))
    assert r1_probe.metadata["ok"] is True
    print("\n=== CASE 1B: 大小核异构隔离真机实测 (P-Core 绑定 vs 8 路后台干扰) ===")
    print(json.dumps(r1_iso.metadata, ensure_ascii=False, indent=2))
    assert r1_iso.metadata["ok"] is True
    assert r1_iso.metadata["speedup_ratio"] >= 1.0

    # Case 2: Simulated 92% VRAM pressure -> OOM Pre-Flight Policy Router (nnunet-cbct-3d & Qwen3-30B)
    r2_cbct = await ctx.tools["vram_plan_route"].handler(
        sys.modules["qwenpaw.plugins.tools"].ToolContext(),
        {
            "task_name": "nnunet-cbct-3d 口腔3D牙齿分割",
            "required_vram_mb": 8192,
            "simulate_vram_pressure": True,
            "simulated_used_pct": 92.0,
            "simulated_total_mb": 16384,
            "allow_quant_downgrade": True,
            "prefer_p_core_relay": True,
            "allow_cloud_fallback": True,
        },
    )
    print("\n=== CASE 2A: 显存告急 (92%) 下的 OralCBCT nnUNet 3D 准入路由 ===")
    print(json.dumps(r2_cbct.metadata, ensure_ascii=False, indent=2))
    assert r2_cbct.metadata["decision"] in ("RELAY_TO_CPU_PCORE", "FALLBACK_CLOUD", "DOWNGRADE_QUANT")
    assert "三件套联动提示" in r2_cbct.metadata["synergy_note"]

    r2_quant = await ctx.tools["vram_plan_route"].handler(
        sys.modules["qwenpaw.plugins.tools"].ToolContext(),
        {
            "task_name": "Qwen3-30B-A3B 本地推理",
            "required_vram_mb": 14500,
            "simulate_vram_pressure": True,
            "simulated_used_pct": 68.0,
            "simulated_total_mb": 16384,
            "allow_quant_downgrade": True,
        },
    )
    print("\n=== CASE 2B: 显存紧张 (68%) 下的 Qwen3-30B 自动量化降级 ===")
    print(json.dumps(r2_quant.metadata, ensure_ascii=False, indent=2))
    assert r2_quant.metadata["decision"] == "DOWNGRADE_QUANT"

    # Case 3: USB4 eGPU 4-step failover relay + 0 MB VRAM vectorless knowledge search
    r3_relay = await ctx.tools["vram_simulate_egpu_relay"].handler(
        sys.modules["qwenpaw.plugins.tools"].ToolContext(),
        {"scenario": "sudden_detach", "active_model": "Qwen3-30B-A3B-Q3_K_M", "kv_tokens": 2048, "p_cores": "0-5"},
    )
    r3_kb = await ctx.tools["vram_zero_vram_search"].handler(
        sys.modules["qwenpaw.plugins.tools"].ToolContext(),
        {"query": "外置显卡掉线 爆显存降级 零显存检索", "top_k": 3},
    )
    print("\n=== CASE 3A: USB4 eGPU 突发掉卡四步接力演练 ===")
    print(json.dumps(r3_relay.metadata, ensure_ascii=False, indent=2))
    assert r3_relay.metadata["within_1s_sla"] is True

    print("\n=== CASE 3B: 0 MB 显存零向量目录树知识检索 ===")
    print(json.dumps(r3_kb.metadata, ensure_ascii=False, indent=2))
    assert r3_kb.metadata["vram_mb"] == 0
    assert len(r3_kb.metadata["citations"]) >= 2

    # Verify PawApp /state returns persisted history synced from all tool calls
    http_state = await app.routes[("GET", "/state")](ctx, _FakeRequest())
    assert http_state.status == 200
    assert len(http_state.body["history"]) >= 6
    print(f"\n[PASS] PawApp GET /state synced {len(http_state.body['history'])} audit events")
    print("[ALL E2E CHECKS PASSED]")


if __name__ == "__main__":
    asyncio.run(main())
