"""
Leitor e Gerador completo de planilhas Excel (.xlsx) e Word (.docx)
usando APENAS a biblioteca padrão do Python (zipfile + xml).
100% compatível com Microsoft Excel, LibreOffice Calc, Google Sheets e WPS Office.
"""
import os
import re
import zipfile
from decimal import Decimal
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape
from typing import Any, Dict, List, Optional, Tuple
from core.erros import Aviso
from core.aderencia import item_para_revisao
from core.valores import centavos, numero

# Remove caracteres de controle ilegais em XML 1.0 (que fazem o Excel abrir corrompido/vazio)
_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x84\x86-\x9F]")


def _clean_xml_str(val: Any) -> str:
    if val is None:
        return ""
    return _ILLEGAL_XML_RE.sub("", str(val))


def col_letter(idx: int) -> str:
    res = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        res = chr(65 + rem) + res
    return res


def _col_to_index(letters: str) -> int:
    idx = 0
    for ch in letters.upper():
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - 64)
    return idx


def _parse_money(value: Any) -> float:
    try:
        return numero(value)
    except ValueError:
        return 0.0


def _parse_int(value: Any, default: int = 0) -> int:
    try:
        if isinstance(value, (int, float)):
            return int(round(value))
        match = re.fullmatch(r"\s*(\d+(?:[.,]0+)?)\s*(?:meses|mês)?\s*", str(value), re.I)
        return int(numero(match.group(1))) if match else default
    except Exception:
        return default


def read_xlsx_to_text(xlsx_path: str, max_rows_per_sheet: Optional[int] = None) -> str:
    if not os.path.exists(xlsx_path):
        return ""

    ns_main = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    ns_rel = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"

    chunks: List[str] = []
    try:
        with zipfile.ZipFile(xlsx_path, "r") as zf:
            names = set(zf.namelist())

            shared: List[str] = []
            if "xl/sharedStrings.xml" in names:
                root_ss = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in root_ss.findall(f"{ns_main}si"):
                    texts = [t.text or "" for t in si.iter(f"{ns_main}t")]
                    shared.append("".join(texts))

            rels_map: Dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in names:
                root_rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
                for rel in root_rels:
                    rid = rel.attrib.get("Id", "")
                    tgt = rel.attrib.get("Target", "")
                    if rid and tgt:
                        tgt = tgt.lstrip("/")
                        if not tgt.startswith("xl/"):
                            tgt = "xl/" + tgt.lstrip("/")
                        rels_map[rid] = tgt

            sheets: List[Tuple[str, str]] = []
            if "xl/workbook.xml" in names:
                root_wb = ET.fromstring(zf.read("xl/workbook.xml"))
                for sh in root_wb.iter(f"{ns_main}sheet"):
                    sh_name = sh.attrib.get("name", "Planilha")
                    rid = sh.attrib.get(f"{ns_rel}id", "")
                    target = rels_map.get(rid, "")
                    if target in names:
                        sheets.append((sh_name, target))

            if not sheets:
                for nm in sorted(names):
                    if nm.startswith("xl/worksheets/sheet") and nm.endswith(".xml"):
                        sheets.append((os.path.basename(nm), nm))

            for sh_name, sh_path in sheets:
                root_sh = ET.fromstring(zf.read(sh_path))
                lines: List[str] = []
                for row_el in root_sh.iter(f"{ns_main}row"):
                    row_vals: Dict[int, str] = {}
                    max_c = 0
                    for c_el in row_el.findall(f"{ns_main}c"):
                        ref = c_el.attrib.get("r", "")
                        m = re.match(r"([A-Za-z]+)", ref)
                        c_idx = _col_to_index(m.group(1)) if m else (max_c + 1)
                        max_c = max(max_c, c_idx)

                        c_type = c_el.attrib.get("t", "")
                        val = ""
                        if c_type == "s":
                            v_el = c_el.find(f"{ns_main}v")
                            if v_el is not None and v_el.text and v_el.text.isdigit():
                                s_idx = int(v_el.text)
                                if 0 <= s_idx < len(shared):
                                    val = shared[s_idx]
                        elif c_type == "inlineStr":
                            val = "".join(t.text or "" for t in c_el.iter(f"{ns_main}t"))
                        else:
                            v_el = c_el.find(f"{ns_main}v")
                            if v_el is not None and v_el.text is not None:
                                val = v_el.text
                            else:
                                formula = c_el.findtext(f"{ns_main}f")
                                if formula:
                                    val = "=" + formula

                        val = val.replace("\r", " ").replace("\n", " ").strip()
                        if val:
                            row_vals[c_idx] = val

                    if row_vals:
                        ordered = [row_vals.get(i, "") for i in range(1, max_c + 1)]
                        lines.append(" | ".join(ordered))
                        if max_rows_per_sheet is not None and len(lines) >= max_rows_per_sheet:
                            break

                if lines:
                    chunks.append(f"=== ABA: {sh_name} ===\n" + "\n".join(lines))
    except Exception as exc:
        raise Aviso(f"Planilha inválida: {os.path.basename(xlsx_path)}. Salve novamente em .xlsx.") from exc

    return "\n\n".join(chunks)


