"""
HTML and XSS Output Sanitizer — Production Grade
Protects against stored and reflected XSS by parsing and sanitizing user inputs.
"""
from __future__ import annotations

import urllib.parse
from html import escape
from html.parser import HTMLParser

# Allowed HTML elements and attributes for safe rendering
ALLOWED_TAGS = {
    "p", "strong", "em", "pre", "code", "a", "ul", "ol", "li",
    "br", "span", "h1", "h2", "h3", "h4", "h5", "h6", "div", "blockquote"
}

ALLOWED_ATTRIBUTES = {
    "a": {"href", "title", "target", "class"},
    "span": {"class"},
    "div": {"class"},
    "pre": {"class"},
    "code": {"class"},
}

GLOBAL_ALLOWED_ATTRIBUTES = {"title", "class"}

class HTMLSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.result: list[str] = []
        self.tag_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower in ALLOWED_TAGS:
            self.tag_stack.append(tag_lower)
            sanitized_attrs = []
            allowed_attrs = ALLOWED_ATTRIBUTES.get(tag_lower, GLOBAL_ALLOWED_ATTRIBUTES)
            for attr_name, attr_val in attrs:
                if attr_val is None:
                    continue
                attr_name_lower = attr_name.lower()
                if attr_name_lower in allowed_attrs or attr_name_lower in GLOBAL_ALLOWED_ATTRIBUTES:
                    if attr_name_lower.startswith("on"):
                        continue
                    if attr_name_lower == "href":
                        val_strip = attr_val.strip()
                        parsed = urllib.parse.urlparse(val_strip)
                        if parsed.scheme.lower() in ("javascript", "data", "vbscript"):
                            continue
                        # Prevent any obfuscated schemes
                        if any(s in val_strip.lower() for s in ("javascript:", "data:", "vbscript:")):
                            continue
                    sanitized_attrs.append(f'{attr_name_lower}="{escape(attr_val, quote=True)}"')
            
            # Enforce security attributes on external links
            if tag_lower == "a":
                has_target_blank = False
                has_rel = False
                for attr_name, attr_val in attrs:
                    if attr_name.lower() == "target" and attr_val and attr_val.lower() == "_blank":
                        has_target_blank = True
                    if attr_name.lower() == "rel":
                        has_rel = True
                if has_target_blank and not has_rel:
                    sanitized_attrs.append('rel="noopener noreferrer"')

            attr_str = f" {' '.join(sanitized_attrs)}" if sanitized_attrs else ""
            self.result.append(f"<{tag_lower}{attr_str}>")

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower in ALLOWED_TAGS:
            # Enforce tag balancing: if the tag is in the stack, close intermediate tags in proper order
            if tag_lower in self.tag_stack:
                while self.tag_stack and self.tag_stack[-1] != tag_lower:
                    unclosed_tag = self.tag_stack.pop()
                    self.result.append(f"</{unclosed_tag}>")
                if self.tag_stack:
                    self.tag_stack.pop()
                self.result.append(f"</{tag_lower}>")

    def handle_data(self, data: str) -> None:
        # Escape any text data within the tags
        self.result.append(escape(data))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower in ALLOWED_TAGS:
            sanitized_attrs = []
            allowed_attrs = ALLOWED_ATTRIBUTES.get(tag_lower, GLOBAL_ALLOWED_ATTRIBUTES)
            for attr_name, attr_val in attrs:
                if attr_val is None:
                    continue
                attr_name_lower = attr_name.lower()
                if attr_name_lower in allowed_attrs or attr_name_lower in GLOBAL_ALLOWED_ATTRIBUTES:
                    if attr_name_lower.startswith("on"):
                        continue
                    if attr_name_lower == "href":
                        val_strip = attr_val.strip()
                        parsed = urllib.parse.urlparse(val_strip)
                        if parsed.scheme.lower() in ("javascript", "data", "vbscript"):
                            continue
                        if any(s in val_strip.lower() for s in ("javascript:", "data:", "vbscript:")):
                            continue
                    sanitized_attrs.append(f'{attr_name_lower}="{escape(attr_val, quote=True)}"')
            attr_str = f" {' '.join(sanitized_attrs)}" if sanitized_attrs else ""
            self.result.append(f"<{tag_lower}{attr_str} />")

    def handle_comment(self, data: str) -> None:
        # Strip all HTML comments
        pass

def sanitize_html(html_content: str) -> str:
    """
    Sanitizes HTML content to remove any XSS vectors, leaving only allowed tags and attributes.
    Guarantees structural tag balance by closing any unclosed tags at EOF.
    """
    if not html_content:
        return ""
    parser = HTMLSanitizer()
    parser.feed(html_content)
    
    # Auto-close any unclosed tags remaining in the stack at end of document
    while parser.tag_stack:
        unclosed_tag = parser.tag_stack.pop()
        parser.result.append(f"</{unclosed_tag}>")
        
    return "".join(parser.result)
