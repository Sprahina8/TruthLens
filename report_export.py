"""Local PDF rendering. No remote scripts, fonts or document resources."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import hashlib
import streamlit as st

HEAD="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>TruthLens 论文查重报告</title>
<style>
body{max-width:900px;margin:3em auto;padding:0 1.2em;color:#1e2f45;font:15px/1.7 'Microsoft YaHei',sans-serif;overflow-wrap:anywhere}
h1{letter-spacing:.03em;color:#182346}h2{margin-top:1.8em;padding-bottom:.3em;border-bottom:1px solid #bcccea;color:#243e77}
h3{font-size:1.05em;color:#294776}p{white-space:pre-wrap}a{color:#2159a2}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:6px;border-bottom:1px solid #d5dfea}
article{padding:5px 15px;border-left:3px solid #7792e3;margin:12px 0;background:#f5f8ff}
nav{padding:.75em 0;border-block:1px solid #ced9ee}nav a,.spot{font-weight:600}
.spot{padding:0 .35em;background:#e4ecff}article:target,.spot:target,p:target{outline:2px solid #4466bf}
[id]{scroll-margin-top:1rem}
ol{padding-left:1.65em}li{margin:.32em 0}article a{font-weight:600}nav a{display:inline-block}
@media screen and (max-width:540px){body{margin:1.2em auto;padding:0 .95em}h1{font-size:1.45em}h2{font-size:1.18em}table{display:block;overflow-x:auto}th{white-space:nowrap}td{min-width:4em}article{padding:.25em .7em}}
.overview{display:grid;grid-template-columns:repeat(auto-fit,minmax(112px,1fr));gap:8px;margin:16px 0}
.overview div{border-top:3px solid #4871ba;background:#eff5ff;padding:10px;color:#435878;font-size:.85em}
.overview strong{display:block;color:#172f58;font-size:1.65em;font-variant-numeric:tabular-nums}
@page{size:A4;margin:18mm 16mm} @media print{body{margin:0;padding:0;font-size:10.5pt}h1,h2,h3{break-after:avoid}tr,article{break-inside:avoid}*{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
@media print{.overview{grid-template-columns:1fr 1.5fr 1fr 1fr}.overview div{padding:6px}h2{margin-top:1.15em}article p{margin:.5em 0}}
</style><body>"""


def _read_printed_pdf(dest, deadline):
    # The Edge launcher may exit before its child opens or finishes the file.
    while True:
        try:
            with dest.open("rb") as pdf:
                if pdf.seek(0, os.SEEK_END) >= 10:
                    pdf.seek(-10, os.SEEK_END)
                    if pdf.read().rstrip().endswith(b"%%EOF"):
                        pdf.seek(0)
                        data = pdf.read()
                        if data.startswith(b"%PDF-"):
                            return data
                        raise OSError("PDF 文件格式无效")
        except (FileNotFoundError, PermissionError):
            pass
        if time.monotonic() >= deadline:
            raise TimeoutError("等待浏览器写入完整 PDF 超时")
        time.sleep(0.1)


def as_pdf(html):
    roots=[os.environ.get(x) for x in ("PROGRAMFILES(X86)","PROGRAMFILES","LOCALAPPDATA")]
    paths=[Path(d)/p for d in roots if d for p in ("Microsoft/Edge/Application/msedge.exe","Google/Chrome/Application/chrome.exe")]
    binary=next((str(p) for p in paths if p.is_file()),None)
    binary=binary or shutil.which("chromium") or shutil.which("google-chrome") or shutil.which("msedge")
    if not binary:
        raise OSError("未安装 Chromium 浏览器")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        src=Path(tmp)/"report.html"
        dest=Path(tmp)/"report.pdf"
        src.write_text(html,encoding="utf8")
        deadline = time.monotonic() + 60
        subprocess.run([binary,"--headless=new","--disable-extensions","--no-first-run","--disable-background-networking",
                        "--no-pdf-header-footer","--user-data-dir="+str(Path(tmp)/"profile"),
                        "--print-to-pdf="+str(dest),src.as_uri()],timeout=60,check=True,
                        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),capture_output=True)
        return _read_printed_pdf(dest, deadline)


def downloads(html,key="current"):
    digest=hashlib.sha256(html.encode()).hexdigest()
    slot="export_pdf_"+key
    if st.button("生成 PDF 报告",key="make_"+key):
        try:
            with st.spinner("正在生成 PDF…"):
                st.session_state[slot]=(digest,as_pdf(html))
        except (OSError,subprocess.SubprocessError):
            st.warning("当前环境无法调起本机浏览器。请下载 HTML 报告，打开后按 Ctrl+P 另存为 PDF。")
    saved=st.session_state.get(slot)
    if saved and saved[0]==digest:
        st.download_button("下载 PDF 报告",saved[1],"TruthLens-查重报告.pdf","application/pdf",key="pdf_"+key)
    st.download_button("下载带标记的查重报告",html.encode(),"TruthLens-查重报告.html","text/html",key="html_"+key)
