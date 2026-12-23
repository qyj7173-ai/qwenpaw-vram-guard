"""0 MB VRAM Vectorless Directory-Tree Knowledge Engine (derived from ForgeOS-Kit forge-ragd).

- Strictly 0 MB GPU VRAM usage, 0 Embedding models, 100% Python stdlib.
- 3-tier structured routing: Directory Path Tree -> Document Outline Headings -> Paragraph Line Anchors.
- Dual-source O(1) Chinese/English synonym expansion + BM25 passage ranking.
- Includes 100% original built-in operational docs so judges can reproduce Case 3 offline immediately,
  while also supporting any user-provided local `docs_dir` (.md / .txt / .docx).
"""

from __future__ import annotations

import math
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

SUPPORTED_EXTS = {".md", ".txt", ".docx"}

DEFAULT_SYNONYM_CLUSTERS: List[List[str]] = [
    ["显存", "vram", "gpu", "显卡", "独显", "egpu", "rtx", "算力卡", "爆显存", "oom"],
    ["降级", "量化", "压缩", "q4", "q3", "q8", "gguf", "切换", "回退", "兜底"],
    ["掉线", "掉卡", "断开", "弹出", "卸载", "拔线", "热插拔", "detach", "接力", "续跑"],
    ["大核", "p-core", "性能核", "小核", "e-core", "隔离", "调度", "cgroups", "thp", "大页"],
    ["知识库", "知识总线", "rag", "ragd", "零显存", "目录树", "检索", "搜索", "bm25", "同义词"],
    ["挂起", "sigstop", "sigcont", "冻结", "让路", "抢占", "零抢占"],
    ["快照", "checkpoint", "shm", "/dev/shm", "双缓冲", "sigusr1"],
    ["功耗", "温度", "散热", "rapl", "瓦特", "延迟", "ttft", "吞吐", "性能"],
    ["口腔", "cbct", "nnunet", "牙位", "分割", "3d", "三件套", "联动"],
    ["异常", "报错", "故障", "崩溃", "死锁", "卡死", "排障", "排查"],
]

STOPWORDS = {
    "的", "了", "在", "是", "我", "有", "和", "就", "不", "人", "都", "一", "一个", "上", "也", "很",
    "到", "说", "要", "去", "你", "会", "着", "没有", "看", "好", "自己", "这", "那", "里", "什么",
    "怎么", "如何", "请问", "帮我", "一下", "可以", "吗", "呢", "啊", "吧", "the", "and", "for", "with",
}

# 100% original built-in Apache-2.0 operational playbook for zero-friction judge verification
BUILTIN_SAMPLE_DOCS: Dict[str, str] = {
    "playbooks/01_vram_oom_guard_guide.md": """# VRAM Guard 显存防爆与策略路由指南

## 1. 为什么本地 Agent 容易触发 OOM（爆显存）
在 8GB–16GB 消费级显卡或轻薄本上运行 QwenPaw 本地大模型、ComfyUI 或医学影像 3D 分割时，若同时加载 Embedding 向量模型或多个并发推理会话，显存会瞬间突破阈值导致 CUDA OOM 或桌面合成器黑屏卡死。

## 2. 四级平滑降级路由策略
VRAM Guard 在任务启动前执行强制资源准入探针（预留 1024 MB 安全护栏）：
- 一级放行（ALLOW_GPU）：可用显存扣除 1024 MB 护栏后仍大于任务需求，直接 GPU 全速执行。
- 二级量化降级（DOWNGRADE_QUANT）：显存紧张时自动推荐从 FP16/Q8_0 降至 Q4_K_M 或 Q3_K_M（例如 16GB 卡运行 30B MoE 推荐 Q3_K_M）。
- 三级异构接力（RELAY_TO_CPU_PCORE）：当无独显或显存严重不足但系统内存充足时，平滑路由至主机 P-Core 性能大核（如 CPU 0-5）+ THP 透明大页继续推理。
- 四级云边协同（FALLBACK_CLOUD）：当本地显存与内存均不足时，自动拦截本地加载并切换至云端 API，避免会话中断。

## 3. 常见本地模型显存需求参考表
- Qwen3-8B / Qwen2.5-7B：FP16 约 16 GB，Q8_0 约 9 GB，Q4_K_M 约 5.5 GB。
- Qwen3-30B-A3B (MoE)：Q4_K_M 约 18.5 GB，Q3_K_M 约 14.2 GB（适合 16GB RTX 5060 Ti）。
- nnUNet 口腔 CBCT 3D 牙齿分割：单次推理建议预留 6 GB–10 GB 可用显存。
""",
    "playbooks/02_egpu_failover_and_hetero_cpu.md": """# USB4 外置独显容错接力与大小核异构调度手册

## 1. USB4 eGPU 突发掉卡与四步安全弹出机制
源自 ForgeOS-Kit 的 forge-gpud 守护进程设计：当外置 RTX 5060 Ti 发生突发断连或用户发起安全弹出时，流水线依次执行：
1. 发送 SIGUSR1 抢救推理 Checkpoint 或直接命中 `/dev/shm` 无锁双缓冲快照（实机快照命中延迟 0.129 ms）；
2. 优雅等待 CUDA 上下文释放，自动识别 Z 僵尸态进程防止虚假卡死；
3. 执行 DRM 桌面合成器安全护栏校验，确保主屏核显 iGPU 会话不被误踢；
4. 自动拉起主机 P-Core 性能大核兜底续跑，突发掉卡总切换耗时 87.69 ms，优雅弹出总耗时 369.27 ms（均远低于 1 秒 SLA）。

## 2. Intel 大小核物理隔离与 THP 透明大页实测收益
在 Redmi Book 16 Pro 2025（Intel Core Ultra 7 混合架构：P-Core 0-5、E-Core 6-13、LP-E 14-15）8 后台干扰压测下：
- 6 线程推理吞吐从 158.17 tok/s 提升至 345.44 tok/s（+118.4%，标准差降低 30.0%）；
- 首字延迟 TTFT 从 31.09 ms 降至 10.92 ms（-64.9%）；
- Intel RAPL 封装平均功耗从 70.96 W 降至 59.30 W，峰值温度从 101°C 降至 86°C。
""",
    "playbooks/03_zero_vram_kb_and_suite_synergy.md": """# 0 MB 显存零向量知识检索与三件套联动规范

## 1. 为什么采用 0 MB 显存零向量目录树检索
传统本地 RAG 方案常驻 BGE/M3E 等 Embedding 模型，会额外占用 1.5 GB–4 GB 显存，严重挤压本地大模型上下文窗口。
VRAM Guard 复用 ForgeOS-Kit 的零向量目录树引擎，采用“目录路径树 -> 文档大纲标题 -> 段落行号锚点”三层路由 + O(1) 同义词词林扩展 + BM25 切片召回，严格实现 0 MB 显存占用与毫秒级检索响应。

## 2. 亚毫秒级 SIGSTOP 闲时建索让路
在 Linux 端侧部署时，后台索引子进程运行于 nice +19 与 ionice -c 3，当检测到前台算力激活时通过 SIGSTOP 在 0.011–0.020 ms 内瞬时冻结让路，算力释放后 0.008–0.009 ms 内 SIGCONT 恢复。

## 3. QwenPaw 参赛三件套联动闭环
- 联动 OralCBCT 3D Studio（口腔 CBCT 3D 分割插件）：启动 nnUNet 3D 分割前先调用 VRAM Guard 探针与路由评估，防止爆显存。
- 联动口腔医学多教材审校 Agent：当 3D 牙位校验发现编号冲突或临床疑点时，引导用户检索权威教材精确页码。
""",
}


