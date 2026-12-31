"""In-memory synthetic documents, requiring only the project's own dependencies."""

import base64
import io
import stat
import zipfile

import pytest
from PIL import Image, PngImagePlugin
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from checkit_server import ingest
from checkit_server.ingest import IngestError, extract


def archive(parts):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return out.getvalue()


def picture(fmt="PNG", size=(21, 13)):
    out = io.BytesIO()
    meta = PngImagePlugin.PngInfo()
    meta.add_text("Comment", "synthetic annotation")
    Image.new("RGB", size, "green").save(out, fmt, pnginfo=meta)
    return out.getvalue()


def word(**extra):
    return archive(
        {
            "[Content_Types].xml": "<Types/>",
            "word/document.xml": """
        <w:document xmlns:w="urn:doc" xmlns:r="urn:links" xmlns:a="urn:draw">
          <w:body>
            <w:p><w:r><w:t>Trial </w:t></w:r><w:r><w:t>alpha</w:t></w:r></w:p>
            <w:tbl><w:tr>
            <w:tc><w:p><w:r><w:t>Stage B</w:t></w:r></w:p></w:tc>
            <w:tc><w:p><w:r><w:t>42</w:t></w:r></w:p></w:tc>
            </w:tr></w:tbl>
            <w:p><w:r><w:drawing><a:blip r:embed="img1"/></w:drawing></w:r></w:p>
            <w:p><w:r><w:drawing><a:blip r:link="img2"/></w:drawing></w:r></w:p>
            <w:p><w:r><w:instrText>field code</w:instrText></w:r>
                 <w:del><w:r><w:t>deleted</w:t><a:blip r:embed="old"/></w:r></w:del></w:p>
            <w:p><w:r><w:drawing><a:blip r:embed="img1"/></w:drawing></w:r></w:p>
          </w:body>
        </w:document>""",
            "word/_rels/document.xml.rels": """
        <Relationships xmlns="urn:rel">
         <Relationship Id="img1" Target="media/drawing.png"/>
         <Relationship Id="old" Target="media/stale.png"/>
         <Relationship Id="img2" TargetMode="External" Target="https://example.invalid/remote"/>
         <Relationship Id="img3" TargetMode="External" Target="file:///unavailable"/>
        </Relationships>""",
            "word/media/drawing.png": picture(),
            "word/media/stale.png": picture("PNG", (4, 8)),
            "word/comments.xml": "<comments>outside body</comments>",
            **extra,
        }
    )


def workbook(**extra):
    return archive(
        {
            "[Content_Types].xml": "<Types/>",
            "xl/workbook.xml": """
        <workbook xmlns="urn:x" xmlns:r="urn:rel">
         <sheets>
          <sheet name="A" r:id="one"/>
          <sheet name="给定值" r:id="two" state="hidden"/>
         </sheets>
        </workbook>""",
            "xl/_rels/workbook.xml.rels": """
        <Relationships xmlns="urn:r">
         <Relationship Id="two" Target="worksheets/raw.xml"/>
         <Relationship Id="one" Target="/xl/worksheets/sheet1.xml"/>
        </Relationships>""",
            "xl/sharedStrings.xml": """
        <sst><si><r><t>Signal</t></r><r><t> strength</t></r><rPh><t>phonetic</t></rPh></si></sst>""",
            "xl/worksheets/sheet1.xml": """
        <worksheet><sheetData>
          <row r="3"><c r="A3" t="s"><v>0</v></c><c r="D3"><v>0</v></c></row>
          <row r="4"><c r="A4" t="inlineStr"><is><t>n/a</t></is></c>
                     <c r="B4"><f>1+2</f><v>3</v></c>
                     <c r="C4"><f>WEBSERVICE("https://example.invalid")</f></c></row>
        </sheetData></worksheet>""",
            "xl/worksheets/raw.xml": """
        <worksheet><sheetData><row r="8" hidden="1">
          <c r="AA8" t="b"><v>1</v></c>
        </row></sheetData></worksheet>""",
            **extra,
        }
    )


