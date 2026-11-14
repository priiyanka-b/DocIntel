"""Report export. Content is assembled into simple blocks, then rendered to Markdown, HTML, PDF
(reportlab, already a dependency) or DOCX (written by hand with zipfile — no extra package needed)."""
import html
import io
import re
import zipfile
from datetime import datetime
from xml.sax.saxutils import escape as xesc

from . import db, extract

# block kinds: ("h1"|"h2"|"h3"|"p"|"small", text) ("bullets", [text]) ("quote", text, cite) ("table", header, rows)
INLINE = re.compile(r"(\*\*[^*\n]+\*\*|\*[^*\n]+\*|`[^`\n]+`)")


def parse_inline(text: str) -> list[tuple[str, str]]:
    """-> [(text, style)] with style in '', 'b', 'i', 'c'."""
    out = []
    for part in INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            out.append((part[2:-2], "b"))
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            out.append((part[1:-1], "c"))
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            out.append((part[1:-1], "i"))
        else:
            out.append((part, ""))
    return out


def md_to_blocks(text: str) -> list[tuple]:
    """A small subset of Markdown (paragraphs, bullets, headings, quotes) -> blocks."""
    blocks, bullets, para = [], [], []

    def flush():
        nonlocal bullets, para
        if para:
            blocks.append(("p", " ".join(para)))
            para = []
        if bullets:
            blocks.append(("bullets", bullets))
            bullets = []

    for line in text.splitlines():
        s = line.strip()
        m = re.match(r"^[-*•]\s+(.*)", s) or re.match(r"^\d+[.)]\s+(.*)", s)
        if not s:
            flush()
        elif m:
            if para:
                blocks.append(("p", " ".join(para)))
                para = []
            bullets.append(m.group(1))
        elif s.startswith(">"):
            flush()
            blocks.append(("quote", s.lstrip("> ").strip(), ""))
        elif re.match(r"^#{1,4}\s", s):
            flush()
            blocks.append(("h3", re.sub(r"^#{1,4}\s+", "", s)))
        else:
            if bullets:
                blocks.append(("bullets", bullets))
                bullets = []
            para.append(s)
    flush()
    return blocks


# ------------------------------------------------------------------ content
def build(title: str, doc_ids: list[int], include: dict, chat_id: int | None = None) -> list[tuple]:
    docs = [d for d in (db.get_document(i) for i in doc_ids) if d]
    ids = {d["id"] for d in docs}
    names = {d["id"]: d["name"] for d in docs}
    b: list[tuple] = [("h1", title or "DocIntel report"),
                      ("small", f"Generated {datetime.now().strftime('%d %b %Y, %H:%M')} · {len(docs)} document(s)")]
    if docs:
        b.append(("table", ["Document", "Pages", "Words"], [[d["name"], str(d["pages"]), f"{d['words']:,}"] for d in docs]))

    if include.get("summaries"):
        b.append(("h2", "Document summaries"))
        for d in docs:
            b.append(("h3", d["title"] or d["name"]))
            b += md_to_blocks(d.get("ai_summary") or d.get("summary") or "No summary available.")
            if d["keywords"]:
                b.append(("p", "**Key terms:** " + ", ".join(d["keywords"][:12])))

    if include.get("facts"):
        b.append(("h2", "Key facts"))
        for d in docs:
            res = extract.run([d["id"]], ["dates", "amounts", "percentages", "contacts"])
            rows = res["rows"][:60]
            b.append(("h3", d["name"]))
            if rows:
                b.append(("table", ["Type", "Value", "Context", "Page"],
                          [[r["type"], r["value"], r["context"][:160], str(r["page"])] for r in rows]))
            else:
                b.append(("p", "No dates, amounts or contacts found."))

    if include.get("chat") and chat_id:
        chat = db.get_chat(chat_id)
        if chat:
            b.append(("h2", f"Conversation: {chat['title']}"))
            for m in db.get_messages(chat_id):
                if m["role"] == "user":
                    b.append(("h3", "Q: " + m["content"]))
                else:
                    b += md_to_blocks(m["content"])
                    if m["sources"]:
                        b.append(("small", "Sources: " + "; ".join(
                            f"[{s['n']}] {s['doc_name']} p.{s['page']}" for s in m["sources"])))

    if include.get("bookmarks"):
        marks = [x for x in db.list_bookmarks() if x["doc_id"] in ids]
        b.append(("h2", "Saved passages"))
        if not marks:
            b.append(("p", "No saved passages for these documents."))
        for x in marks:
            b.append(("quote", x["text"], f"{x['doc_name']}, p.{x['page']}"))
            if x["note"]:
                b.append(("p", "**Note:** " + x["note"]))

    if include.get("annotations"):
        notes = [a for a in db.list_annotations() if a["doc_id"] in ids]
        b.append(("h2", "Highlights & notes"))
        if not notes:
            b.append(("p", "No highlights for these documents."))
        for a in notes:
            b.append(("quote", a["text"] or "(area highlight)", f"{names.get(a['doc_id'], '')}, p.{a['page']}"))
            if a["note"]:
                b.append(("p", "**Note:** " + a["note"]))
    return b


