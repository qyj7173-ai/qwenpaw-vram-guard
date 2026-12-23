(() => {
  "use strict";

  const APP_ID = "vram-guard";
  const PAGE_PATH = "/apps/vram-guard";

  if (!window.QwenPaw || !window.QwenPaw.paw) {
    console.warn("[VRAM Guard] window.QwenPaw.paw not ready");
    return;
  }

  const paw = window.QwenPaw.paw.forApp(APP_ID);

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function badgeStyle(level) {
    const u = String(level || "").toUpperCase();
    if (u === "CRITICAL" || u === "REJECT_OOM_RISK" || u === "FAIL") {
      return "background:rgba(239,68,68,0.16);color:#fca5a5;border:1px solid rgba(239,68,68,0.45);";
    }
    if (u === "WARNING" || u === "DOWNGRADE_QUANT" || u === "RELAY_TO_CPU_PCORE" || u === "FALLBACK_CLOUD") {
      return "background:rgba(245,158,11,0.16);color:#fcd34d;border:1px solid rgba(245,158,11,0.45);";
    }
    return "background:rgba(16,185,129,0.15);color:#34d399;border:1px solid rgba(16,185,129,0.42);";
  }

  function buildLinePaths(values, width, height) {
    if (!values || values.length === 0) return { line: "", area: "" };
    const pts = values.length === 1 ? [values[0], values[0]] : values;
    const stepX = width / (pts.length - 1);
    const coords = pts.map((v, i) => {
      const clamped = Math.max(0, Math.min(100, Number(v) || 0));
      const x = (i * stepX).toFixed(1);
      const y = (height - (clamped / 100) * (height - 8) - 4).toFixed(1);
      return [x, y];
    });
    const line = coords.map((c, i) => (i === 0 ? "M" : "L") + c[0] + " " + c[1]).join(" ");
    const area = line + ` L${width} ${height} L0 ${height} Z`;
    return { line, area };
  }

  paw.ui.registerPage({
    path: PAGE_PATH,
    mount(container) {
      let destroyed = false;
      let busy = false;
      let simLock = false;
      let pollTimer = null;
      const chartHist = { gpu: [], vram: [], pcore: [] };

      container.innerHTML = "";
      const root = document.createElement("div");
      root.className = "fc-root";
      root.innerHTML = `
        <style>
          .fc-root {
            --bg: #0B0B10; --surface: #12131A; --card: #161822; --elev: #1D202D;
            --border: rgba(148,163,184,0.15); --border-hi: rgba(148,163,184,0.3);
            --fg: #F8FAFC; --sec: #94A3B8; --dim: #64748B;
            --blue: #3B82F6; --cyan: #22D3EE; --green: #10B981; --amber: #F59E0B; --red: #EF4444;
            font-family: "Inter","PingFang SC","Microsoft YaHei",system-ui,-apple-system,sans-serif;
            background-color: var(--bg);
            background-image:
              radial-gradient(ellipse 80% 42% at 50% -10%, rgba(59,130,246,0.11), transparent 65%),
              radial-gradient(ellipse 50% 35% at 92% 8%, rgba(34,211,238,0.06), transparent 60%);
            color: var(--fg); min-height: 100%; box-sizing: border-box; padding-bottom: 64px;
          }
          .fc-root * { box-sizing: border-box; }
          .fc-mono { font-family: "JetBrains Mono",ui-monospace,SFMono-Regular,Consolas,monospace; font-variant-numeric: tabular-nums; }
          .fc-topbar {
            position: sticky; top: 0; z-index: 30; display: flex; flex-wrap: wrap; align-items: center;
            justify-content: space-between; gap: 12px; padding: 11px 22px;
            background: rgba(11,11,16,0.88); backdrop-filter: blur(12px); border-bottom: 1px solid var(--border);
          }
          .fc-brand { display: flex; align-items: center; gap: 12px; }
          .fc-brand-name { font-size: 16px; font-weight: 800; letter-spacing: 0.3px; }
          .fc-brand-badge {
            font-size: 10px; font-weight: 700; letter-spacing: 0.9px; padding: 2px 7px; border-radius: 999px;
            background: rgba(59,130,246,0.16); color: #60A5FA; border: 1px solid rgba(59,130,246,0.35); margin-left: 6px;
          }
          .fc-platform { font-size: 11px; color: var(--sec); margin-top: 2px; }
          .fc-top-right { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
          .fc-pills { display: flex; gap: 6px; }
          .fc-pill {
            display: inline-flex; align-items: center; gap: 5px; padding: 4px 9px; border-radius: 999px;
            background: var(--surface); border: 1px solid var(--border); font-size: 11px; color: var(--sec);
          }
          .fc-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--dim); }
          .fc-pill.on .fc-dot { background: var(--green); box-shadow: 0 0 8px rgba(16,185,129,0.7); }
          .fc-pill.on { color: #D1FAE5; border-color: rgba(16,185,129,0.35); }
          .fc-readout {
            display: flex; align-items: center; gap: 10px; padding: 4px 12px; border-radius: 8px;
            background: var(--surface); border: 1px solid var(--border); font-size: 11px;
          }
          .fc-readout b { color: var(--cyan); font-size: 12px; }
          .fc-main { max-width: 1460px; margin: 0 auto; padding: 18px 22px 24px; display: flex; flex-direction: column; gap: 16px; }
          .fc-grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 16px; }
          .fc-card {
            background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px;
            box-shadow: 0 8px 24px rgba(0,0,0,0.28);
          }
          .fc-card-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 14px; }
          .fc-card-title-grp { display: flex; align-items: center; gap: 11px; }
          .fc-icon {
            width: 34px; height: 34px; border-radius: 9px; display: flex; align-items: center; justify-content: center; flex-shrink: 0;
          }
          .fc-icon.blue { background: rgba(59,130,246,0.15); color: #60A5FA; border: 1px solid rgba(59,130,246,0.3); }
          .fc-icon.cyan { background: rgba(34,211,238,0.15); color: #22D3EE; border: 1px solid rgba(34,211,238,0.3); }
          .fc-icon.green { background: rgba(16,185,129,0.15); color: #34D399; border: 1px solid rgba(16,185,129,0.3); }
          .fc-card h2 { margin: 0; font-size: 15px; font-weight: 700; color: var(--fg); }
          .fc-card-sub { margin: 2px 0 0; font-size: 11.5px; color: var(--sec); }
          .fc-card-sub code { color: #93C5FD; background: rgba(59,130,246,0.12); padding: 1px 5px; border-radius: 4px; }
          .fc-btn {
            cursor: pointer; border: 1px solid var(--border-hi); background: var(--elev); color: var(--fg);
            border-radius: 8px; padding: 6px 12px; font-size: 12px; font-weight: 600; transition: all 0.15s;
          }
          .fc-btn:hover { border-color: var(--cyan); background: #24293b; }
          .fc-btn-primary { background: linear-gradient(135deg,#2563EB,#0891B2); border-color: #38BDF8; color: #fff; }
          .fc-btn-warn { background: rgba(245,158,11,0.16); border-color: rgba(245,158,11,0.45); color: #FCD34D; }
          .fc-btn-danger { background: rgba(239,68,68,0.16); border-color: rgba(239,68,68,0.45); color: #FCA5A5; }
          .fc-badge { display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700; }
          .fc-subpanel { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }
          .fc-sub-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 10px; font-size: 12px; }
          .fc-cores-wrap {
            display: grid; grid-template-columns: repeat(auto-fit, minmax(26px, 1fr)); gap: 6px;
            align-items: end; height: 108px; padding-top: 8px;
          }
          .fc-core-col { display: flex; flex-direction: column; align-items: center; gap: 4px; height: 100%; justify-content: flex-end; }
          .fc-core-track { width: 100%; max-width: 24px; height: 74px; background: #1E2230; border-radius: 5px; overflow: hidden; display: flex; align-items: flex-end; }
          .fc-core-fill { width: 100%; border-radius: 4px 4px 0 0; transition: height 0.35s ease; }
          .fc-core-fill.pcore { background: linear-gradient(180deg,#38BDF8,#2563EB); }
          .fc-core-fill.ecore { background: linear-gradient(180deg,#34D399,#059669); }
          .fc-core-lbl { font-size: 9.5px; color: var(--sec); }
          .fc-core-pct { font-size: 9px; color: var(--dim); }
          .fc-matrix { width: 100%; border-collapse: collapse; font-size: 12px; margin-top: 8px; }
          .fc-matrix th, .fc-matrix td { padding: 7px 8px; border-bottom: 1px solid var(--border); text-align: right; }
          .fc-matrix th:first-child, .fc-matrix td:first-child { text-align: left; }
          .fc-matrix th { color: var(--sec); font-weight: 600; font-size: 11px; }
          .fc-kv-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-bottom: 10px; }
          .fc-kv { background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; }
          .fc-kv-l { font-size: 10.5px; color: var(--sec); display: block; }
          .fc-kv-v { font-size: 12.5px; font-weight: 700; color: var(--fg); margin-top: 2px; display: block; }
          .fc-bar-track { width: 100%; height: 8px; border-radius: 999px; background: #1E2230; overflow: hidden; margin: 6px 0 10px; }
          .fc-bar-fill { height: 100%; border-radius: 999px; transition: width 0.3s ease; }
          .fc-svg-wrap { width: 100%; height: 104px; background: #0E1017; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
          .fc-svg-wrap svg { width: 100%; height: 100%; display: block; }
          .fc-pipe-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 8px; margin-top: 8px; }
          .fc-pipe-step { background: #0F131E; border: 1px solid var(--border); border-radius: 8px; padding: 8px 9px; }
          .fc-pipe-num {
            display: inline-flex; width: 18px; height: 18px; border-radius: 50%; background: rgba(34,211,238,0.16);
            color: var(--cyan); font-size: 10px; font-weight: 800; align-items: center; justify-content: center; margin-right: 5px;
          }
          .fc-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 10px; }
          .fc-input, .fc-select {
            background: #0D1018; border: 1px solid var(--border-hi); color: var(--fg);
            border-radius: 8px; padding: 6px 10px; font-size: 12px; outline: none;
          }
          .fc-input:focus, .fc-select:focus { border-color: var(--cyan); }
          .fc-chip {
            display: inline-block; padding: 2px 7px; border-radius: 6px; background: rgba(59,130,246,0.14);
            color: #93C5FD; font-size: 11px; margin: 2px 4px 2px 0;
          }
          .fc-qpill {
            cursor: pointer; background: var(--elev); border: 1px solid var(--border); color: #CBD5E1;
            border-radius: 999px; padding: 4px 10px; font-size: 11px;
          }
          .fc-qpill:hover { border-color: var(--green); color: #A7F3D0; }
          .fc-cite { background: #0F131E; border: 1px solid var(--border); border-radius: 8px; padding: 9px 11px; margin-top: 8px; font-size: 12px; }
          .fc-synergy {
            margin-top: 8px; padding: 8px 10px; border-radius: 8px; font-size: 11.5px;
            background: rgba(99,102,241,0.14); border: 1px solid rgba(129,140,248,0.4); color: #C7D2FE;
          }
          .fc-drawer {
            position: fixed; left: 0; right: 0; bottom: 0; z-index: 40;
            background: rgba(14,16,23,0.96); border-top: 1px solid var(--border-hi); backdrop-filter: blur(10px);
          }
          .fc-drawer-bar {
            display: flex; justify-content: space-between; align-items: center; padding: 8px 20px; cursor: pointer; font-size: 12px;
          }
          .fc-drawer-body { max-height: 190px; overflow: auto; padding: 6px 20px 12px; border-top: 1px solid var(--border); display: none; }
          .fc-drawer.open .fc-drawer-body { display: block; }
          .fc-log { font-size: 11px; padding: 4px 0; border-bottom: 1px solid rgba(148,163,184,0.08); color: #CBD5E1; }
        </style>

        <!-- 顶部全局硬件状态栏 -->
        <header class="fc-topbar">
          <div class="fc-brand">
            <svg width="34" height="34" viewBox="0 0 36 36" fill="none">
              <rect x="2" y="2" width="32" height="32" rx="8" fill="#111827" stroke="#3B82F6" stroke-width="1.6"/>
              <path d="M11 24V12H24.5" stroke="#3B82F6" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
              <path d="M11 18.2H20.5" stroke="#22D3EE" stroke-width="2.4" stroke-linecap="round"/>
              <circle cx="24.5" cy="23.5" r="2.6" fill="#10B981"/>
            </svg>
            <div>
              <div><span class="fc-brand-name">ForgeOS-Kit · VRAM Guard</span><span class="fc-brand-badge">CONTROL CENTER</span></div>
              <div class="fc-platform" id="fc-platform-lbl">检测硬件平台与异构大小核拓扑中...</div>
            </div>
          </div>
          <div class="fc-top-right">
            <div class="fc-pills">
              <span class="fc-pill" id="fc-pill-sched"><i class="fc-dot"></i>schedd</span>
              <span class="fc-pill" id="fc-pill-gpu"><i class="fc-dot"></i>gpud</span>
              <span class="fc-pill" id="fc-pill-rag"><i class="fc-dot"></i>ragd</span>
            </div>
            <div class="fc-readout fc-mono">
              <span>VRAM <b id="fc-top-vram">--</b></span>
              <span>RAM <b id="fc-top-ram">--</b></span>
              <span>GPU <b id="fc-top-temp">--</b></span>
            </div>
            <button id="fc-btn-probe" class="fc-btn">刷新遥测</button>
            <button id="fc-btn-sim92" class="fc-btn fc-btn-danger">模拟 92% 显存告急</button>
            <button id="fc-btn-reset" class="fc-btn">重置</button>
          </div>
        </header>

        <main class="fc-main">
          <!-- 宽幅主卡 1：异构大小核物理隔离引擎 -->
          <section class="fc-card">
            <div class="fc-card-head">
              <div class="fc-card-title-grp">
                <div class="fc-icon blue">CPU</div>
                <div>
                  <h2>1. 异构大小核物理隔离引擎</h2>
                  <p class="fc-card-sub"><code>Win32 SetThreadAffinityMask</code> / <code>Linux sched_setaffinity + forge-schedd</code> · P-Core 专享绑定 + E-Core 噪声隔离</p>
                </div>
              </div>
              <div class="fc-row" style="margin:0;">
                <span id="fc-iso-badge" class="fc-badge" style="${badgeStyle("HEALTHY")}">待实测</span>
                <select id="fc-iso-noise" class="fc-select">
                  <option value="4">4 路干扰</option>
                  <option value="8" selected>8 路后台干扰</option>
                  <option value="12">12 路重度干扰</option>
                </select>
                <button id="fc-btn-isolate" class="fc-btn fc-btn-primary">实机对照压测</button>
              </div>
            </div>

            <div class="fc-grid-2">
              <div class="fc-subpanel">
                <div class="fc-sub-head">
                  <div><strong>Per-Core 实时内核利用率</strong> <span class="fc-chip" id="fc-pcore-tag">P-Core: --</span></div>
                  <div class="fc-mono" style="font-size:11px;color:#94A3B8;">
                    <span style="color:#38BDF8;">■ P-Core <b id="fc-pcore-avg">0%</b></span> &nbsp;
                    <span style="color:#34D399;">■ E-Core <b id="fc-ecore-avg">0%</b></span>
                  </div>
                </div>
                <div class="fc-cores-wrap" id="fc-cores-wrap"></div>
              </div>

              <div class="fc-subpanel">
                <div class="fc-sub-head">
                  <strong>5 组 A/B 实机对照战绩（未隔离混跑 ↔ 大小核隔离）</strong>
                  <span class="fc-chip" id="fc-iso-api">OS 原生亲和性 API</span>
                </div>
                <div id="fc-iso-table-wrap" style="font-size:12px;color:#94A3B8;">点击右上角「实机对照压测」现场跑出 5 轮真实延迟、P95 尾延迟与抖动对比。</div>
              </div>
            </div>
          </section>

          <div class="fc-grid-2">
            <!-- 卡片 2：外置 eGPU 热插拔安全弹出舱 & GPU↔CPU 防 OOM 路由 -->
            <section class="fc-card">
              <div class="fc-card-head">
                <div class="fc-card-title-grp">
                  <div class="fc-icon cyan">GPU</div>
                  <div>
                    <h2>2. 外置 eGPU 热插拔接力与防 OOM 路由</h2>
                    <p class="fc-card-sub"><code>forge-gpud</code> · GPU ↔ CPU P-Core 无缝衔接 · &lt;1.0s 四步软拦截弹出</p>
                  </div>
                </div>
                <span id="fc-gpu-badge" class="fc-badge" style="${badgeStyle("HEALTHY")}">ONLINE</span>
              </div>

              <div class="fc-kv-grid">
                <div class="fc-kv"><span class="fc-kv-l">显卡设备</span><span class="fc-kv-v" id="fc-gpu-name">--</span></div>
                <div class="fc-kv"><span class="fc-kv-l">PCIe BDF</span><span class="fc-kv-v fc-mono" id="fc-gpu-bdf">--</span></div>
                <div class="fc-kv"><span class="fc-kv-l">核心温度 / 功耗</span><span class="fc-kv-v fc-mono" id="fc-gpu-tp">--</span></div>
              </div>
              <div class="fc-sub-head" style="margin-bottom:4px;">
                <span>显存占用 (VRAM)</span><span class="fc-mono" id="fc-vram-txt">-- / -- MB</span>
              </div>
              <div class="fc-bar-track"><div id="fc-vram-bar" class="fc-bar-fill" style="width:0%;background:#22D3EE;"></div></div>

              <div class="fc-subpanel" style="margin-bottom:10px;">
                <div class="fc-sub-head" style="margin-bottom:6px;">
                  <span>GPU / 显存 / CPU 大核三线实时监控</span>
                  <span class="fc-mono" style="font-size:11px;">
                    <span style="color:#10B981;">■ GPU <b id="fc-c-gpu">0%</b></span> &nbsp;
                    <span style="color:#38BDF8;">■ VRAM <b id="fc-c-vram">0%</b></span> &nbsp;
                    <span style="color:#F59E0B;">■ P-Core <b id="fc-c-cpu">0%</b></span>
                  </span>
                </div>
                <div class="fc-svg-wrap">
                  <svg viewBox="0 0 360 100" preserveAspectRatio="none">
                    <line x1="0" y1="25" x2="360" y2="25" stroke="rgba(148,163,184,0.12)" stroke-width="1"/>
                    <line x1="0" y1="50" x2="360" y2="50" stroke="rgba(148,163,184,0.12)" stroke-width="1"/>
                    <line x1="0" y1="75" x2="360" y2="75" stroke="rgba(148,163,184,0.12)" stroke-width="1"/>
                    <path id="fc-vram-area" fill="rgba(56,189,248,0.14)" d=""/>
                    <path id="fc-vram-line" fill="none" stroke="#38BDF8" stroke-width="1.8" d=""/>
                    <path id="fc-cpu-area" fill="rgba(245,158,11,0.14)" d=""/>
                    <path id="fc-cpu-line" fill="none" stroke="#F59E0B" stroke-width="1.8" d=""/>
                    <path id="fc-gpu-area" fill="rgba(16,185,129,0.16)" d=""/>
                    <path id="fc-gpu-line" fill="none" stroke="#10B981" stroke-width="2" d=""/>
                  </svg>
                </div>
              </div>

              <div class="fc-row">
                <select id="fc-preset" class="fc-select" style="flex:1;min-width:170px;">
                  <option value="nnunet-cbct-3d 口腔3D牙齿分割|8192">OralCBCT nnUNet 3D 分割 (8192 MB)</option>
                  <option value="Qwen3-30B-A3B 本地推理|14500">Qwen3-30B-A3B 本地推理 (14500 MB)</option>
                  <option value="ComfyUI Flux 图像生成|12288">ComfyUI Flux 生图 (12288 MB)</option>
                </select>
                <label style="font-size:11.5px;color:#CBD5E1;display:inline-flex;align-items:center;gap:4px;"><input id="fc-opt-sim" type="checkbox" checked/>92% 告急</label>
                <button id="fc-btn-route" class="fc-btn fc-btn-primary">防 OOM 路由</button>
                <button id="fc-btn-relay-sudden" class="fc-btn fc-btn-warn">突发掉卡接力</button>
                <button id="fc-btn-relay-safe" class="fc-btn">四步安全弹出</button>
              </div>
              <div id="fc-route-out" class="fc-subpanel" style="font-size:12px;margin-bottom:8px;">点击「防 OOM 路由」验证显存告急下 GPU → CPU P-Core 无缝切换（含 OralCBCT 三件套联动）。</div>
              <div id="fc-relay-out" class="fc-subpanel" style="font-size:12px;">点击「突发掉卡接力」或「四步安全弹出」查看 &lt;1.0s 四步流水线耗时分解。</div>
            </section>

            <!-- 卡片 3：闲时零抢占知识总线（0 MB 显存本地检索） -->
            <section class="fc-card">
              <div class="fc-card-head">
                <div class="fc-card-title-grp">
                  <div class="fc-icon green">RAG</div>
                  <div>
                    <h2>3. 闲时零抢占知识总线</h2>
                    <p class="fc-card-sub"><code>forge-ragd</code> · 零向量目录树路由（<code>0 MB</code> 显存）+ 双源中文同义词 + BM25 行号溯源</p>
                  </div>
                </div>
                <span class="fc-badge" style="${badgeStyle("HEALTHY")}">VRAM: 0 MB</span>
              </div>

              <div class="fc-row">
                <button class="fc-qpill" data-q="外置显卡掉线 爆显存降级 零显存检索">eGPU 掉卡与 OOM 降级</button>
                <button class="fc-qpill" data-q="OralCBCT 3D 牙齿分割 显存准入 三件套联动">OralCBCT 三件套联动</button>
                <button class="fc-qpill" data-q="大小核 异构隔离 P-Core THP 吞吐">大小核 P-Core 隔离</button>
              </div>
              <div class="fc-row">
                <input id="fc-kb-q" class="fc-input" style="flex:1;" value="外置显卡掉线 爆显存降级 零显存检索" placeholder="输入关键词（支持中英文同义词自动扩展）..." />
                <button id="fc-btn-search" class="fc-btn fc-btn-primary">零显存检索</button>
              </div>
              <div id="fc-kb-out" class="fc-subpanel" style="font-size:12px;">内置 100% 原创运维知识库，亦支持通过工具参数指向本机任意 <code>.md / .txt / .docx</code> 文档目录。</div>
            </section>
          </div>
        </main>

        <!-- 底部可折叠实时系统审计抽屉 -->
        <aside id="fc-drawer" class="fc-drawer">
          <div id="fc-drawer-bar" class="fc-drawer-bar">
            <div><strong style="color:#60A5FA;">&gt;_ 实时系统审计与对话同步抽屉</strong> <span id="fc-drawer-preview" style="color:#94A3B8;margin-left:10px;">点击展开查看对话 ↔ 面板实时同步事件</span></div>
            <span id="fc-sync-time" class="fc-mono" style="color:#64748B;">--</span>
          </div>
          <div id="fc-drawer-body" class="fc-drawer-body"></div>
        </aside>
      `;
      container.appendChild(root);
      const $ = (sel) => root.querySelector(sel);

      function renderState(st) {
        if (!st || destroyed) return;
        const probe = st.latest_probe;
        const iso = st.latest_isolation;
        const route = st.latest_route;
        const relay = st.latest_relay;
        const kb = st.latest_search;

        $("#fc-sync-time").textContent = "同步：" + (st.updated_at || "--");

        if (probe) {
          const gpu = probe.gpu || {};
          const ram = probe.ram || {};
          const cpu = probe.cpu || {};
          const fg = probe.forgeos_bridge || {};
          const daemons = fg.daemons || {};

          $("#fc-platform-lbl").textContent = `${cpu.cpu_model || "CPU"} (${cpu.total_cpus || 0}T) · ${gpu.present ? gpu.name : "RAM 降级模式"} · ${cpu.os || ""}`;
          $("#fc-pill-sched").classList.toggle("on", !!daemons.schedd || !!cpu.heterogeneous);
          $("#fc-pill-gpu").classList.toggle("on", !!daemons.gpud || !!gpu.present);
          $("#fc-pill-rag").classList.toggle("on", true);

          $("#fc-top-vram").textContent = gpu.present ? `${gpu.vram_used_mb}/${gpu.vram_total_mb}M` : "RAM";
          $("#fc-top-ram").textContent = `${ram.ram_available_mb || 0}M 可用`;
          $("#fc-top-temp").textContent = gpu.temp_c != null ? `${gpu.temp_c}°C` : "--";

          // 16-core Per-Core bar chart
          const utils = Array.isArray(cpu.per_core_util) && cpu.per_core_util.length
            ? cpu.per_core_util
            : new Array(Number(cpu.total_cpus || 16)).fill(0);
          const pSet = new Set(Array.isArray(cpu.p_core_list) && cpu.p_core_list.length ? cpu.p_core_list : [0,1,2,3,4,5]);
          let pSum = 0, pCnt = 0, eSum = 0, eCnt = 0;
          $("#fc-pcore-tag").textContent = `P-Core: ${cpu.p_cores || "0-5"}`;
          $("#fc-cores-wrap").innerHTML = utils.map((u, idx) => {
            const val = Math.max(0, Math.min(100, Number(u) || 0));
            const isP = pSet.has(idx);
            if (isP) { pSum += val; pCnt++; } else { eSum += val; eCnt++; }
            return `<div class="fc-core-col" title="CPU ${idx} (${isP ? "P-Core" : "E-Core"}): ${val}%">
              <span class="fc-core-pct fc-mono">${Math.round(val)}</span>
              <div class="fc-core-track"><div class="fc-core-fill ${isP ? "pcore" : "ecore"}" style="height:${Math.max(4, val)}%;"></div></div>
              <span class="fc-core-lbl fc-mono">${isP ? "P" : "E"}${idx}</span>
            </div>`;
          }).join("");
          const pAvg = pCnt ? Number((pSum / pCnt).toFixed(1)) : 0;
          const eAvg = eCnt ? Number((eSum / eCnt).toFixed(1)) : 0;
          $("#fc-pcore-avg").textContent = pAvg + "%";
          $("#fc-ecore-avg").textContent = eAvg + "%";

          // GPU card + 3-line SVG telemetry chart
          const gb = $("#fc-gpu-badge");
          if (!gpu.present) {
            gb.textContent = "eGPU 已断开 · RAM 降级";
            gb.setAttribute("style", badgeStyle("WARNING"));
          } else {
            gb.textContent = probe.pressure_level + " · " + probe.mode;
            gb.setAttribute("style", badgeStyle(probe.pressure_level));
          }
          $("#fc-gpu-name").textContent = gpu.present ? gpu.name : "无独显 (RAM 降级)";
          $("#fc-gpu-bdf").textContent = gpu.bdf || "--";
          $("#fc-gpu-tp").textContent = `${gpu.temp_c != null ? gpu.temp_c + "°C" : "--"} / ${gpu.power_w != null ? gpu.power_w + "W" : "--"}`;
          const vPct = Number(gpu.vram_used_pct || 0);
          $("#fc-vram-txt").textContent = `${gpu.vram_used_mb || 0} / ${gpu.vram_total_mb || 0} MB (${vPct}%)`;
          const vBar = $("#fc-vram-bar");
          vBar.style.width = (gpu.present ? vPct : 0) + "%";
          vBar.style.background = vPct >= 88 ? "#EF4444" : vPct >= 75 ? "#F59E0B" : "#22D3EE";

          const gUtil = Number(gpu.gpu_util_pct || 0);
          chartHist.gpu.push(gUtil); chartHist.vram.push(vPct); chartHist.pcore.push(pAvg);
          if (chartHist.gpu.length > 24) { chartHist.gpu.shift(); chartHist.vram.shift(); chartHist.pcore.shift(); }
          $("#fc-c-gpu").textContent = gUtil + "%";
          $("#fc-c-vram").textContent = vPct + "%";
          $("#fc-c-cpu").textContent = pAvg + "%";
          const gp = buildLinePaths(chartHist.gpu, 360, 100);
          const vp = buildLinePaths(chartHist.vram, 360, 100);
          const cp = buildLinePaths(chartHist.pcore, 360, 100);
          $("#fc-gpu-line").setAttribute("d", gp.line); $("#fc-gpu-area").setAttribute("d", gp.area);
          $("#fc-vram-line").setAttribute("d", vp.line); $("#fc-vram-area").setAttribute("d", vp.area);
          $("#fc-cpu-line").setAttribute("d", cp.line); $("#fc-cpu-area").setAttribute("d", cp.area);
        }

        // 5-round A/B matrix table
        if (iso) {
          const ib = $("#fc-iso-badge");
          ib.textContent = `加速 ${iso.speedup_ratio}x (+${iso.throughput_gain_pct}%)`;
          ib.setAttribute("style", badgeStyle(iso.speedup_ratio >= 1.15 ? "HEALTHY" : "WARNING"));
          $("#fc-iso-api").textContent = iso.os_affinity_api || "OS 亲和性 API";
          const uS = (iso.unisolated && iso.unisolated.samples_ms) || [];
          const iS = (iso.isolated && iso.isolated.samples_ms) || [];
          const cols = Math.max(uS.length, iS.length, 5);
          const ths = Array.from({ length: cols }, (_, k) => `<th>#${k + 1}</th>`).join("");
          const uTds = Array.from({ length: cols }, (_, k) => `<td class="fc-mono" style="color:#FCA5A5;">${uS[k] != null ? esc(uS[k]) : "--"}</td>`).join("");
          const iTds = Array.from({ length: cols }, (_, k) => `<td class="fc-mono" style="color:#34D399;">${iS[k] != null ? esc(iS[k]) : "--"}</td>`).join("");
          $("#fc-iso-table-wrap").innerHTML = `
            <table class="fc-matrix">
              <thead><tr><th>调度策略 (ms)</th>${ths}<th>均值</th><th>P95</th><th>抖动</th></tr></thead>
              <tbody>
                <tr><td>未隔离 (${esc(iso.noise_workers)}路干扰)</td>${uTds}<td class="fc-mono" style="color:#FCA5A5;font-weight:700;">${esc(iso.unisolated.avg_ms)}</td><td class="fc-mono">${esc(iso.unisolated.p95_ms)}</td><td class="fc-mono">${esc(iso.unisolated.stdev_ms)}</td></tr>
                <tr><td><strong style="color:#34D399;">大小核隔离</strong></td>${iTds}<td class="fc-mono" style="color:#34D399;font-weight:700;">${esc(iso.isolated.avg_ms)}</td><td class="fc-mono" style="color:#34D399;">${esc(iso.isolated.p95_ms)}</td><td class="fc-mono" style="color:#34D399;">${esc(iso.isolated.stdev_ms)}</td></tr>
              </tbody>
            </table>
            <div style="margin-top:8px;font-size:11px;color:#94A3B8;line-height:1.5;">${esc(iso.summary)}<br/>${esc(iso.linux_forgeos_baseline || "")}</div>
          `;
        }

        if (route) {
          const acts = (route.actions || []).map((a) => `<li>${esc(a)}</li>`).join("");
          $("#fc-route-out").innerHTML = `
            <div><span class="fc-badge" style="${badgeStyle(route.decision)}">${esc(route.decision)}</span> &nbsp;<strong>${esc(route.recommended_target)}</strong> <span class="fc-chip">${esc(route.recommended_quant || "")}</span></div>
            <div style="margin-top:5px;color:#CBD5E1;">${esc(route.reason)}</div>
            <ul style="margin:5px 0 0 16px;padding:0;color:#94A3B8;">${acts}</ul>
            ${route.synergy_note ? `<div class="fc-synergy">${esc(route.synergy_note)}</div>` : ""}
          `;
        }

        if (relay) {
          const stepsHtml = (relay.steps || []).map((s) => `
            <div class="fc-pipe-step">
              <div><span class="fc-pipe-num">${esc(s.step)}</span><strong style="font-size:11.5px;">${esc(s.name)}</strong></div>
              <div class="fc-mono" style="color:#34D399;font-size:12px;font-weight:700;margin-top:4px;">${esc(s.latency_ms)} ms</div>
            </div>`).join("");
          $("#fc-relay-out").innerHTML = `
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <strong>${relay.scenario === "safe_detach" ? "主动四步安全弹出流水线" : "突发掉卡四步容错接力流水线"}</strong>
              <span class="fc-badge fc-mono" style="${badgeStyle(relay.within_1s_sla ? "HEALTHY" : "CRITICAL")}">${esc(relay.pipeline_total_ms)} ms (${relay.within_1s_sla ? "PASS" : "FAIL"})</span>
            </div>
            <div class="fc-pipe-grid">${stepsHtml}</div>
            <div style="margin-top:6px;font-size:11px;color:#94A3B8;">${esc(relay.reference_baseline || "")}</div>
          `;
        }

        if (kb) {
          const syns = (kb.expanded_synonyms || []).map((s) => `<span class="fc-chip">+${esc(s)}</span>`).join("");
          const cites = (kb.citations || []).map((c, i) => `
            <div class="fc-cite">
              <div><strong>#${i + 1} ${esc(c.section_title)}</strong> <span class="fc-chip fc-mono">${esc(c.rel_path)}:${esc(c.line_range)}</span> <span class="fc-chip fc-mono">BM25 ${esc(c.score)}</span></div>
              <div style="margin-top:4px;color:#94A3B8;line-height:1.5;">${esc(c.snippet)}</div>
            </div>`).join("");
          $("#fc-kb-out").innerHTML = `
            <div class="fc-mono" style="font-size:11.5px;">耗时 <b>${esc(kb.retrieval_ms)} ms</b> · 显存 <b style="color:#34D399;">${esc(kb.vram_mb)} MB</b> · 语料 ${esc(kb.total_docs)} 篇 / ${esc(kb.total_sections)} 章节</div>
            <div style="margin-top:5px;">同义词扩展：${syns || "<span style='color:#64748B;'>无</span>"}</div>
            ${cites || "<div style='color:#64748B;margin-top:6px;'>未命中相关章节</div>"}
          `;
        }

        const hist = st.history || [];
        $("#fc-drawer-preview").textContent = hist.length ? `[${hist[0].timestamp}] (${hist[0].kind}) ${hist[0].summary}` : "点击展开查看对话 ↔ 面板实时同步事件";
        $("#fc-drawer-body").innerHTML = hist.length
          ? hist.map((h) => `<div class="fc-log fc-mono"><span style="color:#38BDF8;">[${esc(h.timestamp)}]</span> <span style="color:#A78BFA;">(${esc(h.kind)})</span> ${esc(h.summary)}</div>`).join("")
          : "<div class='fc-log'>暂无审计记录</div>";
      }

      async function fetchState() {
        try { renderState(await paw.api.get("/state")); } catch (err) { console.error("[VRAM Guard] /state", err); }
      }

      async function runPost(endpoint, payload) {
        if (busy) return;
        busy = true;
        try {
          const resp = await paw.api.post(endpoint, payload || {});
          if (resp && resp.state) renderState(resp.state);
          else await fetchState();
        } catch (err) {
          console.error("[VRAM Guard] POST " + endpoint, err);
        } finally { busy = false; }
      }

      async function pollLiveTelemetry() {
        if (busy || simLock || destroyed) return;
        try {
          const resp = await paw.api.get("/telemetry");
          if (resp && resp.state) renderState(resp.state);
        } catch (err) {
          console.error("[VRAM Guard] /telemetry", err);
        }
      }

      async function runLiveIsolationBench() {
        if (busy) return;
        busy = true;
        const noise = Number($("#fc-iso-noise").value) || 8;
        const totalRounds = 5;
        const uS = [];
        const iS = [];
        let lastMeta = null;
        const ib = $("#fc-iso-badge");
        try {
          for (let r = 1; r <= totalRounds; r++) {
            if (destroyed) return;
            ib.textContent = `直播采集中 ${r}/${totalRounds}`;
            ib.setAttribute("style", badgeStyle("WARNING"));
            const res = await paw.api.post("/isolate_round", { noise_workers: noise, workload_iters: 260000 });
            if (!res || !res.ok) break;
            lastMeta = res;
            uS.push(Number(res.unisolated_ms));
            iS.push(Number(res.isolated_ms));
            const mean = (arr) => Number((arr.reduce((a, b) => a + b, 0) / arr.length).toFixed(2));
            const stdev = (arr) => {
              if (arr.length < 2) return 0;
              const m = arr.reduce((a, b) => a + b, 0) / arr.length;
              return Number(Math.sqrt(arr.reduce((s, v) => s + (v - m) ** 2, 0) / (arr.length - 1)).toFixed(2));
            };
            const uAvg = mean(uS), iAvg = mean(iS);
            const speedup = iAvg > 0 ? Number((uAvg / iAvg).toFixed(2)) : 1.0;
            const gainPct = Number(((speedup - 1) * 100).toFixed(1));
            const dropPct = uAvg > 0 ? Number((((uAvg - iAvg) / uAvg) * 100).toFixed(1)) : 0;
            const liveIso = {
              ok: true,
              os: res.os,
              cpu_model: res.cpu_model,
              heterogeneous_detected: res.heterogeneous_detected,
              p_cores: res.p_cores,
              e_cores: res.e_cores,
              p_core_count: res.p_core_count,
              e_core_count: res.e_core_count,
              noise_workers: noise,
              rounds: r,
              os_affinity_api: res.os_affinity_api,
              affinity_applied: res.affinity_applied,
              unisolated: { avg_ms: uAvg, p95_ms: Math.max(...uS), stdev_ms: stdev(uS), samples_ms: [...uS] },
              isolated: { avg_ms: iAvg, p95_ms: Math.max(...iS), stdev_ms: stdev(iS), samples_ms: [...iS] },
              speedup_ratio: speedup,
              throughput_gain_pct: gainPct,
              latency_reduction_pct: dropPct,
              summary: `第 ${r}/${totalRounds} 轮实时采样：${noise} 路干扰下 P-Core (${res.p_cores}) 隔离将单步耗时从 ${uAvg} ms 降至 ${iAvg} ms（加速 ${speedup}x / 吞吐 +${gainPct}% / 延迟 -${dropPct}%）。`,
              linux_forgeos_baseline: res.linux_forgeos_baseline || "",
            };
            // Update live 16-core bars & matrix table after each round
            const curState = await paw.api.get("/state");
            if (curState && curState.latest_probe && curState.latest_probe.cpu && Array.isArray(res.per_core_util)) {
              curState.latest_probe.cpu.per_core_util = res.per_core_util;
            }
            curState.latest_isolation = liveIso;
            renderState(curState);
            if (r < totalRounds) {
              ib.textContent = `直播采集中 ${r}/${totalRounds}`;
              ib.setAttribute("style", badgeStyle("WARNING"));
            } else {
              const saved = await paw.api.post("/isolate_commit", { result: liveIso });
              if (saved && saved.state) renderState(saved.state);
            }
          }
        } catch (err) {
          console.error("[VRAM Guard] live isolation bench error", err);
        } finally {
          busy = false;
        }
      }

      $("#fc-btn-probe").addEventListener("click", () => { simLock = false; runPost("/probe", { simulate_vram_pressure: false }); });
      $("#fc-btn-sim92").addEventListener("click", () => { simLock = true; runPost("/probe", { simulate_vram_pressure: true, simulated_used_pct: 92.0, simulated_total_mb: 16384 }); });
      $("#fc-btn-reset").addEventListener("click", () => { simLock = false; runPost("/reset", {}); });
      $("#fc-btn-isolate").addEventListener("click", runLiveIsolationBench);
      $("#fc-btn-route").addEventListener("click", () => {
        const [name, mb] = String($("#fc-preset").value).split("|");
        runPost("/route", { task_name: name, required_vram_mb: Number(mb) || 8192, simulate_vram_pressure: $("#fc-opt-sim").checked, allow_quant_downgrade: true, prefer_p_core_relay: true, allow_cloud_fallback: true });
      });
      $("#fc-btn-relay-sudden").addEventListener("click", () => runPost("/relay", { scenario: "sudden_detach", active_model: "Qwen3-30B-A3B-Q3_K_M", kv_tokens: 2048 }));
      $("#fc-btn-relay-safe").addEventListener("click", () => runPost("/relay", { scenario: "safe_detach", active_model: "Qwen3-30B-A3B-Q3_K_M", kv_tokens: 2048 }));
      $("#fc-btn-search").addEventListener("click", () => runPost("/search", { query: $("#fc-kb-q").value.trim() || "外置显卡掉线 爆显存降级 零显存检索", top_k: 3 }));
      root.querySelectorAll(".fc-qpill").forEach((btn) => {
        btn.addEventListener("click", () => {
          $("#fc-kb-q").value = btn.getAttribute("data-q") || "";
          runPost("/search", { query: $("#fc-kb-q").value, top_k: 3 });
        });
      });
      $("#fc-drawer-bar").addEventListener("click", () => $("#fc-drawer").classList.toggle("open"));

      fetchState();
      pollTimer = setInterval(pollLiveTelemetry, 3000);

      return () => {
        destroyed = true;
        if (pollTimer) clearInterval(pollTimer);
        container.innerHTML = "";
      };
    },
  });
})();
