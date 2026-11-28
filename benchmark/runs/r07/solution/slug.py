import re


def slugify(title):
    # Equally valid reading of the spec: characters that are not URL-safe ASCII are removed, not transliterated.
    words = re.sub(r"[^a-z0-9\s-]", "", title.lower()).split()
    return "-".join(words)
