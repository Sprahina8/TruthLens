"""Local PDF text and scan extraction. No network, document cache or temporary files."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from io import BytesIO
import math
from pathlib import Path
import re
import sys
from threading import Lock
import unicodedata

from PIL import Image, ImageOps

from paper_upload import CELL_BREAK

_runtime = Path(__file__).resolve().parent / ".pdf-runtime"
if _runtime.is_dir() and str(_runtime) not in sys.path:
    sys.path.append(str(_runtime))

_PDF_LOCK = Lock()  # PDFium must never be called concurrently across Streamlit sessions.
_OCR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="local-ocr")
_MAX_PAGES = 200
_MAX_TEXT = 200_000
_CJK = r"[\u3400-\u9fff，。！？；：、（）《》“”]"


def _ocr_line(line):
    """Repair a split number only for tightly spaced words in Chinese prose."""
    text = line.text
    if not re.search(r"[0-9] [0-9]", text):
        return text
    words = list(line.words)
    parts = [word.text for word in words]
    if " ".join(parts) != text:
        return text
    joins = set()
    for i in range(1, len(parts)-2):
        left, right = parts[i:i+2]
        if not (left.isdecimal() and right.isdecimal()):
            continue
        prefix, unit = parts[i-1], parts[i+2]
        if not ((prefix in ("有","共","计","中","为","含","收","取") and unit in ("人","名","份","例"))
                or (prefix in ("：",":","年","于","至") and unit == "月"
                    and left == "1" and right in ("0","1","2"))
                or (prefix == "月" and unit == "日" and len(left+right)==2 and 1 <= int(left+right) <= 31)):
            continue
        a, b = words[i].bounding_rect, words[i+1].bounding_rect
        h = min(a.height,b.height)
        if h > 0 and abs(a.y-b.y) < h*.25 and 0 <= b.x-a.x-a.width <= h*.38:
            joins.add(i)
    return "".join(part + ("" if i in joins else " ") for i,part in enumerate(parts)).rstrip()


async def _recognize(png):
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine

    engine = OcrEngine.try_create_from_language(Language("zh-Hans-CN"))
    if not engine:
        raise ValueError("请先安装 Windows 简体中文光学字符识别语言包")
    with InMemoryRandomAccessStream() as stream:
        with DataWriter(stream) as writer:
            writer.write_bytes(png)
            await writer.store_async()
            writer.detach_stream()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)
        with await decoder.get_software_bitmap_async() as bitmap:
            result = await engine.recognize_async(bitmap)
            return "\n".join(_ocr_line(line) for line in result.lines)


def _run_ocr(data):
    return asyncio.run(asyncio.wait_for(_recognize(data), 25))


def recognize(image):
    buffer = BytesIO()
    image.save(buffer, "PNG", compress_level=1)
    try:
        return _OCR.submit(_run_ocr, buffer.getvalue()).result(timeout=55)
    except ImportError as exc:
        raise ValueError("本机未安装 Windows OCR 组件") from exc
    except TimeoutError as exc:
        raise ValueError("本机 OCR 超时，请分批上传") from exc
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("本机 OCR 不可用，请检查简体中文语言包") from exc


def _lines(text):
    lines = []
    for raw in text.splitlines():
        line = re.sub(r"[\x00-\x08\x0b-\x1f\u200b\ufeff]", "", raw).strip()
        if not line:
            continue
        line = re.sub(rf"(?<={_CJK})\s+|\s+(?={_CJK})", "", line)
        if any(ch.isalnum() for ch in line):
            lines.append(line)
    return lines


def _key(line):
    return "".join(c for c in unicodedata.normalize("NFKC", line).casefold() if c.isalnum())


def _merge(native, scanned):
    """Ignore a second reading of a header or existing invisible OCR layer."""
    if not native:
        return scanned
    keys = [_key(line) for line in native]
    joined = "".join(keys)
    extra = []
    for line in scanned:
        key = _key(line)
        if key in joined:
            continue
        if len(key) >= 10 and any(
            abs(len(k)-len(key)) <= len(key)*.2 and SequenceMatcher(None, key, k).ratio() >= .90
            for k in keys
        ):
            continue
        extra.append(line)
    return native + extra


def _page(pdf, number, lib):
    page = pdf[number]
    try:
        width, height = page.get_size()
        if not (1 <= width <= 100_000 and 1 <= height <= 100_000):
            raise ValueError("页面尺寸异常")
        area = width * height
        layer = page.get_textpage()
        try:
            text = layer.get_text_bounded()
            invalid = sum(ch == "\ufffd" or unicodedata.category(ch) == "Co" for ch in text)
            native = [] if invalid > len(text)*.05 else _lines(text)
            scan = not native
            if native:
                # A scan may contain selectable page numbers, watermarks or captions.
                for obj in page.get_objects(filter=[lib.raw.FPDF_PAGEOBJ_IMAGE]):
                    l, b, r, t = obj.get_bounds()
                    if (r-l)*(t-b) < .06 * area:
                        continue
                    overlay = layer.get_text_bounded(l, b, r, t)
                    if len(_key(overlay)) < 24:
                        scan = True
                        break
        finally:
            layer.close()
        if not scan:
            return native, None
        scale = min(3.0, 3200/max(width,height), math.sqrt(7_000_000/area))
        bitmap = page.render(scale=scale)
        try:
            return native, bitmap.to_pil().convert("L")
        finally:
            bitmap.close()
    finally:
        page.close()


def _read_page(native, image):
    if image is None:
        return native, "文字层", ""
    if image.getextrema()[0] >= 248:
        return native, "文字层" if native else "空白", ""
    if native and re.fullmatch(r"(?:page|第)?\d+(?:页)?", _key("".join(native))):
        native = []  # A selectable page number alone is not the scan's body.
    try:
        lines = _lines(recognize(image))
    except ValueError as exc:
        return native, "文字层" if native else "未读取", str(exc)
    if not lines or re.fullmatch(r"(?:page|第)?\d+(?:页)?", _key("".join(lines))):
        return native, "文字层" if native else "未读取", "图像未识别出文字"
    merged = _merge(native, lines)
    return merged, "混合" if native else "OCR", ""


def _photo(data):
    try:
        with Image.open(BytesIO(data), formats=("PNG", "JPEG")) as src:
            if src.width * src.height > 32_000_000:
                raise ValueError("扫描图片超过 3200 万像素，请缩小后上传。")
            src.thumbnail((3200, 3200))
            image = ImageOps.exif_transpose(src).convert("RGBA")
            white = Image.new("L", image.size, 255)
            white.paste(image.convert("L"), mask=image.getchannel("A"))
            return white
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("图片损坏或过大，请另存为 JPG 或 PNG。") from exc


def read_scan(data, *, pdf, cells=None, notes=None):
    if len(data) > 32_000_000:
        raise ValueError("每份 PDF 或扫描件请控制在 32 MB 以内。")
    if not pdf:
        lines, _, problem = _read_page([], _photo(data))
        if not lines:
            raise ValueError(problem or "扫描图片没有可读文字，请上传清晰的正向图片。")
        result = "\n".join(lines)
        if len(result) > _MAX_TEXT:
            raise ValueError("识别结果超过 20 万字符。")
        if notes is not None:
            notes.append("扫描图片 · 本机 OCR 已提取文字，请核对数字、公式与专有名词。")
        return result
    try:
        import pypdfium2 as lib
    except ImportError as exc:
        raise ValueError("缺少 PDF 解析组件，请安装 pypdfium2。") from exc
    try:
        with _PDF_LOCK:
            doc = lib.PdfDocument(data)
    except (lib.PdfiumError, ValueError, OSError) as exc:
        raise ValueError("无法打开 PDF，请检查文件是否损坏或加密，解密后再上传。") from exc
    parts, ranges, warnings = [], [], []
    size, gap, scanned = 0, False, 0
    try:
        with _PDF_LOCK:
            count = len(doc)
        if count > _MAX_PAGES:
            raise ValueError(f"PDF 共 {count} 页，请拆分为每份不超过 {_MAX_PAGES} 页。")
        for i in range(count):
            try:
                with _PDF_LOCK:
                    native, image = _page(doc, i, lib)
                lines, mode, problem = _read_page(native, image)
            except (lib.PdfiumError, ValueError, OSError, OverflowError, RuntimeError):
                lines, mode, problem = [], "未读取", "页面解析失败"
            if problem or not lines:
                scope = "已保留文字层" if lines else "未参与比对"
                warnings.append(f"第 {i+1} 页（{problem or '空白页'}，{scope}）")
            if not lines:
                gap = True
                continue
            scanned += mode in ("OCR", "混合")
            if parts:
                sep = CELL_BREAK if gap else "\n"
                parts.append(sep)
                size += len(sep)
            gap = False
            body = "\n".join(lines)
            parts.append(body)
            ranges.append((size, size+len(body), f"PDF 第 {i+1} 页 · {mode}"))
            size += len(body)
            if size > _MAX_TEXT:
                raise ValueError(f"PDF 读取到第 {i+1} 页时超过 20 万字符，请拆分后上传。")
    finally:
        with _PDF_LOCK:
            doc.close()
    if not parts:
        raise ValueError("PDF 未取得可读文字。" + "、".join(warnings[:3]))
    if cells is not None:
        cells.extend(ranges)
    if notes is not None:
        summary = f"PDF · 已读取 {len(ranges)}/{count} 页，其中 {scanned} 页使用本机 OCR。"
        if scanned:
            summary += "请核对数字、公式与分栏顺序。"
        notes.append(summary)
        if warnings:
            notes.append("PDF 读取提示 · " + "、".join(warnings))
    return "".join(parts)
