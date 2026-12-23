"""OOM Pre-Flight Policy Router for QwenPaw local & heterogeneous workloads."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from .probe import probe_resources

# Quantization memory scaling ratios relative to FP16 baseline (approximate GGUF/runtime footprint)
QUANT_LADDER = [
    {"tier": "FP16 / BF16", "ratio": 1.00, "quality": "原生高精度", "notes": "需要完整显存余量"},
    {"tier": "Q8_0", "ratio": 0.56, "quality": "近无损精度", "notes": "推荐 16GB 卡运行 7B-14B"},
    {"tier": "Q4_K_M", "ratio": 0.34, "quality": "均衡主力档", "notes": "显存减半以上，速度最快"},
    {"tier": "Q3_K_M", "ratio": 0.27, "quality": "极限压缩档", "notes": "16GB 卡运行 30B MoE 推荐"},
    {"tier": "IQ2_XXS", "ratio": 0.20, "quality": "应急保底档", "notes": "仅用于极低显存应急"},
]

SAFETY_HEADROOM_MB = 1024  # Reserve 1 GB safety buffer to prevent CUDA OOM / desktop compositor freeze


def plan_compute_route(
    task_name: str,
    required_vram_mb: int,
    allow_quant_downgrade: bool = True,
    prefer_p_core_relay: bool = True,
    allow_cloud_fallback: bool = True,
    simulate_vram_pressure: bool = False,
    simulated_used_pct: float = 92.0,
    simulated_total_mb: int = 16384,
    probe_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate whether a task can safely run on local GPU, or route to quant downgrade / P-Core CPU / Cloud."""
    t0 = time.perf_counter()
    snap = probe_snapshot or probe_resources(
        simulate_vram_pressure=simulate_vram_pressure,
        simulated_used_pct=simulated_used_pct,
        simulated_total_mb=simulated_total_mb,
    )

    gpu = snap["gpu"]
    ram = snap["ram"]
    cpu = snap["cpu"]

    req_mb = max(256, int(required_vram_mb))
    gpu_present = bool(gpu.get("present"))
    free_vram = int(gpu.get("vram_free_mb", 0)) if gpu_present else 0
    usable_vram = max(0, free_vram - SAFETY_HEADROOM_MB) if gpu_present else 0
    avail_ram = int(ram.get("ram_available_mb", 0))
    usable_ram = max(0, avail_ram - 2048)

    decision = "REJECT_OOM_RISK"
    severity = "CRITICAL"
    recommended_quant: Optional[str] = None
    recommended_target = "none"
    reason = ""
    actions: List[str] = []

    # 1. Direct GPU execution if headroom is sufficient
    if gpu_present and req_mb <= usable_vram:
        decision = "ALLOW_GPU"
        severity = "SAFE"
        recommended_target = f"Local GPU ({gpu['name']})"
        recommended_quant = "原定精度直通"
        reason = (
            f"当前可用显存 {free_vram} MB（扣除 {SAFETY_HEADROOM_MB} MB 安全缓冲后可分配 {usable_vram} MB），"
            f"满足任务「{task_name}」所需的 {req_mb} MB，可直接安全拉起。"
        )
        actions = [
            f"锁定显存安全红线：保留至少 {SAFETY_HEADROOM_MB} MB 给系统桌面合成器（防黑屏/卡死）。",
            "若同时运行本地知识库检索，请使用 VRAM Guard 零显存目录树引擎（0 MB VRAM 占用）。",
        ]
    else:
        # 2. Try quantization downgrade on GPU if GPU exists and allowed
        if gpu_present and allow_quant_downgrade and usable_vram >= 1024:
            for tier in QUANT_LADDER[1:]:
                est_mb = int(round(req_mb * tier["ratio"]))
                if est_mb <= usable_vram:
                    decision = "DOWNGRADE_QUANT"
                    severity = "WARNING"
                    recommended_target = f"Local GPU ({gpu['name']}) @ {tier['tier']}"
                    recommended_quant = tier["tier"]
                    reason = (
                        f"原任务需求 {req_mb} MB 超出当前可安全分配显存 {usable_vram} MB（可用 {free_vram} MB，已预留 "
                        f"{SAFETY_HEADROOM_MB} MB 护栏）；自动降级至 {tier['tier']} 后预计仅需 {est_mb} MB，可避免 OOM 崩溃。"
                    )
                    actions = [
                        f"将模型/算子权重切换为 {tier['tier']}（预计显存占用 {est_mb} MB）。",
                        "优先卸载闲置的 Embedding/视觉模型缓存；保持知识检索走 0 MB 显存目录树通道。",
                    ]
                    if gpu.get("processes"):
                        top_proc = max(gpu["processes"], key=lambda p: p.get("used_vram_mb", 0))
                        actions.append(
                            f"可选释放：当前最高显存占用进程为 {top_proc['name']} (PID {top_proc['pid']}, {top_proc['used_vram_mb']} MB)。"
                        )
                    break

        # 3. Try P-Core CPU heterogeneous relay if still not satisfied
        if decision == "REJECT_OOM_RISK" and prefer_p_core_relay and usable_ram >= int(req_mb * 0.65):
            decision = "RELAY_TO_CPU_PCORE"
            severity = "WARNING"
            p_cores = cpu.get("p_cores", "0-5")
            recommended_target = f"CPU P-Core 性能核隔离 ({p_cores}) + RAM ({avail_ram} MB 可用)"
            recommended_quant = "Q4_K_M / Q3_K_M (CPU GGUF)"
            if not gpu_present:
                reason = (
                    f"未检测到可用 NVIDIA 独显（已优雅降级至 CPU/RAM 模式），系统可用内存 {avail_ram} MB 充足；"
                    f"建议切换至 P-Core ({p_cores}) 隔离推理路径并开启透明大页（THP=always）。"
                )
            else:
                reason = (
                    f"GPU 可安全分配显存仅 {usable_vram} MB，无法承载任务「{task_name}」({req_mb} MB)；"
                    f"已触发 ForgeOS 异构接力策略，平滑切换至主机 P-Core ({p_cores}) + {avail_ram} MB 可用内存续跑，避免 OOM。"
                )
            actions = [
                f"绑定推理线程至 P-Core 性能大核（{p_cores}），避免后台 E-Core 噪声抢占。",
                "若在 Linux + ForgeOS-Kit 环境，可通过 `forge-ctl run --compute` 自动启用 cgroups v2 隔离与 THP=always（实测吞吐 +118.4%，TTFT -64.9%）。",
            ]

        # 4. Fallback to Cloud API if allowed
        if decision == "REJECT_OOM_RISK" and allow_cloud_fallback:
            decision = "FALLBACK_CLOUD"
            severity = "WARNING"
            recommended_target = "Cloud API (DashScope / ModelScope OpenAI-Compatible Endpoint)"
            recommended_quant = "Cloud Remote Inference"
            reason = (
                f"本地可用显存（{free_vram} MB）与可用内存（{avail_ram} MB）均不足以安全运行「{task_name}」({req_mb} MB)，"
                f"已自动阻断本地加载并路由至云端 API，保障 QwenPaw 会话不中断。"
            )
            actions = [
                "将当前大上下文/重推理请求路由至云端模型 Provider。",
                "保留本地轻量任务与 0 MB 显存目录树检索在端侧运行，实现云边协同。",
            ]

        # 5. Hard OOM Rejection
        if decision == "REJECT_OOM_RISK":
            reason = (
                f"硬拦截：任务「{task_name}」需 {req_mb} MB，当前可用显存 {free_vram} MB、可用内存 {avail_ram} MB，"
                f"且未允许降级/云端回退。已主动拦截以防止系统 OOM 或桌面死锁。"
            )
            actions = [
                "建议开启 `allow_quant_downgrade=True` 或 `allow_cloud_fallback=True` 重新评估。",
                "或先清理现有 GPU 占用进程后重试。",
            ]

    # Suite synergy hint (OralCBCT 3D Studio & Textbook Auditor)
    synergy_note = ""
    low_task = task_name.lower()
    if any(k in low_task for k in ("cbct", "nnunet", "tooth", "dental", "3d", "口腔")):
        synergy_note = (
            "【三件套联动提示】检测到医学 3D 分割/口腔 CBCT 重载任务：VRAM Guard 已完成推理前显存准入核验。"
            "若后续 OralCBCT 3D Studio 牙位校验发现编号冲突或临床疑点，可继续调用口腔教材审校 Agent 检索权威页码依据。"
        )

    plan_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "ok": True,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "plan_ms": plan_ms,
        "task_name": task_name,
        "required_vram_mb": req_mb,
        "safety_headroom_mb": SAFETY_HEADROOM_MB,
        "decision": decision,
        "severity": severity,
        "recommended_target": recommended_target,
        "recommended_quant": recommended_quant,
        "reason": reason,
        "actions": actions,
        "synergy_note": synergy_note,
        "telemetry_summary": {
            "mode": snap["mode"],
            "pressure_level": snap["pressure_level"],
            "gpu_present": gpu_present,
            "gpu_name": gpu.get("name"),
            "vram_total_mb": gpu.get("vram_total_mb", 0),
            "vram_used_mb": gpu.get("vram_used_mb", 0),
            "vram_free_mb": free_vram,
            "vram_used_pct": gpu.get("vram_used_pct", 0.0),
            "ram_available_mb": avail_ram,
            "p_cores": cpu.get("p_cores"),
        },
    }
