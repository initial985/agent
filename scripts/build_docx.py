"""把 Markdown 源稿转换成标准 .docx（OOXML），不依赖第三方库。

支持的 Markdown 子集：ATX 标题(#/##/###/####)、无序列表(- )、分隔线(---)、普通段落、行内 `code` 记号（按普通文本处理）。
"""

from __future__ import annotations

import html
import io
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "output" / "看山调解员Agent-产品说明与快速入门-20261206.md"
DST = ROOT / "output" / "看山调解员Agent-产品说明与快速入门-20261206.docx"

FONT = "微软雅黑"


def esc(text: str) -> str:
    return html.escape(text, quote=False)


def make_run(text: str, size: int, bold: bool = False, color: str | None = None) -> str:
    rpr = f'<w:rFonts w:eastAsia="{FONT}" w:ascii="{FONT}" w:hAnsi="{FONT}"/>'
    if bold:
        rpr += "<w:b/><w:bCs/>"
    rpr += f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'
    if color:
        rpr += f'<w:color w:val="{color}"/>'
    return f'<w:r><w:rPr>{rpr}</w:rPr><w:t xml:space="preserve">{esc(text)}</w:t></w:r>'


def make_para(text: str, kind: str) -> str:
    if kind == "h1":
        size, bold, color = 40, True, "1F2A44"
        ppr = '<w:pPr><w:jc w:val="center"/><w:spacing w:before="120" w:after="240" w:line="360" w:lineRule="auto"/></w:pPr>'
    elif kind == "h2":
        size, bold, color = 30, True, "2456A6"
        ppr = '<w:pPr><w:spacing w:before="240" w:after="120" w:line="320" w:lineRule="auto"/><w:outlineLvl w:val="0"/></w:pPr>'
    elif kind == "h3":
        size, bold, color = 24, True, "333333"
        ppr = '<w:pPr><w:spacing w:before="180" w:after="80" w:line="300" w:lineRule="auto"/><w:outlineLvl w:val="1"/></w:pPr>'
    elif kind == "li":
        size, bold, color = 22, False, None
        text = "• " + text
        ppr = '<w:pPr><w:spacing w:before="20" w:after="20" w:line="320" w:lineRule="auto"/><w:ind w:left="420" w:hanging="300"/></w:pPr>'
    else:
        size, bold, color = 22, False, None
        ppr = '<w:pPr><w:jc w:val="both"/><w:spacing w:before="60" w:after="60" w:line="340" w:lineRule="auto"/></w:pPr>'
    return f"<w:p>{ppr}{make_run(text, size, bold, color)}</w:p>"


def parse(md: str) -> list[str]:
    body: list[str] = []
    for raw in md.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.strip() == "---":
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", line)
        if m:
            level = len(m.group(1))
            body.append(make_para(m.group(2).strip(), f"h{min(level, 3)}"))
            continue
        if re.match(r"^\s*-\s+", line):
            body.append(make_para(re.sub(r"^\s*-\s+", "", line).strip(), "li"))
            continue
        body.append(make_para(line.strip(), "p"))
    return body


def build(md: str) -> bytes:
    body = "".join(parse(md))
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}"
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0"/>'
        "</w:sectPr></w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document)
    return buf.getvalue()


def main() -> None:
    md = SRC.read_text(encoding="utf-8")
    data = build(md)
    DST.write_bytes(data)
    print("生成:", DST, len(data), "字节")


if __name__ == "__main__":
    main()