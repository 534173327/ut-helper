"""Markdown -> HTML export (lightweight, no external service)."""

from __future__ import annotations

from pathlib import Path

import markdown as _md


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
body {{ max-width: 860px; margin: 2em auto; padding: 0 1em; font-family: -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; line-height: 1.6; color: #24292f; }}
pre {{ background: #f6f8fa; padding: 12px 16px; border-radius: 6px; overflow: auto; }}
code {{ background: #f6f8fa; padding: 2px 4px; border-radius: 4px; font-size: 0.95em; }}
pre code {{ background: transparent; padding: 0; }}
h1, h2, h3 {{ border-bottom: 1px solid #eaecef; padding-bottom: 0.3em; }}
a {{ color: #0969da; }}
blockquote {{ color: #57606a; border-left: 4px solid #d0d7de; padding: 0 1em; }}
table {{ border-collapse: collapse; }}
th, td {{ border: 1px solid #d0d7de; padding: 6px 12px; }}
</style>
</head>
<body>
{body}
</body>
</html>
"""


def md_to_html(md_text: str, title: str = "ut-helper") -> str:
    body = _md.markdown(md_text, extensions=["fenced_code", "tables", "toc"])
    return HTML_TEMPLATE.format(title=title, body=body)


def md_file_to_html_file(md_path: Path) -> Path:
    md_text = md_path.read_text(encoding="utf-8")
    html = md_to_html(md_text, title=md_path.stem)
    out = md_path.with_suffix(".html")
    out.write_text(html, encoding="utf-8")
    return out
