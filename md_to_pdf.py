from __future__ import annotations

import argparse
import html
import re
import tempfile
from datetime import date
from pathlib import Path

import markdown
from playwright.sync_api import sync_playwright
from pygments.formatters import HtmlFormatter


DEFAULT_CSS = """
@page {
  size: A4;
  margin: 22mm 18mm 22mm 18mm;
}

* {
  box-sizing: border-box;
}

html {
  background: #ffffff;
}

body {
  font-family: Arial, "Segoe UI", sans-serif;
  font-size: 11pt;
  line-height: 1.55;
  color: #202124;
  background: #ffffff;
  margin: 0;
}

main {
  width: 100%;
}

/* ================= Cover / Introduction Page ================= */

.cover-page {
  height: calc(297mm - 44mm);
  position: relative;
  page-break-after: always;
  break-after: page;
}

.cover-logo-wrap {
  position: absolute;
  top: 0;
  right: 0;
  text-align: right;
}

.cover-logo {
  max-width: 44mm;
  max-height: 26mm;
  object-fit: contain;
}

.cover-title-wrap {
  position: absolute;
  top: 42%;
  left: 0;
  right: 0;
  transform: translateY(-50%);
  text-align: center;
}

.cover-title {
  font-size: 30pt;
  font-weight: 700;
  line-height: 1.2;
  color: #111827;
  margin: 0 auto;
  max-width: 165mm;
}

.cover-subtitle {
  margin-top: 14px;
  font-size: 14pt;
  line-height: 1.35;
  color: #4b5563;
}

.cover-meta {
  position: absolute;
  left: 0;
  bottom: 0;
  font-size: 10.5pt;
  color: #111827;
}

.cover-meta table {
  width: auto;
  border-collapse: collapse;
  margin: 0;
  font-size: 10.5pt;
}

.cover-meta td {
  border: none;
  padding: 3px 14px 3px 0;
}

.cover-meta-label {
  font-weight: 700;
  color: #374151;
}

/* ================= Table of Contents Page ================= */

.toc-page {
  page-break-after: always;
  break-after: page;
}

.toc-page h1 {
  font-size: 24pt;
  border-bottom: 1px solid #d1d5db;
  padding-bottom: 8px;
  margin-top: 0;
}

.toc-list {
  list-style: none;
  padding-left: 0;
  margin-top: 20px;
}

.toc-list li {
  margin-bottom: 9px;
}

.toc-row {
  display: flex;
  align-items: baseline;
  width: 100%;
  gap: 8px;
}

.toc-title {
  color: #111827;
  text-decoration: none;
}

.toc-dots {
  flex: 1;
  border-bottom: 1px dotted #9ca3af;
  transform: translateY(-3px);
}

.toc-page-number {
  min-width: 24px;
  text-align: right;
  color: #374151;
}

.toc-level-1 {
  font-weight: 700;
  font-size: 12pt;
  margin-top: 12px;
}

.toc-level-2 {
  padding-left: 14px;
  font-size: 10.8pt;
}

.toc-level-3 {
  padding-left: 28px;
  font-size: 10pt;
  color: #374151;
}

.toc-level-4,
.toc-level-5,
.toc-level-6 {
  padding-left: 42px;
  font-size: 9.5pt;
  color: #4b5563;
}

/* ================= Markdown Content ================= */

h1, h2, h3, h4, h5, h6 {
  color: #111827;
  line-height: 1.25;
  margin-top: 1.4em;
  margin-bottom: 0.55em;
  break-after: avoid;
  page-break-after: avoid;
}

h1 {
  font-size: 25pt;
  border-bottom: 1px solid #d1d5db;
  padding-bottom: 8px;
}

h2 {
  font-size: 18pt;
  border-bottom: 1px solid #e5e7eb;
  padding-bottom: 5px;
}

h3 {
  font-size: 14pt;
}

h4 {
  font-size: 12.5pt;
}

p {
  margin: 0 0 0.85em;
}

a {
  color: #0645ad;
  text-decoration: none;
}

ul, ol {
  margin-top: 0.4em;
  margin-bottom: 0.9em;
}

li {
  margin-bottom: 0.25em;
}

table {
  width: 100%;
  border-collapse: collapse;
  margin: 1em 0;
  font-size: 9.5pt;
  page-break-inside: auto;
}

thead {
  display: table-header-group;
}

tr {
  page-break-inside: avoid;
  break-inside: avoid;
}

th, td {
  border: 1px solid #d1d5db;
  padding: 7px 9px;
  vertical-align: top;
}

th {
  background: #f3f4f6;
  font-weight: 700;
}

pre {
  background: #f6f8fa;
  border: 1px solid #d0d7de;
  border-radius: 5px;
  padding: 11px 13px;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
  font-size: 9pt;
  line-height: 1.45;
  page-break-inside: avoid;
  break-inside: avoid;
}

code {
  font-family: Consolas, "Courier New", monospace;
  font-size: 0.92em;
  background: #f6f8fa;
  padding: 1px 4px;
  border-radius: 3px;
}

pre code {
  background: transparent;
  padding: 0;
}

blockquote {
  border-left: 4px solid #d1d5db;
  margin: 1em 0;
  padding: 0.25em 1em;
  color: #4b5563;
  background: #f9fafb;
}

img {
  max-width: 100%;
  height: auto;
}

hr {
  border: none;
  border-top: 1px solid #d1d5db;
  margin: 2em 0;
}

.page-break {
  break-before: page;
  page-break-before: always;
}

/* Mermaid diagram styling */
.mermaid {
  display: block;
  width: 100%;
  max-width: 100%;
  margin: 18px auto;
  text-align: center;
  page-break-inside: avoid;
  break-inside: avoid;
  background: #ffffff;
}

.mermaid svg {
  max-width: 100%;
  height: auto;
}

.mermaid-error {
  border: 1px solid #dc2626;
  background: #fef2f2;
  color: #991b1b;
  padding: 12px;
  white-space: pre-wrap;
  font-family: Consolas, "Courier New", monospace;
  font-size: 9pt;
}

@media print {
  body {
    print-color-adjust: exact;
    -webkit-print-color-adjust: exact;
  }
}
"""


