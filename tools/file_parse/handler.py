"""file_parse：沙箱里解析用户上传的文件（平台系统工具）。

文件是用户给的，一律当不可信输入：只在沙箱里解析（断网，只能访问对象存储；
手里只有一个短时效只读地址，没有存储凭证）。重依赖在函数里 import——
runner 在宿主进程里也会加载本文件做清单校验，宿主没装 pandas。
"""
import base64
import io
import json
import urllib.request

MAX_BYTES = 50 * 1024 * 1024
MAX_TEXT = 12000          # 单页 / 单文件文字上限（字符）
MAX_PDF_PAGES = 20        # 不指定 pages 时最多看前 20 页
MAX_IMAGE_PAGES = 3       # 无文字页最多渲染几张图
SCAN_TEXT_MIN = 30        # 一页抽出的字少于这个数，按扫描件 / 图纸处理


def _download(url):
    with urllib.request.urlopen(url, timeout=20) as r:  # noqa: S310  地址由平台签发
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ToolError("file_too_large", "文件超过 50MB", False)  # noqa: F821
    return data


def _kind(name, mime):
    n = name.lower()
    if n.endswith((".xlsx", ".xlsm", ".xls")) or "spreadsheet" in mime or "ms-excel" in mime:
        return "excel"
    if n.endswith(".csv") or mime == "text/csv":
        return "csv"
    if n.endswith(".pdf") or mime == "application/pdf":
        return "pdf"
    if n.endswith(".docx") or "wordprocessingml" in mime:
        return "docx"
    if n.endswith((".txt", ".md", ".json", ".log", ".xml", ".yaml", ".yml")) or mime.startswith("text/"):
        return "text"
    return "unknown"


def _parse_pages(spec, total):
    if not spec:
        return list(range(min(total, MAX_PDF_PAGES)))
    out = []
    for part in str(spec).replace("，", ",").split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            out += list(range(int(a) - 1, min(int(b), total)))
        elif part:
            out.append(int(part) - 1)
    return [p for p in out if 0 <= p < total][:MAX_PDF_PAGES]


def _df_summary(df, name, max_rows):
    df = df.dropna(how="all").dropna(axis=1, how="all")
    cols = [str(c) for c in df.columns]
    info = {
        "sheet": name, "rows": int(df.shape[0]), "cols": int(df.shape[1]), "columns": cols,
        "dtypes": {str(c): str(t) for c, t in df.dtypes.items()},
        "null_counts": {str(c): int(v) for c, v in df.isna().sum().items() if int(v) > 0},
        "preview_markdown": df.head(max_rows).to_markdown(index=False),
    }
    num = df.select_dtypes("number")
    if not num.empty:
        info["numeric_sum"] = {str(c): round(float(v), 4) for c, v in num.sum().items()}
    return info


def _read_csv(data):
    import pandas as pd
    for enc in ("utf-8-sig", "gbk", "latin-1"):
        try:
            return pd.read_csv(io.BytesIO(data), encoding=enc)
        except UnicodeDecodeError:
            continue
    raise ToolError("decode_failed", "CSV 编码无法识别", False)  # noqa: F821


def invoke(arguments):
    url, name = arguments["url"], arguments["name"]
    mime = arguments.get("mime_type") or ""
    max_rows = int(arguments.get("max_rows") or 20)
    kind = _kind(name, mime)
    if kind == "unknown":
        raise ToolError("unsupported_type", f"暂不支持解析 {name}（{mime}）", False)  # noqa: F821
    data = _download(url)

    if kind == "csv":
        return {"kind": "table", "name": name, "sheets": [_df_summary(_read_csv(data), "csv", max_rows)]}

    if kind == "excel":
        import pandas as pd
        book = pd.read_excel(io.BytesIO(data), sheet_name=None)
        want = arguments.get("sheet")
        if want and want not in book:
            raise ToolError("sheet_not_found", f"没有工作表 {want}，可选：{list(book)}", False)  # noqa: F821
        sheets = [_df_summary(df, sn, max_rows) for sn, df in book.items() if not want or sn == want]
        return {"kind": "table", "name": name, "sheet_names": list(book), "sheets": sheets}

    if kind == "pdf":
        import pymupdf
        doc = pymupdf.open(stream=data, filetype="pdf")
        pages = _parse_pages(arguments.get("pages"), doc.page_count)
        text_pages, image_pages = [], []
        for p in pages:
            page = doc[p]
            text = page.get_text().strip()
            if len(text) >= SCAN_TEXT_MIN:
                text_pages.append({"page": p + 1, "text": text[:MAX_TEXT]})
            elif len(image_pages) < MAX_IMAGE_PAGES:
                # 无文字层：渲染成图交给视觉模型。长边压到 1600px 以内，够看清标题栏又不过大
                zoom = min(2.0, 1600 / max(page.rect.width, page.rect.height))
                pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
                image_pages.append({"page": p + 1, "mime_type": "image/png",
                                    "data": base64.b64encode(pix.tobytes("png")).decode()})
            else:
                text_pages.append({"page": p + 1, "text": "（无文字层，超出本次渲染张数，可用 pages 参数单独看这一页）"})
        return {"kind": "pdf", "name": name, "page_count": doc.page_count,
                "text_pages": text_pages, "image_pages": image_pages}

    if kind == "docx":
        import docx
        d = docx.Document(io.BytesIO(data))
        paras = [p.text for p in d.paragraphs if p.text.strip()]
        tables = []
        for t in d.tables[:10]:
            rows = [[c.text.strip() for c in r.cells] for r in t.rows[:max_rows + 1]]
            tables.append(rows)
        text = "\n".join(paras)
        return {"kind": "docx", "name": name, "text": text[:MAX_TEXT], "truncated": len(text) > MAX_TEXT,
                "tables": tables}

    for enc in ("utf-8-sig", "gbk"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ToolError("decode_failed", "文本编码无法识别", False)  # noqa: F821
    return {"kind": "text", "name": name, "text": text[:MAX_TEXT], "truncated": len(text) > MAX_TEXT}
