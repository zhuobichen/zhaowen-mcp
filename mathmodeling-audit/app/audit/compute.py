"""代码执行（run_python）。

**两条执行路径，返回里必须说明用了哪条：**

- `jupyter` —— 基于既有 `LocalCodeInterpreter`，能捕获 rich 输出、图片，写 notebook。
- `subprocess` —— `python -c` 直接跑，只拿 stdout/stderr，但几乎不会因环境起不来。

默认 `auto`：先试 jupyter，起不来就降级 subprocess，并在 `backend_used` / `note` 里
写明降级原因。**不静默降级**——调用方要知道自己拿到的是哪种执行结果。

实测本机：`Kernel died before replying to kernel_info`（Windows 上 jupyter/zmq 的
环境问题），所以 auto 会落到底层 subprocess。这条路径同样能跑数值计算、能把图写到
临时目录，只是拿不到 rich 展示对象。

安全：`MODELING_ALLOW_LOCAL_EXEC=1` 必须显式设置（既有 fail-closed 设计），
两条路径都受这条约束，不替调用方开。
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


def _not_allowed() -> dict[str, Any]:
    return {
        "ok": False,
        "error": (
            "本地代码执行未授权。设置环境变量 MODELING_ALLOW_LOCAL_EXEC=1 后重试。"
            "（这是既有的 fail-closed 设计：不在宿主机上静默执行模型生成的代码）"
        ),
    }


def _run_subprocess(code: str, work_dir: str, timeout_s: int) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            cwd=work_dir,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"执行超时（>{timeout_s}s）", "backend_used": "subprocess"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"启动失败: {e}", "backend_used": "subprocess"}

    ok = proc.returncode == 0
    return {
        "ok": ok,
        "output": proc.stdout or "",
        "stderr": proc.stderr or "",
        "returncode": proc.returncode,
        "backend_used": "subprocess",
        **({"error": (proc.stderr or "非零退出").strip()[:800]} if not ok else {}),
    }


def _run_jupyter(code: str, work_dir: str, timeout_s: int) -> dict[str, Any]:
    try:
        from ..tools.local_interpreter import LocalCodeInterpreter
        from ..tools.notebook_serializer import NotebookSerializer
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"缺少执行依赖（jupyter/ipykernel）: {e}", "backend_used": "jupyter"}

    import asyncio
    import os

    # 内核启动失败的真因之一：IPython 的 profile 目录不可写。
    # 实测本机 `~/.ipython/profile_default/db` 报 WinError 5，
    # IPython 初始化时崩掉，表现为 `Kernel died before replying to kernel_info`。
    # 把 IPYTHONDIR / JUPYTER_RUNTIME_DIR 指到本次的临时工作目录，保证可写。
    # 内核是子进程，会继承这两个环境变量。（MCP 工具串行执行，改 env 不影响并发。）
    work = Path(work_dir)
    ipdir = work / ".ipython"
    jrdir = work / ".jupyter"
    ipdir.mkdir(parents=True, exist_ok=True)
    jrdir.mkdir(parents=True, exist_ok=True)
    backup = {k: os.environ.get(k) for k in ("IPYTHONDIR", "JUPYTER_RUNTIME_DIR")}
    os.environ["IPYTHONDIR"] = str(ipdir)
    os.environ["JUPYTER_RUNTIME_DIR"] = str(jrdir)

    interp = LocalCodeInterpreter(
        task_id="mcp",
        work_dir=work_dir,
        notebook_serializer=NotebookSerializer(work_dir=work_dir),
        exec_timeout=timeout_s,
    )
    try:
        # initialize / execute / cleanup 必须在**同一个事件循环**里：
        # 拆成两次 asyncio.run 会让 kernel 的异步任务挂在前一个已关闭的 loop 上，
        # 表现为 cleanup 时抛 `Event loop is closed`（结果虽对，但污染 stderr）。
        #
        # 已知残留噪声：jupyter_client 内部仍会在 loop 关闭后调 timer，偶尔往 stderr
        # 打一条 `Event loop is closed` 的 Traceback。实测连跑 3 次结果均正确，
        # 且 MCP 走 stdout，这段噪声不影响协议。不要把它当执行失败。
        async def _session():
            await interp.initialize()
            try:
                return interp.execute_code_(code, total_timeout=timeout_s)
            finally:
                await interp.cleanup()

        outputs = asyncio.run(_session())
    except Exception as e:  # noqa: BLE001 — 内核起不来或执行失败
        return {"ok": False, "error": f"jupyter 执行失败: {e}", "backend_used": "jupyter"}
    finally:
        for k, v in backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    text = "\n".join(str(item[1]) for item in outputs if len(item) > 1)
    return {"ok": True, "output": text, "chunks": len(outputs), "backend_used": "jupyter"}


def run_python(code: str, timeout_s: int = 180, backend: str = "auto") -> dict[str, Any]:
    """执行一段 Python。

    backend:
        auto（默认）先 jupyter、失败降级 subprocess
        jupyter     只用 jupyter，起不来就报错
        subprocess  只用 subprocess
    """
    if not code.strip():
        return {"ok": False, "error": "code 为空"}

    backend = (backend or "auto").lower()
    if backend not in ("auto", "jupyter", "subprocess"):
        return {"ok": False, "error": f"backend 只支持 auto/jupyter/subprocess，收到 {backend!r}"}

    try:
        from ..tools.interpreter_factory import _local_exec_allowed
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"解释器模块不可用: {e}"}

    if not _local_exec_allowed():
        return _not_allowed()

    with tempfile.TemporaryDirectory(prefix="mm-run-") as td:
        work = str(Path(td))

        if backend in ("auto", "jupyter"):
            r = _run_jupyter(code, work, timeout_s)
            r["timeout_s"] = timeout_s
            if r["ok"] or backend == "jupyter":
                return r
            jupyter_err = r.get("error", "")
            r2 = _run_subprocess(code, work, timeout_s)
            r2["timeout_s"] = timeout_s
            r2["note"] = f"jupyter 不可用，已降级到 subprocess。原因: {jupyter_err}"
            return r2

        r = _run_subprocess(code, work, timeout_s)
        r["timeout_s"] = timeout_s
        return r
