"""Cross-platform GPU/VRAM, RAM, CPU heterogeneous topology & ForgeOS telemetry probe.

Zero third-party dependencies (pure Python stdlib):
- Detects NVIDIA GPU via `nvidia-smi` when available (Windows / Linux).
- Gracefully degrades to system RAM + CPU topology when no discrete GPU is present.
- Optionally enriches telemetry with live ForgeOS-Kit daemon sockets (`/run/forgeos/*.sock`) on Linux.
- Supports deterministic `simulate_vram_pressure` mode so judges can reproduce OOM pressure on any machine.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


def _read_text(path: Path, default: str = "") -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return default


def _parse_int_float(raw: str) -> Optional[float]:
    cleaned = raw.strip().split()[0] if raw.strip() else ""
    try:
        return float(cleaned)
    except ValueError:
        return None


def _probe_nvidia_gpu() -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "present": False,
        "source": "none",
        "name": "No Discrete NVIDIA GPU Detected",
        "bdf": "",
        "vram_total_mb": 0,
        "vram_used_mb": 0,
        "vram_free_mb": 0,
        "vram_used_pct": 0.0,
        "gpu_util_pct": None,
        "temp_c": None,
        "power_w": None,
        "processes": [],
    }
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,pci.bus_id,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu,power.draw",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=3.0,
        ).strip()
        if not out:
            return result
        parts = [p.strip() for p in out.splitlines()[0].split(",")]
        if len(parts) >= 8:
            total = int(float(parts[2])) if _parse_int_float(parts[2]) is not None else 0
            used = int(float(parts[3])) if _parse_int_float(parts[3]) is not None else 0
            free = int(float(parts[4])) if _parse_int_float(parts[4]) is not None else max(0, total - used)
            pct = round((used / total) * 100.0, 1) if total > 0 else 0.0
            bdf = parts[1].lower()
            if bdf.startswith("00000000:"):
                bdf = "0000:" + bdf[9:]
            result.update(
                {
                    "present": True,
                    "source": "nvidia-smi",
                    "name": parts[0],
                    "bdf": bdf,
                    "vram_total_mb": total,
                    "vram_used_mb": used,
                    "vram_free_mb": free,
                    "vram_used_pct": pct,
                    "gpu_util_pct": _parse_int_float(parts[5]),
                    "temp_c": _parse_int_float(parts[6]),
                    "power_w": _parse_int_float(parts[7]),
                }
            )
    except Exception:
        return result

    # Best-effort compute process list
    try:
        pout = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,process_name,used_gpu_memory",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2.5,
        ).strip()
        procs: List[Dict[str, Any]] = []
        for line in pout.splitlines():
            cols = [c.strip() for c in line.split(",")]
            if len(cols) >= 3 and cols[0].isdigit():
                mem_val = _parse_int_float(cols[2])
                procs.append(
                    {
                        "pid": int(cols[0]),
                        "name": Path(cols[1]).name or cols[1],
                        "used_vram_mb": int(mem_val) if mem_val is not None else 0,
                    }
                )
        result["processes"] = procs
    except Exception:
        pass
    return result


def _probe_system_ram() -> Dict[str, Any]:
    sys_name = platform.system()
    total_mb = 0
    avail_mb = 0

    if sys_name == "Linux":
        meminfo = _read_text(Path("/proc/meminfo"))
        kv: Dict[str, int] = {}
        for line in meminfo.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                kv[parts[0].rstrip(":")] = int(parts[1])
        total_mb = kv.get("MemTotal", 0) // 1024
        avail_mb = kv.get("MemAvailable", kv.get("MemFree", 0)) // 1024
    elif sys_name == "Windows":
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))  # type: ignore[attr-defined]
            total_mb = int(stat.ullTotalPhys // (1024 * 1024))
            avail_mb = int(stat.ullAvailPhys // (1024 * 1024))
        except Exception:
            pass
    elif sys_name == "Darwin":
        try:
            total_bytes = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=2.0).strip())
            total_mb = total_bytes // (1024 * 1024)
            vm_out = subprocess.check_output(["vm_stat"], text=True, timeout=2.0)
            free_pages = 0
            for line in vm_out.splitlines():
                if "Pages free:" in line or "Pages inactive:" in line:
                    num = "".join(ch for ch in line.split(":")[-1] if ch.isdigit())
                    if num:
                        free_pages += int(num)
            avail_mb = (free_pages * 4096) // (1024 * 1024)
        except Exception:
            pass

    used_mb = max(0, total_mb - avail_mb)
    used_pct = round((used_mb / total_mb) * 100.0, 1) if total_mb > 0 else 0.0
    return {
        "ram_total_mb": total_mb,
        "ram_used_mb": used_mb,
        "ram_available_mb": avail_mb,
        "ram_used_pct": used_pct,
    }


def _format_cpu_ranges(cpus: List[int]) -> str:
    if not cpus:
        return ""
    s = sorted(set(cpus))
    ranges: List[str] = []
    start = prev = s[0]
    for c in s[1:]:
        if c == prev + 1:
            prev = c
        else:
            ranges.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = c
    ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ",".join(ranges)


def _probe_windows_cpu_sets() -> tuple[List[int], List[int]]:
    """Detect real P-Core / E-Core topology on Windows 10/11 via GetSystemCpuSetInformation."""
    try:
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        fn = k32.GetSystemCpuSetInformation
        fn.argtypes = [ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG), wintypes.HANDLE, wintypes.ULONG]
        fn.restype = wintypes.BOOL
        buf_len = wintypes.ULONG(0)
        fn(None, 0, ctypes.byref(buf_len), None, 0)
        if buf_len.value <= 0:
            return [], []
        buf = (ctypes.c_byte * buf_len.value)()
        ok = fn(ctypes.byref(buf), buf_len, ctypes.byref(buf_len), None, 0)
        if not ok:
            return [], []
        eff_map: Dict[int, List[int]] = {}
        off = 0
        while off + 24 <= buf_len.value:
            size = ctypes.c_uint32.from_buffer(buf, off).value
            typ = ctypes.c_uint32.from_buffer(buf, off + 4).value
            if size <= 0:
                break
            if typ == 0 and size >= 24:
                lpi = ctypes.c_ubyte.from_buffer(buf, off + 14).value
                eff = ctypes.c_ubyte.from_buffer(buf, off + 18).value
                eff_map.setdefault(eff, []).append(lpi)
            off += size
        if len(eff_map) >= 2:
            classes = sorted(eff_map.keys())
            p_list = sorted(set(eff_map[classes[-1]]))
            e_list = sorted(set(c for cls in classes[:-1] for c in eff_map[cls]))
            return p_list, e_list
    except Exception:
        pass
    return [], []


_PREV_CPU_TIMES: List[tuple[int, int]] = []


def _snapshot_per_core_times(total_cpus: int) -> List[tuple[int, int]]:
    sys_name = platform.system()
    if sys_name == "Windows":
        try:
            class _SPPI(ctypes.Structure):
                _fields_ = [
                    ("IdleTime", ctypes.c_longlong),
                    ("KernelTime", ctypes.c_longlong),
                    ("UserTime", ctypes.c_longlong),
                    ("DpcTime", ctypes.c_longlong),
                    ("InterruptTime", ctypes.c_longlong),
                    ("InterruptCount", ctypes.c_ulong),
                ]

            ntdll = ctypes.windll.ntdll  # type: ignore[attr-defined]
            fn = ntdll.NtQuerySystemInformation
            fn.argtypes = [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
            fn.restype = ctypes.c_long
            arr = (_SPPI * total_cpus)()
            ret_len = ctypes.c_ulong(0)
            st = fn(8, ctypes.byref(arr), ctypes.sizeof(arr), ctypes.byref(ret_len))
            if st == 0:
                return [(int(arr[i].IdleTime), int(arr[i].KernelTime + arr[i].UserTime)) for i in range(total_cpus)]
        except Exception:
            return []
    elif sys_name == "Linux":
        try:
            out: List[tuple[int, int]] = []
            for line in _read_text(Path("/proc/stat")).splitlines():
                if line.startswith("cpu") and len(line) > 3 and line[3].isdigit():
                    nums = [int(x) for x in line.split()[1:9] if x.isdigit()]
                    if len(nums) >= 4:
                        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
                        out.append((idle, sum(nums)))
            return out[:total_cpus]
        except Exception:
            return []
    return []


def _probe_per_core_util(total_cpus: int) -> List[float]:
    global _PREV_CPU_TIMES
    s1 = _PREV_CPU_TIMES
    if len(s1) != total_cpus:
        s1 = _snapshot_per_core_times(total_cpus)
        if not s1:
            return [0.0] * total_cpus
        time.sleep(0.06)
    s2 = _snapshot_per_core_times(total_cpus)
    if len(s2) != total_cpus:
        return [0.0] * total_cpus
    _PREV_CPU_TIMES = s2
    utils: List[float] = []
    for (i1, t1), (i2, t2) in zip(s1, s2):
        dt = max(1, t2 - t1)
        di = max(0, i2 - i1)
        utils.append(round(max(0.0, min(100.0, (1.0 - di / dt) * 100.0)), 1))
    return utils


def _probe_cpu_topology() -> Dict[str, Any]:
    total_cpus = os.cpu_count() or 8
    sys_name = platform.system()
    p_cores = ""
    e_cores = ""
    lp_e_cores = ""
    p_core_list: List[int] = []
    e_core_list: List[int] = []
    cpu_model = platform.processor() or platform.machine()
    cpu_temp_c: Optional[float] = None
    thp_mode = "n/a"

    if sys_name == "Linux":
        for line in _read_text(Path("/proc/cpuinfo")).splitlines():
            if line.startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
        p_cores = _read_text(Path("/sys/devices/cpu_core/cpus"))
        e_cores = _read_text(Path("/sys/devices/cpu_atom/cpus"))
        if e_cores:
            try:
                e_end = int(e_cores.split("-")[-1])
                if e_end + 1 < total_cpus:
                    lp_e_cores = f"{e_end + 1}-{total_cpus - 1}"
            except ValueError:
                pass
        raw_thp = _read_text(Path("/sys/kernel/mm/transparent_hugepage/enabled"))
        for tok in raw_thp.split():
            if tok.startswith("[") and tok.endswith("]"):
                thp_mode = tok[1:-1]
                break
        thermal = Path("/sys/class/thermal")
        if thermal.is_dir():
            for z in sorted(thermal.glob("thermal_zone*")):
                if _read_text(z / "type") == "x86_pkg_temp":
                    raw = _read_text(z / "temp")
                    if raw.lstrip("-").isdigit():
                        cpu_temp_c = round(int(raw) / 1000.0, 1)
                        break
    elif sys_name == "Windows":
        p_core_list, e_core_list = _probe_windows_cpu_sets()
        if p_core_list and e_core_list:
            p_cores = _format_cpu_ranges(p_core_list)
            e_cores = _format_cpu_ranges(e_core_list)

    heterogeneous = bool(p_cores and e_cores)
    return {
        "os": f"{platform.system()} {platform.release()}",
        "hostname": platform.node(),
        "cpu_model": cpu_model,
        "total_cpus": total_cpus,
        "heterogeneous": heterogeneous,
        "p_cores": p_cores or f"0-{max(0, total_cpus // 2 - 1)}",
        "e_cores": e_cores or (f"{total_cpus // 2}-{total_cpus - 1}" if total_cpus > 1 else ""),
        "p_core_list": p_core_list,
        "e_core_list": e_core_list,
        "per_core_util": _probe_per_core_util(total_cpus),
        "lp_e_cores": lp_e_cores,
        "cpu_temp_c": cpu_temp_c,
        "thp_mode": thp_mode,
        "cgroup_v2": Path("/sys/fs/cgroup/cgroup.controllers").exists() if sys_name == "Linux" else False,
    }


def _probe_forgeos_daemons() -> Dict[str, Any]:
    """Optional non-blocking check for live ForgeOS-Kit Unix sockets on Linux."""
    run_dir = Path("/run/forgeos")
    if platform.system() != "Linux" or not run_dir.exists():
        return {"detected": False, "daemons": {}}

    daemons: Dict[str, bool] = {}
    for name in ("gpud", "schedd", "ragd"):
        sock_path = run_dir / f"{name}.sock"
        alive = False
        if sock_path.exists():
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(0.4)
                    s.connect(str(sock_path))
                    s.sendall((json.dumps({"action": "status", "params": {}}) + "\n").encode("utf-8"))
                    data = s.recv(4096)
                    alive = bool(data)
            except Exception:
                alive = False
        daemons[name] = alive
    return {"detected": any(daemons.values()), "daemons": daemons}


def probe_resources(
    simulate_vram_pressure: bool = False,
    simulated_used_pct: float = 92.0,
    simulated_total_mb: int = 16384,
    simulated_gpu_name: str = "NVIDIA GeForce RTX 5060 Ti (16GB Simulated)",
) -> Dict[str, Any]:
    """Collect real cross-platform GPU/RAM/CPU telemetry, with optional deterministic pressure simulation."""
    t0 = time.perf_counter()
    gpu = _probe_nvidia_gpu()
    ram = _probe_system_ram()
    cpu = _probe_cpu_topology()
    forgeos = _probe_forgeos_daemons()

    mode = "live_gpu" if gpu["present"] else "ram_fallback"
    if simulate_vram_pressure:
        pct = max(5.0, min(99.5, float(simulated_used_pct)))
        total = max(2048, int(simulated_total_mb))
        used = int(round(total * pct / 100.0))
        free = max(0, total - used)
        gpu = {
            "present": True,
            "source": "simulated_pressure",
            "name": simulated_gpu_name,
            "bdf": "0000:67:00.0 (USB4 eGPU)",
            "vram_total_mb": total,
            "vram_used_mb": used,
            "vram_free_mb": free,
            "vram_used_pct": round(pct, 1),
            "gpu_util_pct": 94.0 if pct >= 85 else 62.0,
            "temp_c": 78.0 if pct >= 85 else 61.0,
            "power_w": 168.5 if pct >= 85 else 95.0,
            "processes": [
                {"pid": 24108, "name": "llama-server (Qwen3-30B)", "used_vram_mb": int(used * 0.72)},
                {"pid": 24512, "name": "comfyui-worker", "used_vram_mb": int(used * 0.28)},
            ],
        }
        mode = "simulated_vram_pressure"

    # Compute overall health status
    if gpu["present"]:
        pct = float(gpu["vram_used_pct"])
        if pct >= 88.0:
            pressure_level = "CRITICAL"
        elif pct >= 75.0:
            pressure_level = "WARNING"
        else:
            pressure_level = "HEALTHY"
    else:
        ram_pct = float(ram["ram_used_pct"])
        if ram_pct >= 88.0:
            pressure_level = "CRITICAL"
        elif ram_pct >= 75.0:
            pressure_level = "WARNING"
        else:
            pressure_level = "HEALTHY"

    probe_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "ok": True,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "probe_ms": probe_ms,
        "mode": mode,
        "pressure_level": pressure_level,
        "gpu": gpu,
        "ram": ram,
        "cpu": cpu,
        "forgeos_bridge": forgeos,
    }
