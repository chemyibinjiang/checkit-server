"""Bounded, in-memory material extraction for the isolated ingestion process.

Only the supplied bytes are data sources. No extraction to disk, document
automation, link traversal, rendering, formula evaluation or OCR.
"""

from __future__ import annotations

import base64
import csv
import io
import re
import stat
import unicodedata
import zipfile
from pathlib import PurePosixPath

from defusedxml import ElementTree as xml
from PIL import Image, ImageOps
from pypdf import PdfReader, apply_configuration

SUPPORTED = (
    ".txt",
    ".md",
    ".py",
    ".csv",
    ".tsv",
    ".xlsx",
    ".docx",
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".zip",
)
_MIB = 1024 * 1024
_MAX_FILES = 32
_MAX_MEMBERS = 1500
_MAX_EXPANDED = 64 * _MIB
_MAX_ROWS = 10000
_MAX_COLUMNS = 256
_MAX_SHEETS = 64
_MAX_PAGES = 150
_MAX_IMAGE_PIXELS = 16_000_000
_IMAGE_TYPES = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG"}
_BAD_NAME = re.compile(r"[\\:\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]")
_CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")


class IngestError(ValueError):
    """The batch is malformed, unsafe, over budget or has no usable content."""


def _check(ok: object) -> None:
    if not ok:
        raise IngestError("Unsupported, invalid or oversized material.")


def _path(name: str, *, nested: bool = False) -> str:
    _check(isinstance(name, str) and 0 < len(name) <= 240)
    path = unicodedata.normalize("NFKC", name)
    parts = path.split("/")
    _check(not _BAD_NAME.search(path) and len(parts) <= (10 if nested else 1))
    _check(
        all(part and part == part.strip() and not part.endswith(".") for part in parts)
    )
    return path.casefold()


def _field(value: str) -> str:
    return value.replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")


class _Batch:
    """All documents and both levels of container share a single set of limits."""

    def __init__(self, max_chars: int, max_images: int, vision: bool):
        self.remaining = max_chars
        self.max_images = max_images if vision else 0
        self.tables: list[tuple[str, bytes]] | None = None
        self.vision = vision
        self.members = self.expanded = self.rows = self.sheets = self.pages = 0
        self.nodes = self.pixels = self.pdf_bytes = self.operations = 0
        self.sources: list[str] = []
        self.lines: list[str] = []
        self.images: list[str] = []
        self.warnings: dict[str, None] = {}
        self.header = ""

    def warn(self, message: str) -> None:
        self.warnings[f"{self.sources[-1]} — {message}"] = None

    def put(self, location: str, value: str, *, atomic: bool = False) -> bool:
        if not value.strip():
            return True
        prefix = f"{self.header}{location}\t"
        space = self.remaining - len(prefix) - 1
        complete = len(value) <= space
        if not complete:
            self.warn("Text budget reached. Some content was omitted.")
            # Never cut a numeric table row or an image reference in half.
            marker = "…[cut]"
            value = (
                ""
                if atomic or space <= len(marker)
                else value[: space - len(marker)] + marker
            )
        if value:
            line = prefix + value + "\n"
            self.lines.append(line)
            self.header = ""
            self.remaining -= len(line)
        if not complete:
            self.remaining = 0
        return complete

    def row(self) -> bool:
        self.rows += 1
        if self.rows > _MAX_ROWS:
            self.warn("Row limit reached. Further rows were omitted.")
            return False
        return True

    def image(self, raw: bytes, suffix: str, location: str) -> None:
        with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG")) as image:
            _check(image.format == _IMAGE_TYPES[suffix])
            pixels = image.width * image.height
            self.pixels += pixels
            _check(0 < pixels <= _MAX_IMAGE_PIXELS and self.pixels <= 48_000_000)
            _check(not getattr(image, "is_animated", False))
            if len(self.images) >= self.max_images:
                self.warn(
                    "Image limit reached. Further images were omitted."
                    if self.vision
                    else "Images omitted because vision is disabled."
                )
                return
            if not self.put(location, f"[Image {len(self.images) + 1}]", atomic=True):
                return
            image.load()
            ImageOps.exif_transpose(image, in_place=True)
            if max(image.size) > 1600:
                self.warn(
                    "Large images were resized to fit 1600 pixels on the longest edge."
                )
            image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            # Flatten onto fresh white pixels, dropping EXIF, profiles and text chunks.
            clean = Image.new("RGB", image.size, "white")
            rgba = image.convert("RGBA")
            clean.paste(rgba, mask=rgba.getchannel("A"))
            output = io.BytesIO()
            clean.save(output, format="JPEG", quality=88)
            _check(output.tell() <= 4 * _MIB)
            self.warn(
                "Images are JPEG previews. Verify pixel-level findings against the originals."
            )
            self.images.append(
                "data:image/jpeg;base64,"
                + base64.b64encode(output.getvalue()).decode("ascii")
            )


