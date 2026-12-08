"""沙箱里读写平台文件的小助手（预装在文件类沙箱镜像里）。

读：worker 把本次运行可用的文件以 {文件编号: {url, name, mime_type}} 放进环境变量 AP_FILES，
    url 是短时效只读预签名地址——沙箱里没有任何存储凭证。
写：产出文件写到 /tmp/out/，工具结束后由沙箱入口收走、extra 上传落库，
    模型拿到的是新文件编号，用户在页面上下载。

    import apfiles
    apfiles.list_files()                    # [{"file_no","name","mime_type"}]
    df = apfiles.read_table("FIL…")         # Excel / CSV → pandas.DataFrame（Excel 默认第一个工作表）
    raw = apfiles.read_bytes("FIL…")
    apfiles.save_table(df, "汇总.xlsx")     # DataFrame → 产出文件（xlsx / csv）
    apfiles.save_bytes(b"...", "报告.md")
"""
import io
import json
import os
import urllib.request

OUT_DIR = "/tmp/out"
MAX_BYTES = 50 * 1024 * 1024


def _files():
    try:
        return json.loads(os.environ.get("AP_FILES") or "{}")
    except json.JSONDecodeError:
        return {}


def list_files():
    return [{"file_no": k, "name": v.get("name"), "mime_type": v.get("mime_type")} for k, v in _files().items()]


def _resolve(ref):
    """按文件编号找；模型常把文件名当编号传，名字能唯一对上也认（去掉空白后比较）。"""
    files = _files()
    if ref in files:
        return ref, files[ref]
    norm = str(ref).strip().replace(" ", "")
    hits = [(k, v) for k, v in files.items() if str(v.get("name", "")).replace(" ", "") == norm]
    if len(hits) == 1:
        return hits[0]
    avail = "；".join(f"{k}（{v.get('name')}）" for k, v in files.items()) or "无"
    raise KeyError(f"本次运行没有文件 {ref}。请用文件编号，可用：{avail}")


def read_bytes(file_no):
    file_no, f = _resolve(file_no)
    with urllib.request.urlopen(f["url"], timeout=20) as r:  # noqa: S310  平台签发的地址
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("文件超过 50MB")
    return data


def read_table(file_no, sheet=0, **kw):
    import pandas as pd
    file_no, f = _resolve(file_no)
    name = str(f.get("name", "")).lower()
    data = read_bytes(file_no)
    if name.endswith(".csv"):
        for enc in ("utf-8-sig", "gbk"):
            try:
                return pd.read_csv(io.BytesIO(data), encoding=enc, **kw)
            except UnicodeDecodeError:
                continue
    return pd.read_excel(io.BytesIO(data), sheet_name=sheet, **kw)


def _safe(name):
    name = os.path.basename(str(name).replace("\\", "/")) or "output"
    return name[:120]


def save_bytes(data, name):
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, _safe(name))
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, (bytes, bytearray)) else str(data).encode("utf-8"))
    return path


def save_table(df, name, **kw):
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, _safe(name))
    if path.lower().endswith(".csv"):
        df.to_csv(path, index=False, encoding="utf-8-sig", **kw)
    else:
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        df.to_excel(path, index=False, **kw)
    return path