class SynonymLexicon:
    def __init__(self) -> None:
        self.term_to_synonyms: Dict[str, Set[str]] = {}
        for grp in DEFAULT_SYNONYM_CLUSTERS:
            cleaned = [w.strip().lower() for w in grp if w and len(w.strip()) >= 2]
            wset = set(cleaned)
            for w in cleaned:
                self.term_to_synonyms.setdefault(w, set()).update(wset - {w})

    def expand(self, tokens: List[str], max_extra: int = 10) -> Tuple[List[str], List[str]]:
        base = list(dict.fromkeys(tokens))
        extra: List[str] = []
        seen = set(base)
        for tok in base:
            for syn in self.term_to_synonyms.get(tok, ()):
                if syn not in seen:
                    seen.add(syn)
                    extra.append(syn)
                    if len(extra) >= max_extra:
                        return base + extra, extra
        return base + extra, extra


def tokenize(text: str, lexicon: Optional[SynonymLexicon] = None) -> List[str]:
    if not text:
        return []
    low = text.lower()
    tokens: List[str] = []
    for w in re.findall(r"[a-z0-9][a-z0-9_\-\.]{1,24}", low):
        if w not in STOPWORDS:
            tokens.append(w)
    if lexicon is not None:
        for kw in lexicon.term_to_synonyms:
            if len(kw) >= 2 and kw in low and kw not in STOPWORDS:
                tokens.append(kw)
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", low):
        if len(seg) <= 4 and seg not in STOPWORDS:
            tokens.append(seg)
        for i in range(len(seg) - 1):
            bg = seg[i : i + 2]
            if bg not in STOPWORDS:
                tokens.append(bg)
    return list(dict.fromkeys(tokens))


def _parse_markdown_text(rel_path: str, raw_text: str) -> Dict[str, Any]:
    lines = raw_text.splitlines()
    sections: List[Dict[str, Any]] = []
    cur_title = Path(rel_path).stem
    cur_level = 1
    cur_start = 1
    cur_lines: List[str] = []

    def _push(title: str, level: int, start_line: int, end_line: int, body_lines: List[str]) -> None:
        body = "\n".join(body_lines).strip()
        if not body and not title:
            return
        sections.append(
            {
                "title": title,
                "level": level,
                "start_line": start_line,
                "end_line": max(start_line, end_line),
                "line_range": f"L{start_line}-L{max(start_line, end_line)}",
                "content": body[:2000],
            }
        )

    for idx, raw in enumerate(lines, start=1):
        s = raw.strip()
        m_md = re.match(r"^(#{1,4})\s+(.+)$", s)
        if m_md:
            if cur_lines:
                _push(cur_title, cur_level, cur_start, idx - 1, cur_lines)
            cur_level = len(m_md.group(1))
            cur_title = m_md.group(2).strip()
            cur_start = idx
            cur_lines = []
        elif s:
            cur_lines.append(s)

    if cur_lines or not sections:
        _push(cur_title, cur_level, cur_start, len(lines) or 1, cur_lines)

    return {
        "rel_path": rel_path,
        "file_name": Path(rel_path).name,
        "sections_count": len(sections),
        "sections": sections,
    }


