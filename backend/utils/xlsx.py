"""零依赖 XLSX 读写（基于 zipfile + xml.etree，仅用标准库）。

支持：
- 写入：多工作表、加粗表头、列宽、自适应
- 读取：.xlsx 首个工作表 → list[list[str]]（兼容 sharedStrings / inlineStr / 数值 / 日期序列号）
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime, timedelta
from xml.etree import ElementTree as ET

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
{sheet_overrides}
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
</Types>"""

_ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""

_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="2">
<font><sz val="11"/><name val="等线"/></font>
<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="等线"/></font>
</fonts>
<fills count="3">
<fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF2F6FEB"/><bgColor indexed="64"/></patternFill></fill>
</fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="2">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>
</cellXfs>
</styleSheet>"""


def _esc(s) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _col_name(idx: int) -> str:
    name = ""
    idx += 1
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        name = chr(65 + rem) + name
    return name


def _is_number(v) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return True
    if isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v.strip()):
        return True
    return False


def write_xlsx(
    sheets: list[tuple[str, list[list]]], col_widths: dict[str, list[int]] | None = None
) -> bytes:
    """sheets: [(sheet_name, rows)]，rows[0] 作为加粗表头。"""
    buf = io.BytesIO()
    overrides = "\n".join(
        f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
        f'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for i in range(len(sheets))
    )
    sheet_tags = "".join(
        f'<sheet name="{_esc(n[:31])}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
        for i, (n, _) in enumerate(sheets)
    )
    wb = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<workbook xmlns="{NS_MAIN}" xmlns:r="{NS_REL}"><sheets>{sheet_tags}</sheets></workbook>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{NS_PKG_REL}">'
        + "".join(
            f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            f'relationships/worksheet" Target="worksheets/sheet{i + 1}.xml"/>'
            for i in range(len(sheets))
        )
        + f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/'
        f'officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        "</Relationships>"
    )

    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml", _CONTENT_TYPES.format(sheet_overrides=overrides)
        )
        z.writestr("_rels/.rels", _ROOT_RELS)
        z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", rels)
        z.writestr("xl/styles.xml", _STYLES)
        for i, (name, rows) in enumerate(sheets):
            widths = (col_widths or {}).get(name)
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", _sheet_xml(rows, widths))
    return buf.getvalue()


def _sheet_xml(rows: list[list], widths: list[int] | None) -> str:
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        f'<worksheet xmlns="{NS_MAIN}">',
    ]
    if widths:
        parts.append("<cols>")
        for i, w in enumerate(widths):
            parts.append(
                f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
            )
        parts.append("</cols>")
    parts.append("<sheetData>")
    for r, row in enumerate(rows, start=1):
        cells = []
        for c, val in enumerate(row):
            if val is None or val == "":
                continue
            ref = f"{_col_name(c)}{r}"
            style = ' s="1"' if r == 1 else ""
            if _is_number(val) and r != 1:
                cells.append(f'<c r="{ref}"{style}><v>{val}</v></c>')
            else:
                cells.append(
                    f'<c r="{ref}"{style} t="inlineStr"><is><t xml:space="preserve">{_esc(val)}</t></is></c>'
                )
        parts.append(f'<row r="{r}">' + "".join(cells) + "</row>")
    parts.append("</sheetData></worksheet>")
    return "".join(parts)


# --------------------------------------------------------------- 读取


def _serial_to_date(v: float) -> str:
    try:
        base = datetime(1899, 12, 30)
        return (base + timedelta(days=float(v))).strftime("%Y-%m-%d")
    except Exception:
        return str(v)


def read_xlsx(content: bytes, sheet: int = 1) -> list[list[str]]:
    """读取 .xlsx 指定工作表为二维字符串数组（跳过完全空行）。"""
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        names = z.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root:
                shared.append("".join(t.text or "" for t in si.iter(f"{{{NS_MAIN}}}t")))
        target = f"xl/worksheets/sheet{sheet}.xml"
        if target not in names:
            sheets = sorted(n for n in names if n.startswith("xl/worksheets/sheet"))
            if not sheets:
                raise ValueError("工作簿中未找到任何工作表")
            target = sheets[0]
        root = ET.fromstring(z.read(target))

    rows: list[list[str]] = []
    for row in root.iter(f"{{{NS_MAIN}}}row"):
        cells: dict[int, str] = {}
        for c in row.iter(f"{{{NS_MAIN}}}c"):
            ref = c.get("r") or ""
            m = re.match(r"([A-Z]+)", ref)
            if not m:
                continue
            idx = 0
            for ch in m.group(1):
                idx = idx * 26 + (ord(ch) - 64)
            idx -= 1
            t = c.get("t")
            v_node = c.find(f"{{{NS_MAIN}}}v")
            if t == "inlineStr":
                is_node = c.find(f"{{{NS_MAIN}}}is")
                text = (
                    "".join(x.text or "" for x in is_node.iter(f"{{{NS_MAIN}}}t"))
                    if is_node is not None
                    else ""
                )
            elif t == "s":
                text = (
                    shared[int(v_node.text)]
                    if v_node is not None and v_node.text
                    else ""
                )
            elif t == "str":
                text = v_node.text if v_node is not None else ""
            else:
                raw = v_node.text if v_node is not None else ""
                if (
                    raw
                    and re.fullmatch(r"\d{5}(\.\d+)?", raw)
                    and c.get("s") in ("2", "3", "4")
                ):
                    text = _serial_to_date(float(raw))
                else:
                    text = raw or ""
            cells[idx] = (text or "").strip()
        if not cells:
            rows.append([])
            continue
        width = max(cells) + 1
        rows.append([cells.get(i, "") for i in range(width)])

    while rows and not any(x.strip() for x in rows[-1]):
        rows.pop()
    return rows


def read_table(content: bytes, filename: str) -> list[list[str]]:
    """按扩展名分发：.xlsx/.xlsm → xlsx，其余按文本 CSV/TSV 解析。"""
    lower = filename.lower()
    if lower.endswith((".xlsx", ".xlsm")):
        return read_xlsx(content)
    text = content.decode("utf-8-sig", "ignore")
    if not text.strip():
        return []
    # 分隔符嗅探
    first = text.splitlines()[0]
    delim = "\t" if first.count("\t") > first.count(",") else ","
    return _parse_csv(text, delim)


def _parse_csv(text: str, delim: str) -> list[list[str]]:
    import csv

    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [[(c or "").strip() for c in row] for row in reader]
    while rows and not any(rows[-1]):
        rows.pop()
    return rows