def pdf(encrypted=False):
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    page = writer.add_blank_page(width=200, height=200)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F"): font})}
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F 10 Tf 10 10 Td (Observation) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("test-only")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_text_and_delimited_line_locations():
    files = [
        ("notes.TXT", b"\xef\xbb\xbfhead\n\nthird"),
        ("extra.md", "序列".encode("utf-16")),
        ("samples.csv", b'id,label\r\nx,"red,\nblue"\r\ny,green'),
        ("codes.tsv", b"item\tcount\n0042\t7"),
    ]
    result = extract(files)
    assert result["sources"] == [name for name, _ in files]
    assert "File notes.TXT\nL1\thead\nL3\tthird" in result["text"]
    assert "L1\t序列" in result["text"]
    assert "L2-3\tx\tred,\\nblue\nL4\ty\tgreen" in result["text"]
    assert "L2\t0042\t7" in result["text"]
    assert result["warnings"] == result["images"] == []


@pytest.mark.parametrize(
    "bom,encoding",
    [
        (b"", "utf-8"),
        (b"\xef\xbb\xbf", "utf-8"),
        (b"\xff\xfe", "utf-16-le"),
        (b"\xfe\xff", "utf-16-be"),
    ],
)
def test_python_preserves_comments_indentation_and_physical_lines(bom, encoding):
    source = "# coding: unknown_codec\r\n\r\ndef fit():\r\treturn 3  # 结果\n"
    result = extract([("fit.PY", bom + source.encode(encoding))])
    assert result["text"] == (
        "File fit.PY\nL1\t# coding: unknown_codec\n"
        "L3\tdef fit():\nL4\t\treturn 3  # 结果\n"
    )
    assert any("not executed or imported" in w for w in result["warnings"])


def test_python_uploads_are_inert_even_with_importable_names(monkeypatch):
    source = b"from checkit_server.ingest import probe\nprobe('ran')"
    packed = archive({"checkit_server/ingest.py": source, "data.csv": b"id\n5"})
    calls = []
    tables = []
    with monkeypatch.context() as patch:
        patch.setattr(ingest, "probe", calls.append, raising=False)
        patch.setattr("builtins.open", lambda *a, **kw: pytest.fail("file access"))
        patch.setattr(io, "open", lambda *a, **kw: pytest.fail("file access"))
        result = extract(
            [("sitecustomize.py", source), ("pack.zip", packed)], tables=tables
        )
    assert not calls
    assert result["sources"] == [
        "sitecustomize.py",
        "pack.zip/checkit_server/ingest.py",
        "pack.zip/data.csv",
    ]
    assert result["text"].count("L2\tprobe('ran')") == 2
    assert sum("read-only text" in w for w in result["warnings"]) == 2
    assert tables == [("pack.zip/data.csv", b"id\n5")]


@pytest.mark.parametrize(
    "name,data",
    [
        ("mod.pyc", b"pass"),
        ("mod.pyo", b"pass"),
        ("bytecode.py", b"\xa7\r\r\n" + bytes(12)),
        ("binary.py", b"ok\n\x00"),
        ("control.py", b"ok\n\x03"),
        ("invalid.py", b"# coding: latin-1\n# \xff"),
        ("partial.py", b"\xff\xfeX"),
        ("disguised.py", archive({"xl/vbaProject.bin": b"fake"})),
    ],
)
def test_python_rejects_invalid_material_direct_and_zipped(name, data):
    with pytest.raises(IngestError):
        extract([(name, data)])
    with pytest.raises(IngestError):
        extract([("bundle.zip", archive({"ok.txt": b"ok", f"src/{name}": data}))])


def test_python_uses_plain_text_size_and_shared_row_limits(monkeypatch):
    with pytest.raises(IngestError):
        extract([("large.py", b"#" * (4 * 1024 * 1024 + 1))])
    monkeypatch.setattr(ingest, "_MAX_ROWS", 2)
    packed = archive({"src/fit.py": b"# note\nx = 5"})
    result = extract([("memo.txt", b"start"), ("work.zip", packed)])
    assert result["text"].endswith("L1\t# note\n")
    assert any("Row limit" in w for w in result["warnings"])


