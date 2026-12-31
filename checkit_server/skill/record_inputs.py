"""Bounded read-only record inputs. All public locations are one-based ordinals."""
import csv
from decimal import Decimal
from io import BytesIO
import json
from pathlib import Path, PureWindowsPath
import re
import stat
import sys
from xml.etree import ElementTree as ET
import zipfile


MIB = 1024 * 1024
LIMIT = 12
MAX_COLUMNS = 512
SOURCE_FIELDS = {"file", "sheet", "skip", "delimiter", "encoding", "key_columns", "value_columns"}


class Incomplete(ValueError):
    """Constant reason codes only, never include untrusted strings."""


def require(condition, code="invalid_mapping"):
    if not condition:
        raise Incomplete(code)


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def _unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def _regular(path):
    info = path.lstat()
    require(not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
            and stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unsafe_path")
    return info.st_size


def local_file(root, name):
    require(isinstance(name, str) and 0 < len(name) <= 512
            and not any(ord(c) < 32 or c in ':\\*?"<>|' for c in name), "unsafe_path")
    path = root
    for part in name.split("/"):
        require(part and not part.endswith((".", " ")) and not PureWindowsPath(part).is_reserved(),
                "unsafe_path")
        path = path / part
        info = path.lstat()
        require(not stat.S_ISLNK(info.st_mode)
                and not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
                "unsafe_path")
    require(path.resolve(strict=True).is_relative_to(root), "unsafe_path")
    size = _regular(path)
    require(path.suffix.lower() in {".csv", ".tsv", ".txt", ".dat", ".xlsx"}, "unsupported_file")
    return path, size


def main(audit):
    try:
        require(len(sys.argv) == 2)
        path = Path(sys.argv[1])
        require(_regular(path) <= MIB, "limit_exceeded")
        mapping = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique,
                             parse_float=Decimal)
        result = audit(mapping, path.parent.resolve(strict=True))
        payload = json.dumps(result, allow_nan=False, separators=(",", ":"))
        require(len(payload) <= 256 * 1024, "limit_exceeded")
    except Incomplete as error:
        payload = json.dumps(dict(status="not_tested", reason=str(error)))
    except Exception:
        # Codecs, ZIP and XML errors may otherwise disclose file paths or cell content.
        payload = json.dumps(dict(status="not_tested", reason="invalid_or_unreadable_input"))
    print(payload)


def _text_rows(path, source):
    delimiter = source.get("delimiter", "," if path.suffix.lower() == ".csv" else "\t")
    encoding = source.get("encoding", "utf-8-sig")
    require(delimiter in (",", "\t", ";", "|", " "))
    require(encoding in ("utf-8-sig", "utf-8", "utf-16", "gb18030", "gbk", "cp1252"))
    with path.open(encoding=encoding, newline="") as stream:
        def lines():
            nonlocal length
            while line := stream.readline(65537):
                length += len(line)
                require(length <= 65536, "limit_exceeded")
                require("\0" not in line, "invalid_text")
                yield line

        length = 0
        for number, row in enumerate(csv.reader(lines(), delimiter=delimiter, strict=True), 1):
            length = 0
            yield number, row, False, 0, 0


def _xml(book, name, maximum=MIB):
    require(book.getinfo(name).file_size <= maximum, "limit_exceeded")
    raw = book.read(name)
    require(b"\0" not in raw and b"<!DOCTYPE" not in raw and b"<!ENTITY" not in raw,
            "unsupported_xml")
    return raw


def _items(book, name, target):
    """Ignore inflated dimensions. Parse only physical worksheet rows or shared strings."""
    stack = []
    nodes = container_count = 0
    item_start = None
    container = "sheetData" if target == "row" else "sst"
    data = _xml(book, name, 32 * MIB)
    for event, node in ET.iterparse(BytesIO(data), events=("start", "end")):
        tag = node.tag.rsplit("}", 1)[-1]
        if event == "start":
            nodes += 1
            require(len(stack) < 48 and nodes <= 3000000, "limit_exceeded")
            if not stack:
                require(tag == ("worksheet" if target == "row" else "sst"), "invalid_workbook")
            if tag == container:
                container_count += 1
            if tag == target:
                require(item_start is None, "invalid_workbook")
                item_start = nodes
            if item_start is not None:
                require(nodes - item_start <= 16384, "limit_exceeded")
            stack.append(node)
            continue
        stack.pop()
        if tag == target:
            require(stack and stack[-1].tag.rsplit("}", 1)[-1] == container, "invalid_workbook")
            yield node
            item_start = None
        if item_start is None and stack:
            stack[-1].remove(node)
    require(container_count == 1, "invalid_workbook")


