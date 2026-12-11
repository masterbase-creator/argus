"""Documents agents can hand you: PDF reports written from markdown, without running any code.

Uses the open-source fpdf2 (PDF) and Python-Markdown libraries. Files go to your output folder
(`output_dir`, default ~/Documents/Argus), get a fresh name every time (nothing is ever overwritten), and can be
downloaded from the web app at /api/files/<name>.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from .skills import _cfg, skill

FONT_SETS = [  # (regular, bold, italic, bold-italic, unicode fallback)
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
     "/System/Library/Fonts/Supplemental/Arial Italic.ttf", "/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf",
     "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf",
     None),
]
MAX_CHARS = 400_000


def output_dir() -> Path:
    d = Path(_cfg().get("output_dir") or "~/Documents/Argus").expanduser()
    d.mkdir(parents=True, exist_ok=True)
    return d


def safe_name(name: str, ext: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9 _.-]+", "", Path(name or "document").stem).strip(" .-_")[:80] or "document"
    return stem.replace(" ", "_") + ext


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for i in range(1, 1000):
        p = path.with_name(f"{path.stem}-{stamp}{f'-{i}' if i > 1 else ''}{path.suffix}")
        if not p.exists():
            return p
    raise RuntimeError("could not find a free file name")


def _pdf(title: str):
    from fpdf import FPDF

    class Doc(FPDF):
        def footer(self):
            self.set_y(-12)
            self.set_font(self.base_font, size=8)
            self.set_text_color(130, 130, 130)
            self.cell(0, 8, f"{title[:90]}  ·  page {self.page_no()}/{{nb}}", align="C")

    pdf = Doc(format="A4")
    pdf.set_margins(18, 16, 18)
    pdf.set_auto_page_break(True, margin=18)
    pdf.base_font = "Helvetica"
    for reg, bold, it, bi, uni in FONT_SETS:
        if Path(reg).exists():
            pdf.add_font("Body", "", reg)
            pdf.add_font("Body", "B", bold if Path(bold).exists() else reg)
            pdf.add_font("Body", "I", it if Path(it).exists() else reg)
            pdf.add_font("Body", "BI", bi if Path(bi).exists() else reg)
            if uni and Path(uni).exists():
                pdf.add_font("Uni", "", uni)
                pdf.set_fallback_fonts(["Uni"])
            pdf.base_font = "Body"
            break
    return pdf


def _latin(text: str) -> str:
    """Core PDF fonts only know Latin-1: swap typographic characters for close equivalents."""
    table = {"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "•": "*",
             "…": "...", "→": "->", " ": " "}
    return "".join(table.get(c, c) for c in text).encode("latin-1", "replace").decode("latin-1")


def render_pdf(title: str, content: str, path: Path) -> int:
    import markdown

    pdf = _pdf(title)
    if pdf.base_font == "Helvetica":
        title, content = _latin(title), _latin(content)
    pdf.add_page()
    m = re.match(r"\A\s*#\s+(.+?)\s*\n", content)
    if m:  # the document brings its own title: use it once, as the big heading
        title, content = m[1].strip(), content[m.end():]
    pdf.set_font(pdf.base_font, "B", 20)
    pdf.set_text_color(30, 30, 46)
    pdf.multi_cell(0, 9, title, align="L", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(pdf.base_font, size=9)
    pdf.set_text_color(120, 120, 130)
    pdf.cell(0, 6, f"Prepared by Argus · {datetime.now():%d %B %Y}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_text_color(25, 25, 30)
    pdf.set_font(pdf.base_font, size=10.5)
    body = content
    html = markdown.markdown(body, extensions=["tables", "sane_lists", "fenced_code"])
    html = re.sub(r"<(/?)code>", r"<\1tt>", html)  # fpdf2 renders <tt> as monospace
    try:
        pdf.write_html(html, font_family=pdf.base_font, table_line_separators=True, ul_bullet_char="•" if pdf.base_font != "Helvetica" else "-")
    except Exception:  # unusual markup: fall back to clean plain text rather than failing
        pdf.set_font(pdf.base_font, size=10.5)
        plain = re.sub(r"<[^>]+>", "", html)
        pdf.multi_cell(0, 5.5, plain)
    pdf.output(str(path))
    path.with_suffix(".md").write_text(content if not m else f"# {title}\n\n{content}")  # editable source, next to the PDF
    return pdf.pages_count


@skill
def make_pdf(title: str, content: str, filename: str = "") -> str:
    """Create a nicely formatted PDF (A4) from markdown and save it for the owner. Use this for reports,
    briefs, prep notes and summaries; no code needed. Supports headings, bold/italic, lists, tables, links,
    quotes and code blocks.

    Args:
        title: document title, shown at the top
        content: the full document in markdown
        filename: optional file name, e.g. "Market_Report" (".pdf" is added)
    """
    if not content.strip():
        return "Not created: the content is empty."
    if len(content) > MAX_CHARS:
        return f"Not created: the content is too long ({len(content) // 1000}k characters; max {MAX_CHARS // 1000}k)."
    path = _unique(output_dir() / safe_name(filename or title, ".pdf"))
    try:
        pages = render_pdf(title.strip()[:200] or "Document", content, path)
    except Exception as e:
        path.unlink(missing_ok=True)
        return f"PDF failed: {type(e).__name__}: {e}"
    shown = str(path).replace(str(Path.home()), "~", 1)
    return f"Saved the PDF ({pages} page{'s' if pages != 1 else ''}): {shown}\nDownload: [/api/files/{path.name}](/api/files/{path.name})"


def file_path(name: str) -> Path | None:
    """The web app's download endpoint: plain names inside the output folder only."""
    if not name or name != Path(name).name or name.startswith("."):
        return None
    p = output_dir() / name
    try:
        real = p.resolve(strict=True)
    except OSError:
        return None
    return real if real.parent == output_dir().resolve() and real.is_file() else None