def test_ordinary_zip_with_multiple_office_documents():
    packed = archive(
        {"docs/notes.docx": word(), "data.xlsx": workbook(), "plain.csv": b"n\n8"}
    )
    result = extract([("pack.zip", packed)], vision=True)
    assert result["sources"] == [
        "pack.zip/docs/notes.docx",
        "pack.zip/data.xlsx",
        "pack.zip/plain.csv",
    ]
    text = result["text"]
    assert "P1\tTrial alpha" in text
    assert "Table 1 R1 C2 P3\t42" in text
    assert "P4\t[Image 1]" in text
    assert "P7\t[Image 1 reused]" in text
    assert len(result["images"]) == 1
    assert "Sheet A R3\tA3=Signal strength\tD3=0" in text
    assert "A4=n/a\tB4=3 [cached]\tC4=[no cached value]" in text
    assert "Sheet 给定值 [hidden] R8 [hidden]\tAA8=TRUE" in text
    assert not any(
        token in text
        for token in (
            "WEBSERVICE",
            "file:",
            "https:",
            "deleted",
            "field code",
            "outside body",
        )
    )
    assert any("External links" in w for w in result["warnings"])
    assert any("not evaluated" in w for w in result["warnings"])


def test_pdf_page_coordinates_and_explicit_coverage():
    result = extract([("observation.pdf", pdf())], vision=True)
    assert "Page 2\tObservation" in result["text"]
    assert any("page(s) 1." in w for w in result["warnings"])
    assert any("No OCR" in w for w in result["warnings"])
    assert result["images"] == []


def test_image_output_is_bounded_reencoded_and_without_metadata():
    files = [
        ("sample.png", picture(size=(2000, 1000))),
        ("graph.JPEG", picture("JPEG")),
    ]
    result = extract(files, vision=True, max_images=1)
    assert len(result["images"]) == 1
    kind, encoded = result["images"][0].split(",")
    assert kind == "data:image/jpeg;base64"
    cleaned = base64.b64decode(encoded, validate=True)
    with Image.open(io.BytesIO(cleaned)) as img:
        assert img.size == (1600, 800)
        assert img.format == "JPEG"
    assert b"synthetic annotation" not in cleaned
    assert "File sample.png\nImage\t[Image 1]" in result["text"]
    assert any("graph.JPEG" in w and "Image limit" in w for w in result["warnings"])
    assert any("resized" in w for w in result["warnings"])
    assert len(extract(files, vision=True)["images"]) == 2


def test_vision_disabled_and_text_budget_apply_to_entire_batch():
    result = extract(
        [("p.png", picture()), ("memo.txt", b"abc" * 400), ("more.txt", b"extra")],
        max_chars=73,
    )
    assert not result["images"]
    assert len(result["text"]) <= 73
    assert result["text"].endswith("…[cut]\n")
    assert any("vision is disabled" in w for w in result["warnings"])
    assert any("more.txt" in w and "budget" in w for w in result["warnings"])


def test_numeric_row_is_not_silently_cut_to_a_different_number():
    result = extract([("x.csv", b"sample,value\none,123456789.03")], max_chars=39)
    assert result["text"] == "File x.csv\nL1\tsample\tvalue\n"
    assert any("budget" in warning for warning in result["warnings"])


def test_limits_shared_across_containers_and_rows(monkeypatch):
    monkeypatch.setattr(ingest, "_MAX_COLUMNS", 2)
    monkeypatch.setattr(ingest, "_MAX_ROWS", 2)
    result = extract(
        [("start.txt", b"first"), ("end.zip", archive({"data.csv": b"a,b,c\nx,y,z"}))]
    )
    assert (
        "L1\ta\tb\n" in result["text"]
        and "x" not in result["text"].split("data.csv")[1]
    )
    assert any("Column limit" in w for w in result["warnings"])
    assert any("Row limit" in w for w in result["warnings"])
    monkeypatch.setattr(ingest, "_MAX_EXPANDED", 10)
    with pytest.raises(IngestError):
        extract(
            [
                ("one.zip", archive({"data.csv": b"123456"})),
                ("two.zip", archive({"data.csv": b"123456"})),
            ]
        )


@pytest.mark.parametrize(
    "name",
    [
        "../outside.txt",
        "/root.txt",
        "x/../y.txt",
        "a\\b.txt",
        "c:/x.txt",
        "a//b.txt",
        "./x.txt",
        "a.txt:alt",
        "x\u202etxt.md",
        "note.exe",
    ],
)
def test_reject_bad_members(name):
    data = archive({name: b"example"})
    if "\\" in name:
        # Windows' zip writer normalizes backslashes before serializing.
        data = data.replace(name.replace("\\", "/").encode(), name.encode())
    with pytest.raises(IngestError):
        extract([("input.zip", data)])


