"""Small HTML reader built on the standard library (no network, no JavaScript)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

_SKIP_TEXT = {"script", "style", "noscript", "template", "svg"}


@dataclass
class Doc:
    title: str = ""
    metas: dict[str, str] = field(default_factory=dict)
    h1: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    forms: int = 0
    form_fields: list[str] = field(default_factory=list)
    jsonld: list[Any] = field(default_factory=list)
    itemtypes: list[str] = field(default_factory=list)
    text: str = ""
    mailto: list[str] = field(default_factory=list)
    tel: list[str] = field(default_factory=list)
    # A viewport tag that only appears in page source (for example added by a script at load time).
    viewport_in_source: bool = False
    source_head: str = ""  # first part of the raw page source, lower case

    def ld_types(self) -> set[str]:
        out: set[str] = set()

        def walk(node: Any) -> None:
            if isinstance(node, dict):
                t = node.get("@type")
                if isinstance(t, str):
                    out.add(t)
                elif isinstance(t, list):
                    out.update(x for x in t if isinstance(x, str))
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)

        walk(self.jsonld)
        for it in self.itemtypes:
            out.add(it.rstrip("/").rsplit("/", 1)[-1])
        return out


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.doc = Doc()
        self._stack: list[str] = []
        self._in_title = False
        self._in_h1 = False
        self._h1_buf: list[str] = []
        self._in_ld = False
        self._ld_buf: list[str] = []
        self._text: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or a.get("http-equiv") or "").lower()
            if key:
                self.doc.metas[key] = a.get("content", "")
        elif tag == "h1":
            self._in_h1 = True
            self._h1_buf = []
        elif tag == "a":
            href = a.get("href", "").strip()
            if href.lower().startswith("mailto:"):
                self.doc.mailto.append(href[7:].split("?")[0])
            elif href.lower().startswith("tel:"):
                self.doc.tel.append(href[4:])
            elif href:
                self.doc.links.append(href)
        elif tag == "form":
            self.doc.forms += 1
        elif tag in ("input", "textarea", "select"):
            self.doc.form_fields.append(tag if tag != "input" else (a.get("type") or "text").lower())
        elif tag == "script":
            if a.get("type", "").lower() == "application/ld+json":
                self._in_ld = True
                self._ld_buf = []
        if "itemtype" in a:
            self.doc.itemtypes.extend(a["itemtype"].split())
        if tag in _SKIP_TEXT:
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "h1" and self._in_h1:
            self._in_h1 = False
            t = " ".join("".join(self._h1_buf).split())
            if t:
                self.doc.h1.append(t)
        elif tag == "script" and self._in_ld:
            self._in_ld = False
            raw = "".join(self._ld_buf).strip()
            try:
                self.doc.jsonld.append(json.loads(raw))
            except ValueError:
                if raw:
                    self.doc.jsonld.append({"@type": "_unparsed"})
        if tag in _SKIP_TEXT and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.doc.title += data
        if self._in_ld:
            self._ld_buf.append(data)
            return
        if self._in_h1:
            self._h1_buf.append(data)
        if not self._skip:
            self._text.append(data)


def parse_html(html: str) -> Doc:
    p = _Parser()
    try:
        p.feed(html)
        p.close()
    except Exception:  # noqa: S110 - a broken page still yields what was read
        pass
    d = p.doc
    d.title = " ".join(d.title.split())
    low = html.lower()
    d.source_head = low[:20000]
    d.viewport_in_source = 'name="viewport"' in low or "name='viewport'" in low or "name=viewport" in low
    d.text = re.sub(r"\s+", " ", " ".join(p._text)).strip()
    return d


EMAIL_RE = re.compile(r"\b[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b", re.I)
_BAD_EMAIL_END = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js")


def find_emails(doc: Doc) -> list[str]:
    found = [m.strip().lower() for m in doc.mailto] + [m.lower() for m in EMAIL_RE.findall(doc.text)]
    out: list[str] = []
    for e in found:
        if e.endswith(_BAD_EMAIL_END) or "example." in e or "sentry" in e or "wixpress" in e:
            continue
        if EMAIL_RE.fullmatch(e) and e not in out:
            out.append(e)
    return out