# ------------------------------------------------------------------ renderers
def to_markdown(blocks) -> str:
    out = []
    for k, *rest in blocks:
        if k in ("h1", "h2", "h3"):
            out.append("#" * int(k[1]) + " " + rest[0] + "\n")
        elif k == "p":
            out.append(rest[0] + "\n")
        elif k == "small":
            out.append(f"*{rest[0]}*\n")
        elif k == "bullets":
            out.append("\n".join(f"- {t}" for t in rest[0]) + "\n")
        elif k == "quote":
            out.append(f"> {rest[0]}\n" + (f">\n> — *{rest[1]}*\n" if rest[1] else ""))
        elif k == "table":
            head, rows = rest
            esc = lambda c: str(c).replace("|", "\\|").replace("\n", " ")  # noqa: E731
            out.append("| " + " | ".join(head) + " |\n|" + "---|" * len(head) + "\n" +
                       "\n".join("| " + " | ".join(esc(c) for c in r) + " |" for r in rows) + "\n")
    return "\n".join(out)


def _inline_html(text: str) -> str:
    tags = {"b": "strong", "i": "em", "c": "code", "": None}
    out = []
    for t, st in parse_inline(text):
        t = html.escape(t)
        out.append(f"<{tags[st]}>{t}</{tags[st]}>" if tags[st] else t)
    return "".join(out)


