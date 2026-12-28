"""Synthetic browser exports only. All imports use the temporary test library."""

import socket

import pytest

from conftest import make_entry
from designlib.cli import CODE_IMPORTERS, main
from designlib.core.index import save_and_index
from designlib.core.storage import iter_entries, load_entry

EXPORT = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>Bookmarks</TITLE><H1>Bookmarks</H1>
<DL><p>
    <DT><H3>Toolbar</H3>
    <DL><p>
        <DT><A HREF="https://example.org/cards?a=1&amp;b=2" ICON="data:image/png,ignored">Café &amp; Cards</A>
        <DD>Ignored description
        <DT><A HREF="http://www.example.org/CARDS/#top">Duplicate</A>
        <DT><A HREF="javascript:alert(1)">Ignored bookmarklet</A>
    </DL><p>
    <dt><a href="http://example.net/grid"></a>
</DL><p>"""


@pytest.fixture
def bookmarks(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("bookmark imports must not contact the network")

    monkeypatch.setattr(socket, "getaddrinfo", offline)
    monkeypatch.setattr(socket.socket, "connect", offline)
    path = tmp_path / "test bookmarks.html"
    path.write_text(EXPORT, encoding="utf-8")
    return path


def test_preview_then_apply(bookmarks, temp_library, capsys):
    args = ["import", "bookmarks", "--file", str(bookmarks)]
    main(args)
    preview = capsys.readouterr().out
    assert "Café & Cards" in preview and "example.net" in preview
    assert "2 new" in preview and "1 duplicate" in preview and "1 invalid" in preview
    assert "--apply" in preview and "javascript:" not in preview
    assert list(iter_entries()) == [] and not (temp_library / "index.db").exists()

    main([*args, "--apply"])
    assert "2 added" in capsys.readouterr().out
    cards, grid = sorted(iter_entries(), key=lambda entry: entry.title)
    assert cards.title == "Café & Cards" and cards.source == "example.org"
    assert cards.url == "https://example.org/cards?a=1&b=2"
    assert cards.license == "link-only" and cards.type == "screen"
    assert cards.code is None and cards.preview_image_url is None and cards.notes == ""
    assert grid.title == "example.net"
    assert (temp_library / "index.db").exists()
    main(["search", "--keyword", "Cards"])
    assert cards.id in capsys.readouterr().out

    main([*args, "--apply"])
    assert "0 added" in capsys.readouterr().out
    assert len(list(iter_entries())) == 2


def test_skip_existing_url_even_with_preview_and_limit_only_new(bookmarks, capsys):
    existing = make_entry(url="https://example.org/cards/", preview_image_url="https://example.org/pic",
                          favorite=True, notes="Keep me")
    save_and_index(existing)
    args = ["import", "bookmarks", "--file", str(bookmarks), "--limit", "1"]
    main(args)
    out = capsys.readouterr().out
    assert "example.net" in out and "Café" not in out
    main([*args, "--apply"])
    assert load_entry(existing.id) == existing
    assert len(list(iter_entries())) == 2


def test_same_page_in_two_folders_is_added_once(bookmarks, capsys):
    bookmarks.write_text("""<!DOCTYPE NETSCAPE-Bookmark-file-1>
        <DL><p>
            <DT><H3>Layouts</H3>
            <DL><p><DT><A HREF="https://example.org/grid">First</A></DL><p>
            <DT><H3>Inspiration</H3>
            <DL><p><DT><A HREF="https://example.org/grid">Second</A></DL><p>
        </DL><p>""", encoding="utf-8")
    args = ["import", "bookmarks", "--file", str(bookmarks)]
    main(args)
    preview = capsys.readouterr().out
    assert "1 new" in preview and "1 duplicate" in preview and "Second" not in preview
    assert not list(iter_entries())
    main([*args, "--apply"])
    main([*args, "--apply"])
    assert [entry.title for entry in iter_entries()] == ["First"]


def test_reject_unsafe_and_malformed_links(bookmarks, capsys):
    bad = [
        "", "/relative", "//example.org", "data:text/html,hi", "ftp://example.org",
        "file:///tmp/example", "mailto:hello@example.org", "java&#10;script:alert(1)",
        "https:///path", "http://[", "https://example.org:99999", "http://example.org:abc",
        "https://user:secret@example.org/", "http://example.org\\@localhost",
        "https://bad host.org", "http://example.org/\x1b[0m", "http://example.org/&#10;x",
        "http://localhost:8000", "http://host.local", "http://home.arpa", "http://[::ffff:127.0.0.1]",
        "http://127.1", "https://[::1]/", "http://192.168.1.2", "http://169.254.169.254/",
    ]
    links = "".join(f'<DT><A HREF="{url}">Hidden</A>' for url in bad)
    bookmarks.write_text(f"<DL>{links}</DL>", encoding="utf-8")
    main(["import", "bookmarks", "--file", str(bookmarks), "--apply"])
    out = capsys.readouterr().out
    assert f"{len(bad)} invalid" in out and "secret" not in out
    assert not list(iter_entries())


def test_limit_and_plain_text_preview(bookmarks, capsys):
    bookmarks.write_text(
        '<dl><dt><a href="https://example.org/a">A\x1b[31m <b>card</b></a>'
        '<dt><a href="https://example.org/b">Second</a></dl>', encoding="utf-8",
    )
    args = ["import", "bookmarks", "--file", str(bookmarks), "--limit", "1"]
    main(args)
    out = capsys.readouterr().out
    assert "card" in out and "\x1b" not in out and "Second" not in out
    main([*args, "--apply"])
    assert [entry.url for entry in iter_entries()] == ["https://example.org/a"]


def test_require_explicit_file_and_keep_import_all_separate(bookmarks):
    assert "bookmarks" not in CODE_IMPORTERS
    for args in (["bookmarks"], ["all", "--file", str(bookmarks)], ["all", "--apply"],
                 ["bookmarks", "--file", str(bookmarks), "--refresh"]):
        with pytest.raises(SystemExit) as stopped:
            main(["import", *args])
        assert stopped.value.code != 0


def test_bad_export_stops_before_writing(bookmarks, capsys):
    for data in (b"\xff", b'<a href="https://example.org">Ordinary page</a>', None):
        if data is None:
            bookmarks.unlink()
        else:
            bookmarks.write_bytes(data)
        with pytest.raises(SystemExit) as stopped:
            main(["import", "bookmarks", "--file", str(bookmarks), "--apply"])
        assert stopped.value.code == 1
        assert "Import stopped" in capsys.readouterr().err
        assert not list(iter_entries())