# --------------------------------------------------------------------------- Word, Excel and PowerPoint (open source)
# Argus' own versions of the document skills: python-docx, openpyxl and python-pptx, no code execution needed.

_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`|\[[^\]]+\]\([^)]+\))")


def _runs(par, text: str) -> None:
    """Add markdown-ish inline text (bold, italic, code, links) to a python-docx paragraph."""
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            par.add_run(part[2:-2]).bold = True
        elif part.startswith("`") and part.endswith("`"):
            r = par.add_run(part[1:-1])
            r.font.name = "Courier New"
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            par.add_run(part[1:-1]).italic = True
        elif part.startswith("["):
            m = re.match(r"\[([^\]]+)\]\(([^)]+)\)", part)
            par.add_run(f"{m[1]} ({m[2]})" if m else part)
        else:
            par.add_run(part)


def render_docx(title: str, content: str, path: Path) -> int:
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    st = doc.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(11)
    m = re.match(r"\A\s*#\s+(.+?)\s*\n", content)
    if m:
        title, content = m[1].strip(), content[m.end():]
    doc.add_heading(title, level=0)
    meta = doc.add_paragraph()
    r = meta.add_run(f"Prepared by Argus · {datetime.now():%d %B %Y}")
    r.font.size, r.font.color.rgb = Pt(9), RGBColor(0x78, 0x78, 0x82)
    lines = content.splitlines()
    i, count = 0, 0
    while i < len(lines):
        line = lines[i].rstrip()
        if line.startswith("```"):
            block = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                block.append(lines[i])
                i += 1
            p = doc.add_paragraph()
            run = p.add_run("\n".join(block))
            run.font.name, run.font.size = "Courier New", Pt(9.5)
        elif re.match(r"^\|.*\|\s*$", line):
            rows = []
            while i < len(lines) and re.match(r"^\|.*\|\s*$", lines[i].rstrip()):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            i -= 1
            if rows:
                width = max(len(r) for r in rows)
                t = doc.add_table(rows=len(rows), cols=width)
                t.style = "Light Grid Accent 1"
                for ri, row in enumerate(rows):
                    for ci in range(width):
                        cell = t.cell(ri, ci)
                        cell.text = ""
                        _runs(cell.paragraphs[0], row[ci] if ci < len(row) else "")
                        if ri == 0:
                            for run in cell.paragraphs[0].runs:
                                run.bold = True
        elif m := re.match(r"^(#{1,4})\s+(.*)", line):
            doc.add_heading(m[2].strip(), level=min(len(m[1]), 4))
        elif m := re.match(r"^(\s*)[-*+]\s+(.*)", line):
            _runs(doc.add_paragraph(style="List Bullet" if len(m[1]) < 2 else "List Bullet 2"), m[2])
        elif m := re.match(r"^(\s*)\d+[.)]\s+(.*)", line):
            _runs(doc.add_paragraph(style="List Number"), m[2])
        elif line.startswith(">"):
            _runs(doc.add_paragraph(style="Intense Quote"), line.lstrip("> "))
        elif re.fullmatch(r"\s*(-{3,}|\*{3,})\s*", line):
            doc.add_page_break()
        elif line.strip():
            para = [line.strip()]
            while i + 1 < len(lines) and lines[i + 1].strip() and not re.match(r"^(#|\s*[-*+]\s|\s*\d+[.)]\s|>|\||```)", lines[i + 1]):
                i += 1
                para.append(lines[i].strip())
            _runs(doc.add_paragraph(), " ".join(para))
        i += 1
        count += 1
    doc.core_properties.title, doc.core_properties.author = title[:200], "Argus"
    doc.save(str(path))
    path.with_suffix(".md").write_text(f"# {title}\n\n{content}")
    return count