def to_html(blocks, title: str) -> str:
    body = []
    for k, *rest in blocks:
        if k in ("h1", "h2", "h3"):
            body.append(f"<{k}>{html.escape(rest[0])}</{k}>")
        elif k == "p":
            body.append(f"<p>{_inline_html(rest[0])}</p>")
        elif k == "small":
            body.append(f"<p class='small'>{html.escape(rest[0])}</p>")
        elif k == "bullets":
            body.append("<ul>" + "".join(f"<li>{_inline_html(t)}</li>" for t in rest[0]) + "</ul>")
        elif k == "quote":
            body.append(f"<blockquote>{html.escape(rest[0])}" + (f"<cite>{html.escape(rest[1])}</cite>" if rest[1] else "") + "</blockquote>")
        elif k == "table":
            head, rows = rest
            body.append("<table><thead><tr>" + "".join(f"<th>{html.escape(h)}</th>" for h in head) + "</tr></thead><tbody>" +
                        "".join("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>")
    css = ("body{font:15px/1.6 Georgia,serif;max-width:820px;margin:40px auto;padding:0 20px;color:#1c1a15}"
           "h1{font-size:30px}h2{margin-top:2em;border-bottom:1px solid #ddd;padding-bottom:4px}h3{margin-bottom:.3em}"
           ".small{color:#777;font-size:13px}blockquote{margin:1em 0;padding:.4em 1em;border-left:4px solid #d98a00;background:#fdf6e3}"
           "cite{display:block;font-size:12px;color:#777;margin-top:4px}table{border-collapse:collapse;width:100%;font-size:13px}"
           "td,th{border:1px solid #ddd;padding:5px 8px;text-align:left;vertical-align:top}th{background:#f3f0e8}")
    return f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title><style>{css}</style></head><body>{''.join(body)}</body></html>"


# --- PDF
_FONT = {}


def _fonts():
    """Register a Unicode TTF if one is available (Arial on Windows, DejaVu on Linux), else Helvetica."""
    if _FONT:
        return _FONT
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    candidates = [
        ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/ariali.ttf"),
        ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/segoeuii.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf"),
        ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf", "/Library/Fonts/Arial Italic.ttf"),
    ]
    import os
    for reg, bold, ital in candidates:
        if os.path.exists(reg):
            try:
                pdfmetrics.registerFont(TTFont("DI", reg))
                pdfmetrics.registerFont(TTFont("DI-B", bold if os.path.exists(bold) else reg))
                pdfmetrics.registerFont(TTFont("DI-I", ital if os.path.exists(ital) else reg))
                pdfmetrics.registerFontFamily("DI", normal="DI", bold="DI-B", italic="DI-I", boldItalic="DI-B")
                _FONT.update(name="DI", bold="DI-B", ttf=pdfmetrics.getFont("DI"))
                return _FONT
            except Exception:
                continue
    _FONT.update(name="Helvetica", bold="Helvetica-Bold", ttf=None)
    return _FONT


def _pdf_safe(text: str) -> str:
    f = _fonts()
    text = text.replace("\u00a0", " ").replace("\t", " ")
    if f["ttf"] is not None:
        cmap = f["ttf"].face.charToGlyph
        return "".join(ch if ord(ch) in cmap or ch in "\n" else "?" for ch in text)
    return text.encode("latin-1", "replace").decode("latin-1")  # Helvetica: WinAnsi only


def _inline_rl(text: str) -> str:
    out = []
    for t, st in parse_inline(_pdf_safe(text)):
        t = html.escape(t, quote=False)
        out.append({"b": f"<b>{t}</b>", "i": f"<i>{t}</i>", "c": f"<font face='Courier'>{t}</font>", "": t}[st])
    return "".join(out)


def to_pdf(blocks, title: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    f = _fonts()
    base = ParagraphStyle("base", fontName=f["name"], fontSize=10.5, leading=15, alignment=TA_LEFT, spaceAfter=6)
    st = {
        "h1": ParagraphStyle("h1", parent=base, fontName=f["bold"], fontSize=22, leading=27, spaceAfter=4),
        "h2": ParagraphStyle("h2", parent=base, fontName=f["bold"], fontSize=15, leading=19, spaceBefore=14, spaceAfter=6,
                             textColor=colors.HexColor("#4338ca")),
        "h3": ParagraphStyle("h3", parent=base, fontName=f["bold"], fontSize=11.5, leading=15, spaceBefore=8, spaceAfter=3),
        "p": base,
        "small": ParagraphStyle("small", parent=base, fontSize=8.5, leading=11, textColor=colors.HexColor("#777777")),
        "quote": ParagraphStyle("quote", parent=base, leftIndent=10, borderPadding=(4, 4, 4, 8), backColor=colors.HexColor("#fdf6e3"),
                                spaceBefore=4, spaceAfter=2),
        "cell": ParagraphStyle("cell", parent=base, fontSize=8.5, leading=11, spaceAfter=0),
    }
    story = []
    for k, *rest in blocks:
        if k in ("h1", "h2", "h3", "p", "small"):
            story.append(Paragraph(_inline_rl(rest[0]), st[k]))
        elif k == "bullets":
            story.append(ListFlowable([ListItem(Paragraph(_inline_rl(t), base), leftIndent=14) for t in rest[0]],
                                      bulletType="bullet", start="•", leftIndent=14))
        elif k == "quote":
            story.append(Paragraph(_inline_rl(rest[0]), st["quote"]))
            if rest[1]:
                story.append(Paragraph(_inline_rl("— " + rest[1]), st["small"]))
        elif k == "table":
            head, rows = rest
            data = [[Paragraph(f"<b>{html.escape(_pdf_safe(h))}</b>", st["cell"]) for h in head]]
            data += [[Paragraph(html.escape(_pdf_safe(str(c))), st["cell"]) for c in r] for r in rows]
            width = A4[0] - 44 * mm
            n = len(head)
            weights = [1.0] * n if n < 3 else [1.1, 1.3, 3.6, 0.6][:n] if n == 4 else [3, 1, 1][:n]
            colw = [width * w / sum(weights) for w in weights]
            t = Table(data, colWidths=colw, repeatRows=1)
            t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d9d4c5")),
                                   ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f0e8")),
                                   ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 3),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
            story += [t, Spacer(1, 8)]

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(f["name"], 8)
        canvas.setFillColor(colors.HexColor("#999999"))
        canvas.drawString(22 * mm, 12 * mm, _pdf_safe(title)[:80])
        canvas.drawRightString(A4[0] - 22 * mm, 12 * mm, f"Page {doc.page}")
        canvas.restoreState()

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm, topMargin=20 * mm, bottomMargin=22 * mm,
                      title=_pdf_safe(title), author="DocIntel").build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


