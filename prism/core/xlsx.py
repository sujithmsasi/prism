"""Write a small Excel workbook with the standard library (D195): text, whole numbers and yes/no cells, a bold heading
row that stays in view, and column widths. And read the texts of the first sheet of one (D218). An .xlsx file is a zip of XML
files, so no package is needed."""

from __future__ import annotations

import io
import re
import zipfile
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from xml.etree import ElementTree
from xml.sax.saxutils import escape, quoteattr

MAX_CELL = 32767  # Excel's limit for one cell
_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")  # not allowed in XML
_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACK = "http://schemas.openxmlformats.org/package/2006"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml"

_STYLES = f"""{_HEAD}<styleSheet xmlns="{_MAIN}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>\
<font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill>\
<fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FFD9E7EC"/></patternFill>\
</fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2">\
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>\
<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>\
</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>"""


@dataclass(frozen=True)
class Sheet:
    name: str
    headings: Sequence[str]
    rows: Sequence[Sequence[Any]]
    widths: Sequence[int] = ()


def column_letter(n: int) -> str:
    """1 is A, 27 is AA."""
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def _cell(ref: str, value: Any, style: int) -> str:
    if value is None or value == "":
        return f'<c r="{ref}" s="{style}"/>'
    if isinstance(value, bool):
        return f'<c r="{ref}" s="{style}" t="b"><v>{int(value)}</v></c>'
    if isinstance(value, int):
        return f'<c r="{ref}" s="{style}"><v>{value}</v></c>'
    text = escape(_BAD.sub("", str(value))[:MAX_CELL])  # as text, so a value such as =1+1 is never run
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def _sheet(sheet: Sheet) -> str:
    rows = "".join(
        f'<row r="{r}">' + "".join(_cell(f"{column_letter(c)}{r}", v, int(r == 1)) for c, v in enumerate(row, 1)) + "</row>"
        for r, row in enumerate([sheet.headings, *sheet.rows], 1))
    cols = "".join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(sheet.widths, 1))
    last = f"{column_letter(len(sheet.headings))}{len(sheet.rows) + 1}"
    return (f'{_HEAD}<worksheet xmlns="{_MAIN}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
            f'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>{f"<cols>{cols}</cols>" if cols else ""}'
            f'<sheetData>{rows}</sheetData><autoFilter ref="A1:{last}"/></worksheet>')


def workbook(sheets: Sequence[Sheet]) -> bytes:
    n = range(1, len(sheets) + 1)
    files = {
        "[Content_Types].xml": f'{_HEAD}<Types xmlns="{_PACK}/content-types"><Default Extension="rels" '
                               f'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                               f'<Default Extension="xml" ContentType="application/xml"/>'
                               f'<Override PartName="/xl/workbook.xml" ContentType="{_TYPE}.sheet.main+xml"/>'
                               f'<Override PartName="/xl/styles.xml" ContentType="{_TYPE}.styles+xml"/>'
                               + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{_TYPE}.worksheet+xml"/>'
                                         for i in n) + "</Types>",
        "_rels/.rels": f'{_HEAD}<Relationships xmlns="{_PACK}/relationships"><Relationship Id="rId1" '
                       f'Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'{_HEAD}<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><sheets>'
                           + "".join(f'<sheet name={quoteattr(s.name[:31])} sheetId="{i}" r:id="rId{i}"/>'
                                     for i, s in enumerate(sheets, 1)) + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f'{_HEAD}<Relationships xmlns="{_PACK}/relationships">'
                                      + "".join(f'<Relationship Id="rId{i}" Type="{_REL}/worksheet" Target="worksheets/sheet{i}.xml"/>'
                                                for i in n)
                                      + f'<Relationship Id="rId{len(sheets) + 1}" Type="{_REL}/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": _STYLES,
        **{f"xl/worksheets/sheet{i}.xml": _sheet(s) for i, s in enumerate(sheets, 1)},
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text)
    return out.getvalue()


# Read a file --------------------------------------------------------------------------------------------------------

