"""Preview or save link-only references from a local Netscape bookmark export."""

import hashlib
import ipaddress
import re
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from pydantic import AnyHttpUrl

from designlib.core.dedupe import normalise_url
from designlib.core.fetch import source_name
from designlib.core.index import rebuild_index
from designlib.core.schema import LINK_ONLY, Entry
from designlib.core.storage import entry_path, iter_entries, save_entry
from designlib.importers.common import ImportStopped


def web_url(url: str) -> bool:
    """Check the written address offline. Never resolve names or follow links."""
    if not url.isprintable() or re.search(r'[\s\\<>"`]', url):
        return False
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False
        if "@" in parts.netloc or "%" in parts.netloc or parts.netloc.endswith(":"):
            return False
        # Browser-style parsing also expands unusual IPv4 forms such as 127.1.
        parsed = AnyHttpUrl(url)
        host = parsed.host
        if not host or parsed.port == 0:
            return False
    except ValueError:
        return False

    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        host = host.removesuffix(".")
        return (
            "." in host and len(host) <= 253 and host != "home.arpa"
            and not host.endswith((".localhost", ".local", ".internal", ".home.arpa"))
            and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                    for label in host.split("."))
        )
    return address.is_global and not address.is_multicast


def run(path: Path, limit: int = 0, apply: bool = False) -> str:
    """Count new links in file order and write only on explicit request."""
    try:
        if not path.is_file():
            raise ImportStopped("expected a local bookmark HTML file")
        html = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as error:
        raise ImportStopped("could not read the bookmark file as UTF-8") from error

    root = BeautifulSoup(html, "html.parser").find("dl")
    if root is None:
        raise ImportStopped("expected a browser bookmark HTML export")

    # A bookmark points to a page, even when an existing entry also has code or an image.
    seen = {normalise_url(entry.url) for entry in iter_entries() if entry.url}
    pending = []
    duplicates = invalid = 0
    for link in root.find_all("a"):
        if link.parent.name != "dt":
            continue
        url = link.get("href", "")
        if not web_url(url):
            invalid += 1
            continue
        key = normalise_url(url)
        entry_id = "bookmark-" + hashlib.sha256(key.encode()).hexdigest()[:20]
        if key in seen or entry_path(entry_id).exists():
            duplicates += 1
            continue
        seen.add(key)
        source = source_name(url)
        title = " ".join(link.get_text().split())
        title = "".join(char for char in title if char.isprintable()) or source
        pending.append(Entry(id=entry_id, title=title, source=source, url=url,
                             license=LINK_ONLY, type="screen", tags=["bookmark"]))
        if limit and len(pending) >= limit:
            break

    counts = f"{duplicates} duplicate{'s' if duplicates != 1 else ''}, {invalid} invalid"
    if not apply:
        for entry in pending:
            print(f"  {entry.source}  {entry.title}")
        return f"bookmarks preview: {len(pending)} new, {counts}. Run with --apply to save."

    if pending:
        for entry in pending:
            save_entry(entry)
        rebuild_index()
    return f"bookmarks: {len(pending)} added, {counts}"
