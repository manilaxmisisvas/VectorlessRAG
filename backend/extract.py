import ast
import csv
import io
import json
import re
import shutil
import tomllib
import zipfile
from functools import lru_cache
from importlib.util import find_spec

import filetype
import yaml
from bs4 import BeautifulSoup
from defusedxml import ElementTree
from PIL import Image
from striprtf.striprtf import rtf_to_text

from core import Reject, cfg, protect_output

images = "png jpeg jpg webp tiff tif bmp gif".split()
code = "py js ts jsx tsx java c cpp go rs sql css scss sh bash dockerfile".split()
formats = (
    images
    + code
    + "pdf docx pptx xlsx txt rtf md markdown html csv tsv json jsonl xml yaml yml toml ini".split()
)


def validate(name, b, mime):
    ext = name.lower().split(".")[-1]
    if (
        not re.fullmatch(r"[\w .()+-]{1,150}", name)
        or name.startswith(".")
        or ext not in formats
        or not b
    ):
        raise Reject("Empty file, unsafe name or unsupported extension")
    kind = filetype.guess(b)
    if ext in ("xlsx", "docx", "pptx"):
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            if (
                len(z.infolist()) > 5000
                or sum(i.file_size for i in z.infolist()) > 100_000_000
                or any("vbaproject" in x.lower() for x in z.namelist())
                or {
                    "xlsx": "xl/workbook.xml",
                    "docx": "word/document.xml",
                    "pptx": "ppt/presentation.xml",
                }[ext]
                not in z.namelist()
            ):
                raise Reject("Unsafe or mismatched Office archive")
    elif ext in images + ["pdf"]:
        if (
            not kind
            or kind.extension != {"jpeg": "jpg", "tiff": "tif"}.get(ext, ext)
            or mime not in ("", "application/octet-stream", kind.mime, "image/x-ms-bmp")
        ):
            raise Reject("File signature or media type mismatch")
    elif (
        b"\0" in b
        or kind
        and kind.extension != "rtf"
        or mime.startswith(("image/", "video/", "audio/"))
    ):
        raise Reject("Expected UTF-8 text")
    else:
        b.decode("utf-8-sig")
    return ext


def ocr_available():
    return bool(
        cfg.enable_ocr
        and (shutil.which("tesseract") or find_spec("rapidocr_onnxruntime"))
    )


@lru_cache(maxsize=1)
def local_reader():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)


def screen_image(im):
    if not ocr_available():
        raise Reject(
            "Visual screening needs local OCR. Install the backend requirements and enable OCR."
        )
    if shutil.which("tesseract"):
        import pytesseract

        text = pytesseract.image_to_string(im, timeout=25)
    else:
        result, _ = local_reader()(im)
        text = "\n".join(entry[1] for entry in result or [])
    protect_output(text)
    return text