def test_reject_special_entries_nested_packages_and_duplicates():
    link = zipfile.ZipInfo("path.txt")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    for parts in [
        {link: b"target.txt"},
        {"a.txt": b"x", "A.TXT": b"y"},
        {"nested.zip": archive({"x.txt": b"hi"})},
        {"fake.txt": workbook()},
    ]:
        with pytest.raises(IngestError):
            extract([("bundle.zip", archive(parts))])


@pytest.mark.parametrize(
    "files",
    [
        [],
        [("empty.txt", b"")],
        [("blank.md", b"\n")],
        [("../x.txt", b"ok")],
        [("same.txt", b"a"), ("same.txt", b"b")],
        [("bad.csv", b'x,"not closed')],
        [("unsupported.xlsm", workbook())],
        [("fake.xlsx", word())],
        [("empty.zip", archive({"folder/": b""})), ("ok.txt", b"text")],
        [("broken.pdf", b"%PDF-nothing")],
        [("protected.pdf", pdf(True))],
        [("picture.png", picture())],
        [("wrong.jpg", picture())],
        [("unsafe.docx", word(**{"word/vbaProject.bin": b"fake"}))],
        [
            (
                "unsafe.docx",
                word(
                    **{
                        "word/document.xml": '<!DOCTYPE d [<!ENTITY x "abc">]><d>&x;</d>'
                    }
                ),
            )
        ],
        [
            (
                "unsafe.xlsx",
                workbook(**{"xl/embeddings/sub.zip": archive({"x.txt": b"x"})}),
            )
        ],
        [
            (
                "unsafe.xlsx",
                workbook(
                    **{
                        "[Content_Types].xml": '<Types><Override ContentType="macroEnabled"/></Types>'
                    }
                ),
            )
        ],
    ],
)
def test_reject_invalid_batches(files):
    with pytest.raises(IngestError):
        extract(files)


def test_safety_caps_are_enforced(monkeypatch):
    monkeypatch.setattr(ingest, "_MAX_PAGES", 1)
    monkeypatch.setattr(ingest, "_MAX_IMAGE_PIXELS", 10)
    monkeypatch.setattr(ingest, "_MAX_MEMBERS", 1)
    for name, raw in [
        ("pages.pdf", pdf()),
        ("pixels.png", picture()),
        ("book.xlsx", workbook()),
    ]:
        with pytest.raises(IngestError):
            extract([(name, raw)], vision=True)


def test_missing_cell_references_and_sheet_cap(monkeypatch):
    row = '<row><c r="Z1"><v>7</v></c><c><v>8</v></c></row>'
    raw = workbook(
        **{
            "xl/worksheets/sheet1.xml": f"<worksheet><sheetData>{row}</sheetData></worksheet>"
        }
    )
    monkeypatch.setattr(ingest, "_MAX_SHEETS", 1)
    result = extract([("batch.xlsx", raw)])
    assert "Z1=7\tAA1=8" in result["text"]
    assert any("Sheet limit" in w for w in result["warnings"])


def test_expansion_ratio_and_xml_depth_rejected():
    deep = word(**{"word/document.xml": "<d>" * 90 + "</d>" * 90})
    packed = archive({"sample.txt": b"A" * (2 * 1024 * 1024)})
    for name, raw in [("deep.docx", deep), ("large.zip", packed)]:
        with pytest.raises(IngestError):
            extract([(name, raw), ("ok.txt", b"ok")])


@pytest.mark.parametrize(
    "options", [{"vision": "yes"}, {"max_chars": -1}, {"max_images": 99}]
)
def test_invalid_options(options):
    with pytest.raises(IngestError):
        extract([("file.md", b"alpha")], **options)


def test_no_pdf_external_decoder_and_configuration_restored(monkeypatch):
    import pypdf

    previous = pypdf.get_configuration()
    constructor = ingest.PdfReader
    seen = []

    def reader(*args, **kwargs):
        seen.append(pypdf.get_configuration().jbig2dec_binary)
        return constructor(*args, **kwargs)

    monkeypatch.setattr(ingest, "PdfReader", reader)
    extract([("page.pdf", pdf())])
    assert seen == [None]
    assert pypdf.get_configuration() is previous