@skill
def make_docx(title: str, content: str, filename: str = "") -> str:
    """Create a Word document (.docx) from markdown: headings, paragraphs, bold/italic, bullet and numbered lists,
    tables, quotes, code blocks, and page breaks (a line with ---). For letters, memos, proposals, reports.

    Args:
        title: document title
        content: the document in markdown
        filename: optional file name (".docx" is added)
    """
    if not content.strip():
        return "Not created: the content is empty."
    if len(content) > MAX_CHARS:
        return "Not created: the content is too long."
    path = _unique(output_dir() / safe_name(filename or title, ".docx"))
    try:
        render_docx(title.strip()[:200] or "Document", content, path)
    except Exception as e:
        path.unlink(missing_ok=True)
        return f"Word document failed: {type(e).__name__}: {e}"
    return f"Saved the Word document: {str(path).replace(str(Path.home()), '~', 1)}\nDownload: [/api/files/{path.name}](/api/files/{path.name})"


DANGEROUS_FORMULA = re.compile(r"^\s*[=+\-@].*\b(WEBSERVICE|HYPERLINK|IMPORTXML|IMPORTDATA|IMPORTHTML|IMPORTRANGE|IMAGE|FILTERXML|CALL|REGISTER|EXEC|DDE)\b|\|", re.I)


class _Text(str):
    pass


def _cell(v):
    if isinstance(v, str):
        s = v.strip()
        if s.startswith(("=", "+", "-", "@")) and DANGEROUS_FORMULA.search(s):
            return _Text(s)  # formulas that can call out to the web or run commands become plain text
        if re.fullmatch(r"-?\d+", s) and len(s) < 16 and not (len(s) > 1 and s.startswith("0")):
            return int(s)
        if re.fullmatch(r"-?\d+\.\d+", s):
            return float(s)
    return v


