import re

def split_items(raw_value: str) -> list[str]:
    if not raw_value.strip():
        return []

    if ";" in raw_value:
        parts = raw_value.split(";")
    else:
        parts = raw_value.split(",")

    return [part.strip() for part in parts if part.strip()]

def normalize_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()

def indefinite_article(phrase: str) -> str:
    return "an" if phrase[:1].lower() in {"a", "e", "i", "o", "u"} else "a"