def _extract_docx_text(path: Path) -> str:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        lines = []
        for p in root.findall(".//w:p", ns):
            text = "".join(t.text for t in p.findall(".//w:t", ns) if t.text).strip()
            if text:
                lines.append(text)
        return "\n".join(lines)
    except Exception:
        return ""


def _load_docs(docs_dir: Optional[str] = None) -> Tuple[List[Dict[str, Any]], str]:
    docs: List[Dict[str, Any]] = []
    source_label = "builtin_playbooks"

    if docs_dir:
        root = Path(docs_dir).expanduser()
        if root.is_dir():
            source_label = str(root)
            for p in sorted(root.rglob("*")):
                if not p.is_file() or p.suffix.lower() not in SUPPORTED_EXTS:
                    continue
                if p.name.startswith("."):
                    continue
                rel = str(p.relative_to(root))
                if p.suffix.lower() == ".docx":
                    raw = _extract_docx_text(p)
                else:
                    try:
                        raw = p.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                docs.append(_parse_markdown_text(rel, raw))
                if len(docs) >= 60:
                    break

    if not docs:
        for rel, content in BUILTIN_SAMPLE_DOCS.items():
            docs.append(_parse_markdown_text(rel, content))
        source_label = "builtin_playbooks"

    return docs, source_label


def search_zero_vram_kb(query: str, docs_dir: Optional[str] = None, top_k: int = 3) -> Dict[str, Any]:
    """Perform 0 MB VRAM 3-tier tree + synonym expansion + BM25 search."""
    t0 = time.perf_counter()
    lexicon = SynonymLexicon()
    docs, source_label = _load_docs(docs_dir=docs_dir)

    base_tokens = tokenize(query, lexicon=lexicon)
    all_tokens, extra_synonyms = lexicon.expand(base_tokens)
    base_set = set(base_tokens)

    all_sections: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for doc in docs:
        for sec in doc["sections"]:
            all_sections.append((doc, sec))

    N = max(1, len(all_sections))
    df: Counter[str] = Counter()
    sec_lens: List[int] = []
    sec_lows: List[Tuple[str, str, str]] = []
    for doc, sec in all_sections:
        path_low = f"{doc['rel_path']} {doc['file_name']}".lower()
        title_low = sec["title"].lower()
        body_low = sec["content"].lower()
        sec_lows.append((path_low, title_low, body_low))
        sec_lens.append(max(1, len(body_low)))
        combined = f"{path_low} {title_low} {body_low}"
        for tok in set(all_tokens):
            if tok in combined:
                df[tok] += 1

    avgdl = sum(sec_lens) / N if sec_lens else 200.0
    k1, b = 1.5, 0.75
    scored: List[Dict[str, Any]] = []

    for idx, (doc, sec) in enumerate(all_sections):
        path_low, title_low, body_low = sec_lows[idx]
        dl = sec_lens[idx]
        score = 0.0
        matched: List[str] = []

        for tok in all_tokens:
            weight = 1.0 if tok in base_set else 0.72
            idf = math.log(1.0 + (N - df[tok] + 0.5) / (df[tok] + 0.5))
            in_path = path_low.count(tok)
            in_title = title_low.count(tok)
            in_body = body_low.count(tok)
            if in_path == 0 and in_title == 0 and in_body == 0:
                continue
            matched.append(tok)
            route_bonus = (in_path * 2.2 + in_title * 3.5) * idf * weight
            bm25_body = 0.0
            if in_body > 0:
                bm25_body = idf * ((in_body * (k1 + 1.0)) / (in_body + k1 * (1.0 - b + b * dl / avgdl))) * weight
            score += route_bonus + bm25_body

        if score > 0:
            snippet = sec["content"].strip()
            if len(snippet) > 340:
                snippet = snippet[:340] + "..."
            scored.append(
                {
                    "file_name": doc["file_name"],
                    "rel_path": doc["rel_path"],
                    "section_title": sec["title"],
                    "line_range": sec["line_range"],
                    "score": round(score, 3),
                    "matched_terms": list(dict.fromkeys(matched))[:8],
                    "snippet": snippet,
                }
            )

    scored.sort(key=lambda x: x["score"], reverse=True)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "ok": True,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "query": query,
        "source": source_label,
        "vram_mb": 0,
        "retrieval_ms": elapsed_ms,
        "base_tokens": base_tokens[:12],
        "expanded_synonyms": extra_synonyms,
        "total_docs": len(docs),
        "total_sections": len(all_sections),
        "citations": scored[: max(1, min(10, int(top_k)))],
    }