def read_text_file(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def preprocess_mermaid_blocks(markdown_text: str) -> str:
    """
    Convert fenced Mermaid blocks into raw HTML blocks.

    Input Markdown:

        ```mermaid
        graph LR
            A --> B
        ```

    Output HTML:

        <div class="mermaid">
        graph LR
            A --> B
        </div>

    Python-Markdown normally treats Mermaid as a code block.
    This preprocessing step allows Mermaid.js to render it as a diagram.
    """

    pattern = re.compile(
        r"```mermaid\s*\n(.*?)\n```",
        re.DOTALL | re.IGNORECASE,
    )

    def replace(match: re.Match[str]) -> str:
        mermaid_code = match.group(1).strip()
        escaped_code = html.escape(mermaid_code)

        return f"""

<div class="mermaid">
{escaped_code}
</div>

"""

    return pattern.sub(replace, markdown_text)


def build_cover_page_html(
    title: str,
    subtitle: str,
    logo_path: Path | None,
    created_by: str,
    reviewed_by: str,
    doc_date: str,
) -> str:
    safe_title = html.escape(title)
    safe_subtitle = html.escape(subtitle)
    safe_created_by = html.escape(created_by)
    safe_reviewed_by = html.escape(reviewed_by)
    safe_doc_date = html.escape(doc_date)

    logo_html = ""

    if logo_path:
        logo_uri = logo_path.resolve().as_uri()
        logo_html = f"""
        <div class="cover-logo-wrap">
          <img class="cover-logo" src="{html.escape(logo_uri)}" alt="Logo">
        </div>
        """

    subtitle_html = ""
    if subtitle:
        subtitle_html = f"""<div class="cover-subtitle">{safe_subtitle}</div>"""

    return f"""
<section class="cover-page">
  {logo_html}

  <div class="cover-title-wrap">
    <div class="cover-title">{safe_title}</div>
    {subtitle_html}
  </div>

  <div class="cover-meta">
    <table>
      <tr>
        <td class="cover-meta-label">Created by</td>
        <td>{safe_created_by}</td>
      </tr>
      <tr>
        <td class="cover-meta-label">Reviewed by</td>
        <td>{safe_reviewed_by}</td>
      </tr>
      <tr>
        <td class="cover-meta-label">Date</td>
        <td>{safe_doc_date}</td>
      </tr>
    </table>
  </div>
</section>
"""


def strip_html_tags(value: str) -> str:
    value = re.sub(r"<[^>]+>", "", value)
    return html.unescape(value).strip()


def extract_toc_items_from_html(
    html_body: str,
    max_depth: int = 3,
) -> list[dict[str, str | int]]:
    """
    Build TOC items from the final Markdown-generated HTML.

    This function does not modify Markdown source.
    That is intentional because modifying Markdown before conversion can break
    fenced code blocks such as ```python.
    """

    heading_pattern = re.compile(
        r"<h([1-6])\s+[^>]*id=\"([^\"]+)\"[^>]*>(.*?)</h\1>",
        re.IGNORECASE | re.DOTALL,
    )

    toc_items: list[dict[str, str | int]] = []

    for match in heading_pattern.finditer(html_body):
        level = int(match.group(1))

        if level > max_depth:
            continue

        anchor = match.group(2)
        heading_html = match.group(3)
        heading_text = strip_html_tags(heading_html)

        if not heading_text:
            continue

        toc_items.append(
            {
                "level": level,
                "anchor": anchor,
                "text": heading_text,
            }
        )

    return toc_items


def build_toc_page_html(toc_items: list[dict[str, str | int]]) -> str:
    if not toc_items:
        return """
<section class="toc-page">
  <h1>Table of Contents</h1>
  <p>No headings found in the Markdown document.</p>
</section>
"""

    rows: list[str] = []

    for item in toc_items:
        level = int(item["level"])
        anchor = html.escape(str(item["anchor"]), quote=True)
        text = html.escape(str(item["text"]))

        rows.append(
            f"""
            <li class="toc-level-{level}">
              <div class="toc-row">
                <a class="toc-title" href="#{anchor}">{text}</a>
                <span class="toc-dots"></span>
                <span class="toc-page-number" data-target-id="{anchor}">--</span>
              </div>
            </li>
            """
        )

    return f"""
<section class="toc-page">
  <h1>Table of Contents</h1>
  <ul class="toc-list">
    {"".join(rows)}
  </ul>
</section>
"""


def build_html(
    markdown_text: str,
    title: str,
    subtitle: str,
    logo_path: Path | None,
    created_by: str,
    reviewed_by: str,
    doc_date: str,
    extra_css: str = "",
) -> str:
    markdown_text = preprocess_mermaid_blocks(markdown_text)

    pygments_css = HtmlFormatter(style="default").get_style_defs(".codehilite")

    html_body = markdown.markdown(
        markdown_text,
        extensions=[
            "extra",
            "toc",
            "tables",
            "fenced_code",
            "codehilite",
            "footnotes",
            "sane_lists",
            "smarty",
            "attr_list",
            "md_in_html",
        ],
        extension_configs={
            "codehilite": {
                "guess_lang": False,
                "use_pygments": True,
            },
            "toc": {
                "permalink": False,
                "toc_depth": "1-3",
            },
        },
        output_format="html5",
    )

    safe_title = html.escape(title)

    cover_html = build_cover_page_html(
        title=title,
        subtitle=subtitle,
        logo_path=logo_path,
        created_by=created_by,
        reviewed_by=reviewed_by,
        doc_date=doc_date,
    )

    toc_items = extract_toc_items_from_html(
        html_body=html_body,
        max_depth=3,
    )
    toc_html = build_toc_page_html(toc_items)

    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>{safe_title}</title>
  <style>
    {DEFAULT_CSS}
    {pygments_css}
    {extra_css}
  </style>
</head>
<body>
  <main>
    {cover_html}

    {toc_html}

    {html_body}
  </main>


    <script type="module">
        import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.esm.min.mjs";

        window.__MERMAID_RENDERED__ = false;

        mermaid.initialize({{
        startOnLoad: false,
        theme: "default",
        securityLevel: "loose",
        flowchart: {{
            useMaxWidth: true,
            htmlLabels: true
        }}
        }});

        try {{
        await mermaid.run({{
            querySelector: ".mermaid"
        }});

        window.__MERMAID_RENDERED__ = true;
        }} catch (error) {{
        console.error("Mermaid render failed:", error);

        const diagrams = document.querySelectorAll(".mermaid");
        diagrams.forEach((diagram) => {{
            const originalText = diagram.textContent || "";
            diagram.classList.add("mermaid-error");
            diagram.textContent = "Mermaid render failed:\\n\\n" + originalText;
        }});

        window.__MERMAID_RENDERED__ = true;
        }}
    </script>

  <script>
    window.__MATHJAX_RENDERED__ = false;

    window.MathJax = {{
      tex: {{
        inlineMath: [["$", "$"], ["\\\\(", "\\\\)"]],
        displayMath: [["$$", "$$"], ["\\\\[", "\\\\]"]]
      }},
      svg: {{
        fontCache: "global"
      }},
      startup: {{
        pageReady: () => {{
          return MathJax.startup.defaultPageReady().then(() => {{
            window.__MATHJAX_RENDERED__ = true;
          }});
        }}
      }}
    }};
  </script>

  <script
    src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-svg.js"
    onerror="window.__MATHJAX_RENDERED__ = true;"
  ></script>


</body>
</html>
"""


def populate_toc_page_numbers(page) -> None:
    """
    Fill TOC page numbers after Mermaid and MathJax have rendered.

    This does not modify document content.
    It only replaces -- in the TOC with calculated page numbers.
    """

    page.evaluate(
        """
        () => {
          const pageHeightPx = 1122.52;

          document.querySelectorAll(".toc-page-number").forEach((span) => {
            const targetId = span.getAttribute("data-target-id");
            const target = document.getElementById(targetId);

            if (!target) {
              span.textContent = "?";
              return;
            }

            const rect = target.getBoundingClientRect();
            const absoluteTop = rect.top + window.scrollY;
            const pageNumber = Math.floor(absoluteTop / pageHeightPx) + 1;

            span.textContent = String(pageNumber);
          });
        }
        """
    )


def convert_markdown_to_pdf(
    input_md: Path,
    output_pdf: Path,
    title: str,
    subtitle: str,
    logo_path: Path | None = None,
    created_by: str = "",
    reviewed_by: str = "",
    doc_date: str = "",
    css_path: Path | None = None,
) -> None:
    if not input_md.exists():
        raise FileNotFoundError(f"Input Markdown file not found: {input_md}")

    if input_md.suffix.lower() not in {".md", ".markdown"}:
        raise ValueError(f"Input file must be a Markdown file: {input_md}")

    if logo_path and not logo_path.exists():
        raise FileNotFoundError(f"Logo file not found: {logo_path}")

    extra_css = ""
    if css_path:
        if not css_path.exists():
            raise FileNotFoundError(f"CSS file not found: {css_path}")
        extra_css = read_text_file(css_path)

    if not doc_date:
        doc_date = date.today().isoformat()

    markdown_text = read_text_file(input_md)

    html_document = build_html(
        markdown_text=markdown_text,
        title=title,
        subtitle=subtitle,
        logo_path=logo_path,
        created_by=created_by,
        reviewed_by=reviewed_by,
        doc_date=doc_date,
        extra_css=extra_css,
    )

    output_pdf.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp_dir:
        temp_dir = Path(tmp_dir)
        html_path = temp_dir / "document.html"
        html_path.write_text(html_document, encoding="utf-8")

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(
                viewport={
                    "width": 1240,
                    "height": 1754,
                }
            )

            page.goto(
                html_path.resolve().as_uri(),
                wait_until="networkidle",
            )

            # Wait for Mermaid diagrams to render before printing the PDF.
            # If there are no Mermaid blocks, this still completes because the
            # script sets window.__MERMAID_RENDERED__ to true.
            page.wait_for_function(
                "window.__MERMAID_RENDERED__ === true",
                timeout=30000,
            )

            page.wait_for_function(
                "window.__MATHJAX_RENDERED__ === true",
                timeout=30000,
            )

            # Allow MathJax SVGs and Mermaid SVGs to settle in layout,
            # then populate TOC page numbers.
            page.wait_for_timeout(300)
            populate_toc_page_numbers(page)

            page.pdf(
                path=str(output_pdf),
                format="A4",
                print_background=True,
                prefer_css_page_size=True,
                display_header_footer=True,
                header_template="<div></div>",
                footer_template="""
                <div style="width:100%; font-size:9px; color:#666; text-align:center; padding-bottom:4px;">
                  Page <span class="pageNumber"></span> of <span class="totalPages"></span>
                </div>
                """,
                margin={
                    "top": "0mm",
                    "right": "0mm",
                    "bottom": "0mm",
                    "left": "0mm",
                },
            )

            browser.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert Markdown to a professional PDF with cover page, TOC, Mermaid, and MathJax support."
    )

    parser.add_argument(
        "input",
        type=Path,
        help="Path to input Markdown file.",
    )

    parser.add_argument(
        "output",
        type=Path,
        help="Path to output PDF file.",
    )

    parser.add_argument(
        "--title",
        default="Document",
        help="Title shown on the first page and PDF metadata.",
    )

    parser.add_argument(
        "--subtitle",
        default="",
        help="Optional subtitle shown below the title on the first page.",
    )

    parser.add_argument(
        "--logo",
        type=Path,
        default=None,
        help="Optional logo image path for the top-right of the first page.",
    )

    parser.add_argument(
        "--created-by",
        default="",
        help="Created by value shown on the first page.",
    )

    parser.add_argument(
        "--reviewed-by",
        default="",
        help="Reviewed by value shown on the first page.",
    )

    parser.add_argument(
        "--doc-date",
        default=date.today().isoformat(),
        help="Document date shown on the first page.",
    )

    parser.add_argument(
        "--css",
        type=Path,
        default=None,
        help="Optional CSS file to override or extend default styling.",
    )

    return parser.parse_args()


def main() -> None:
    args = parse_args()

    convert_markdown_to_pdf(
        input_md=args.input,
        output_pdf=args.output,
        title=args.title,
        subtitle=args.subtitle,
        logo_path=args.logo,
        created_by=args.created_by,
        reviewed_by=args.reviewed_by,
        doc_date=args.doc_date,
        css_path=args.css,
    )

    print(f"PDF generated successfully: {args.output}")


if __name__ == "__main__":
    main()