def _members(batch: _Batch, archive: zipfile.ZipFile) -> None:
    seen = set()
    for item in archive.infolist():
        batch.members += 1
        batch.expanded += item.file_size
        _check(batch.members <= _MAX_MEMBERS and batch.expanded <= _MAX_EXPANDED)
        _check(
            item.file_size <= 20 * _MIB
            and item.file_size <= _MIB + item.compress_size * 200
        )
        _check(item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
        _check(not item.flag_bits & 0x41 and item.orig_filename == item.filename)
        kind = stat.S_IFMT(item.external_attr >> 16)
        _check(kind in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG))
        _check(not item.external_attr & 0x400)  # Windows reparse point
        name = _path(item.filename.removesuffix("/"), nested=True)
        _check(name not in seen)
        seen.add(name)
        _check(not name.endswith("vbaproject.bin"))
        _check(not set(name.split("/")) & {"embeddings", "activex", "macrosheets"})


def _read(archive: zipfile.ZipFile, name: str) -> bytes:
    entry = archive.getinfo(name)
    with archive.open(entry) as handle:
        data = handle.read(entry.file_size + 1)
    _check(len(data) == entry.file_size)
    return data


def _xml(batch: _Batch, archive: zipfile.ZipFile, name: str):
    stream = io.BytesIO(_read(archive, name))
    depth = 0
    events = xml.iterparse(stream, events=("start", "end"), forbid_dtd=True)
    for event, node in events:
        if event == "start":
            batch.nodes += 1
            depth += 1
            _check(batch.nodes <= 250_000 and depth <= 80)
            # Match both Strict and Transitional Office namespace URIs.
            node.tag = node.tag.rsplit("}", 1)[-1]
        else:
            depth -= 1
    return events.root


def _attr(node, key: str) -> str:
    return next((v for k, v in node.attrib.items() if k.rsplit("}", 1)[-1] == key), "")


def _relations(
    batch: _Batch, archive: zipfile.ZipFile, base: str, part: str
) -> dict[str, str]:
    name = f"{base}/_rels/{part}.xml.rels"
    if name not in archive.NameToInfo:
        return {}
    result = {}
    for link in _xml(batch, archive, name):
        target = link.get("Target", "")
        if link.get("TargetMode", "Internal") != "Internal":
            batch.warn("External links were ignored.")
            continue
        if (
            target.startswith("//")
            or any(c in target for c in "\\:?#%")
            or ".." in target.split("/")
        ):
            batch.warn("Unresolved links were ignored.")
            continue
        rid = link.get("Id")
        _check(rid and rid not in result)
        result[rid] = target[1:] if target.startswith("/") else f"{base}/{target}"
    return result


