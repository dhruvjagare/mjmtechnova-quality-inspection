"""
extractor.py - Industrial Drawing Extractor for Quality Inspection
Project: Automation of Quality Inspection Report Generation
Client: MJMTECHNOVA ENGINEERING PVT. LTD.
"""

import re
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple
import fitz  # PyMuPDF


class DrawingExtractor:
    """
    Robust drawing extractor for 2D CAD engineering drawings (PDF).
    Extracts:
      - Title block metadata (Part No, Material, Description, Revision, Weight, Surface Treatment)
      - Coordinate Hole Tables (Hole ID, X Nominal, Tolerance IN X, Y Nominal, Tolerance IN Y, Size, Hole Callout, Remark)
      - Hole & Thread callouts (combining stacked drill + tap / counterbore lines)
      - Toleranced & linear dimensions with X/Y axis detection and IS 2102-m general tolerances
      - Chamfers, Radii, GD&T, and Surface Finish
    """

    BORDER_TOLERANCES = {
        "±1.0", "±0.2", "±0.05", "±0.1", "±0.15", "±0.3", "±0.5", "±0.8", "±1.2", "±2.0", "±3.0",
        "+1.0", "+0.2", "+0.05", "+0.1", "+0.15", "+0.3", "+0.5", "+0.8", "+1.2", "+2.0", "+3.0",
        "-1.0", "-0.2", "-0.05", "-0.1", "-0.15", "-0.3", "-0.5", "-0.8", "-1.2", "-2.0", "-3.0",
    }

    GRID_BOILERPLATE = {
        "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12",
        "A", "B", "C", "D", "E", "F", "G", "H",
        "RESERVED SPACE", "FOR", "CONTROLLED COPY", "STAMP",
        "WIPRO PARI GROUP", "SCALE", "SHEET", "DRG./PART CODE", "MATERIAL", "DESCRIPTION",
        "SURFACE TREATMENT MACHINING", "DRN.BY", "CHKD.BY", "APPD.BY", "NET WEIGHT-Kg",
        "REV.", "www.wipropari.com", "TEAM NO.", "1.ALL DIMENSIONS ARE", "IN mm",
        "2.DO NOT SCALE", "DRAWING.", "3.IF IN DOUBT ,", "ASK TEAM MEMBER",
        "ALL RIGHTS OF REPRODUCTION &", "DISTRIBUTION ARE RESERVED", "DRAWING TYPE",
        "SHEET SIZE", "SURFACE AREA", "REFERENCE DWG.", "PART CLASS.", "A3", "A2", "A1", "A4",
        "LOCATION :", "HEAT TREATMENT", "DESIGN UNIT", "DESIGN UNIT CD.", "Gen Tol.: IS 2102",
        "TOLERANCE UNLESS SPECIFIED", "FOR LINEAR IN mm.", "SHEET METAL/", "WELDING",
        "(c)", "MACHINING", "PARTS", "(m)", "SIZE RANGE", "PUNE", "PL-07", "1200", "WPHSA",
        "REF.NOTE", "REF. NOTE", "REF NOTE", "---", "1 OF 1", "1 OF 2", "2 OF 2", "DATE", "REVISION",
        "1000 UP TO 2000", "OVER 2000", "400 UP TO 1000", "120 UP TO 400", "30 UP TO 120",
        "6 UP TO 30", "0 UP TO 6", "DETAIL A", "DETAIL B", "DETAIL C",
        "SECTION A-A", "SECTION B-B", "SECTION C-C", "SECTION D-D",
        "SCALE 1:1", "SCALE 1:2", "SCALE 2:1", "SCALE 1:5", "SCALE 5:1", "2 : 1", "1 : 1", "1 : 2", "1:5",
    }

    @staticmethod
    def normalize_symbols(text: str) -> str:
        """
        Standardizes CAD engineering callout symbols to clean Unicode:
          - Diameter: Ø
          - Depth: ↧
          - Counterbore: ⌴ (handles SolidEdge 'c O...', '[ ]', C'BORE)
          - Plus/Minus: ±
          - Cleans trailing quotes or artifact marks
        """
        if not text:
            return ""
        s = text.strip().rstrip("'\"")
        s = s.replace("Ã˜", "Ø").replace("⌀", "Ø")
        # Normalize SolidEdge AIGDT counterbore 'c' before O/Ø (e.g. 'cO6.5' or 'c O 8')
        s = re.sub(r"(?:(?<=\s)|(?<=^))c\s*(?=(?:Ø|O)\s*\d)", "⌴ ", s)
        # Replace standalone or quantity-attached 'O' followed by digit with Ø (e.g. '4XO3.4', 'O 3.3')
        s = re.sub(r"(?:(?<=\s)|(?<=^)|(?<=[xX]))O\s*(?=\d)", "Ø ", s)
        # Counterbore symbols: [ ], [], C'BORE
        s = re.sub(r"\[\s*\]", "⌴", s)
        s = re.sub(r"\bC['’]?BORE\b", "⌴", s, flags=re.I)
        # Depth symbol: SolidEdge/AutoCAD uses backtick ` or 'mm DEEP'
        s = s.replace("`", " ↧ ").replace("↧", " ↧ ")
        s = re.sub(r"(\d+(?:\.\d+)?)\s*mm\s*DEEP\b", r"↧ \1 mm", s, flags=re.I)
        s = re.sub(r"\bDEEP\s*(\d+(?:\.\d+)?)", r"↧ \1", s, flags=re.I)
        s = re.sub(r"\s*[xX]\s*↧", " ↧", s)
        s = re.sub(r"\bDEEP\b", "↧", s, flags=re.I)
        # Handle 'M10 x 20.00 mm' -> 'M10 ↧ 20.00 mm' (when followed by mm, not pitch like M5 x 0.8)
        s = re.sub(r"\b(M\d+(?:\s*[xX]\s*\d+(?:\.\d+)?)?)\s*[xX]\s*(\d+(?:\.\d+)?\s*mm)\b", r"\1 ↧ \2", s)
        s = re.sub(r"\b(M\d+)\s*[xX]\s*(\d+(?:\.\d+)?)\s*↧", r"\1 ↧ \2", s)
        # Normalize +/- to ±
        s = s.replace("+/-", "±")
        # Clean stray apostrophes/depth markers right after THRU (e.g. "THRU'" or "THRU `" -> "THRU")
        s = re.sub(r"\bTHRU['`↧\s]+(?=$|\s|⌴|M\d|Ø)", "THRU ", s, flags=re.I)
        # Clean spacing around symbols
        s = re.sub(r"\s*Ø\s*", "Ø ", s)
        s = re.sub(r"(?<=\w)Ø", " Ø", s)  # ensure space before Ø in e.g. 4XØ -> 4X Ø
        s = re.sub(r"\s*↧\s*", " ↧ ", s)
        s = re.sub(r"\s*⌴\s*", " ⌴ ", s)
        s = re.sub(r"[ \t]+", " ", s).strip()
        return s

    @classmethod
    def get_general_tolerance(cls, nominal: float) -> Tuple[float, float]:
        """Returns (upper_tol, lower_tol) per IS 2102 / ISO 2768-m (Medium)"""
        val = abs(nominal)
        if val <= 6.0:
            return 0.05, -0.05
        elif val <= 30.0:
            return 0.10, -0.10
        elif val <= 120.0:
            return 0.15, -0.15
        elif val <= 400.0:
            return 0.20, -0.20
        elif val <= 1000.0:
            return 0.30, -0.30
        elif val <= 2000.0:
            return 0.50, -0.50
        else:
            return 1.00, -1.00

    @classmethod
    def format_tol(cls, up_tol: float, lo_tol: float) -> str:
        """Formats tolerance cleanly as ±0.02 or +0.03/-0.01."""
        if abs(up_tol + lo_tol) < 1e-4:
            return f"±{up_tol:g}" if abs(up_tol * 100 - round(up_tol * 100)) > 1e-4 else f"±{up_tol:.2f}"
        up_s = f"+{up_tol:g}" if up_tol > 0 else ("0" if up_tol == 0 else f"{up_tol:g}")
        lo_s = f"+{lo_tol:g}" if lo_tol > 0 else ("0" if lo_tol == 0 else f"{lo_tol:g}")
        return f"{up_s}/{lo_s}"

    @classmethod
    def extract_size_from_callout(cls, callout: str, fallback_nom: float = 0.0) -> str:
        """Extracts clean feature size (e.g. '10 mm', '4.2 mm', 'M5') from hole/thread callout."""
        if not callout:
            return f"{fallback_nom:g} mm" if fallback_nom else "—"
        m_dia = re.search(r"Ø\s*(\d+(?:\.\d+)?)", callout)
        if m_dia:
            return f"{m_dia.group(1)} mm"
        m_thr = re.search(r"\bM(\d+(?:\.\d+)?)", callout, re.I)
        if m_thr:
            return f"M{m_thr.group(1)}"
        m_num = re.search(r"(\d+(?:\.\d+)?)", callout)
        if m_num:
            return f"{m_num.group(1)} mm"
        return f"{fallback_nom:g} mm" if fallback_nom else "—"

    @classmethod
    def parse_tolerance_cell(cls, raw_tol: str, nominal: float) -> Tuple[float, float, str, bool]:
        """
        Parses tolerance text from a Hole Table cell (e.g. '0.02', '+/-0.02', '+/-0.01 OR +/-0.02').
        If empty, falls back to IS 2102-m general tolerance for the given nominal value.
        Returns (upper_tol, lower_tol, display_str, is_explicit).
        """
        txt = (raw_tol or "").strip().replace("+/-", "±")
        if not txt or txt == "-":
            up, lo = cls.get_general_tolerance(nominal)
            return up, lo, cls.format_tol(up, lo), False

        # Handle "±0.01 OR ±0.02"
        or_matches = re.findall(r"±\s*(\d+(?:\.\d+)?)", txt)
        if len(or_matches) >= 2:
            vals = [float(v) for v in or_matches]
            max_v = max(vals)
            disp = " / ".join(f"±{v:g}" for v in vals)
            return max_v, -max_v, disp, True

        if len(or_matches) == 1:
            v = float(or_matches[0])
            return v, -v, f"±{v:g}", True

        # Handle plain positive number like "0.02" -> ±0.02
        m_plain = re.match(r"^(\d+(?:\.\d+)?)$", txt)
        if m_plain:
            v = float(m_plain.group(1))
            return v, -v, f"±{v:g}", True

        # Handle asymmetric e.g. "+0.03/-0.01" or "+0.03 +0.01"
        asym = re.findall(r"([+-]\d+(?:\.\d+)?)", txt)
        if len(asym) >= 2:
            t1, t2 = float(asym[0]), float(asym[1])
            up, lo = max(t1, t2), min(t1, t2)
            return up, lo, cls.format_tol(up, lo), True

        up, lo = cls.get_general_tolerance(nominal)
        return up, lo, cls.format_tol(up, lo), False

    @classmethod
    def suggest_tool(cls, category: str, nominal: Optional[float] = None, tol_range: Optional[float] = None) -> str:
        """Suggests appropriate quality inspection instrument."""
        cat = category.upper()
        if "THREAD" in cat:
            return "Thread Plug Gauge (6H Go/No-Go) & Depth Micrometer"
        if "HOLE" in cat:
            if tol_range is not None and tol_range <= 0.04:
                return "Plug Gauge (Go/No-Go) / Inside Micrometer"
            return "Digital Vernier Caliper (0.01 mm) / Bore Gauge"
        if "COORDINATE" in cat:
            if tol_range is not None and tol_range <= 0.045:
                return "Coordinate Measuring Machine (CMM) / Plug Gauge"
            return "Coordinate Measuring Machine (CMM) / 2D Height Gauge"
        if "CHAMFER" in cat:
            return "Chamfer Gauge / Optical Profile Projector"
        if "RADIUS" in cat:
            return "Radius Gauge Set (R0.5 - R25)"
        if "SURFACE" in cat:
            return "Surface Roughness Tester (Ra µm)"
        if "GEOMETRIC" in cat or "GD&T" in cat:
            return "CMM / Dial Indicator with Surface Plate"
        if "TOLERANCE" in cat or "DIMENSION" in cat:
            if tol_range is not None and tol_range < 0.05:
                return "Digital External Micrometer (0.001 mm)"
            if nominal is not None:
                if nominal <= 150:
                    return "Digital Vernier Caliper 0-150 mm (0.01 mm)"
                elif nominal <= 300:
                    return "Digital Vernier Caliper 0-300 mm"
                elif nominal <= 600:
                    return "Vernier Caliper 0-600 mm / Height Gauge"
                else:
                    return "Heavy-duty Caliper 0-1000 mm / CMM"
            return "Digital Vernier Caliper (0.01 mm)"
        return "Digital Vernier Caliper (0.01 mm)"

    def extract_metadata(self, pdf_path: Path) -> Dict[str, str]:
        """Extracts complete title block metadata from the PDF."""
        with fitz.open(pdf_path) as doc:
            full_text = "\n".join(p.get_text() for p in doc)
            page1_lines = [l.strip() for l in doc[0].get_text().split("\n") if l.strip()]

        # 1. Part Number
        pn = "Not found"
        for line in page1_lines:
            m = re.search(r"\b(P\d{2}[A-Z0-9]{3}\d{5,6})\b", line, re.I)
            if m:
                pn = m.group(1).upper()
                break
        if pn == "Not found":
            m = re.search(r"\b(P\d{2}[A-Z0-9]+)\b", pdf_path.stem, re.I)
            if m:
                pn = m.group(1).upper()

        # 2. Material
        mat = "Not found"
        m_bz = re.search(r"BZ\s*MATERIAL\s*[:-]+\s*([A-Za-z0-9_.\s,-]+)", full_text, re.I)
        if m_bz:
            val = m_bz.group(1).split("\n")[0].strip()
            if val and len(val) < 40:
                mat = val

        if mat == "Not found":
            for l in page1_lines:
                if re.search(r"^(?:Stainless\s*Steel[,\s]*304|Aluminum[,\s]*6061-T6|Aluminium[,\s]*6061-T6|C45|S45C|SUS\s*304|ALU\.6061-T6)$", l, re.I):
                    mat = l.strip()
                    break

        if mat == "Not found":
            if "Stainless Steel, 304" in full_text or "SUS 304" in full_text:
                mat = "Stainless Steel, 304"
            elif "Aluminum, 6061-T6" in full_text or "ALU.6061-T6" in full_text:
                mat = "Aluminum, 6061-T6"
            elif re.search(r"\bC45\b", full_text) or "S45C" in full_text:
                mat = "C45"

        # 3. Description / Part Name
        desc = "Not found"
        known_map = {
            "P24CDE200022": "KNOB FIXING BLOCK-XS",
            "P24G2A100233": "UNLOCK THE SUPPORT PLATE",
            "P24J9A100038": "VERTICAL BOARD",
            "P25AYC100161": "JACKING SLIDE RAIL VERTICAL PLATE",
            "P25AYC100162": "JACKING SLIDE RAIL VERTICAL PLATE-1",
            "P25AYC100229": "Front Return-Flow Line Side Plate B2",
            "P26G2A200001": "MOUNTING PLATE",
            "P24J9E100015": "Z - AXIS COMMON PLATE",
            "P25BAC100002": "V64 SHUTTLE N BASE",
        }
        for code_prefix, name in known_map.items():
            if code_prefix in pn or code_prefix in pdf_path.stem:
                desc = name
                break

        if desc == "Not found":
            for line in page1_lines:
                if re.search(r"\b(?:PLATE|BLOCK|BOARD|RAIL|BRACKET|SUPPORT|SHAFT|BASE)\b", line, re.I) and len(line) < 60:
                    if not any(k in line.upper() for k in ["WIPRO", "CONTROLLED", "MACHINING", "NOTES", "SURFACE"]):
                        desc = re.sub(r"^\d+[\w-]+\s*", "", line).strip()
                        break

        # 4. Surface Treatment / Finish
        surface = "Standard Machined (Ra 3.2)"
        if re.search(r"ELECTROLESS\s*NICKEL\s*PLATING[_\s-]*\d+-\d+μm", full_text, re.I):
            surface = "Electroless Nickel Plating 5-8 µm"
        elif re.search(r"NATURAL\s*ANODIZED", full_text, re.I):
            surface = "Natural Anodized"

        # 5. Weight
        weight = "Not found"
        w_match = re.search(r"\b(\d+(?:\.\d+)?)\s*kg\b", full_text, re.I)
        if w_match:
            weight = f"{w_match.group(1)} kg"

        # 6. Revision
        rev = "00"
        for i, l in enumerate(page1_lines):
            if re.match(r"^\d+\s*OF\s*\d+$", l, re.I):
                for j in [i - 2, i - 1, i + 1, i + 2]:
                    if 0 <= j < len(page1_lines) and re.match(r"^0[0-9]$", page1_lines[j]):
                        rev = page1_lines[j]
                        break
                if rev != "00":
                    break

        return {
            "pdf_name": pdf_path.name,
            "part_number": pn,
            "description": desc,
            "material": mat,
            "surface_treatment": surface,
            "net_weight": weight,
            "revision": rev,
            "client": "MJMTECHNOVA ENGINEERING PVT. LTD.",
            "project": "Automation of Quality Inspection Report Generation",
        }

    def _get_visual_spans_and_lines(self, page: fitz.Page) -> Tuple[List[Tuple[float, float, float, float, str, Tuple[float, float]]], List[Tuple[float, float, float]], List[Tuple[float, float, float]]]:
        """Extracts spans, horizontal vector lines, and vertical vector lines in visual (rotated) coordinates."""
        mat = page.rotation_matrix
        d = page.get_text("dict")
        spans = []
        for b in d["blocks"]:
            for l in b.get("lines", []):
                dx, dy = l["dir"]
                vx = dx * mat.a + dy * mat.c
                vy = dx * mat.b + dy * mat.d
                for s in l.get("spans", []):
                    t = s["text"].strip()
                    if not t:
                        continue
                    r = fitz.Rect(s["bbox"]) * mat
                    spans.append((r.x0, r.y0, r.x1, r.y1, t, (vx, vy)))

        h_lines = []
        v_lines = []
        for dr in page.get_drawings():
            for item in dr["items"]:
                if item[0] == "l":
                    p1 = item[1] * mat
                    p2 = item[2] * mat
                    if abs(p1.y - p2.y) < 0.8 and abs(p1.x - p2.x) > 8:
                        h_lines.append((round(p1.y, 1), round(min(p1.x, p2.x), 1), round(max(p1.x, p2.x), 1)))
                    elif abs(p1.x - p2.x) < 0.8 and abs(p1.y - p2.y) > 8:
                        v_lines.append((round(p1.x, 1), round(min(p1.y, p2.y), 1), round(max(p1.y, p2.y), 1)))
        return spans, h_lines, v_lines

    def _extract_coordinate_table_with_boxes(self, pdf_path: Path) -> Tuple[List[Dict[str, Any]], Dict[int, List[fitz.Rect]]]:
        """
        Extracts 2D coordinate hole tables accurately using visual vector-grid & column mapping.
        Each hole (e.g., A.1, D.1, F.1) produces ONE unified record containing BOTH:
          - X (Nominal) & Tolerance IN X
          - Y (Nominal) & Tolerance IN Y
          - Size, Hole Callout, Remark
        Also returns detected table bounding boxes per page so extract_features() avoids duplicates.
        """
        rows: List[Dict[str, Any]] = []
        table_bboxes: Dict[int, List[fitz.Rect]] = {}

        with fitz.open(pdf_path) as doc:
            for pno, page in enumerate(doc):
                spans, h_lines, v_lines = self._get_visual_spans_and_lines(page)
                hole_headers = sorted(
                    [s for s in spans if s[4].upper() == "HOLE"],
                    key=lambda s: (round(s[1] / 10), s[0])
                )

                page_boxes: List[fitz.Rect] = []
                for hh in hole_headers:
                    hy_mid = (hh[1] + hh[3]) / 2
                    raw_xs = sorted(set(vx for vx, vy0, vy1 in v_lines if vy0 <= hy_mid + 15 and vy1 >= hy_mid - 5))
                    col_xs: List[float] = []
                    for x in raw_xs:
                        if not col_xs or x - col_xs[-1] > 2.0:
                            col_xs.append(x)

                    left_cands = [x for x in col_xs if x <= hh[0] + 2]
                    if not left_cands:
                        continue
                    t_left = max(left_cands)

                    next_limit = page.rect.width
                    for oh in hole_headers:
                        if oh[0] > hh[0] + 50 and abs(oh[1] - hh[1]) < 30:
                            oh_lefts = [x for x in col_xs if x <= oh[0] + 2]
                            if oh_lefts:
                                next_limit = min(next_limit, max(oh_lefts) + 1)

                    table_xs = [x for x in col_xs if t_left - 1 <= x <= next_limit]
                    col_map: Dict[str, Tuple[float, float]] = {}
                    for k in range(len(table_xs) - 1):
                        cx0, cx1 = table_xs[k], table_xs[k + 1]
                        if cx1 - cx0 < 10:
                            continue
                        hdr_texts = [
                            s[4] for s in spans
                            if (s[0] + s[2]) / 2 >= cx0 - 2 and (s[0] + s[2]) / 2 <= cx1 + 2
                            and hh[1] - 5 <= s[1] <= hh[1] + 25
                        ]
                        htxt = " ".join(hdr_texts).upper()
                        if "HOLE CALLOUT" in htxt:
                            col_map["callout"] = (cx0, cx1)
                        elif "HOLE" in htxt:
                            col_map["hole"] = (cx0, cx1)
                        elif "TOLER" in htxt and "X" in htxt:
                            col_map["tol_x"] = (cx0, cx1)
                        elif "TOLER" in htxt and "Y" in htxt:
                            col_map["tol_y"] = (cx0, cx1)
                        elif htxt == "X":
                            col_map["x"] = (cx0, cx1)
                        elif htxt == "Y":
                            col_map["y"] = (cx0, cx1)
                        elif "SIZE" in htxt:
                            col_map["size"] = (cx0, cx1)
                        elif "REMARK" in htxt:
                            col_map["remark"] = (cx0, cx1)
                            break

                    if "hole" not in col_map or "x" not in col_map or "y" not in col_map:
                        continue

                    hx0, hx1 = col_map["hole"]
                    hole_spans = [
                        s for s in spans
                        if (s[0] + s[2]) / 2 >= hx0 - 1 and (s[0] + s[2]) / 2 <= hx1 + 1
                        and s[1] >= hh[1] + 15 and re.match(r"^[A-Z]+\.\d+$", s[4])
                    ]
                    hole_spans.sort(key=lambda s: s[1])
                    if not hole_spans:
                        continue

                    t_right = max(v[1] for v in col_map.values())
                    t_bottom = max(s[3] for s in hole_spans) + 20
                    page_boxes.append(fitz.Rect(t_left - 2, hh[1] - 18, t_right + 2, t_bottom))

                    def get_cell_text(col_key: str, y_mid: float) -> str:
                        if col_key not in col_map:
                            return ""
                        cx0, cx1 = col_map[col_key]
                        c_mid = (cx0 + cx1) / 2
                        col_hy = sorted(set(
                            hy for hy, xa, xb in h_lines
                            if hy >= hh[1] + 10 and xa <= c_mid - 2 and xb >= c_mid + 2
                        ))
                        above = [y for y in col_hy if y <= y_mid]
                        below = [y for y in col_hy if y >= y_mid]
                        cell_top = max(above) if above else (y_mid - 10)
                        cell_bot = min(below) if below else (y_mid + 10)
                        cell_spans = [
                            s for s in spans
                            if (s[0] + s[2]) / 2 >= cx0 - 1 and (s[0] + s[2]) / 2 <= cx1 + 1
                            and (s[1] + s[3]) / 2 >= cell_top - 1 and (s[1] + s[3]) / 2 <= cell_bot + 1
                        ]
                        cell_spans.sort(key=lambda s: (round(s[1] / 3), s[0]))
                        return " ".join(s[4] for s in cell_spans).strip()

                    for hs in hole_spans:
                        hole_id = hs[4]
                        ymid = (hs[1] + hs[3]) / 2

                        raw_x = get_cell_text("x", ymid)
                        raw_y = get_cell_text("y", ymid)
                        mx = re.search(r"-?\d+(?:\.\d+)?", raw_x)
                        my = re.search(r"-?\d+(?:\.\d+)?", raw_y)
                        if not mx or not my:
                            continue

                        x_val = float(mx.group(0))
                        y_val = float(my.group(0))

                        raw_tx = get_cell_text("tol_x", ymid)
                        raw_ty = get_cell_text("tol_y", ymid)
                        x_up, x_lo, x_tol_str, x_explicit = self.parse_tolerance_cell(raw_tx, x_val)
                        y_up, y_lo, y_tol_str, y_explicit = self.parse_tolerance_cell(raw_ty, y_val)

                        raw_size = get_cell_text("size", ymid)
                        raw_callout = get_cell_text("callout", ymid)
                        raw_remark = get_cell_text("remark", ymid)

                        # Determine Hole Callout vs Size cleanly:
                        # Some drawings (e.g. P26G2A) put the full callout in a column titled "Size"
                        if raw_callout and raw_size:
                            callout = self.normalize_symbols(raw_callout)
                            size_val = self.normalize_symbols(raw_size)
                        elif raw_callout:
                            callout = self.normalize_symbols(raw_callout)
                            size_val = self.extract_size_from_callout(callout)
                        elif raw_size:
                            callout = self.normalize_symbols(raw_size)
                            size_val = self.extract_size_from_callout(callout)
                        else:
                            callout = "Coordinate Hole"
                            size_val = "—"

                        remark_parts = []
                        if raw_remark:
                            remark_parts.append(self.normalize_symbols(raw_remark))
                        if not x_explicit and not y_explicit and not raw_remark:
                            remark_parts.append("General Tol. IS 2102-m")
                        remark = " | ".join(remark_parts) if remark_parts else ""

                        tol_range = min(x_up - x_lo, y_up - y_lo)
                        rows.append({
                            "feature_label": hole_id,
                            "parameter": f"Hole {hole_id}",
                            "category": "COORDINATE_FEATURE",
                            "axis": "XY",
                            "nominal": x_val,
                            "x_nominal": x_val,
                            "upper_tol": x_up,
                            "lower_tol": x_lo,
                            "tol_x_display": x_tol_str,
                            "y_nominal": y_val,
                            "y_upper_tol": y_up,
                            "y_lower_tol": y_lo,
                            "y_tolerance": y_tol_str,
                            "lsl": round(x_val + x_lo, 4),
                            "usl": round(x_val + x_up, 4),
                            "size": size_val,
                            "hole_callout": callout,
                            "remarks": remark,
                            "raw_text": f"{hole_id} X={x_val}mm Y={y_val}mm ({callout})",
                            "source_pdf": pdf_path.name,
                            "page": pno + 1,
                            "inspection_tool": self.suggest_tool("COORDINATE_FEATURE", x_val, tol_range),
                        })

                if page_boxes:
                    table_bboxes[pno] = page_boxes

        return rows, table_bboxes

    def extract_coordinate_table(self, pdf_path: Path) -> List[Dict[str, Any]]:
        """Extracts coordinate hole tables (backward-compatible wrapper)."""
        rows, _ = self._extract_coordinate_table_with_boxes(pdf_path)
        return rows

    def _is_inside_excluded_zones(
        self,
        r: fitz.Rect,
        page_w: float,
        page_h: float,
        hole_boxes: List[fitz.Rect],
        notes_top_y: Optional[float],
    ) -> bool:
        """Filters out outer drawing frame, title block, general tolerance table, notes block, and parsed Hole Tables."""
        # Outer border grid zone
        if r.x0 < 38 or r.x1 > page_w - 38 or r.y0 < 36 or r.y1 > page_h - 36:
            return True
        # Bottom-right title block & revision table
        if r.x0 > page_w - 565 and r.y0 > page_h - 195:
            return True
        # General tolerance legend box above title block
        if r.x0 > page_w - 195 and r.y0 > page_h - 325:
            return True
        # Controlled copy stamp box
        if page_w - 700 <= r.x0 <= page_w - 555 and r.y0 > page_h - 115:
            return True
        # Bottom-left Notes block
        if notes_top_y is not None and r.x0 < 420 and r.y0 >= notes_top_y - 5:
            return True
        # Any already-parsed Hole Table region
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        for hb in hole_boxes:
            if hb.x0 <= cx <= hb.x1 and hb.y0 <= cy <= hb.y1:
                return True
        return False

    def extract_features(self, pdf_path: Path, excluded_bboxes: Optional[Dict[int, List[fitz.Rect]]] = None) -> List[Dict[str, Any]]:
        """
        Extracts inspectable dimensions, hole/thread callouts, chamfers, radii, and GD&T
        with accurate X vs Y axis detection based on visual text direction and grouped stacked lines.
        """
        features: List[Dict[str, Any]] = []
        excluded_bboxes = excluded_bboxes or {}

        with fitz.open(pdf_path) as doc:
            for pno, page in enumerate(doc):
                mat = page.rotation_matrix
                page_w, page_h = page.rect.width, page.rect.height
                hole_boxes = excluded_bboxes.get(pno, [])

                d = page.get_text("dict")
                raw_lines = []
                notes_top_y = None

                for b in d["blocks"]:
                    for l in b.get("lines", []):
                        txt = "".join(s["text"] for s in l.get("spans", [])).strip()
                        if not txt:
                            continue
                        r = fitz.Rect(l["bbox"]) * mat
                        if "NOTES :" in txt.upper() and r.x0 < 200 and r.y0 > page_h * 0.65:
                            notes_top_y = min(notes_top_y, r.y0) if notes_top_y else r.y0
                        dx, dy = l["dir"]
                        vx = dx * mat.a + dy * mat.c
                        vy = dx * mat.b + dy * mat.d
                        axis = "X" if abs(vx) >= abs(vy) else "Y"
                        raw_lines.append({"rect": r, "axis": axis, "text": txt, "used": False})

                # Filter out border, title block, notes, hole table, and pure boilerplate lines
                cand_lines = []
                for item in raw_lines:
                    r = item["rect"]
                    txt = item["text"]
                    if self._is_inside_excluded_zones(r, page_w, page_h, hole_boxes, notes_top_y):
                        continue
                    if txt in self.BORDER_TOLERANCES or txt in self.GRID_BOILERPLATE:
                        continue
                    if txt.startswith("\\\\") or re.match(r"^(?:SCALE|DETAIL|SECTION)\b", txt, re.I):
                        continue
                    if txt in ["=", "-", "---"]:
                        continue
                    cand_lines.append(item)

                # Pass 1: Merge stacked hole + thread/counterbore lines or quantity prefixes (e.g., "4 X" + "Ø 3.4")
                for i, cur in enumerate(cand_lines):
                    if cur["used"]:
                        continue
                    t = cur["text"]
                    r = cur["rect"]
                    axis = cur["axis"]

                    # Merge detached "+0.03" / "+0.01" / "0" tolerances onto nearby dimension or fit callout
                    if re.match(r"^(\d+(?:\.\d+)?)\s*([+-]\d+\.\d+)$", t):
                        m1 = re.match(r"^(\d+(?:\.\d+)?)\s*([+-]\d+\.\d+)$", t)
                        nom = float(m1.group(1))
                        t1 = float(m1.group(2))
                        # Look for sibling tolerance line close by
                        t2 = None
                        for j, sib in enumerate(cand_lines):
                            if j == i or sib["used"]:
                                continue
                            if re.match(r"^[+-]\d+\.\d+$", sib["text"]):
                                dist = abs(sib["rect"].x0 - r.x0) + abs(sib["rect"].y0 - r.y0)
                                if dist < 45:
                                    t2 = float(sib["text"])
                                    sib["used"] = True
                                    break
                        up_tol = max(t1, t2) if t2 is not None else t1
                        lo_tol = min(t1, t2) if t2 is not None else t1
                        cur["used"] = True
                        tol_str = self.format_tol(up_tol, lo_tol)
                        features.append(self._make_axis_feature(
                            parameter=f"Precision Dimension ({axis})",
                            category="TOLERANCED_DIMENSION",
                            axis=axis,
                            nominal=nom,
                            up_tol=up_tol,
                            lo_tol=lo_tol,
                            tol_str=tol_str,
                            size=f"{nom:g} mm",
                            callout=f"{nom:g} {tol_str}",
                            remarks=f"Precision {axis}-axis fit dimension",
                            source_pdf=pdf_path.name,
                            page=pno + 1,
                        ))
                        continue

                    # Merge integer/decimal followed by TWO sibling "+0.04" / "+0.02" tolerance lines (e.g., "32" + "+0.04" + "+0.02")
                    if re.match(r"^(\d+(?:\.\d+)?)$", t):
                        sib_tols = []
                        for j, sib in enumerate(cand_lines):
                            if j == i or sib["used"] or sib["axis"] != axis:
                                continue
                            if re.match(r"^[+-]\d+\.\d+$", sib["text"]):
                                sr = sib["rect"]
                                if abs((sr.x0 + sr.x1)/2 - (r.x0 + r.x1)/2) < 45 and abs((sr.y0 + sr.y1)/2 - (r.y0 + r.y1)/2) < 45:
                                    sib_tols.append((j, float(sib["text"])))
                        if len(sib_tols) >= 2:
                            sib_tols = sib_tols[:2]
                            for idx_s, _ in sib_tols:
                                cand_lines[idx_s]["used"] = True
                            t1, t2 = sib_tols[0][1], sib_tols[1][1]
                            up_tol, lo_tol = max(t1, t2), min(t1, t2)
                            nom = float(t)
                            cur["used"] = True
                            tol_str = self.format_tol(up_tol, lo_tol)
                            features.append(self._make_axis_feature(
                                parameter=f"Precision Dimension ({axis})",
                                category="TOLERANCED_DIMENSION",
                                axis=axis,
                                nominal=nom,
                                up_tol=up_tol,
                                lo_tol=lo_tol,
                                tol_str=tol_str,
                                size=f"{nom:g} mm",
                                callout=f"{nom:g} {tol_str}",
                                remarks=f"Precision {axis}-axis fit dimension",
                                source_pdf=pdf_path.name,
                                page=pno + 1,
                            ))
                            continue

                # Pass 2: Process remaining feature lines cleanly
                for i, cur in enumerate(cand_lines):
                    if cur["used"]:
                        continue
                    line = cur["text"]
                    axis = cur["axis"]
                    r = cur["rect"]
                    norm = self.normalize_symbols(line)

                    # Skip standalone limit tolerance numbers already consumed or stray
                    if re.match(r"^[+-]\d+\.\d+$", line) or line in ["0", "TYP", "TYP.", "A", "B", "C"]:
                        continue

                    # 1. THREAD CALLOUTS (or Drill + Thread pair vertically stacked)
                    if re.search(r"\bM\d+(?:\s*[xX]\s*\d+(?:\.\d+)?)?\s*[- ]?\s*\d*H\b", line, re.I) or re.search(r"\bM\d+\s+THRU\b", line, re.I):
                        full_callout = norm
                        # Look immediately above (same x, y slightly smaller) for drill spec like "2 X Ø 3.3"
                        for j, prev in enumerate(cand_lines):
                            if j == i or prev["used"]:
                                continue
                            pr = prev["rect"]
                            if abs(pr.x0 - r.x0) < 25 and 0 < (r.y0 - pr.y0) < 20:
                                if re.search(r"(?:Ø|O)\s*\d", prev["text"]):
                                    full_callout = f"{self.normalize_symbols(prev['text'])} / {norm}"
                                    prev["used"] = True
                                    break
                        tm = re.search(r"\bM(\d+(?:\.\d+)?)", line, re.I)
                        nom = float(tm.group(1)) if tm else 0.0
                        cur["used"] = True
                        features.append(self._make_axis_feature(
                            parameter=f"Thread M{nom:g}",
                            category="THREAD_CALLOUT",
                            axis="X",
                            nominal=nom,
                            up_tol=0.05,
                            lo_tol=-0.05,
                            tol_str="6H (±0.05)",
                            size=f"M{nom:g}",
                            callout=full_callout,
                            remarks="Check with Thread Plug Gauge (6H Go/No-Go)",
                            source_pdf=pdf_path.name,
                            page=pno + 1,
                        ))
                        continue

                    # 2. HOLE CALLOUTS & COUNTERBORES
                    if re.search(r"(?:\b\d*\s*[xX]\s*(?:Ø|O)\s*\d+|(?:Ø|⌀)\s*\d+|\b(?:c\s*)?O\s*\d+(?:\.\d+)?\s*(?:H\d|THRU|`)|THRU`)", line, re.I):
                        full_callout = norm
                        # Merge counterbore line below if present (e.g. "cO6.5X`3.4") or depth/fit tolerance beside it
                        for j, nxt in enumerate(cand_lines):
                            if j == i or nxt["used"]:
                                continue
                            nr = nxt["rect"]
                            # line right below
                            if abs(nr.x0 - r.x0) < 25 and 0 < (nr.y0 - r.y0) < 18:
                                if re.search(r"(?:c\s*O|⌴|Ø|O|M\d+)", nxt["text"], re.I):
                                    full_callout = f"{full_callout} {self.normalize_symbols(nxt['text'])}"
                                    nxt["used"] = True
                            # quantity prefix right to the left ("2 X")
                            elif abs(nr.y0 - r.y0) < 10 and 0 < (r.x0 - nr.x0) < 35 and re.match(r"^\d+\s*[xX]$", nxt["text"]):
                                full_callout = f"{nxt['text'].replace(' ', '')} {full_callout}"
                                nxt["used"] = True
                            # depth/fit tolerance right to the right ("+0.018", "0", "`8")
                            elif abs((nr.y0 + nr.y1)/2 - (r.y0 + r.y1)/2) < 14 and 0 < (nr.x0 - r.x0) < 95:
                                if re.match(r"^(?:[+-]\d+\.\d+|0|`\s*\d+(?:\.\d+)?)$", nxt["text"]):
                                    full_callout = f"{full_callout} {self.normalize_symbols(nxt['text'])}"
                                    nxt["used"] = True

                        dia_match = re.search(r"Ø\s*(\d+(?:\.\d+)?)", full_callout)
                        nom = float(dia_match.group(1)) if dia_match else 0.0
                        if "H7" in full_callout:
                            up_tol, lo_tol = 0.015, 0.0
                        elif "H8" in full_callout:
                            up_tol, lo_tol = 0.018, 0.0
                        else:
                            up_tol, lo_tol = self.get_general_tolerance(nom)
                        cur["used"] = True
                        features.append(self._make_axis_feature(
                            parameter=f"Hole Callout Ø {nom:g} mm",
                            category="HOLE_CALLOUT",
                            axis="X",
                            nominal=nom,
                            up_tol=up_tol,
                            lo_tol=lo_tol,
                            tol_str=self.format_tol(up_tol, lo_tol),
                            size=f"{nom:g} mm",
                            callout=full_callout,
                            remarks="Verify hole diameter, fit & depth",
                            source_pdf=pdf_path.name,
                            page=pno + 1,
                        ))
                        continue

                    # 3. SYMMETRIC TOLERANCED DIMENSIONS (e.g., 16±0.02, 70.5±0.02, 10.7±0.02(FOR DOWEL))
                    sym_m = re.match(r"^(\d+(?:\.\d+)?)\s*±\s*(\d+(?:\.\d+)?)(.*)$", line)
                    if sym_m:
                        nom = float(sym_m.group(1))
                        tol = float(sym_m.group(2))
                        extra = sym_m.group(3).strip()
                        cur["used"] = True
                        features.append(self._make_axis_feature(
                            parameter=f"Precision Dim ({axis}) {nom:g} mm",
                            category="TOLERANCED_DIMENSION",
                            axis=axis,
                            nominal=nom,
                            up_tol=tol,
                            lo_tol=-tol,
                            tol_str=f"±{tol:g}",
                            size=f"{nom:g} mm",
                            callout=norm,
                            remarks=extra.strip("()") if extra else f"Critical {axis}-axis tolerance",
                            source_pdf=pdf_path.name,
                            page=pno + 1,
                        ))
                        continue

                    # 4. GD&T (lowercase SolidEdge AIGDT prefixes: r=runout/perp, n=parallel/pos, i=parallel)
                    if re.search(r"^(?:[nri]\s*0\.\d+(?:\s*[A-Z])?|⌖\s*0\.\d+)", line):
                        sym_gdt = norm
                        sym_gdt = re.sub(r"^n\s+", "// ", sym_gdt)
                        sym_gdt = re.sub(r"^r\s*", "⊥ ", sym_gdt)
                        sym_gdt = re.sub(r"^i\s+", "// ", sym_gdt)
                        tol_m = re.search(r"0\.\d+", line)
                        tol_v = float(tol_m.group(0)) if tol_m else 0.05
                        cur["used"] = True
                        features.append(self._make_axis_feature(
                            parameter=f"GD&T {sym_gdt}",
                            category="GEOMETRIC_TOLERANCE",
                            axis=axis,
                            nominal=0.0,
                            up_tol=tol_v,
                            lo_tol=0.0,
                            tol_str=f"{tol_v:g}",
                            size=f"{tol_v:g} mm",
                            callout=sym_gdt,
                            remarks="Geometric control (Parallelism / Perpendicularity / Runout)",
                            source_pdf=pdf_path.name,
                            page=pno + 1,
                        ))
                        continue

                    # 5. CHAMFERS
                    if re.search(r"\b(?:\d+(?:\.\d+)?\s*[xX]\s*45[°\s]*|\d+\s*[xX-]\s*C\d*)\b", line, re.I):
                        cur["used"] = True
                        features.append(self._make_axis_feature(
                            parameter=f"Chamfer {norm}",
                            category="CHAMFER",
                            axis=axis,
                            nominal=1.0,
                            up_tol=0.2,
                            lo_tol=-0.2,
                            tol_str="±0.20",
                            size=norm,
                            callout=norm,
                            remarks="Verify edge deburring & chamfer angle",
                            source_pdf=pdf_path.name,
                            page=pno + 1,
                        ))
                        continue

                    # 6. RADII (uppercase R only so lowercase 'r0.02' GD&T isn't captured)
                    if re.match(r"^(?:\d+\s*[xX]\s*)?R\s*(\d+(?:\.\d+)?)(?:\s*TYP\.?)?$", line):
                        rad_m = re.search(r"R\s*(\d+(?:\.\d+)?)", line)
                        nom = float(rad_m.group(1)) if rad_m else 1.0
                        cur["used"] = True
                        features.append(self._make_axis_feature(
                            parameter=f"Radius R{nom:g}",
                            category="RADIUS",
                            axis=axis,
                            nominal=nom,
                            up_tol=0.2,
                            lo_tol=-0.2,
                            tol_str="±0.20",
                            size=f"R{nom:g} mm",
                            callout=norm,
                            remarks="Inspect with Radius Gauge Set",
                            source_pdf=pdf_path.name,
                            page=pno + 1,
                        ))
                        continue

                    # 7. GENERAL LINEAR DIMENSIONS WITH X/Y AXIS MAPPING
                    num_m = re.match(r"^(\d+(?:\.\d+)?)$", line)
                    if num_m:
                        val = float(num_m.group(1))
                        if 1.0 < val <= 2000.0 and int(val) not in [2024, 2025, 2026, 1200]:
                            up_tol, lo_tol = self.get_general_tolerance(val)
                            tol_str = self.format_tol(up_tol, lo_tol)
                            cur["used"] = True
                            features.append(self._make_axis_feature(
                                parameter=f"Linear Dim ({axis}) {val:g} mm",
                                category="LINEAR_DIMENSION",
                                axis=axis,
                                nominal=val,
                                up_tol=up_tol,
                                lo_tol=lo_tol,
                                tol_str=tol_str,
                                size=f"{val:g} mm",
                                callout=f"{val:g} mm ({axis}-Axis)",
                                remarks="General Tol. IS 2102-m / ISO 2768-m",
                                source_pdf=pdf_path.name,
                                page=pno + 1,
                            ))

        # Deduplicate cleanly by (category, axis, nominal, hole_callout)
        unique_features = []
        seen_keys = set()
        for f in features:
            k = (f["category"], f["axis"], f["nominal"], f["hole_callout"])
            if k not in seen_keys:
                seen_keys.add(k)
                f["inspection_tool"] = self.suggest_tool(f["category"], f["nominal"], f["upper_tol"] - f["lower_tol"])
                unique_features.append(f)

        return unique_features

    def _make_axis_feature(
        self,
        parameter: str,
        category: str,
        axis: str,
        nominal: float,
        up_tol: float,
        lo_tol: float,
        tol_str: str,
        size: str,
        callout: str,
        remarks: str,
        source_pdf: str,
        page: int,
    ) -> Dict[str, Any]:
        """Builds a unified feature record placing X dimensions in X columns and Y dimensions in Y columns."""
        if axis == "Y":
            return {
                "parameter": parameter,
                "category": category,
                "axis": "Y",
                "nominal": nominal,
                "x_nominal": "",
                "upper_tol": up_tol,
                "lower_tol": lo_tol,
                "tol_x_display": "",
                "y_nominal": nominal,
                "y_upper_tol": up_tol,
                "y_lower_tol": lo_tol,
                "y_tolerance": tol_str,
                "lsl": round(nominal + lo_tol, 4),
                "usl": round(nominal + up_tol, 4),
                "unit": "mm",
                "size": size,
                "hole_callout": callout,
                "raw_text": callout,
                "remarks": remarks,
                "source_pdf": source_pdf,
                "page": page,
            }
        else:
            return {
                "parameter": parameter,
                "category": category,
                "axis": "X",
                "nominal": nominal,
                "x_nominal": nominal,
                "upper_tol": up_tol,
                "lower_tol": lo_tol,
                "tol_x_display": tol_str,
                "y_nominal": "",
                "y_upper_tol": None,
                "y_lower_tol": None,
                "y_tolerance": "",
                "lsl": round(nominal + lo_tol, 4),
                "usl": round(nominal + up_tol, 4),
                "unit": "mm",
                "size": size,
                "hole_callout": callout,
                "raw_text": callout,
                "remarks": remarks,
                "source_pdf": source_pdf,
                "page": page,
            }

    def extract_all(self, pdf_path: Path) -> Dict[str, Any]:
        """Extracts metadata, coordinate hole tables, and directional features for a given drawing."""
        metadata = self.extract_metadata(pdf_path)
        coord_rows, table_bboxes = self._extract_coordinate_table_with_boxes(pdf_path)
        feat_rows = self.extract_features(pdf_path, excluded_bboxes=table_bboxes)

        return {
            "metadata": metadata,
            "coordinates": coord_rows,
            "features": feat_rows,
            "total_items": len(coord_rows) + len(feat_rows),
        }