def _sheets(book):
    entries = book.infolist()
    names = {item.filename for item in entries}
    require(len(entries) == len(names) <= 2048
            and sum(item.file_size for item in entries) <= 48 * MIB
            and all(item.compress_type in (0, 8) and not item.flag_bits & 1 for item in entries),
            "unsupported_archive")
    workbook = ET.fromstring(_xml(book, "xl/workbook.xml"))
    rels = ET.fromstring(_xml(book, "xl/_rels/workbook.xml.rels"))
    links = {}
    for rel in rels.findall("{*}Relationship"):
        rid = rel.get("Id")
        require(rid and rid not in links, "invalid_workbook")
        links[rid] = rel
    sheets = []
    for sheet in workbook.findall("{*}sheets/{*}sheet"):
        rid, = [val for attr, val in sheet.attrib.items() if attr.endswith("}id")]
        rel = links[rid]
        match = re.fullmatch(r"(?:/xl/|\./)?(worksheets/[^/\\:]+\.xml)", rel.get("Target", ""))
        require(match and rel.get("Type", "").endswith("/worksheet")
                and rel.get("TargetMode", "Internal") == "Internal", "unsupported_sheet")
        sheets.append((sheet.attrib["name"], "xl/" + match[1], sheet.get("state", "visible") != "visible"))
    require(1 <= len(sheets) <= 64 and len({s[0].casefold() for s in sheets}) == len(sheets)
            and len({s[1] for s in sheets}) == len(sheets), "invalid_workbook")
    return sheets


def _string(element):
    return "".join(n.text or "" for n in element.iterfind("{*}t")) + "".join(
        n.text or "" for n in element.iterfind("{*}r/{*}t"))


def _xlsx_rows(book, part, strings):
    previous = 0
    for node in _items(book, part, "row"):
        number = int(node.attrib["r"])
        require(previous < number <= 1048576, "invalid_workbook")
        previous = number
        row, formulas, errors = [], 0, 0
        for cell in node.findall("{*}c"):
            match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", cell.get("r", ""))
            require(match and int(match[2]) == number, "invalid_workbook")
            col = 0
            for char in match[1]:
                col = col * 26 + ord(char) - 64
            require(len(row) < col <= MAX_COLUMNS, "invalid_or_wide_sheet")
            row.extend([""] * (col - len(row)))
            kind = cell.get("t", "n")
            value = cell.findtext("{*}v", "")
            if cell.find("{*}f") is not None:
                formulas += 1
            elif kind == "e":
                errors += 1
            elif kind == "inlineStr":
                inline = cell.find("{*}is")
                row[-1] = _string(inline) if inline is not None else ""
            elif kind == "s":
                require(value.isascii() and value.isdigit(), "invalid_workbook")
                row[-1] = strings[int(value)]
            elif kind == "b":
                require(value in ("0", "1"), "invalid_workbook")
                row[-1] = "TRUE" if value == "1" else "FALSE"
            else:
                require(kind in ("n", "str", "d"), "unsupported_cell")
                row[-1] = value
        yield number, row, node.get("hidden") in ("1", "true"), formulas, errors