def read_docx_to_text(docx_path: str) -> str:
    if not os.path.exists(docx_path):
        return ""
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    parts: List[str] = []
    try:
        with zipfile.ZipFile(docx_path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return ""
            root = ET.fromstring(zf.read("word/document.xml"))
            for p in root.iter(f"{ns}p"):
                txt = "".join(t.text or "" for t in p.iter(f"{ns}t")).strip()
                if txt:
                    parts.append(txt)
    except Exception as exc:
        raise Aviso(f"Documento inválido: {os.path.basename(docx_path)}. Salve novamente em .docx.") from exc
    return f"=== ARQUIVO WORD: {os.path.basename(docx_path)} ===\n" + "\n".join(parts) if parts else ""


class _SharedStrings:
    def __init__(self) -> None:
        self.items: List[str] = []
        self.index: Dict[str, int] = {}

    def add(self, text: str) -> int:
        clean = _clean_xml_str(text)
        if clean in self.index:
            return self.index[clean]
        idx = len(self.items)
        self.items.append(clean)
        self.index[clean] = idx
        return idx

    def to_xml(self) -> str:
        n = len(self.items)
        parts = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{n}" uniqueCount="{n}">',
        ]
        for s in self.items:
            parts.append(f'<si><t xml:space="preserve">{xml_escape(s)}</t></si>')
        parts.append("</sst>")
        return "".join(parts)


def _build_styles_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <numFmts count="3">
    <numFmt numFmtId="164" formatCode="&quot;R$ &quot;#,##0.00"/>
    <numFmt numFmtId="165" formatCode="#,##0.##"/>
    <numFmt numFmtId="166" formatCode="0.0%"/>
  </numFmts>
  <fonts count="10">
    <font><sz val="10"/><color rgb="FF1E293B"/><name val="Calibri"/></font>
    <font><b/><sz val="14"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>
    <font><i/><sz val="10"/><color rgb="FFE2E8F0"/><name val="Calibri"/></font>
    <font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>
    <font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>
    <font><b/><sz val="10"/><color rgb="FF1E293B"/><name val="Calibri"/></font>
    <font><sz val="10"/><color rgb="FF0B5394"/><name val="Calibri"/></font>
    <font><b/><sz val="11"/><color rgb="FF137333"/><name val="Calibri"/></font>
    <font><i/><sz val="9"/><color rgb="FF475569"/><name val="Calibri"/></font>
    <font><b/><sz val="10"/><color rgb="FF92400E"/><name val="Calibri"/></font>
  </fonts>
  <fills count="11">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF1B365D"/><bgColor indexed="64"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF2C5282"/><bgColor indexed="64"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF334E68"/><bgColor indexed="64"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFFFFFFF"/><bgColor indexed="64"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFF8FAFC"/><bgColor indexed="64"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFEBF5FF"/><bgColor indexed="64"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFEDF2F7"/><bgColor indexed="64"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFE6F4EA"/><bgColor indexed="64"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFFEF3C7"/><bgColor indexed="64"/></patternFill></fill>
  </fills>
  <borders count="4">
    <border><left/><right/><top/><bottom/><diagonal/></border>
    <border>
      <left style="thin"><color rgb="FFCBD5E1"/></left>
      <right style="thin"><color rgb="FFCBD5E1"/></right>
      <top style="thin"><color rgb="FFCBD5E1"/></top>
      <bottom style="thin"><color rgb="FFCBD5E1"/></bottom>
    </border>
    <border>
      <left style="thin"><color rgb="FFCBD5E1"/></left>
      <right style="thin"><color rgb="FFCBD5E1"/></right>
      <top style="thin"><color rgb="FF1B365D"/></top>
      <bottom style="thin"><color rgb="FF1B365D"/></bottom>
    </border>
    <border>
      <left style="thin"><color rgb="FFCBD5E1"/></left>
      <right style="thin"><color rgb="FFCBD5E1"/></right>
      <top style="medium"><color rgb="FF1B365D"/></top>
      <bottom style="double"><color rgb="FF1B365D"/></bottom>
    </border>
  </borders>
  <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
  <cellXfs count="34">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
    <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="left" vertical="center" indent="1"/></xf>
    <xf numFmtId="0" fontId="2" fillId="3" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="left" vertical="center" indent="1"/></xf>
    <xf numFmtId="0" fontId="3" fillId="4" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="left" vertical="center" indent="1"/></xf>
    <xf numFmtId="0" fontId="4" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="0" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="0" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="0" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="0" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="6" fillId="7" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="165" fontId="6" fillId="7" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="164" fontId="6" fillId="7" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="166" fontId="6" fillId="7" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="165" fontId="0" fillId="5" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="165" fontId="0" fillId="6" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="164" fontId="5" fillId="5" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="164" fontId="5" fillId="6" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="0" fontId="5" fillId="8" borderId="2" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="165" fontId="5" fillId="8" borderId="2" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="164" fontId="5" fillId="8" borderId="2" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="0" fontId="7" fillId="9" borderId="3" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="165" fontId="7" fillId="9" borderId="3" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="164" fontId="7" fillId="9" borderId="3" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="0" fontId="8" fillId="9" borderId="3" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="0" fontId="5" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" indent="1"/></xf>
    <xf numFmtId="0" fontId="5" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" indent="1"/></xf>
    <xf numFmtId="0" fontId="8" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" indent="1"/></xf>
    <xf numFmtId="0" fontId="8" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" indent="1"/></xf>
    <xf numFmtId="166" fontId="5" fillId="5" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="166" fontId="5" fillId="6" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="0" fontId="7" fillId="9" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" indent="1"/></xf>
    <xf numFmtId="0" fontId="7" fillId="9" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="9" fillId="10" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="5" fillId="8" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
  </cellXfs>
  <cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


