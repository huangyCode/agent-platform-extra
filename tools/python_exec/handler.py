"""python_exec：在沙箱容器里执行模型写的代码（Code Mode）。

这个文件只在容器里被调用（manifest sandbox=true，runner 不会在宿主进程里跑 invoke）。
代码报错不抛 ToolError，而是把 traceback 当结果还给模型，让它改代码重试。
"""
import contextlib, io, os, time, traceback

MAX_OUT = 6000


def invoke(arguments):
    code = arguments.get("code") or ""
    if not code.strip():
        raise ToolError("empty_code", "code 不能为空", False)  # noqa: F821  由 entrypoint 注入
    buf = io.StringIO()
    t0 = time.time()
    err = None
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            exec(compile(code, "<agent_code>", "exec"), {"__name__": "__main__"})
        except BaseException:  # noqa: BLE001  包括 SystemExit
            err = traceback.format_exc(limit=5)
    out = buf.getvalue()
    token = os.environ.get("SHOP_TOKEN")
    if token:  # 代码就算 print(os.environ) 也不把凭证带回模型
        out = out.replace(token, "***")
        err = err.replace(token, "***") if err else err
    res = {"ok": err is None, "stdout": out[-MAX_OUT:], "truncated": len(out) > MAX_OUT,
           "duration_ms": int((time.time() - t0) * 1000)}
    if err:
        res["error"] = err[-3000:]
        res["hint"] = "代码执行出错，按 error 修改后重新调用 python_exec"
    return res