class Inputs:
    def __init__(self, mapping, root, *, lineage=False):
        allowed = {"sources", "window" if lineage else "block_size"}
        require(isinstance(mapping, dict) and mapping.keys() <= allowed)
        sources = mapping.get("sources")
        require(isinstance(sources, list) and (2 if lineage else 1) <= len(sources) <= 16)
        self.root, self.sources, self.lineage = Path(root).resolve(strict=True), sources, lineage
        self.tables, self.seen = [], set()
        self.bytes = self.rows = self.cells = self.characters = self.mapped_cells = 0
        self.window = "window" in mapping
        self.mapped = lineage or any("key_columns" in s or "value_columns" in s
                                     for s in sources if isinstance(s, dict))
        shape = None
        for source in sources:
            require(isinstance(source, dict) and source.keys() <=
                    (SOURCE_FIELDS | ({"window_column"} if self.window else set())))
            require(integer(source.get("skip", 0), 0, 1048576))
            if self.window:
                require(integer(source.get("window_column"), 1, MAX_COLUMNS))
            if self.mapped:
                keys, values = source.get("key_columns"), source.get("value_columns")
                require(isinstance(keys, list) and isinstance(values, list) and keys and values)
                columns = keys + values
                require(len(columns) <= 64 and all(integer(i, 1, MAX_COLUMNS) for i in columns)
                        and len(set(columns)) == len(columns))
                require(shape is None or shape == (len(keys), len(values)))
                shape = len(keys), len(values)

    def _table(self, source_id, sheet, hidden, iterator, path):
        identity = path, sheet
        require(identity not in self.seen, "repeated_table")
        self.seen.add(identity)
        require(len(self.tables) < 64, "limit_exceeded")
        source = self.sources[source_id-1]
        table = dict(source=source_id, sheet=sheet, hidden_sheet=hidden, rows=0, hidden_rows=0,
                     blank_rows=0, skipped_rows=0, formula_cells=0, error_cells=0,
                     incomplete_rows=0, incomplete_examples=[])
        self.tables.append(table)
        columns = source.get("key_columns", []) + source.get("value_columns", [])
        if self.window:
            columns.append(source["window_column"])
        for number, row, hidden_row, formulas, errors in iterator:
            self.rows += 1
            self.cells += len(row)
            self.characters += sum(map(len, row))
            self.mapped_cells += len(columns)
            require(self.rows <= (200000 if self.mapped else 500000) and self.cells <= 4000000
                    and self.characters <= 128 * MIB
                    and (not self.lineage or self.mapped_cells <= 1000000)
                    and len(row) <= MAX_COLUMNS and all(len(cell) <= 8192 for cell in row),
                    "limit_exceeded")
            table["hidden_rows"] += hidden_row
            table["formula_cells"] += formulas
            table["error_cells"] += errors
            if number <= source.get("skip", 0):
                table["skipped_rows"] += 1
            elif formulas or errors:
                self.incomplete(table, number)
            elif not any(row):
                table["blank_rows"] += 1
            elif any(i > len(row) or not row[i-1].strip() for i in columns):
                self.incomplete(table, number)
            else:
                table["rows"] += 1
                yield number, row

    @staticmethod
    def incomplete(table, number):
        table["incomplete_rows"] += 1
        if len(table["incomplete_examples"]) < LIMIT:
            table["incomplete_examples"].append(number)

    def read(self):
        for index, source in enumerate(self.sources, 1):
            path, size = local_file(self.root, source.get("file"))
            self.bytes += size
            require(self.bytes <= 128 * MIB, "limit_exceeded")
            if path.suffix.lower() != ".xlsx":
                require("sheet" not in source)
                yield source, self._table(index, 1, False, _text_rows(path, source), path)
                continue
            require(size <= 16 * MIB, "limit_exceeded")
            require("delimiter" not in source and "encoding" not in source)
            with zipfile.ZipFile(path) as book:
                sheets = _sheets(book)
                selected = [(i, s) for i, s in enumerate(sheets, 1) if "sheet" not in source or
                            (type(source["sheet"]) is int and source["sheet"] == i)
                            or source["sheet"] == s[0]]
                require(selected and (not self.lineage or len(selected) == 1), "ambiguous_or_missing_sheet")
                strings = []
                if "xl/sharedStrings.xml" in book.namelist():
                    for item in _items(book, "xl/sharedStrings.xml", "si"):
                        value = _string(item)
                        require(len(value) <= 8192 and len(strings) < 200000, "limit_exceeded")
                        strings.append(value)
                for i, (_, part, hidden) in selected:
                    rows = _xlsx_rows(book, part, strings)
                    yield source, self._table(index, i, hidden, rows, path)

    def result(self):
        result = dict(status="ok", tables=self.tables)
        if any(t["incomplete_rows"] for t in self.tables):
            result.update(status="not_tested", reason="incomplete_rows")
        elif len({t["source"] for t in self.tables if t["rows"]}) < len(self.sources):
            result.update(status="not_tested", reason="empty_source")
        return result
