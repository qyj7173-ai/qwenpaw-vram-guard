# -*- coding: utf-8 -*-
"""VRAM Guard — QwenPaw v2.3.1 Plugin Entry (Tools + PawApp).

Apache-2.0 License | Author: super_loong
Derived from ForgeOS-Kit heterogeneous compute & zero-VRAM knowledge bus architecture.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import sys
from pathlib import Path
from typing import Any, Dict

# Ensure plugin-local `core` package is importable regardless of how QwenPaw loads plugin.py
_PLUGIN_DIR = Path(__file__).resolve().parent
if str(_PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_DIR))

from core.isolation import run_hetero_isolation_benchmark, run_single_isolation_round  # noqa: E402
from core.probe import probe_resources  # noqa: E402
from core.relay import run_egpu_relay  # noqa: E402
from core.router import plan_compute_route  # noqa: E402
from core.state import load_state, record_event, reset_state  # noqa: E402
from core.vectorless_kb import search_zero_vram_kb  # noqa: E402

from qwenpaw.plugins.apps import HttpResponse, PawApp  # noqa: E402
from qwenpaw.plugins.tools import ToolContext, ToolResult, ToolSpec  # noqa: E402

APP_ID = "vram-guard"


def _make_tool_result(summary_text: str, payload: Dict[str, Any]) -> ToolResult:
    """Construct a ToolResult compatible across QwenPaw 2.3.x SDK minor revisions."""
    body = summary_text + "\n\n```json\n" + json.dumps(payload, ensure_ascii=False, indent=2) + "\n```"
    if hasattr(ToolResult, "text") and callable(getattr(ToolResult, "text")):
        try:
            return ToolResult.text(body)  # type: ignore[attr-defined]
        except Exception:
            pass
    try:
        sig = inspect.signature(ToolResult)
        params = sig.parameters
        kwargs: Dict[str, Any] = {}
        if "content" in params:
            kwargs["content"] = body
        elif "text" in params:
            kwargs["text"] = body
        elif "output" in params:
            kwargs["output"] = body
        if "metadata" in params:
            kwargs["metadata"] = payload
        if kwargs:
            return ToolResult(**kwargs)  # type: ignore[arg-type]
    except Exception:
        pass
    return ToolResult(body)  # type: ignore[misc]


def _extract_args(context_or_args: Any, maybe_args: Any = None) -> Dict[str, Any]:
    """Support both `(ctx, args)` and `(args,)` tool handler calling conventions."""
    if isinstance(maybe_args, dict):
        return maybe_args
    if isinstance(context_or_args, dict):
        return context_or_args
    if hasattr(context_or_args, "arguments") and isinstance(context_or_args.arguments, dict):
        return context_or_args.arguments
    return {}


async def _handle_probe_tool(ctx: ToolContext, args: Dict[str, Any] | None = None) -> ToolResult:
    params = _extract_args(ctx, args)
    sim = bool(params.get("simulate_vram_pressure", False))
    sim_pct = float(params.get("simulated_used_pct", 92.0))
    sim_total = int(params.get("simulated_total_mb", 16384))
    sim_name = str(params.get("simulated_gpu_name", "NVIDIA GeForce RTX 5060 Ti (16GB Simulated)"))

    res = await asyncio.to_thread(probe_resources, sim, sim_pct, sim_total, sim_name)
    gpu = res["gpu"]
    ram = res["ram"]
    if gpu["present"]:
        line = (
            f"[VRAM Guard 探针] 状态={res['pressure_level']} | 模式={res['mode']} | "
            f"GPU={gpu['name']} | 显存={gpu['vram_used_mb']}/{gpu['vram_total_mb']} MB ({gpu['vram_used_pct']}%, 可用 {gpu['vram_free_mb']} MB) | "
            f"RAM 可用={ram['ram_available_mb']} MB"
        )
    else:
        line = (
            f"[VRAM Guard 探针] 状态={res['pressure_level']} | 模式=RAM优雅降级(未检测到NVIDIA独显) | "
            f"RAM={ram['ram_used_mb']}/{ram['ram_total_mb']} MB ({ram['ram_used_pct']}%, 可用 {ram['ram_available_mb']} MB) | "
            f"CPU={res['cpu']['cpu_model']} ({res['cpu']['total_cpus']} 线程)"
        )
    await asyncio.to_thread(record_event, "probe", line, res, "latest_probe")
    return _make_tool_result(line, res)


async def _handle_isolate_tool(ctx: ToolContext, args: Dict[str, Any] | None = None) -> ToolResult:
    params = _extract_args(ctx, args)
    noise_workers = int(params.get("noise_workers", 8))
    rounds = int(params.get("rounds", 5))
    workload_iters = int(params.get("workload_iters", 50000))

    res = await asyncio.to_thread(
        run_hetero_isolation_benchmark,
        noise_workers=noise_workers,
        rounds=rounds,
        workload_iters=workload_iters,
    )
    line = (
        f"[大小核异构隔离实测] {res['os']} | API={res['os_affinity_api']} | "
        f"P-Core={res['p_cores']} vs E-Core={res['e_cores']} | "
        f"未隔离={res['unisolated']['avg_ms']} ms -> 隔离后={res['isolated']['avg_ms']} ms "
        f"(加速 {res['speedup_ratio']}x / 吞吐 +{res['throughput_gain_pct']}%)"
    )
    await asyncio.to_thread(record_event, "isolate", line, res, "latest_isolation")
    return _make_tool_result(line, res)


async def _handle_route_tool(ctx: ToolContext, args: Dict[str, Any] | None = None) -> ToolResult:
    params = _extract_args(ctx, args)
    task_name = str(params.get("task_name") or "local-llm-inference")
    required_vram_mb = int(params.get("required_vram_mb", 8192))
    allow_quant = bool(params.get("allow_quant_downgrade", True))
    prefer_pcore = bool(params.get("prefer_p_core_relay", True))
    allow_cloud = bool(params.get("allow_cloud_fallback", True))
    sim = bool(params.get("simulate_vram_pressure", False))
    sim_pct = float(params.get("simulated_used_pct", 92.0))
    sim_total = int(params.get("simulated_total_mb", 16384))

    res = await asyncio.to_thread(
        plan_compute_route,
        task_name=task_name,
        required_vram_mb=required_vram_mb,
        allow_quant_downgrade=allow_quant,
        prefer_p_core_relay=prefer_pcore,
        allow_cloud_fallback=allow_cloud,
        simulate_vram_pressure=sim,
        simulated_used_pct=sim_pct,
        simulated_total_mb=sim_total,
    )
    line = (
        f"[VRAM Guard 策略路由] 任务={res['task_name']} (需 {res['required_vram_mb']} MB) -> "
        f"决策={res['decision']} | 目标={res['recommended_target']} | 理由={res['reason']}"
    )
    await asyncio.to_thread(record_event, "route", line, res, "latest_route")
    return _make_tool_result(line, res)


async def _handle_relay_tool(ctx: ToolContext, args: Dict[str, Any] | None = None) -> ToolResult:
    params = _extract_args(ctx, args)
    scenario = str(params.get("scenario") or "sudden_detach")
    active_model = str(params.get("active_model") or "Qwen3-30B-A3B-Q3_K_M")
    kv_tokens = int(params.get("kv_tokens", 2048))
    p_cores = str(params.get("p_cores") or "0-5")

    res = await asyncio.to_thread(run_egpu_relay, scenario, active_model, kv_tokens, p_cores)
    line = (
        f"[VRAM Guard eGPU接力] 场景={res['scenario']} | 模型={res['active_model']} | "
        f"四步流水线总耗时={res['pipeline_total_ms']} ms (<1s SLA={'PASS' if res['within_1s_sla'] else 'FAIL'})"
    )
    await asyncio.to_thread(record_event, "relay", line, res, "latest_relay")
    return _make_tool_result(line, res)


async def _handle_search_tool(ctx: ToolContext, args: Dict[str, Any] | None = None) -> ToolResult:
    params = _extract_args(ctx, args)
    query = str(params.get("query") or "").strip()
    if not query:
        query = "显存 OOM 降级策略"
    docs_dir = params.get("docs_dir")
    top_k = int(params.get("top_k", 3))

    res = await asyncio.to_thread(search_zero_vram_kb, query, docs_dir, top_k)
    top_hit = res["citations"][0]["section_title"] if res["citations"] else "无命中"
    line = (
        f"[VRAM Guard 零显存检索] 查询=「{res['query']}」 | 显存占用=0 MB | "
        f"耗时={res['retrieval_ms']} ms | 命中={len(res['citations'])} 条 (Top1: {top_hit})"
    )
    await asyncio.to_thread(record_event, "search", line, res, "latest_search")
    return _make_tool_result(line, res)


async def _handle_state_tool(ctx: ToolContext, args: Dict[str, Any] | None = None) -> ToolResult:
    params = _extract_args(ctx, args)
    if bool(params.get("reset", False)):
        st = await asyncio.to_thread(reset_state)
        return _make_tool_result("[VRAM Guard 状态] 已重置持久化监控状态与历史审计日志。", st)
    st = await asyncio.to_thread(load_state)
    line = (
        f"[VRAM Guard 状态] 更新时间={st['updated_at']} | 审计事件数={len(st.get('history', []))}"
    )
    return _make_tool_result(line, st)


def _create_paw_app() -> PawApp:
    app = PawApp("VRAM Guard", app_id=APP_ID)

    def _safe_json(request: Any) -> Dict[str, Any]:
        try:
            body = request.json()
            return body if isinstance(body, dict) else {}
        except Exception:
            return {}

    @app.route("/state", methods=("GET",))
    async def api_state(_context, _request):
        st = await asyncio.to_thread(load_state)
        if st.get("latest_probe") is None:
            snap = await asyncio.to_thread(probe_resources, False)
            st = await asyncio.to_thread(
                record_event,
                "probe",
                f"面板初始化探针：{snap['mode']} ({snap['pressure_level']})",
                snap,
                "latest_probe",
            )
        return HttpResponse(st)

    @app.route("/telemetry", methods=("GET",))
    async def api_telemetry(_context, _request):
        st = await asyncio.to_thread(load_state)
        prev_probe = st.get("latest_probe") or {}
        prev_gpu_present = bool((prev_probe.get("gpu") or {}).get("present")) if prev_probe else None
        snap = await asyncio.to_thread(probe_resources, False)
        cur_gpu_present = bool((snap.get("gpu") or {}).get("present"))
        hotplug_event = None
        if prev_gpu_present is True and not cur_gpu_present:
            hotplug_event = "detached"
            st = await asyncio.to_thread(
                record_event,
                "hotplug",
                "检测到外置 GPU 物理断开，已自动切换至 CPU P-Core + RAM 优雅降级模式",
                snap,
                "latest_probe",
            )
        elif prev_gpu_present is False and cur_gpu_present:
            hotplug_event = "attached"
            st = await asyncio.to_thread(
                record_event,
                "hotplug",
                f"检测到外置 GPU 重新上线 ({snap['gpu']['name']})，已恢复 GPU 加速模式",
                snap,
                "latest_probe",
            )
        else:
            st["latest_probe"] = snap
        return HttpResponse({"probe": snap, "hotplug_event": hotplug_event, "state": st})

    @app.route("/isolate_round", methods=("POST",))
    async def api_isolate_round(_context, request):
        body = _safe_json(request)
        noise_workers = int(body.get("noise_workers", 8))
        workload_iters = int(body.get("workload_iters", 260000))
        r = await asyncio.to_thread(run_single_isolation_round, noise_workers, workload_iters)
        return HttpResponse(r)

    @app.route("/isolate_commit", methods=("POST",))
    async def api_isolate_commit(_context, request):
        body = _safe_json(request)
        iso_payload = body.get("result")
        if not isinstance(iso_payload, dict):
            return HttpResponse({"ok": False}, status=400)
        summary = (
            f"UI 5 轮直播压测：{iso_payload.get('noise_workers', 8)} 路干扰 | "
            f"{iso_payload.get('unisolated', {}).get('avg_ms')} ms -> {iso_payload.get('isolated', {}).get('avg_ms')} ms "
            f"({iso_payload.get('speedup_ratio')}x, +{iso_payload.get('throughput_gain_pct')}%)"
        )
        st = await asyncio.to_thread(record_event, "isolate", summary, iso_payload, "latest_isolation")
        return HttpResponse({"ok": True, "state": st})

    @app.route("/probe", methods=("POST",))
    async def api_probe(_context, request):
        body = _safe_json(request)
        sim = bool(body.get("simulate_vram_pressure", False))
        sim_pct = float(body.get("simulated_used_pct", 92.0))
        sim_total = int(body.get("simulated_total_mb", 16384))
        sim_name = str(body.get("simulated_gpu_name", "NVIDIA GeForce RTX 5060 Ti (16GB Simulated)"))
        res = await asyncio.to_thread(probe_resources, sim, sim_pct, sim_total, sim_name)
        summary = (
            f"UI 探针：模式={res['mode']} | 级别={res['pressure_level']} | "
            f"VRAM可用={res['gpu']['vram_free_mb']} MB | RAM可用={res['ram']['ram_available_mb']} MB"
        )
        st = await asyncio.to_thread(record_event, "probe", summary, res, "latest_probe")
        return HttpResponse({"result": res, "state": st})

    @app.route("/isolate", methods=("POST",))
    async def api_isolate(_context, request):
        body = _safe_json(request)
        noise_workers = int(body.get("noise_workers", 8))
        rounds = int(body.get("rounds", 5))
        workload_iters = int(body.get("workload_iters", 50000))
        res = await asyncio.to_thread(
            run_hetero_isolation_benchmark,
            noise_workers=noise_workers,
            rounds=rounds,
            workload_iters=workload_iters,
        )
        summary = (
            f"UI 大小核隔离实测：{noise_workers} 路干扰 | "
            f"{res['unisolated']['avg_ms']} ms -> {res['isolated']['avg_ms']} ms "
            f"({res['speedup_ratio']}x, +{res['throughput_gain_pct']}%)"
        )
        st = await asyncio.to_thread(record_event, "isolate", summary, res, "latest_isolation")
        return HttpResponse({"result": res, "state": st})

    @app.route("/route", methods=("POST",))
    async def api_route(_context, request):
        body = _safe_json(request)
        res = await asyncio.to_thread(
            plan_compute_route,
            task_name=str(body.get("task_name") or "Qwen3-30B-A3B 本地推理"),
            required_vram_mb=int(body.get("required_vram_mb", 14500)),
            allow_quant_downgrade=bool(body.get("allow_quant_downgrade", True)),
            prefer_p_core_relay=bool(body.get("prefer_p_core_relay", True)),
            allow_cloud_fallback=bool(body.get("allow_cloud_fallback", True)),
            simulate_vram_pressure=bool(body.get("simulate_vram_pressure", False)),
            simulated_used_pct=float(body.get("simulated_used_pct", 92.0)),
            simulated_total_mb=int(body.get("simulated_total_mb", 16384)),
        )
        summary = f"UI 路由：{res['task_name']} ({res['required_vram_mb']} MB) -> {res['decision']}"
        st = await asyncio.to_thread(record_event, "route", summary, res, "latest_route")
        return HttpResponse({"result": res, "state": st})

    @app.route("/relay", methods=("POST",))
    async def api_relay(_context, request):
        body = _safe_json(request)
        res = await asyncio.to_thread(
            run_egpu_relay,
            scenario=str(body.get("scenario") or "sudden_detach"),
            active_model=str(body.get("active_model") or "Qwen3-30B-A3B-Q3_K_M"),
            kv_tokens=int(body.get("kv_tokens", 2048)),
            p_cores=str(body.get("p_cores") or "0-5"),
        )
        summary = f"UI 接力：{res['scenario']} | 总耗时 {res['pipeline_total_ms']} ms"
        st = await asyncio.to_thread(record_event, "relay", summary, res, "latest_relay")
        return HttpResponse({"result": res, "state": st})

    @app.route("/search", methods=("POST",))
    async def api_search(_context, request):
        body = _safe_json(request)
        query = str(body.get("query") or "显存 OOM 降级策略").strip()
        docs_dir = body.get("docs_dir") or None
        top_k = int(body.get("top_k", 3))
        res = await asyncio.to_thread(search_zero_vram_kb, query, docs_dir, top_k)
        summary = f"UI 零显存检索：「{query}」 -> 命中 {len(res['citations'])} 条 (0 MB VRAM, {res['retrieval_ms']} ms)"
        st = await asyncio.to_thread(record_event, "search", summary, res, "latest_search")
        return HttpResponse({"result": res, "state": st})

    @app.route("/reset", methods=("POST",))
    async def api_reset(_context, _request):
        st = await asyncio.to_thread(reset_state)
        return HttpResponse({"ok": True, "state": st})

    return app


class Plugin:
    def register(self, context: Any) -> None:
        context.register_tool(
            ToolSpec(
                name="vram_probe_resources",
                description=(
                    "探测当前主机的 GPU 显存（nvidia-smi）、系统 RAM、CPU 异构大小核拓扑与 ForgeOS 守护进程状态；"
                    "无独显时自动优雅降级为 RAM 探针，并支持 simulate_vram_pressure=True 模拟显存告急压测。"
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "simulate_vram_pressure": {
                            "type": "boolean",
                            "description": "是否开启确定性显存告急模拟（供无独显或空载机器复现 OOM 预警）",
                            "default": False,
                        },
                        "simulated_used_pct": {
                            "type": "number",
                            "description": "模拟显存占用百分比（默认 92.0）",
                            "default": 92.0,
                        },
                        "simulated_total_mb": {
                            "type": "integer",
                            "description": "模拟显卡总显存 MB（默认 16384，即 16GB）",
                            "default": 16384,
                        },
                        "simulated_gpu_name": {
                            "type": "string",
                            "description": "模拟显卡型号名称",
                            "default": "NVIDIA GeForce RTX 5060 Ti (16GB Simulated)",
                        },
                    },
                    "additionalProperties": False,
                },
                handler=_handle_probe_tool,
                enabled=True,
            )
        )

        context.register_tool(
            ToolSpec(
                name="vram_benchmark_hetero_isolation",
                description=(
                    "在当前主机真机运行大小核异构隔离对比实测：自动识别 P-Core/E-Core 硬件拓扑，"
                    "在 Windows 调用 SetThreadAffinityMask+SetThreadPriority、在 Linux 调用 sched_setaffinity，"
                    "现场对比「后台干扰混跑」与「P-Core 专享 + E-Core 噪声隔离」的真实耗时与吞吐提升。"
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "noise_workers": {
                            "type": "integer",
                            "description": "并发后台干扰线程数（默认 8，范围 2-16）",
                            "default": 8,
                        },
                        "rounds": {
                            "type": "integer",
                            "description": "每阶段采样轮次（默认 5，范围 3-10）",
                            "default": 5,
                        },
                        "workload_iters": {
                            "type": "integer",
                            "description": "单次计算负载迭代次数（默认 50000）",
                            "default": 50000,
                        },
                    },
                    "additionalProperties": False,
                },
                handler=_handle_isolate_tool,
                enabled=True,
            )
        )

        context.register_tool(
            ToolSpec(
                name="vram_plan_route",
                description=(
                    "在启动本地大模型、ComfyUI 或医学 3D 分割（如 nnUNet CBCT）前执行显存准入评估与防 OOM 策略路由，"
                    "自动决策 ALLOW_GPU / DOWNGRADE_QUANT / RELAY_TO_CPU_PCORE / FALLBACK_CLOUD / REJECT_OOM_RISK。"
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "task_name": {
                            "type": "string",
                            "description": "待执行任务名称，例如 Qwen3-30B-A3B 或 nnunet-cbct-3d",
                        },
                        "required_vram_mb": {
                            "type": "integer",
                            "description": "任务预计需要占用的显存大小（MB）",
                        },
                        "allow_quant_downgrade": {
                            "type": "boolean",
                            "description": "显存不足时是否允许自动推荐更低量化档位（如 Q4_K_M / Q3_K_M）",
                            "default": True,
                        },
                        "prefer_p_core_relay": {
                            "type": "boolean",
                            "description": "GPU 不可用或显存不足时是否优先接力到主机 P-Core 性能核 + RAM",
                            "default": True,
                        },
                        "allow_cloud_fallback": {
                            "type": "boolean",
                            "description": "本地显存与内存均不足时是否允许回退至云端 API",
                            "default": True,
                        },
                        "simulate_vram_pressure": {
                            "type": "boolean",
                            "description": "是否启用显存告急模拟模式进行策略路由演练",
                            "default": False,
                        },
                        "simulated_used_pct": {
                            "type": "number",
                            "description": "模拟显存占用百分比（默认 92.0）",
                            "default": 92.0,
                        },
                        "simulated_total_mb": {
                            "type": "integer",
                            "description": "模拟总显存 MB（默认 16384）",
                            "default": 16384,
                        },
                    },
                    "required": ["task_name", "required_vram_mb"],
                    "additionalProperties": False,
                },
                handler=_handle_route_tool,
                enabled=True,
            )
        )

        context.register_tool(
            ToolSpec(
                name="vram_simulate_egpu_relay",
                description=(
                    "执行源自 ForgeOS-Kit 的 USB4 外置独显四步容错接力 / 优雅安全弹出流水线验证"
                    "（Checkpoint 快照命中 -> CUDA 释放 -> DRM 桌面护栏 -> P-Core 续跑）。"
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "scenario": {
                            "type": "string",
                            "enum": ["sudden_detach", "safe_detach"],
                            "description": "演练场景：sudden_detach（突发掉卡接力）或 safe_detach（四步优雅弹出）",
                            "default": "sudden_detach",
                        },
                        "active_model": {
                            "type": "string",
                            "description": "正在运行的本地模型名称",
                            "default": "Qwen3-30B-A3B-Q3_K_M",
                        },
                        "kv_tokens": {
                            "type": "integer",
                            "description": "已生成并受保护的 KV 上下文 Token 数",
                            "default": 2048,
                        },
                        "p_cores": {
                            "type": "string",
                            "description": "兜底续跑的 P-Core 核编号范围（如 0-5）",
                            "default": "0-5",
                        },
                    },
                    "additionalProperties": False,
                },
                handler=_handle_relay_tool,
                enabled=True,
            )
        )

        context.register_tool(
            ToolSpec(
                name="vram_zero_vram_search",
                description=(
                    "使用严格 0 MB 显存占用的三层目录树路由 + 双源中文同义词词林 + BM25 引擎检索运维手册或本地文档，"
                    "避免传统 Embedding 向量模型抢占大模型显存。"
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "中文或英文检索问题",
                        },
                        "docs_dir": {
                            "type": "string",
                            "description": "可选：本地文档目录路径（支持 .md/.txt/.docx）；留空则检索内置运维知识库",
                        },
                        "top_k": {
                            "type": "integer",
                            "description": "返回最相关的章节数量（默认 3）",
                            "default": 3,
                        },
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
                handler=_handle_search_tool,
                enabled=True,
            )
        )

        context.register_tool(
            ToolSpec(
                name="vram_get_guard_state",
                description="读取或重置 VRAM Guard 持久化状态（用于与前端 /apps/vram-guard 面板实时同步历史探针与决策记录）。",
                input_schema={
                    "type": "object",
                    "properties": {
                        "reset": {
                            "type": "boolean",
                            "description": "是否清空历史状态并重置",
                            "default": False,
                        }
                    },
                    "additionalProperties": False,
                },
                handler=_handle_state_tool,
                enabled=True,
            )
        )

        app = _create_paw_app()
        app.register(context)


plugin = Plugin()


def register(context: Any) -> None:
    plugin.register(context)