def _text(batch: _Batch, raw: bytes, suffix: str) -> None:
    _check(len(raw) <= 4 * _MIB)
    # An uploaded Python coding declaration is just a comment, never a codec name.
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    value = raw.decode(encoding)
    _check("\x00" not in value)
    if suffix == ".py":
        # Allow tabs, newlines and Python's form feed, but no binary controls.
        _check(not re.search(r"[\x01-\x08\x0b\x0e-\x1f\x7f-\x9f]", value))
        batch.warn(
            "Python source is read-only text. Code was not executed or imported."
        )
    stream = io.StringIO(value, newline="")
    if suffix in (".csv", ".tsv"):
        reader = csv.reader(
            stream, delimiter="," if suffix == ".csv" else "\t", strict=True
        )
        first = 1
        for row in reader:
            if not batch.row():
                break
            if len(row) > _MAX_COLUMNS:
                batch.warn("Column limit reached. Further columns were omitted.")
            last = reader.line_num
            location = f"L{first}" if last == first else f"L{first}-{last}"
            if not batch.put(
                location, "\t".join(_field(v) for v in row[:_MAX_COLUMNS]), atomic=True
            ):
                break
            first = last + 1
    else:
        for index, line in enumerate(stream, 1):
            if not batch.row() or not batch.put(f"L{index}", line.rstrip("\r\n")):
                break


def _rich_text(node) -> str:
    if node is None:
        return ""
    # Exclude phonetic annotations (rPh) from the stored string.
    return (node.findtext("t") or "") + "".join(
        t.text or "" for t in node.findall("r/t")
    )


def _column_name(index: int) -> str:
    result = ""
    while index:
        index, offset = divmod(index - 1, 26)
        result = chr(offset + 65) + result
    return result


def _xlsx(batch: _Batch, archive: zipfile.ZipFile) -> None:
    book = _xml(batch, archive, "xl/workbook.xml")
    links = _relations(batch, archive, "xl", "workbook")
    strings = []
    if "xl/sharedStrings.xml" in archive.NameToInfo:
        strings = [
            _rich_text(item)
            for item in _xml(batch, archive, "xl/sharedStrings.xml").findall("si")
        ]
    batch.warn(
        "Stored cell values only. Dates, percentages and other formats, charts and images were not rendered."
    )
    visited = set()
    for sheet in book.findall("sheets/sheet"):
        batch.sheets += 1
        if batch.sheets > _MAX_SHEETS:
            batch.warn("Sheet limit reached. Further sheets were omitted.")
            return
        name = _field(sheet.get("name", ""))
        _check(0 < len(name) <= 64)
        target = links.get(_attr(sheet, "id"), "")
        if not target.startswith("xl/worksheets/") or target not in archive.NameToInfo:
            batch.warn("A missing or non-worksheet tab was skipped.")
            continue
        _check(target not in visited)
        visited.add(target)
        tab = _xml(batch, archive, target)
        state = "" if sheet.get("state", "visible") == "visible" else " [hidden]"
        previous = 0
        for row in tab.findall("sheetData/row"):
            if not batch.row():
                return
            number = int(row.get("r", previous + 1))
            _check(previous < number <= 1048576)
            previous = number
            values = []
            size = 0
            last_col = 0
            for index, cell in enumerate(row.findall("c"), 1):
                address = cell.get("r") or f"{_column_name(last_col + 1)}{number}"
                match = _CELL.fullmatch(address)
                _check(match and int(match[2]) == number)
                col = 0
                for char in match[1]:
                    col = col * 26 + ord(char) - 64
                _check(last_col < col <= 16384)
                last_col = col
                if index > _MAX_COLUMNS or col > _MAX_COLUMNS:
                    batch.warn("Column limit reached. Further columns were omitted.")
                    break
                kind = cell.get("t")
                value = cell.findtext("v", "")
                if kind == "s":
                    offset = int(value)
                    _check(0 <= offset < len(strings))
                    value = strings[offset]
                elif kind == "inlineStr":
                    value = _rich_text(cell.find("is"))
                elif kind == "b":
                    _check(value in ("0", "1"))
                    value = "TRUE" if value == "1" else "FALSE"
                if cell.find("f") is not None:
                    batch.warn(
                        "Formulas were not evaluated. Cached results can be missing or outdated."
                    )
                    value = f"{value} [cached]" if value else "[no cached value]"
                if value:
                    item = f"{address}={_field(value)}"
                    values.append(item)
                    size += len(item)
                    if size > batch.remaining:
                        break
            hidden = " [hidden]" if row.get("hidden") in ("1", "true") else ""
            if not batch.put(
                f"Sheet {name}{state} R{number}{hidden}", "\t".join(values), atomic=True
            ):
                return