# --- DOCX (minimal, hand-written OOXML)
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{_W}">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/><w:sz w:val="22"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="80"/></w:pPr><w:rPr><w:b/><w:sz w:val="48"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="320" w:after="120"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:color w:val="4338CA"/><w:sz w:val="32"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="200" w:after="60"/><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:sz w:val="26"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Quote"><w:name w:val="Quote"/><w:basedOn w:val="Normal"/><w:pPr><w:pBdr><w:left w:val="single" w:sz="24" w:space="8" w:color="D98A00"/></w:pBdr><w:shd w:val="clear" w:color="auto" w:fill="FDF6E3"/><w:ind w:left="240"/></w:pPr><w:rPr><w:i/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Small"><w:name w:val="Small"/><w:basedOn w:val="Normal"/><w:rPr><w:color w:val="777777"/><w:sz w:val="18"/></w:rPr></w:style>
<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:tblPr><w:tblBorders>
<w:top w:val="single" w:sz="4" w:color="D9D4C5"/><w:left w:val="single" w:sz="4" w:color="D9D4C5"/><w:bottom w:val="single" w:sz="4" w:color="D9D4C5"/><w:right w:val="single" w:sz="4" w:color="D9D4C5"/>
<w:insideH w:val="single" w:sz="4" w:color="D9D4C5"/><w:insideV w:val="single" w:sz="4" w:color="D9D4C5"/></w:tblBorders><w:tblCellMar><w:left w:w="80" w:type="dxa"/><w:right w:w="80" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>
</w:styles>"""


def _clean_xml(t: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", t)  # control chars are illegal in XML


def _runs(text: str, extra: str = "") -> str:
    out = []
    for t, st in parse_inline(_clean_xml(text)):
        props = extra + {"b": "<w:b/>", "i": "<w:i/>", "c": '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas"/>', "": ""}[st]
        out.append(f'<w:r>{"<w:rPr>" + props + "</w:rPr>" if props else ""}<w:t xml:space="preserve">{xesc(t)}</w:t></w:r>')
    return "".join(out)


def _p(text: str, style: str = "", extra_ppr: str = "", rpr: str = "") -> str:
    ppr = (f'<w:pStyle w:val="{style}"/>' if style else "") + extra_ppr
    return f'<w:p>{"<w:pPr>" + ppr + "</w:pPr>" if ppr else ""}{_runs(text, rpr)}</w:p>'


def to_docx(blocks, title: str) -> bytes:
    body = []
    for k, *rest in blocks:
        if k == "h1":
            body.append(_p(rest[0], "Title"))
        elif k == "h2":
            body.append(_p(rest[0], "Heading1"))
        elif k == "h3":
            body.append(_p(rest[0], "Heading2"))
        elif k == "p":
            body.append(_p(rest[0]))
        elif k == "small":
            body.append(_p(rest[0], "Small"))
        elif k == "bullets":
            body += [_p("• " + t, extra_ppr='<w:ind w:left="360" w:hanging="220"/>') for t in rest[0]]
        elif k == "quote":
            body.append(_p(rest[0], "Quote"))
            if rest[1]:
                body.append(_p("— " + rest[1], "Small"))
        elif k == "table":
            head, rows = rest
            ncol = len(head)
            total = 9000
            weights = [1.0] * ncol if ncol < 3 else [1.1, 1.3, 3.6, 0.6][:ncol] if ncol == 4 else [3, 1, 1][:ncol]
            widths = [int(total * w / sum(weights)) for w in weights]
            grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in widths)

            def cell(txt, w, bold=False):
                shade = '<w:shd w:val="clear" w:color="auto" w:fill="F3F0E8"/>' if bold else ""
                rpr = "<w:b/>" if bold else '<w:sz w:val="18"/>'
                return f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>{shade}</w:tcPr>{_p(txt, rpr=rpr)}</w:tc>'

            trs = ["<w:tr><w:trPr><w:tblHeader/></w:trPr>" + "".join(cell(h, w, True) for h, w in zip(head, widths)) + "</w:tr>"]
            trs += ["<w:tr>" + "".join(cell(str(c), w) for c, w in zip(r, widths)) + "</w:tr>" for r in rows]
            body.append(f'<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="{total}" w:type="dxa"/></w:tblPr>'
                        f"<w:tblGrid>{grid}</w:tblGrid>{''.join(trs)}</w:tbl>{_p('')}")
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{_W}"><w:body>{"".join(body)}'
           '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1247" w:bottom="1134" w:left="1247" w:header="708" w:footer="708" w:gutter="0"/></w:sectPr>'
           "</w:body></w:document>")
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
          '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>')
    doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>' + xesc(_clean_xml(title)) + "</dc:title><dc:creator>DocIntel</dc:creator></cp:coreProperties>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", _STYLES)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        z.writestr("docProps/core.xml", core)
    return buf.getvalue()


FORMATS = {
    "pdf": ("application/pdf", "pdf"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
    "md": ("text/markdown; charset=utf-8", "md"),
    "html": ("text/html; charset=utf-8", "html"),
}


def render(fmt: str, blocks, title: str) -> bytes:
    if fmt == "pdf":
        return to_pdf(blocks, title)
    if fmt == "docx":
        return to_docx(blocks, title)
    if fmt == "html":
        return to_html(blocks, title).encode("utf-8")
    return to_markdown(blocks).encode("utf-8")
