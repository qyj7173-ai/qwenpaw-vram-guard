# VRAM Guard — 显存守卫与异构算力调度插件（QwenPaw `v2.3.1`）

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![QwenPaw](https://img.shields.io/badge/QwenPaw-%3E%3D2.3.1-0ea5e9.svg)]()
[![Zero-Deps](https://img.shields.io/badge/Python_Deps-Stdlib_Only-10b981.svg)]()

> **作者**：`super_loong` ｜ **协议**：Apache License 2.0  
> **项目渊源与演进**：本项目是作者在操作系统应用设计大赛中的原创系统级项目 **ForgeOS-Kit**（GitLab 原项目仓库：https://gitlab.eduxiji.net/T2026104109914085/project3331747-430455 ）向 AI Agent 生态的**轻量化重构与跨平台延伸**，将其大小核异构隔离、GPU/CPU 容错接力与零显存检索架构演进为原生适配 Windows / Linux 的 QwenPaw 前后端一体插件（在 Linux 下仍可直接桥接原版守护进程）。

---

## 为什么需要 VRAM Guard？

在个人 PC / 轻薄本 + 消费级独显（8 GB–16 GB）或无独显环境下使用 QwenPaw 运行本地大模型（`llama.cpp`）、生图工作流（ComfyUI）或医学影像 3D 分割（`nnUNet`）时，开发者和用户常面临三大痛点：

1. **盲目启动导致 CUDA OOM / 桌面黑屏死锁**：任务启动前缺乏显存水位检查与安全缓冲护栏；
2. **传统本地 RAG 倒抢显存**：常驻 Embedding 模型动辄占用 1.5–4 GB 显存，挤压主模型上下文窗口；
3. **外置 USB4 eGPU 掉线或无独显环境体验割裂**：缺省脚本遇到无 `nvidia-smi` 直接报错崩溃，缺乏向主机 P-Core 性能大核或云端 API 的平滑降级机制。

**VRAM Guard** 将操作系统级异构算力治理理念下沉封装为开箱即用的 QwenPaw 插件：
- **100% Python 标准库，零外部依赖**（Windows / macOS / Linux 全平台秒装）；
- **单文件离线前端面板**（`/apps/vram-guard`，零外网 CDN，完美兼容 QwenPaw Desktop Tauri 桌面端）；
- **内置确定性压测开关**（`simulate_vram_pressure=True`）与 **100% 原创运维知识库**，评委无需 GPU、无需下载任何大模型或数据集即可在 1 分钟内完整复现全部核心闭环。

---

## 核心能力与 Agent Tools

| 工具名 | 核心能力 | 亮点 |
| :--- | :--- | :--- |
| `vram_benchmark_hetero_isolation` | **大小核异构隔离真机实测**（Windows `SetThreadAffinityMask` / Linux `sched_setaffinity`） | Windows 自动调用 `GetSystemCpuSetInformation` 识别真实 P-Core/E-Core，现场对比 8 路干扰混跑 vs 隔离后延迟与抖动 |
| `vram_probe_resources` | 跨平台 GPU/VRAM、系统 RAM、CPU 大小核拓扑与 ForgeOS 守护进程探针 | 支持 Windows `GetSystemCpuSetInformation` 与 Linux `sysfs`；无独显自动降级至 RAM 模式 |
| `vram_plan_route` | 任务启动前显存准入评估与四级防 OOM 策略路由器 | 自动在 `ALLOW_GPU` / `DOWNGRADE_QUANT` / `RELAY_TO_CPU_PCORE` / `FALLBACK_CLOUD` / `REJECT_OOM_RISK` 间决策，预留 1024 MB 安全护栏 |
| `vram_simulate_egpu_relay` | USB4 外置独显四步容错接力 & 优雅安全弹出流水线验证 | 复刻 ForgeOS-Kit `/dev/shm` 快照命中 + CUDA 释放 + DRM 护栏 + P-Core 续跑（`< 1s` SLA） |
| `vram_zero_vram_search` | **0 MB 显存**三层目录树路由 + 双源中文同义词词林 + BM25 知识检索 | 严格 0 MB VRAM，支持内置运维手册与任意本地 `.md/.txt/.docx` 目录 |
| `vram_get_guard_state` | 读取/重置持久化监控状态（`~/.qwenpaw/vram_guard/state.json`） | 打通 QwenPaw 对话工具与 `/apps/vram-guard` 前端面板实时同步 |

---

## 源自 ForgeOS-Kit 的实机基线数据参考

VRAM Guard 的策略阈值与接力流水线模型基于作者在 **Redmi Book 16 Pro 2025（Intel Core Ultra 7 混合大小核）+ USB4 外置 RTX 5060 Ti 16GB（Ubuntu 26.04 LTS）** 上的实机压测基线：

| 机制模块 | 关键指标 | 实机实测结果 |
| :--- | :--- | :--- |
| `forge-gpud` 突发掉卡容错接力 | 五步容错接力总耗时（含 `/dev/shm` 快照命中） | **87.69 ms**（快照命中 **0.129 ms**） |
| `forge-gpud` 优雅安全弹出 | 四步弹出 + P-Core 兜底续跑总耗时 | **369.27 ms**（`< 1000 ms` PASS） |
| `forge-schedd` 异构核隔离 + THP | 8 后台干扰下 6 线程推理吞吐（Baseline vs ForgeOS） | **158.17 → 345.44 tok/s（+118.4%）** |
| `forge-schedd` 首字延迟与能效 | TTFT / RAPL 封装功耗 / 峰值温度 | **31.09 → 10.92 ms（-64.9%）\| 70.96 → 59.30 W \| 101 → 86°C** |
| `forge-ragd` 零显存目录树检索 | 显存占用 / 前台激活 `SIGSTOP` 冻结延迟 | **0 MB VRAM \| 0.011–0.020 ms** |

---

## 典型本地重载场景协同

VRAM Guard 作为 QwenPaw 的底层算力守门员，天然适配各类本地重载工作流：
- **本地大模型推理（llama.cpp / Ollama / Qwen3）**：启动前核验显存余量、自动推荐合适量化档位（如 `Q4_K_M / Q3_K_M`）或 P-Core 隔离运行；
- **多模态生图与科研 3D 计算（ComfyUI / nnUNet 医学影像分割）**：推理前自动拦截 OOM 风险并定位高显存占用进程，避免拖垮系统桌面；
- **端侧私有知识库**：严格 0 MB 显存消耗完成本地 `.md / .txt / .docx` 目录检索与行号溯源，绝不挤占主模型显存。

---

## 安装与使用

### 方式一：QwenPaw Desktop 插件市场 / 本地 ZIP 安装
1. 在 QwenPaw Desktop（`v2.3.1+`）进入 **扩展 → 插件 → 从本地 ZIP 或 URL 安装**；
2. 安装完成后启用 `VRAM Guard`，在 **扩展 → 应用** 中打开 **`/apps/vram-guard`** 交互控制台；
3. 在对话窗口中可直接向 Agent 提问，例如：
   - *“真机跑一下大小核异构隔离实测，对比 P-Core 绑定和后台干扰混跑”*
   - *“模拟 92% 显存告急，评估启动 8192 MB 的 nnunet-cbct-3d 任务该怎么调度”*
   - *“用零显存目录树检索外置显卡掉线和 OOM 降级方案”*

### 方式二：离线端到端自动化自检
```bash
python3 tests/run_e2e_cases.py
```

---

## 开源协议与合规声明

- 本插件全部代码与内置测试运维手册均为作者原创，遵循 **Apache License 2.0** 协议开源（见 [LICENSE](LICENSE)）。
- 插件包内**不包含**任何第三方非 Apache-2.0 数据集、商业素材或大模型权重文件，所有外部文档目录均通过工具参数按需本地挂载。
