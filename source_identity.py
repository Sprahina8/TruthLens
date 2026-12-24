"""Stable identifiers shared by local indexing, search results and comparisons."""
from hashlib import sha256
import re
import unicodedata
from urllib.parse import unquote, urlsplit


def fold(value):
    return unicodedata.normalize("NFKC", value or "").strip().casefold()


def canonical_doi(value):
    text = re.sub(r"^doi\s*:\s*", "", fold(value))
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    text = unquote(re.split(r"[?#]", text, maxsplit=1)[0]).casefold().rstrip(".,;。")
    if text.endswith(")"):
        excess = max(0, text.count(")") - text.count("("))
        text = text[:max(len(text.rstrip(")")), len(text) - excess)]
    return text if re.fullmatch(r"10\.\d{1,9}/\S+", text) else ""


def canonical_url(value):
    try:
        url = urlsplit((value or "").strip())
    except ValueError:
        return ""
    if url.scheme not in ("http", "https") or not url.hostname:
        return ""
    # Preserve case-sensitive paths, document IDs and per-paper PDF page anchors.
    query = "&".join(part for part in url.query.split("&")
                     if not part.casefold().startswith(("utm_", "fbclid=", "gclid=")))
    path = url.path.rstrip("/")
    if not (path or query or url.fragment):
        return ""
    return url.netloc.lower() + path + ("?" + query if query else "") + (
        "#" + url.fragment if url.fragment else "")


def text_key(text):
    # Keep mathematical signs, decimal points, case and word boundaries.
    text = " ".join(unicodedata.normalize("NFC", text).split())
    if " " in text:
        text = re.sub(r"(?<=[一-鿿]) (?=[一-鿿])", "", text)
    return sha256(text.encode()).hexdigest()


def keys_for(record, text=""):
    keys = set(getattr(record, "aliases", ()))
    if record.identifier:
        keys.add(("id", record.provider, record.identifier))
    for value in (record.doi, record.identifier, record.url):
        if doi := canonical_doi(value):
            keys.add(("doi", doi))
    if url := canonical_url(record.url):
        keys.add(("url", url))
    # Short abstracts, boilerplate and snippets may be shared by unrelated works.
    if len(text) >= 1200:
        keys.add(("body", text_key(text)))
    return keys


def groups(items, keys_for_item):
    """Connect aliases transitively, preserving original order within and across groups."""
    parents, owners = [], {}

    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    for i, item in enumerate(items):
        parents.append(i)
        for key in keys_for_item(item):
            parents[root(owners.setdefault(key, i))] = i
    result = {}
    for i, item in enumerate(items):
        result.setdefault(root(i), []).append(item)
    return result.values()