def _docx(batch: _Batch, archive: zipfile.ZipFile) -> None:
    body = _xml(batch, archive, "word/document.xml").find("body")
    _check(body is not None)
    links = _relations(batch, archive, "word", "document")
    batch.warn(
        "Word body paragraphs and tables only. Headers, footnotes, comments and page layout were omitted."
    )
    paragraph = table = 0
    images: dict[str, int | None] = {}
    omitted = {"del", "moveFrom", "Fallback", "instrText"}

    def visit(node, location=""):
        nonlocal paragraph, table
        if node.tag in omitted:
            return
        if node.tag == "tbl":
            table += 1
            location = f"Table {table}"
        if node.tag == "p":
            paragraph += 1
            location = f"{location} P{paragraph}".strip()
            figures = []
            content = "".join(tokens(node, figures))
            if not batch.row() or not batch.put(location, content):
                return False
            for rid in figures:
                target = links.get(rid, "")
                suffix = PurePosixPath(target).suffix.lower()
                if not (
                    target.startswith("word/media/")
                    and suffix in _IMAGE_TYPES
                    and target in archive.NameToInfo
                ):
                    batch.warn(
                        "An unsupported, missing or linked Word figure was omitted."
                    )
                elif target not in images:
                    before = len(batch.images)
                    batch.image(_read(archive, target), suffix, location)
                    images[target] = before + 1 if len(batch.images) > before else None
                elif images[target]:
                    batch.put(location, f"[Image {images[target]} reused]", atomic=True)
            return
        counts = {"tr": 0, "tc": 0}
        for child in node:
            label = location
            if child.tag in counts:
                counts[child.tag] += 1
                number = counts[child.tag]
                if child.tag == "tc" and number > _MAX_COLUMNS:
                    batch.warn("Column limit reached. Further columns were omitted.")
                    continue
                label += f" {'R' if child.tag == 'tr' else 'C'}{number}"
            if visit(child, label) is False:
                return False

    def tokens(node, figures):
        if node.tag in omitted:
            return
        if node.tag == "t":
            yield node.text or ""
        elif node.tag in ("blip", "imagedata"):
            figures.append(_attr(node, "embed" if node.tag == "blip" else "id"))
        elif node.tag in ("tab", "br", "cr"):
            yield " "
        else:
            for child in node:
                yield from tokens(child, figures)

    visit(body)


@apply_configuration(
    disable_legacy_handling=True,
    jbig2dec_binary=None,  # Never start external decoders on upload data.
    page_tree_maximum_entries=512,
    page_tree_maximum_depth=24,
    page_tree_maximum_page_entries=_MAX_PAGES,
    xform_maximum_invocations_per_extraction=256,
    stream_decoding_work_maximum_length=32 * _MIB,
    stream_parsing_work_maximum_count=250_000,
    maximum_declared_stream_length=20 * _MIB,
    array_based_stream_maximum_output_length=8 * _MIB,
    zlib_maximum_output_length=8 * _MIB,
    lzw_maximum_output_length=8 * _MIB,
    run_length_maximum_output_length=8 * _MIB,
    brotli_maximum_output_length=8 * _MIB,
)
def _pdf(batch: _Batch, raw: bytes) -> None:
    _check(raw.startswith(b"%PDF-"))
    reader = PdfReader(
        io.BytesIO(raw), strict=True, xref_stream_maximum_entries=100_000
    )
    _check(not reader.is_encrypted)
    declared = int(reader.root_object["/Pages"]["/Count"])
    _check(0 < declared <= _MAX_PAGES and len(reader.pages) == declared)
    batch.warn(
        "PDF text layer only. Reading order may differ. No OCR, page images or figure rendering."
    )
    empty = []

    def count_operation(*_):
        batch.operations += 1
        _check(batch.operations <= 250_000)

    for number, page in enumerate(reader.pages, 1):
        batch.pages += 1
        if batch.pages > _MAX_PAGES:
            batch.warn("Page limit reached. Further pages were omitted.")
            break
        if "/Contents" in page:
            contents = page["/Contents"]
            streams = contents if isinstance(contents, list) else [contents]
            _check(len(streams) <= 128)
            for stream in streams:
                batch.pdf_bytes += len(stream.get_object().get_data())
                _check(batch.pdf_bytes <= 16 * _MIB)
        text = page.extract_text(visitor_operand_before=count_operation) or ""
        _check(batch.operations <= 250_000)
        if not text.strip():
            empty.append(str(number))
        elif not batch.put(f"Page {number}", text):
            break
    if empty:
        batch.warn("No extractable text on page(s) " + ", ".join(empty) + ".")