@skill
def make_xlsx(sheets: str, filename: str = "workbook", title: str = "") -> str:
    """Create an Excel workbook (.xlsx). Formatted header row, frozen panes, filters, sensible column widths,
    numbers stored as numbers, and normal formulas like =SUM(B2:B9) kept as formulas.

    Args:
        sheets: JSON: {"Sheet name": [["Header A", "Header B"], ["row 1", 12], ...], "Other": [...]}; or CSV text for one sheet
        filename: file name (".xlsx" is added)
        title: optional title, stored in the file's properties
    """
    import csv
    import io
    import json

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    try:
        data = json.loads(sheets)
        if isinstance(data, list):
            data = {"Sheet1": data}
    except (json.JSONDecodeError, TypeError):
        data = {"Sheet1": list(csv.reader(io.StringIO(sheets or "")))}
    if not isinstance(data, dict) or not data or not all(isinstance(v, list) for v in data.values()):
        return "Not created: give JSON like {\"Sheet\": [[headers], [row], ...]} or CSV text."
    if sum(len(v) for v in data.values()) > 200_000:
        return "Not created: more than 200,000 rows."
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in list(data.items())[:50]:
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", "", str(name))[:31] or "Sheet")
        for row in rows:
            vals = [_cell(v) for v in (row if isinstance(row, list) else [row])]
            ws.append(vals)
            for c, v in zip(ws[ws.max_row], vals):
                if isinstance(v, _Text):
                    c.value, c.data_type = str(v), "s"
        if rows:
            for c in ws[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="4F46E5")
                c.alignment = Alignment(vertical="center")
            ws.freeze_panes = "A2"
            if ws.max_row > 1:
                ws.auto_filter.ref = ws.dimensions
            for col in ws.columns:
                width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
                ws.column_dimensions[get_column_letter(col[0].column)].width = min(60, max(9, width + 2))
    wb.properties.title, wb.properties.creator = (title or filename)[:200], "Argus"
    path = _unique(output_dir() / safe_name(filename or title or "workbook", ".xlsx"))
    try:
        wb.save(str(path))
    except Exception as e:
        path.unlink(missing_ok=True)
        return f"Excel workbook failed: {type(e).__name__}: {e}"
    return f"Saved the Excel workbook ({len(wb.sheetnames)} sheet(s)): {str(path).replace(str(Path.home()), '~', 1)}\nDownload: [/api/files/{path.name}](/api/files/{path.name})"


@skill
def make_pptx(title: str, slides: str, filename: str = "", subtitle: str = "") -> str:
    """Create a PowerPoint deck (.pptx). Write the slides in markdown, separated by a line with ---. Each slide:
    "# Slide title", then bullet points ("- point", indent two spaces for sub-points) or a short paragraph, and
    optionally a last line "Notes: what the speaker says".

    Args:
        title: deck title (first slide)
        slides: the slides in markdown, separated by ---
        filename: optional file name (".pptx" is added)
        subtitle: optional subtitle for the title slide
    """
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt

    parts = [p.strip() for p in re.split(r"(?m)^\s*-{3,}\s*$", slides or "") if p.strip()]
    if not parts:
        return "Not created: no slides. Separate slides with a line containing ---."
    if len(parts) > 120:
        return "Not created: more than 120 slides."
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    accent = RGBColor(0x4F, 0x46, 0xE5)
    first = prs.slides.add_slide(prs.slide_layouts[0])
    first.shapes.title.text = title[:200]
    first.placeholders[1].text = subtitle or f"{datetime.now():%B %Y}"
    first.shapes.title.text_frame.paragraphs[0].runs[0].font.color.rgb = accent
    for part in parts:
        lines = part.splitlines()
        head = re.sub(r"^#+\s*", "", lines[0]).strip() if lines and lines[0].lstrip().startswith("#") else ""
        body = lines[1:] if head else lines
        notes = [l.split(":", 1)[1].strip() for l in body if l.lower().startswith("notes:")]
        body = [l for l in body if not l.lower().startswith("notes:")]
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = head[:200] or " "
        s.shapes.title.text_frame.paragraphs[0].runs[0].font.color.rgb = accent
        tf = s.placeholders[1].text_frame
        tf.clear()
        first_para = True
        for l in body:
            if not l.strip():
                continue
            m = re.match(r"^(\s*)[-*+]\s+(.*)", l)
            text, level = (m[2], min(len(m[1]) // 2, 4)) if m else (l.strip(), 0)
            p = tf.paragraphs[0] if first_para else tf.add_paragraph()
            first_para = False
            p.text = re.sub(r"\*\*([^*]+)\*\*|\*([^*]+)\*|`([^`]+)`", lambda x: x[1] or x[2] or x[3], text)[:1000]
            p.level = level
            for r in p.runs:
                r.font.size = Pt(24 if level == 0 else 20)
        if notes:
            s.notes_slide.notes_text_frame.text = "\n".join(notes)[:5000]
    path = _unique(output_dir() / safe_name(filename or title, ".pptx"))
    try:
        prs.save(str(path))
    except Exception as e:
        path.unlink(missing_ok=True)
        return f"PowerPoint failed: {type(e).__name__}: {e}"
    return (f"Saved the PowerPoint deck ({len(parts) + 1} slides): {str(path).replace(str(Path.home()), '~', 1)}\n"
            f"Download: [/api/files/{path.name}](/api/files/{path.name})")
