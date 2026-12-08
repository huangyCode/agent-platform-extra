"""python_data：沙箱里跑模型写的数据处理代码（Code Mode，文件类）。

顺着模型写代码的习惯兜底（实测小模型常犯）：
  - 不用 import：apfiles / pd 预先放进命名空间；
  - pd.read_excel("FIL…") / pd.read_csv("费用.xlsx") 直接写文件编号或文件名也能读（转给 apfiles）；
  - 工作目录就是产出目录 /tmp/out：df.to_excel("结果.xlsx")、plt.savefig("图.png") 这类相对路径
    保存的文件自动成为产出文件，由沙箱入口收走、extra 上传落库。
代码报错 = 工具失败，报错只保留模型代码相关的部分，交还模型改了重试。
"""
import contextlib
import io
import os
import time
import traceback

MAX_OUT = 8000
OUT_DIR = "/tmp/out"


def _patched_pandas(apfiles):
    import pandas as pd

    known = {k for k in (f["file_no"] for f in apfiles.list_files())}
    names = {f["name"] for f in apfiles.list_files()}

    def wrap(orig):
        def reader(src, *a, **kw):
            if isinstance(src, str) and (src in known or os.path.basename(src) in names):
                return orig(io.BytesIO(apfiles.read_bytes(os.path.basename(src) if src not in known else src)), *a, **kw)
            return orig(src, *a, **kw)
        return reader

    pd.read_excel = wrap(pd.read_excel)
    pd.read_csv = wrap(pd.read_csv)
    return pd


def _agent_traceback(exc):
    """只留模型代码里的帧和异常本身，去掉平台调用栈。"""
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if f.filename == "<agent_code>"]
    lines = [f'  第 {f.lineno} 行: {f.line or ""}' for f in frames[-3:]]
    return "\n".join(lines + traceback.format_exception_only(type(exc), exc)).strip()


def invoke(arguments):
    code = arguments.get("code") or ""
    if not code.strip():
        raise ToolError("empty_code", "code 不能为空", False)  # noqa: F821  由 entrypoint 注入
    os.makedirs(OUT_DIR, exist_ok=True)
    os.chdir(OUT_DIR)
    import apfiles  # noqa: PLC0415
    pd = _patched_pandas(apfiles)
    buf = io.StringIO()
    t0 = time.time()
    err = None
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            exec(compile(code, "<agent_code>", "exec"), {"__name__": "__main__", "apfiles": apfiles, "pd": pd})
        except BaseException as e:  # noqa: BLE001
            err = _agent_traceback(e)
    out = buf.getvalue()
    if err:
        msg = f"代码执行出错：\n{err[-3000:]}"
        if out.strip():
            msg += f"\n出错前的输出：\n{out[-2000:]}"
        raise ToolError("code_error", msg, False)  # noqa: F821
    return {"ok": True, "stdout": out[-MAX_OUT:], "truncated": len(out) > MAX_OUT,
            "duration_ms": int((time.time() - t0) * 1000)}