def _file(batch: _Batch, name: str, raw: bytes, *, nested: bool = False) -> None:
    suffix = PurePosixPath(name).suffix.lower()
    _check(suffix in SUPPORTED and raw)
    if suffix in (".zip", ".docx", ".xlsx"):
        _check(suffix != ".zip" or not nested)
        _check(
            raw.startswith(b"PK\x03\x04") and raw.count(b"PK\x01\x02") <= _MAX_MEMBERS
        )
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            _members(batch, archive)
            if suffix == ".zip":
                before = len(batch.sources)
                for item in archive.infolist():
                    if not item.is_dir():
                        _file(
                            batch,
                            f"{name}/{item.filename}",
                            _read(archive, item.filename),
                            nested=True,
                        )
                _check(len(batch.sources) > before)
                return
            _source(batch, name)
            types = _xml(batch, archive, "[Content_Types].xml")
            for part in types:
                value = part.get("ContentType", "").lower()
                _check(
                    not any(
                        s in value
                        for s in ("macroenabled", "vbaproject", "activex", "macrosheet")
                    )
                )
            (_docx if suffix == ".docx" else _xlsx)(batch, archive)
    else:
        _check(not raw.startswith(b"PK\x03\x04"))
        _source(batch, name)
        if suffix in _IMAGE_TYPES:
            batch.image(raw, suffix, "Image")
        elif suffix == ".pdf":
            _pdf(batch, raw)
        else:
            _text(batch, raw, suffix)
            if suffix in {".csv", ".tsv"} and batch.tables is not None:
                batch.tables.append((name, raw))
    if batch.header:
        batch.warn("No usable content was included from this source.")


def _source(batch: _Batch, name: str) -> None:
    _check(len(batch.sources) < _MAX_FILES)
    batch.sources.append(name)
    batch.header = f"File {name}\n"


def extract(
    files: list[tuple[str, bytes]],
    *,
    vision: bool = False,
    max_chars: int = 60000,
    max_images: int = 4,
    tables: list[tuple[str, bytes]] | None = None,
) -> dict:
    """Extract a batch of uploads. Treat all returned text and names as untrusted."""
    try:
        _check(type(max_chars) is int and 0 < max_chars <= 500_000)
        _check(
            type(max_images) is int and 0 <= max_images <= 8 and type(vision) is bool
        )
        _check(isinstance(files, list) and 0 < len(files) <= _MAX_FILES)
        batch = _Batch(max_chars, max_images, vision)
        batch.tables = tables
        seen = set()
        size = 0
        for name, raw in files:
            key = _path(name)
            _check(key not in seen and isinstance(raw, bytes))
            seen.add(key)
            size += len(raw)
            _check(size <= 20 * _MIB)
        for name, raw in files:
            _file(batch, name, raw)
        _check(batch.lines)
        return {
            "text": "".join(batch.lines),
            "images": batch.images,
            "warnings": list(batch.warnings),
            "sources": batch.sources,
        }
    except IngestError:
        raise
    except Exception:
        # Avoid leaking content, filenames or parser internals in an API error.
        raise IngestError("The material could not be read safely.") from None