LARGEST = 20 * 1024 * 1024  # of one part, unpacked


class SheetError(ValueError):
    """A file that cannot be read. The message is safe to show."""


def read_first_sheet(data: bytes) -> list[tuple[int, list[str]]]:
    """The first tab: the number of each row that is not blank, and its texts. A cell with a formula gives its last value."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            book, links = _part(z, "xl/workbook.xml"), _part(z, "xl/_rels/workbook.xml.rels")
            first = book.find(f".//{{{_MAIN}}}sheet")
            if first is None:  # also the form "Strict Open XML", which has other names
                raise SheetError("PRISM finds no sheet in this file. Save it in Excel as an Excel workbook (.xlsx)")
            at = next(r.get("Target", "") for r in links if r.get("Id") == first.get(f"{{{_REL}}}id"))
            shared = []
            if "xl/sharedStrings.xml" in z.namelist():
                shared = [_texts(si) for si in _part(z, "xl/sharedStrings.xml")]
            return _cells(_part(z, at.lstrip("/") if at.startswith("/") else f"xl/{at}"), shared)
    except SheetError:
        raise
    except (zipfile.BadZipFile, zlib.error, ElementTree.ParseError, LookupError, StopIteration, NotImplementedError, RuntimeError,
            ValueError, ArithmeticError, EOFError) as exc:  # what a damaged file gives
        raise SheetError("PRISM cannot read this file. Save it in Excel as an Excel workbook (.xlsx), without a password") from exc


def _part(z: zipfile.ZipFile, name: str) -> ElementTree.Element:
    if z.getinfo(name).file_size > LARGEST:
        raise SheetError("This Excel file is too large. Keep only the codes in it")
    with z.open(name) as f:
        text = f.read(LARGEST + 1).decode("utf-8-sig")  # as Excel writes it
    if "<!DOCTYPE" in text or "<!ENTITY" in text:  # Excel writes none, and one could make the text grow without end
        raise SheetError("PRISM does not read this file, because Excel did not write it")
    return ElementTree.fromstring(text.encode())


def _texts(cell: ElementTree.Element) -> str:
    """The text of a cell without its reading help (`rPh`)."""
    return "".join(t.text or "" for part in cell for t in ([part] if part.tag == f"{{{_MAIN}}}t" else
                                                           part.findall(f"{{{_MAIN}}}t") if part.tag == f"{{{_MAIN}}}r" else []))


def _cells(sheet: ElementTree.Element, shared: list[str]) -> list[tuple[int, list[str]]]:
    out, at = [], 0
    for row in sheet.iter(f"{{{_MAIN}}}row"):
        at, found = int(row.get("r") or at + 1), {}
        for n, c in enumerate(row.findall(f"{{{_MAIN}}}c")):
            letters = re.match(r"[A-Z]*", c.get("r", ""))[0]
            place = _place(letters) if letters else n
            value, kind, inside = c.findtext(f"{{{_MAIN}}}v") or "", c.get("t"), c.find(f"{{{_MAIN}}}is")
            if kind == "s" and value:
                value = shared[int(value)]
            elif kind == "inlineStr" and inside is not None:
                value = _texts(inside)
            elif kind == "e":
                raise SheetError(f"The cell {c.get('r')} has the error {value}. Correct it in Excel")
            elif kind in (None, "n") and value:
                value = _number(value)
            if value.strip():
                found[place] = value.strip()
        if found:
            out.append((at, [found.get(i, "") for i in range(max(found) + 1)]))
    return out


def _place(letters: str) -> int:
    n = 0
    for c in letters:
        n = n * 26 + ord(c) - 64
    if n > 16384:  # Excel has no column after XFD
        raise SheetError("PRISM does not read this file, because Excel did not write it")
    return n - 1


def _number(text: str) -> str:
    """Excel can write 100 as 1E2."""
    try:
        n = Decimal(text)
        return str(int(n)) if n == n.to_integral_value() and abs(n) < 10**18 else text
    except (ArithmeticError, ValueError):
        return text