class _SheetBuilder:
    def __init__(self, title: str, col_widths: List[float], freeze_row: int = 0, selected: bool = False):
        safe_title = re.sub(r"[\[\]:*?/\\]", "-", _clean_xml_str(title)).strip()[:31] or "Planilha"
        self.title = safe_title
        self.col_widths = col_widths
        self.freeze_row = freeze_row
        self.selected = selected
        self.rows: Dict[int, Dict[int, Tuple[str, Any, int, Optional[float]]]] = {}
        self.row_heights: Dict[int, float] = {}
        self.merges: List[str] = []

    def set_height(self, row: int, h: float) -> None:
        self.row_heights[row] = h

    def merge(self, r1: int, c1: int, r2: int, c2: int, style: int = 0) -> None:
        self.merges.append(f"{col_letter(c1)}{r1}:{col_letter(c2)}{r2}")
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                if r == r1 and c == c1:
                    continue
                if c not in self.rows.get(r, {}):
                    self.set_blank(r, c, style)

    def set_str(self, row: int, col: int, val: Any, style: int = 5) -> None:
        self.rows.setdefault(row, {})[col] = ("s", _clean_xml_str(val), style, None)

    def set_num(self, row: int, col: int, val: Optional[float], style: int = 11) -> None:
        if val is None:
            self.set_blank(row, col, style)
        else:
            self.rows.setdefault(row, {})[col] = ("n", float(val), style, None)

    def set_formula(self, row: int, col: int, formula: str, style: int = 15, cached: Optional[float] = None) -> None:
        f = formula[1:] if formula.startswith("=") else formula
        self.rows.setdefault(row, {})[col] = ("f", _clean_xml_str(f), style, cached)

    def set_blank(self, row: int, col: int, style: int = 5) -> None:
        self.rows.setdefault(row, {})[col] = ("b", "", style, None)

    def to_xml(self, sst: _SharedStrings) -> str:
        max_r = max(self.rows.keys()) if self.rows else 1
        max_c = max((max(cols.keys()) for cols in self.rows.values() if cols), default=1)
        dim_ref = f"A1:{col_letter(max_c)}{max_r}"
        tab_sel = ' tabSelected="1"' if self.selected else ""

        out: List[str] = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
            '<sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>',
            f'<dimension ref="{dim_ref}"/>',
        ]
        if self.freeze_row > 0:
            tl = f"A{self.freeze_row + 1}"
            out.append(
                f'<sheetViews><sheetView{tab_sel} workbookViewId="0">'
                f'<pane ySplit="{self.freeze_row}" topLeftCell="{tl}" activePane="bottomLeft" state="frozen"/>'
                f'<selection pane="bottomLeft" activeCell="{tl}" sqref="{tl}"/>'
                f'</sheetView></sheetViews>'
            )
        else:
            out.append(f'<sheetViews><sheetView{tab_sel} workbookViewId="0"/></sheetViews>')

        out.append('<sheetFormatPr defaultRowHeight="20"/>')
        out.append('<cols>')
        for i, w in enumerate(self.col_widths, start=1):
            out.append(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>')
        out.append('</cols>')

        out.append('<sheetData>')
        for r in sorted(self.rows.keys()):
            ht = self.row_heights.get(r)
            ht_attr = f' ht="{ht}" customHeight="1"' if ht else ""
            out.append(f'<row r="{r}"{ht_attr}>')
            for c in sorted(self.rows[r].keys()):
                kind, val, style, cached = self.rows[r][c]
                ref = f"{col_letter(c)}{r}"
                if kind == "s":
                    s_idx = sst.add(str(val))
                    out.append(f'<c r="{ref}" t="s" s="{style}"><v>{s_idx}</v></c>')
                elif kind == "n":
                    out.append(f'<c r="{ref}" s="{style}"><v>{val}</v></c>')
                elif kind == "f":
                    esc_f = xml_escape(str(val))
                    v_tag = f"<v>{cached}</v>" if cached is not None else ""
                    out.append(f'<c r="{ref}" s="{style}"><f>{esc_f}</f>{v_tag}</c>')
                else:
                    out.append(f'<c r="{ref}" s="{style}"/>')
            out.append('</row>')
        out.append('</sheetData>')

        if self.merges:
            out.append(f'<mergeCells count="{len(self.merges)}">')
            for m in self.merges:
                out.append(f'<mergeCell ref="{m}"/>')
            out.append('</mergeCells>')

        out.append('<pageMargins left="0.5" right="0.5" top="0.5" bottom="0.5" header="0.3" footer="0.3"/>')
        out.append('<pageSetup paperSize="9" orientation="landscape" fitToWidth="1" fitToHeight="0"/>')
        out.append('</worksheet>')
        return "".join(out)


def generate_pricing_workbook(
    output_path: str,
    pregao_meta: Dict[str, Any],
    items: List[Dict[str, Any]],
    lotes: Optional[List[Dict[str, Any]]] = None,
    auditoria: Optional[List[Dict[str, Any]]] = None,
    margin_pct: float = 0.0,
) -> str:
    sheets: List[_SheetBuilder] = []
    items = [item_para_revisao(it) for it in items]

    ws1 = _SheetBuilder("Planilha de Preços", [10, 12, 50, 18, 29, 13, 20, 20, 29, 34], freeze_row=8, selected=True)
    ws1.set_height(1, 30)
    ws1.set_str(1, 1, "PLANILHA DE CUSTOS E ORÇAMENTO — LICITAÇÕES", 1)
    ws1.merge(1, 1, 1, 10, 1)

    ws1.set_height(2, 20)
    ws1.set_str(2, 1, "Preencha ou ajuste as células em AZUL CLARO (Marca, Modelo, Quantidade Indireta e Preço Unitário). Todos os totais calculam automaticamente.", 2)
    ws1.merge(2, 1, 2, 9, 2)

    vig_meses = _parse_int(pregao_meta.get("vigencia_meses"), 12) or 12
    val_edital = _parse_money(pregao_meta.get("valor_estimado"))
    marg_dec = numero(margin_pct or 0) / 100

    meta_rows = [
        ("Pregão / Processo:", pregao_meta.get("numero_pregao") or pregao_meta.get("titulo", ""), "Vigência (meses):", vig_meses, 10),
        ("Órgão:", pregao_meta.get("orgao", ""), "Valor Estimado Edital (R$):", val_edital, 11),
        ("Objeto:", str(pregao_meta.get("objeto", ""))[:180], "Margem / BDI Adicional (%):", marg_dec, 12),
    ]
    for idx, (l1, v1, l2, v2, st_v2) in enumerate(meta_rows, start=4):
        ws1.set_height(idx, 22)
        ws1.set_str(idx, 1, l1, 33)
        ws1.set_str(idx, 2, v1, 5)
        ws1.merge(idx, 2, idx, 6, 5)
        ws1.set_str(idx, 7, l2, 33)
        ws1.merge(idx, 7, idx, 8, 33)
        ws1.set_num(idx, 9, v2, st_v2)

    headers = ["Item", "Tipo", "Equipamento / Descrição", "Marca proposta", "Modelo proposto", "Quantidade", "Preço Unitário (R$)", "Preço Total (R$)", "Status / Aderência", "Referência citada no edital"]
    ws1.set_height(8, 28)
    for c_i, h in enumerate(headers, start=1):
        ws1.set_str(8, c_i, h, 4)

    diretos = [x for x in items if str(x.get("tipo", "Direto")).lower().startswith("dir")]
    indiretos = [x for x in items if not str(x.get("tipo", "Direto")).lower().startswith("dir")]

    cur = 9

    def write_sec(title_txt: str, rows_data: List[Dict[str, Any]], editable_qty: bool, prefix: str) -> Tuple[int, int, float]:
        nonlocal cur
        ws1.set_height(cur, 22)
        ws1.set_str(cur, 1, title_txt, 3)
        ws1.merge(cur, 1, cur, 10, 3)
        cur += 1

        start_r = cur
        if not rows_data:
            rows_data = [{"codigo": f"{prefix}-01", "tipo": "Direto" if prefix == "D" else "Indireto", "equipamento": "(Nenhum item mapeado)", "marca": "", "modelo": "", "quantidade": 0, "preco_unitario": None, "status_aderencia": "Pendente Cotação"}]

        sum_qty = 0
        sum_val = 0.0
        for i, it in enumerate(rows_data):
            z = (i % 2 == 1)
            code = it.get("codigo") or f"{prefix}-{i+1:02d}"
            tipo = it.get("tipo") or ("Direto" if prefix == "D" else "Indireto")
            equip = it.get("equipamento") or it.get("nome") or ""
            marca = it.get("marca") or ""
            modelo = it.get("modelo") or ""
            qtd = _parse_money(it.get("quantidade", 1)) if it.get("quantidade", 1) not in (None, "") else None
            p_raw = it.get("preco_unitario")
            p_val = _parse_money(p_raw) if p_raw not in (None, "") else None
            st_txt = it.get("status_aderencia") or it.get("status") or "Pendente Cotação"

            row_tot = centavos(Decimal(str(qtd or 0)) * Decimal(str(p_val or 0)))
            sum_qty += qtd or 0
            sum_val += row_tot

            ws1.set_str(cur, 1, code, 8 if z else 6)
            ws1.set_str(cur, 2, tipo, 8 if z else 6)
            ws1.set_str(cur, 3, equip, 7 if z else 5)
            ws1.set_str(cur, 4, marca, 9)
            ws1.set_str(cur, 5, modelo, 9)
            ws1.set_num(cur, 6, qtd, 10 if editable_qty else (14 if z else 13))
            ws1.set_num(cur, 7, p_val, 11)
            ws1.set_formula(cur, 8, f"=IF(ISNUMBER(G{cur}),ROUND(F{cur}*G{cur},2),0)", 16 if z else 15, cached=row_tot)

            st_low = st_txt.lower()
            st_style = 31 if ("100%" in st_low or "aprov" in st_low) else (32 if "revis" in st_low else (8 if z else 6))
            if it.get("indicacao"):
                st_txt += "\n" + it["indicacao"]
                ws1.set_height(cur, 66)
                st_style = 32
            ws1.set_str(cur, 9, st_txt, st_style)
            referencias = [" ".join(filter(None, (r["marca"], r["modelo"]))) for r in it.get("referencias_edital", [])]
            ws1.set_str(cur, 10, "\n".join(referencias) or "Sem referência identificada", 7 if z else 5)
            cur += 1

        end_r = cur - 1
        sub_r = cur
        ws1.set_height(sub_r, 23)
        lbl_sub = "SUBTOTAL — EQUIPAMENTOS DIRETOS" if prefix == "D" else "SUBTOTAL — ITENS INDIRETOS E COMPLEMENTARES"
        ws1.set_str(sub_r, 1, lbl_sub, 17)
        ws1.merge(sub_r, 1, sub_r, 5, 17)
        ws1.set_formula(sub_r, 6, f"=SUM(F{start_r}:F{end_r})", 18, cached=float(sum_qty))
        ws1.set_blank(sub_r, 7, 17)
        ws1.set_formula(sub_r, 8, f"=SUM(H{start_r}:H{end_r})", 19, cached=round(sum_val, 2))
        ws1.set_blank(sub_r, 9, 17)
        cur += 1
        return sub_r, sum_qty, round(sum_val, 2)

    sub1, q1, v1 = write_sec("1. EQUIPAMENTOS DIRETOS (LISTADOS NA PLANILHA DO EDITAL)", diretos, False, "D")
    sub2, q2, v2 = write_sec("2. ITENS INDIRETOS E COMPLEMENTARES (FUNCIONAMENTO 100% DO KIT)", indiretos, True, "I")

    tot_qty = q1 + q2
    tot_val = round(v1 + v2, 2)
    tot_marg = centavos(Decimal(str(tot_val)) * (1 + Decimal(str(marg_dec))))
    med_mensal = centavos(Decimal(str(tot_marg)) / vig_meses) if vig_meses > 0 else 0.0
    pct_teto = tot_marg / val_edital if val_edital > 0 else 0.0

    tot_r = cur
    ws1.set_height(tot_r, 28)
    ws1.set_str(tot_r, 1, "TOTAL GERAL DO PROJETO (DIRETOS + INDIRETOS)", 20)
    ws1.merge(tot_r, 1, tot_r, 5, 20)
    ws1.set_formula(tot_r, 6, f"=F{sub1}+F{sub2}", 21, cached=float(tot_qty))
    ws1.set_blank(tot_r, 7, 20)
    ws1.set_formula(tot_r, 8, f"=H{sub1}+H{sub2}", 22, cached=tot_val)
    ws1.set_str(tot_r, 9, "Custo Base do Kit", 23)

    kpi_hdr = tot_r + 2
    ws1.set_height(kpi_hdr, 24)
    ws1.set_str(kpi_hdr, 1, "RESUMO EXECUTIVO & INDICADORES PARA APROVAÇÃO", 1)
    ws1.merge(kpi_hdr, 1, kpi_hdr, 9, 1)

    kpis = [
        ("Total Equipamentos Diretos (R$)", f"=H{sub1}", v1, "curr", False, "Equipamentos solicitados diretamente no edital"),
        ("Total Itens Indiretos / Complementares (R$)", f"=H{sub2}", v2, "curr", False, "Acessórios, infraestrutura, licenças e instalação"),
        ("Custo Base Total do Projeto (R$)", f"=H{tot_r}", tot_val, "curr", False, "Soma Diretos + Indiretos"),
        ("Total Estimado com Margem / BDI (célula I6)", f"=ROUND(H{tot_r}*(1+I6),2)", tot_marg, "curr", True, "Custo Base aplicado do percentual de margem/BDI"),
        ("Média Mensal Diluída na Vigência (÷ célula I4)", f"=IF(I4>0,ROUND(F{kpi_hdr+4}/I4,2),0)", med_mensal, "curr", False, "Útil para contratos de locação/comodato/serviço continuado"),
        ("Percentual sobre o Teto do Edital (÷ célula I5)", f"=IF(I5>0,F{kpi_hdr+4}/I5,0)", pct_teto, "pct", False, "Comparativo com o valor estimado oficial"),
    ]
    for idx, (lbl, form, cached_v, fmt_t, hi, obs) in enumerate(kpis, start=kpi_hdr + 1):
        ws1.set_height(idx, 21)
        z = (idx % 2 == 0)
        st_lbl = 30 if hi else (25 if z else 24)
        st_val = 22 if hi else ((29 if z else 28) if fmt_t == "pct" else (16 if z else 15))
        st_obs = 23 if hi else (27 if z else 26)
        ws1.set_str(idx, 1, lbl, st_lbl)
        ws1.merge(idx, 1, idx, 5, st_lbl)
        ws1.set_formula(idx, 6, form, st_val, cached=cached_v)
        ws1.merge(idx, 6, idx, 7, st_val)
        ws1.set_str(idx, 8, obs, st_obs)
        ws1.merge(idx, 8, idx, 9, st_obs)

    sheets.append(ws1)

    ws2 = _SheetBuilder("Matriz de Aderência", [12, 32, 26, 46, 34, 19, 45, 44, 42], freeze_row=3)
    ws2.set_height(1, 28)
    ws2.set_str(1, 1, "MATRIZ DE ADERÊNCIA TÉCNICA E DATASHEETS OFICIAIS", 1)
    ws2.merge(1, 1, 1, 9, 1)

    ws2.set_height(3, 26)
    for c_i, h in enumerate(["Item", "Equipamento", "Modelo proposto", "Requisito", "Valor do modelo", "Resultado", "Evidência", "Fonte técnica", "Parecer e pendências do item"], start=1):
        ws2.set_str(3, c_i, h, 4)

    refs = _SheetBuilder("Referências do edital", [12, 32, 22, 26, 35, 46, 24, 35, 46, 24, 35, 46, 24, 38, 46], freeze_row=3)
    refs.set_str(1, 1, "REFERÊNCIAS DO EDITAL E CONDIÇÕES DE FORNECIMENTO", 1)
    refs.set_height(1, 28)
    refs.merge(1, 1, 1, 15, 1)
    refs.set_height(3, 36)
    titulos = ["Item", "Equipamento", "Marca citada", "Modelo citado", "Local da referência", "Trecho da referência",
               "Edital declara que a referência atende?", "Local da declaração", "Trecho da declaração",
               "Edital aceita fora de linha?", "Local da regra", "Trecho e condições",
               "Situação do modelo proposto", "Fonte do fabricante", "Evidência de fabricação"]
    for col, titulo in enumerate(titulos, 1):
        refs.set_str(3, col, titulo, 4)

    linha_matriz = linha_ref = 4
    for i, it in enumerate(items, 1):
        codigo = it.get("codigo") or f"IT-{i:02d}"
        equip = it.get("equipamento", "")
        mm = " ".join(filter(None, (it.get("marca"), it.get("modelo")))) or "A definir"
        notas = [it.get("indicacao"), it.get("origem_escolha"), it.get("observacao_tecnica")] + (it.get("pontos_revisao") or [])
        matriz = it["matriz_requisitos"] or [{"requisito": "Sem comparação técnica registrada", "status": "Inconclusivo"}]
        for n, row in enumerate(matriz):
            valores = [codigo, equip, mm, row["requisito"], row.get("valor_produto"), row["status"],
                       row.get("evidencia"), row.get("fonte") or it.get("datasheet_url"), "\n".join(filter(None, notas)) if not n else ""]
            for col, valor in enumerate(valores, 1):
                estilo = 7 if i % 2 == 0 else 5
                if col == 6:
                    estilo = 31 if valor in ("Atende", "Superior") else 32
                ws2.set_str(linha_matriz, col, valor or "", estilo)
            linha_matriz += 1
        regra = it["fora_de_linha"]
        for ref in it["referencias_edital"] or [{}]:
            confirmacao = ref.get("confirmacao") or {}
            valores = [codigo, equip, ref.get("marca"), ref.get("modelo"), ref.get("fonte"), ref.get("trecho"),
                       confirmacao.get("resposta", "Sem referência identificada"), confirmacao.get("fonte"), confirmacao.get("trecho"),
                       regra["resposta"], regra["fonte"], regra["trecho"], it.get("situacao_linha") or "Não verificada",
                       it.get("fonte_linha"), it.get("evidencia_linha")]
            for col, valor in enumerate(valores, 1):
                refs.set_str(linha_ref, col, valor or "", 7 if i % 2 == 0 else 5)
            linha_ref += 1
    sheets.extend([ws2, refs])

    if any(it.get("opcoes_modelos") for it in items):
        opcoes = _SheetBuilder("Opções de modelo", [12, 40, 18, 23, 36, 54, 58], freeze_row=3)
        opcoes.set_str(1, 1, "OPÇÕES DE MARCA E MODELO PARA COTAÇÃO", 1)
        opcoes.set_height(1, 28)
        opcoes.merge(1, 1, 1, 7, 1)
        for col, titulo in enumerate(["Item", "Equipamento", "Seleção", "Marca", "Modelo",
                                      "Observações para revisão", "Ficha do fabricante"], 1):
            opcoes.set_str(3, col, titulo, 4)
        pos = 4
        for it in items:
            escolhida = (it.get("marca"), it.get("modelo"))
            alternativas = [o for o in it.get("opcoes_modelos", [])
                            if (o["marca"], o["modelo"]) != escolhida]
            for opcao in ([it] if all(escolhida) else []) + alternativas:
                valores = [it.get("codigo"), it.get("equipamento"),
                           "Escolhido" if opcao is it else "Alternativa", opcao["marca"], opcao["modelo"],
                           opcao.get("observacao_tecnica") or opcao.get("nota"), opcao.get("datasheet_url")]
                for col, valor in enumerate(valores, 1):
                    opcoes.set_str(pos, col, valor or "", 7 if opcao is it else 5)
                pos += 1
        sheets.append(opcoes)

    if lotes:
        ws3 = _SheetBuilder("Detalhamento por Lote", [10, 28, 38, 44, 22], freeze_row=3)
        ws3.set_height(1, 28)
        ws3.set_str(1, 1, "DISTRIBUIÇÃO POR LOTE / LOCALIDADE", 1)
        ws3.merge(1, 1, 1, 5, 1)
        ws3.set_height(3, 26)
        for c_i, h in enumerate(["Lote", "Localidade / Núcleo", "Endereço / Detalhes", "Resumo de Equipamentos", "Valor Estimado Lote (R$)"], start=1):
            ws3.set_str(3, c_i, h, 4)
        for i, lt in enumerate(lotes, start=4):
            ws3.set_height(i, 28)
            z = (i % 2 == 1)
            ws3.set_str(i, 1, lt.get("lote", i - 3), 8 if z else 6)
            ws3.set_str(i, 2, lt.get("nome", ""), 7 if z else 5)
            ws3.set_str(i, 3, lt.get("endereco", ""), 7 if z else 5)
            ws3.set_str(i, 4, lt.get("resumo_itens", ""), 7 if z else 5)
            vl = _parse_money(lt.get("valor_estimado"))
            ws3.set_num(i, 5, vl if vl > 0 else None, 16 if z else 15)
        sheets.append(ws3)

    if auditoria:
        ws4 = _SheetBuilder("Auditoria e Impugnações", [16, 12, 24, 38, 38, 54], freeze_row=3)
        ws4.set_height(1, 28)
        ws4.set_str(1, 1, "AUDITORIA DO EDITAL — ESCLARECIMENTOS E IMPUGNAÇÕES", 1)
        ws4.merge(1, 1, 1, 6, 1)
        ws4.set_height(3, 26)
        for c_i, h in enumerate(["Tipo", "Gravidade", "Referência (Anexo/Item/Pág.)", "Inconsistência Detectada", "Fundamentação", "Minuta Pronta p/ Protocolo"], start=1):
            ws4.set_str(3, c_i, h, 4)
        for i, a in enumerate(auditoria, start=4):
            ws4.set_height(i, 48)
            z = (i % 2 == 1)
            ws4.set_str(i, 1, a.get("tipo", ""), 8 if z else 6)
            ws4.set_str(i, 2, a.get("gravidade", ""), 8 if z else 6)
            ws4.set_str(i, 3, a.get("referencia", ""), 7 if z else 5)
            ws4.set_str(i, 4, a.get("problema", ""), 7 if z else 5)
            ws4.set_str(i, 5, a.get("fundamentacao", ""), 7 if z else 5)
            ws4.set_str(i, 6, a.get("minuta_pronta", ""), 7 if z else 5)
        sheets.append(ws4)

    sst = _SharedStrings()
    sheet_xmls = [sh.to_xml(sst) for sh in sheets]

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
        overrides = [
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
            '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>',
        ]
        wb_sheets_xml = []
        wb_rels_xml = [
            '<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
            '<Relationship Id="rIdStrings" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>',
        ]

        for idx, (sh, s_xml) in enumerate(zip(sheets, sheet_xmls), start=1):
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", s_xml.encode("utf-8"))
            overrides.append(
                f'<Override PartName="/xl/worksheets/sheet{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
            wb_sheets_xml.append(
                f'<sheet name="{xml_escape(sh.title)}" sheetId="{idx}" r:id="rId{idx}"/>'
            )
            wb_rels_xml.append(
                f'<Relationship Id="rId{idx}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{idx}.xml"/>'
            )

        content_types = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            + "".join(overrides)
            + "</Types>"
        )
        root_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        )
        workbook_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<bookViews><workbookView xWindow="0" yWindow="0" windowWidth="24000" windowHeight="14000"/></bookViews>'
            '<sheets>' + "".join(wb_sheets_xml) + "</sheets>"
            '<calcPr calcId="171027" fullCalcOnLoad="1"/>'
            "</workbook>"
        )
        wb_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(wb_rels_xml)
            + "</Relationships>"
        )

        zf.writestr("[Content_Types].xml", content_types.encode("utf-8"))
        zf.writestr("_rels/.rels", root_rels.encode("utf-8"))
        zf.writestr("xl/workbook.xml", workbook_xml.encode("utf-8"))
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels.encode("utf-8"))
        zf.writestr("xl/styles.xml", _build_styles_xml().encode("utf-8"))
        zf.writestr("xl/sharedStrings.xml", sst.to_xml().encode("utf-8"))

    return output_path
