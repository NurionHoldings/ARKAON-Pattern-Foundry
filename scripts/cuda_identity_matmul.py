"""Prove Identity and MatMul run on CUDA. A CPU node is a failed run."""
from __future__ import annotations

import json
import os
import site
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
from onnx import TensorProto, helper


def cuda_library_paths() -> list[Path]:
    roots = [Path(item) for item in site.getsitepackages()]
    found = []
    for root in roots:
        nvidia = root / "nvidia"
        if not nvidia.is_dir():
            continue
        for name in ("cublasLt64_13.dll", "cudnn64_9.dll", "cudart64_13.dll"):
            matches = list(nvidia.rglob(name))
            found.extend(path.parent for path in matches)
    return sorted(set(found))


def main() -> int:
    libraries = cuda_library_paths()
    if not libraries:
        print(json.dumps({"ok": False, "error": "CUDA runtime libraries are not installed"}))
        return 2
    os.environ["PATH"] = os.pathsep.join(str(path) for path in libraries) + os.pathsep + os.environ.get("PATH", "")
    if "CUDAExecutionProvider" not in ort.get_available_providers():
        print(json.dumps({"ok": False, "error": "CUDAExecutionProvider is not installed"}))
        return 2
    graph = helper.make_graph(
        [
            helper.make_node("Identity", ["a"], ["a_id"]),
            helper.make_node("MatMul", ["a_id", "b"], ["c"]),
        ],
        "arkaon-cuda-identity-matmul",
        [
            helper.make_tensor_value_info("a", TensorProto.FLOAT, [2, 2]),
            helper.make_tensor_value_info("b", TensorProto.FLOAT, [2, 2]),
        ],
        [helper.make_tensor_value_info("c", TensorProto.FLOAT, [2, 2])],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    options = ort.SessionOptions()
    options.enable_profiling = True
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    session = ort.InferenceSession(model.SerializeToString(), sess_options=options, providers=["CUDAExecutionProvider"])
    if session.get_providers()[0] != "CUDAExecutionProvider":
        print(json.dumps({"ok": False, "active_providers": session.get_providers(), "error": "session did not select CUDA"}))
        return 3
    left = np.array([[1.0, 2.0], [3.0, 4.0]], dtype=np.float32)
    right = np.array([[5.0, 6.0], [7.0, 8.0]], dtype=np.float32)
    expected = np.array([[19.0, 22.0], [43.0, 50.0]], dtype=np.float32)
    repeats = 30
    elapsed = []
    memory = []
    for _ in range(repeats):
        started = time.perf_counter()
        output = session.run(None, {"a": left, "b": right})[0]
        elapsed.append((time.perf_counter() - started) * 1000)
        if not np.allclose(output, expected):
            print(json.dumps({"ok": False, "error": "numeric mismatch"}))
            return 4
        used = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            text=True,
        ).strip()
        memory.append(int(used))
    rows = json.loads(Path(session.end_profiling()).read_text(encoding="utf-8"))
    ops = []
    for row in rows:
        args = row.get("args") or {}
        if args.get("op_name") in {"Identity", "MatMul"}:
            if args.get("provider") != "CUDAExecutionProvider":
                print(json.dumps({"ok": False, "op": args.get("op_name"), "provider": args.get("provider")}))
                return 4
            ops.append({"op_name": args["op_name"], "provider": args["provider"]})
    print(json.dumps({
        "ok": True,
        "ops": ops[:2],
        "profiled_nodes": len(ops),
        "repeats": repeats,
        "elapsed_ms_min": round(min(elapsed), 3),
        "elapsed_ms_max": round(max(elapsed), 3),
        "memory_used_mib_min": min(memory),
        "memory_used_mib_max": max(memory),
        "numeric_result": output.tolist(),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
