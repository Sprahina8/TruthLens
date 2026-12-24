"""Read comparison materials and collect image evidence from Word or uploads."""

from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath
import posixpath
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageOps

from paper_upload import read_upload


FILE_TYPES = ["docx", "txt", "pdf", "png", "jpg", "jpeg", "webp"]
MAX_IMAGES = 6
MAX_FILE_BYTES = 8_000_000
MAX_TEXT = 200_000
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
RELATION = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
VML = "{urn:schemas-microsoft-com:vml}"


@dataclass(frozen=True)
class Picture:
    name: str
    data: bytes
    paragraph: int | None = None


@dataclass(frozen=True)
class Material:
    text: str
    pictures: tuple[Picture, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class CarriedFile:
    name: str
    data: bytes

    def getvalue(self):
        return self.data


def picture(raw, name, paragraph=None):
    with Image.open(BytesIO(raw)) as image:
        if image.width * image.height > 32_000_000:
            raise ValueError("图片像素过多，请缩小后上传。")
        if getattr(image, "n_frames", 1) > 1:
            raise ValueError("请选择单张静态图片。")
        image.draft("RGB", (2048, 2048))
        image = ImageOps.exif_transpose(image)
        image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
        rgba = image.convert("RGBA")
        background = Image.new("RGB", image.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        output = BytesIO()
        background.save(output, "JPEG", quality=93)
    return Picture(name, output.getvalue(), paragraph)


def zip_part(archive, path):
    member = archive.getinfo(path)
    if member.file_size > MAX_FILE_BYTES:
        raise ValueError("Word 文件中的正文或图片过大，请拆分后上传。")
    return archive.read(member)


def word_material(data, name, capacity):
    with ZipFile(BytesIO(data)) as archive:
        root = ET.fromstring(zip_part(archive, "word/document.xml"))
        rel_path = "word/_rels/document.xml.rels"
        rels = {}
        if rel_path in archive.namelist():
            relationships = ET.fromstring(zip_part(archive, rel_path))
            rels = {node.get("Id"): node for node in relationships if node.get("Type", "").endswith("/image")}
        lines, pictures, notes = [], [], []
        for number, paragraph in enumerate(root.iter(WORD + "p"), 1):
            lines.append("".join(t.text or "" for t in paragraph.iter(WORD + "t")))
            seen = set()
            for element in paragraph.iter():
                if element.tag == DRAWING + "blip":
                    ref = element.get(RELATION + "embed") or element.get(RELATION + "link")
                elif element.tag == VML + "imagedata":
                    ref = element.get(RELATION + "id")
                else:
                    continue
                if not ref or ref in seen:
                    continue
                seen.add(ref)
                info = rels.get(ref)
                label = f"{name} · 第 {number} 段图片"
                if info is None or info.get("TargetMode", "").lower() == "external":
                    notes.append(f"{label}未嵌入文件，请将图片单独上传。")
                    continue
                if len(pictures) >= capacity:
                    raise ValueError(f"每侧最多对照 {MAX_IMAGES} 张图片，请分批提交。")
                target = unquote(info.get("Target", ""))
                path = posixpath.normpath(target.lstrip("/") if target.startswith("/") else "word/" + target)
                # Read only an archive part. Linked files and URLs are never fetched.
                try:
                    pictures.append(picture(zip_part(archive, path), label, number))
                except (KeyError, OSError, Image.DecompressionBombError, ValueError):
                    notes.append(f"{label}无法读取，请另存为 PNG 或 JPG 后单独上传。")
        return Material("\n".join(lines), tuple(pictures), tuple(dict.fromkeys(notes)))


def read_material(text, uploads):
    parts = [text.strip()] if text.strip() else []
    pictures, notes = [], []
    for upload in uploads:
        name = upload.name
        suffix = PurePosixPath(name).suffix.lower()
        raw = upload.getvalue()
        if suffix == ".pdf":
            page_notes = []
            parts.append(read_upload(upload, notes=page_notes))
            notes.extend(f"{name} · {note}" for note in page_notes)
            continue
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError(f"{name} 超过 8 MB，请拆分或压缩后上传。")
        if suffix == ".docx":
            try:
                material = word_material(raw, name, MAX_IMAGES - len(pictures))
            except (BadZipFile, ET.ParseError, KeyError, OSError) as exc:
                raise ValueError(f"无法读取 {name}，请检查 Word 文件格式。") from exc
            parts.append(material.text.strip())
            pictures.extend(material.pictures)
            notes.extend(material.notes)
        elif suffix == ".txt":
            try:
                parts.append(read_upload(upload).strip())
            except UnicodeDecodeError as exc:
                raise ValueError(f"无法读取 {name}，请将它保存为 UTF-8 文本。") from exc
        elif suffix[1:] in FILE_TYPES:
            if len(pictures) >= MAX_IMAGES:
                raise ValueError(f"每侧最多对照 {MAX_IMAGES} 张图片，请分批提交。")
            try:
                pictures.append(picture(raw, name))
            except (OSError, Image.DecompressionBombError) as exc:
                raise ValueError(f"无法读取图片 {name}，请重新保存为 PNG 或 JPG 后上传。") from exc
        else:
            raise ValueError(f"暂不支持 {name} 的文件格式。")
    content = "\n\n".join(part for part in parts if part)
    if len(content) > MAX_TEXT:
        raise ValueError("每侧最多对照 20 万字符，请分段提交。")
    return Material(content, tuple(pictures), tuple(notes))