def extract(path, name, on_page=None):
    ext = name.lower().split(".")[-1]
    out = []
    visuals = {}
    total = 0

    def add(text, kind="paragraph", **meta):
        nonlocal total
        if not text.strip():
            return
        total += len(text)
        if total > 4000000 or len(out) > 8000:
            raise Reject("Extraction limit reached. Split the file.")
        if kind == "table":
            if len(text) > 12000:
                raise Reject("Table row exceeds context limit. Split wide columns.")
            out.append(dict(index=len(out), kind=kind, text=text, **meta))
            return
        for i in range(0, len(text), 5000):
            out.append(dict(index=len(out), kind=kind, text=text[i : i + 5000], **meta))

    def table(rows, **meta):
        headers = next(rows, None)
        if headers is None:
            return
        ident = "T" + str(len(out) + 1)
        batch = []
        n = 1
        for n, row in enumerate(rows, 2):
            if n > 50000:
                raise Reject("Table exceeds row limit")
            batch.append(row)
            if len(batch) >= 25 or len(str(batch)) > 3000:
                add(
                    json.dumps(
                        dict(headers=headers, rows=batch),
                        default=str,
                        ensure_ascii=False,
                    ),
                    "table",
                    table=ident,
                    start_row=n - len(batch) + 1,
                    end_row=n,
                    **meta,
                )
                batch = []
        if batch or not any(x.get("table") == ident for x in out):
            add(
                json.dumps(
                    dict(headers=headers, rows=batch), default=str, ensure_ascii=False
                ),
                "table",
                table=ident,
                start_row=n - len(batch) + 1,
                end_row=n,
                **meta,
            )

    def picture(im, page):
        if im.width * im.height > 25000000 or len(visuals) >= 80:
            raise Reject("Image budget exceeded")
        im.thumbnail((1800, 1800))
        im = im.convert("RGB")
        add(screen_image(im), "ocr", page=page)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        visuals[len(out)] = buf.getvalue()
        add("Visual", "image", page=page)

    if ext == "pdf":
        import pymupdf

        with pymupdf.open(stream=path.read_bytes(), filetype="pdf") as pdf:
            if pdf.needs_pass:
                raise Reject("Encrypted PDF")
            for p in pdf:
                page = p.number + 1
                text = p.get_text(sort=True)
                add(text, page=page)
                drawings = p.get_drawings()
                # Only attempt ruled-table detection on pages with potential grid lines.
                # Borderless text remains present in the sorted page extraction.
                for t in p.find_tables(paths=drawings).tables if drawings else []:
                    table(iter(t.extract()), page=page, bbox=list(t.bbox))
                if (
                    len(text.strip()) < 40
                    or (cfg.analyze_all_visuals and p.get_images())
                    or any(
                        pymupdf.Rect(im["bbox"]).get_area() >= p.rect.get_area() * 0.04
                        for im in p.get_image_info()
                    )
                    or len(drawings) > 15
                ):
                    pix = p.get_pixmap(
                        matrix=pymupdf.Matrix(
                            *(2 * [min(2, 1750 / max(p.rect.width, p.rect.height))])
                        )
                    )
                    picture(Image.open(io.BytesIO(pix.tobytes())), page)
                if on_page:
                    on_page(page, len(pdf), len(out), len(visuals))
    elif ext in images:
        picture(Image.open(path), 1)
    elif ext == "docx":
        from docx import Document

        section = ""
        for obj in Document(path).iter_inner_content():
            if hasattr(obj, "rows"):
                table(([c.text for c in r.cells] for r in obj.rows), section=section)
            else:
                if obj.style.name.startswith("Heading"):
                    section = obj.text
                add(obj.text, section=section)
    elif ext == "pptx":
        from pptx import Presentation

        for i, slide in enumerate(Presentation(path).slides, 1):
            for s in slide.shapes:
                if s.has_table:
                    table(([c.text for c in r.cells] for r in s.table.rows), page=i)
                elif s.has_text_frame:
                    add(s.text, page=i)
                elif s.shape_type == 13:
                    picture(Image.open(io.BytesIO(s.image.blob)), i)
    elif ext == "xlsx":
        from openpyxl import load_workbook

        book = load_workbook(
            io.BytesIO(path.read_bytes()), read_only=True, keep_links=False
        )
        for sheet in book:
            if (sheet.max_column or 0) > 1000:
                raise Reject("Sheet too wide")
            table(sheet.values, sheet=sheet.title)
        book.close()
    else:
        s = path.read_text("utf-8-sig")
        if ext in ("csv", "tsv"):
            table(csv.reader(io.StringIO(s), delimiter="," if ext == "csv" else "\t"))
        elif ext in code:
            lines = s.splitlines()
            starts = {0}
            if ext == "py":
                try:
                    starts.update(
                        n.lineno - 1 for n in ast.parse(s).body if hasattr(n, "body")
                    )
                except SyntaxError:
                    pass
            else:
                starts.update(
                    i
                    for i, l in enumerate(lines)
                    if re.match(
                        r"^(export |public )?(class|function|fn|func|interface) ", l
                    )
                )
            a = 0
            for i in range(1, len(lines) + 1):
                if i in starts or i - a >= 60 or i == len(lines):
                    add("\n".join(lines[a:i]), "code", lines=[a + 1, i])
                    a = i
        else:
            if ext == "html":
                s = BeautifulSoup(s, "html.parser").get_text("\n", strip=True)
            if ext == "xml":
                ElementTree.fromstring(s)
            if ext == "toml":
                tomllib.loads(s)
            if ext in ("yaml", "yml"):
                yaml.safe_load(s)
            if ext == "json":
                json.loads(s)
            if ext == "jsonl":
                for line in s.splitlines():
                    json.loads(line)
            if ext == "rtf":
                s = rtf_to_text(s)
            for part in re.split(r"\n\s*\n|(?=^#{1,6} )", s, flags=re.M):
                add(part)
    if not out:
        raise Reject("No readable content")
    return out, visuals
