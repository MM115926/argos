"""Text out of the documents people attach: PDF, Word, Excel, PowerPoint and plain text."""
import io
import re
import zipfile
from xml.etree import ElementTree

OFFICE = (".docx", ".xlsx", ".pptx")
DOCUMENTS = OFFICE + (".pdf",)
MAX_XML = 50_000_000


def _xml(archive, name):
    if archive.getinfo(name).file_size > MAX_XML:
        raise ValueError("The document is too large")
    return ElementTree.fromstring(archive.read(name))


def _tag(node):
    return node.tag.rsplit("}", 1)[-1]


def _paragraphs(root):
    return "\n".join("".join(t.text or "" for t in p.iter() if _tag(t) == "t")
                     for p in root.iter() if _tag(p) == "p")


def _sheet(root, shared):
    rows = []
    for row in (n for n in root.iter() if _tag(n) == "row"):
        cells = []
        for cell in row:
            value = next((v.text for v in cell.iter() if _tag(v) in ("v", "t")), "") or ""
            if cell.get("t") == "s" and value.isdigit():
                value = shared[int(value)]
            cells.append(f"{cell.get('r', '')}={value}")
        rows.append("  ".join(cells))
    return "\n".join(rows)


def _number(name):
    return int(re.findall(r"\d+", name)[-1])


def _office(data, suffix):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        if suffix == ".docx":
            return _paragraphs(_xml(archive, "word/document.xml"))
        if suffix == ".pptx":
            slides = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=_number)
            return "\n\n".join(f"# Slide {_number(n)}\n{_paragraphs(_xml(archive, n))}" for n in slides)
        shared = []
        if "xl/sharedStrings.xml" in names:
            shared = ["".join(t.text or "" for t in item.iter() if _tag(t) == "t")
                      for item in _xml(archive, "xl/sharedStrings.xml")]
        sheets = sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=_number)
        return "\n\n".join(f"# Sheet {_number(n)}\n{_sheet(_xml(archive, n), shared)}" for n in sheets)


def extract(name, data):
    suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    try:
        if suffix in OFFICE:
            return _office(data, suffix)
        if suffix == ".pdf":
            try:
                from pypdf import PdfReader
            except ImportError:
                raise ValueError("Reading PDF needs the pypdf package: "
                                 r".venv\Scripts\python.exe -m pip install pypdf") from None
            pages = PdfReader(io.BytesIO(data)).pages
            return "\n\n".join(f"# Page {n}\n{p.extract_text()}" for n, p in enumerate(pages, 1))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as error:
        raise ValueError(f"{name} is damaged or not a {suffix} file: {error}") from None
    if b"\0" in data[:4096]:
        raise ValueError(f"I cannot read {name}: it is not a text, PDF or Office document")
    return data.decode("utf-8", "replace")
