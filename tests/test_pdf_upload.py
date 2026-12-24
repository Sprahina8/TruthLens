"""Build small real PDFs in memory, with no OCR installation needed in CI."""
from io import BytesIO
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib
from PIL import Image, ImageDraw

from paper_upload import read_upload, CELL_BREAK
from paper_match import compare_passages
from compare_inputs import read_material
from proofreading import read_manuscript
import pdf_reader


class Upload(BytesIO):
    def __init__(self, data, name="example.pdf"):
        super().__init__(data)
        self.name, self.size = name, len(data)


def pdf_pages(pages, image=None):
    # Pages are pairs of selectable text and a flag for a raster block below it.
    if image is None:
        image = Image.new("RGB", (640, 300), "white")
        ImageDraw.Draw(image).rectangle((80, 70, 360, 90), fill="black")
    compressed = zlib.compress(image.convert("RGB").tobytes())
    kids = " ".join(f"{5+2*i} 0 R" for i in range(len(pages)))
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        (f"<< /Type /XObject /Subtype /Image /Width {image.width} /Height {image.height} "
         f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode /Length {len(compressed)} >>\n"
         "stream\n").encode() + compressed + b"\nendstream",
    ]
    for text, raster in pages:
        content = f"BT /F1 16 Tf 36 427 Td ({text}) Tj ET\n" if text else ""
        if raster:
            content += "q 640 0 0 350 0 40 cm /Scan Do Q\n"
        objs.extend([
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 640 470] /Contents {len(objs)+2} 0 R "
             "/Resources << /Font << /F1 3 0 R >> /XObject << /Scan 4 0 R >> >> >>").encode(),
            f"<< /Length {len(content)} >>\nstream\n{content}endstream".encode(),
        ])
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(data))
        data.extend(f"{i} 0 obj\n".encode()+obj+b"\nendobj\n")
    xref = len(data)
    data.extend(f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode())
    for n in offsets:
        data.extend(f"{n:010} 00000 n \n".encode())
    data.extend(f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(data)


class PDFTests(unittest.TestCase):
    def test_scan_repairs_tightly_spaced_counts_and_months_only(self):
        def scan(text, gap=13):
            x = 0
            words = []
            for part in text.split():
                rect = SimpleNamespace(x=x, y=1, width=18, height=37)
                words.append(SimpleNamespace(text=part, bounding_rect=rect))
                x += 18 + gap
            return pdf_reader._ocr_line(SimpleNamespace(text=text, words=words))
        self.assertEqual(scan("共 有 1 20 人"), "共 有 120 人")
        self.assertEqual(scan("截 止 ： 1 2 月 2 1 日"), "截 止 ： 12 月 21 日")
        for text in ("组 别 1 20 人", "截 止 ： 1 4 月", "1 20 78", "编 号 ： 1 20"):
            self.assertEqual(scan(text), text)
        self.assertEqual(scan("共 有 1 20 人", 36), "共 有 1 20 人")
        self.assertEqual(pdf_reader._lines("共有1 20人"), ["共有1 20人"])

    @patch("pdf_reader.recognize", side_effect=["研 究 人 员 采 用 分 层 抽 样 方 法 验 证 数 据 一 致 性 。",
                                               "Original heading\n补充图表数据与表内信息"])
    def test_native_scan_mixed(self, engine):
        pages = [("Scientific evidence in documents", False), ("", True), ("Original heading", True)]
        cells, notes = [], []
        body = read_upload(Upload(pdf_pages(pages)), cells=cells, notes=notes)
        self.assertEqual(engine.call_count, 2)
        self.assertEqual(body.count("Original heading"), 1)
        self.assertIn("补充图表", body)
        self.assertIn("3/3", notes[0])
        self.assertIn("第 3 页 · 混合", cells[-1][2])
        quote = "研究人员采用分层抽样方法验证数据一致性"
        a,b,label = cells[1]
        self.assertIn("OCR", label)
        self.assertEqual(body[a:b], quote+"。")
        self.assertEqual(compare_passages(body,[("扫描",quote)])[0], len(quote))

    @patch("pdf_reader.recognize", side_effect=ValueError("未安装引擎"))
    def test_gap_is_never_a_contiguous_match(self, engine):
        notes = []
        body = read_upload(Upload(pdf_pages([("abcdefg",False),("",True),("",False),("hijklmn",False)])), notes=notes)
        self.assertIn(CELL_BREAK, body)
        self.assertIn("第 2 页", notes[1])
        self.assertIn("第 3 页", notes[1])
        self.assertEqual(engine.call_count, 1)
        self.assertEqual(compare_passages(body, [("source","abcdefghijklmn")])[0], 0)
        with self.assertRaisesRegex(ValueError, "未安装引擎"):
            read_upload(Upload(pdf_pages([("",True)])))

    @patch("pdf_reader.recognize", side_effect=ValueError("未安装引擎"))
    def test_unread_scan_with_only_page_number(self, engine):
        with self.assertRaisesRegex(ValueError, "未安装引擎"):
            read_upload(Upload(pdf_pages([("42",True)])))

    @patch("pdf_reader.recognize", return_value="学 术 论 文 扫 描 图 片")
    def test_photo(self, engine):
        stream = BytesIO()
        Image.new("RGB",(200,80),"gray").save(stream, "PNG")
        self.assertEqual(read_upload(Upload(stream.getvalue(), "scan.PNG")), "学术论文扫描图片")

    def test_invalid_and_limits(self):
        with self.assertRaisesRegex(ValueError, "损坏或加密"):
            read_upload(Upload(b"invalid"))
        with self.assertRaisesRegex(ValueError, "200 页"):
            read_upload(Upload(pdf_pages([("a",False)]*201)))
        with self.assertRaisesRegex(ValueError, "没有可读|未取得"):
            read_upload(Upload(pdf_pages([("",False)])))
        with self.assertRaisesRegex(ValueError, "图片"):
            read_upload(Upload(b"invalid","scan.png"))

    def test_project_and_comparison(self):
        upload=Upload(pdf_pages([("File content to compare",False)]))
        notes=[]
        rows,_,_,kind=read_manuscript(upload,"",notes=notes)
        self.assertEqual(kind,"pdf")
        material = read_material("",[upload])
        self.assertEqual(material.text,rows[0][0])
        self.assertIn("1/1",notes[0])
        self.assertIn(notes[0],material.notes[0])
