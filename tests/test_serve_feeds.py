"""Unit tests for serve_feeds filtering logic (no network)."""

import xml.etree.ElementTree as ET

import serve_feeds as sf

ATOM_NS = "{http://www.w3.org/2005/Atom}"

ATOM_FEED = """<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="fr">
  <id>https://example.com/feed</id>
  <title>Test</title>
  <entry>
    <id>1</id>
    <title>Intelligence artificielle pour la santé</title>
    <content>Un texte de contenu intéressant.</content>
  </entry>
  <entry>
    <id>2</id>
    <title>Autre nouvelle</title>
    <content>Quelque chose d'autre.</content>
  </entry>
</feed>
"""

RSS_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Test RSS</title>
    <item><title>Intelligence artificielle</title><description>Un sujet</description></item>
    <item><title>Autre sujet</title><description>Texte</description></item>
  </channel>
</rss>
"""


def test_strip_accents():
    assert sf._strip_accents("éàçù") == "eacu"
    assert sf._strip_accents("") == ""
    assert sf._strip_accents(None) == ""


def test_normalize():
    assert sf._normalize("CAFÉ À Paris") == "cafe a paris"


def test_filter_atom_matches_all_words():
    out = sf.filter_feed_content(ATOM_FEED, "intelligence artificielle")
    root = ET.fromstring(out)
    entries = root.findall(ATOM_NS + "entry")
    assert len(entries) == 1
    title_el = entries[0].find(ATOM_NS + "title")
    assert title_el is not None and title_el.text is not None
    assert "Intelligence artificielle" in title_el.text


def test_filter_atom_accent_insensitive():
    out = sf.filter_feed_content(ATOM_FEED, "sante")
    root = ET.fromstring(out)
    entries = root.findall(ATOM_NS + "entry")
    # "santé" matches "sante" after accent stripping.
    assert len(entries) == 1


def test_filter_atom_no_match_is_still_a_valid_feed():
    out = sf.filter_feed_content(ATOM_FEED, "introuvablexyz")
    root = ET.fromstring(out)
    assert root.tag == ATOM_NS + "feed"
    assert root.findall(ATOM_NS + "entry") == []
    assert root.find(ATOM_NS + "title") is not None


def test_filter_no_query_returns_original():
    assert sf.filter_feed_content(ATOM_FEED, "") == ATOM_FEED


def test_filter_rss_matches():
    out = sf.filter_feed_content(RSS_FEED, "intelligence")
    root = ET.fromstring(out)
    channel = root.find("channel")
    assert channel is not None
    items = channel.findall("item")
    assert len(items) == 1
    title_el = items[0].find("title")
    assert title_el is not None and title_el.text is not None
    assert "Intelligence artificielle" in title_el.text


# --------------------------------------------------------------------- search syntax

TITLES = {
    "1": ("Développement IA pour analyse de données HYDRO", ""),
    "2": ("Licences d'utilisation du logiciel WIKIT à base d'IA pour l'assistance MF2", ""),
    "3": ("2025_HAB_Gants de combat IA, gants grand froid", ""),
    "4": ("Maintenance préventive des installations HNIA Percy", ""),
    "5": ("Nettoyage des locaux sociaux", "Un marché de SOCIAL"),
    "6": ("Projet d'intelligence artificielle", "Traitement de données"),
    "7": ("Formation à l'intelligence artificielle", ""),
    "8": ("Travaux de voirie", "Une solution (IA) de gestion"),
    "9": ("Marchés de maintenance", "Des prix et des marchés"),
}


def _feed(entries=TITLES):
    body = "".join(
        f"<entry><id>urn:{i}</id><title>{t}</title><summary>{c}</summary></entry>"
        for i, (t, c) in entries.items()
    )
    return (
        "<?xml version='1.0' encoding='UTF-8'?>"
        f'<feed xmlns="http://www.w3.org/2005/Atom"><id>f</id><title>F</title>{body}</feed>'
    )


def _entry_id(entry: ET.Element) -> str:
    el = entry.find(ATOM_NS + "id")
    assert el is not None and el.text is not None
    return el.text


def _ids(q, feed=None):
    out = sf.filter_feed_content(feed or _feed(), q)
    return [
        _entry_id(e).removeprefix("urn:") for e in ET.fromstring(out).findall(ATOM_NS + "entry")
    ]


def test_search_phrase_and_implicit_and():
    assert _ids("intelligence artificielle") == ["6", "7"]
    assert _ids('"intelligence artificielle"') == ["6", "7"]
    # a phrase is contiguous, bare words are not
    assert _ids('"artificielle intelligence"') == []
    assert _ids("artificielle intelligence") == ["6", "7"]


def test_search_or_is_a_union():
    base = _ids("intelligence artificielle")
    with_or = _ids("intelligence artificielle OR IA")
    assert set(base) < set(with_or)
    assert set(with_or) == {"1", "2", "3", "6", "7", "8"}


def test_search_short_word_matches_whole_word_only():
    ids = _ids("IA")
    assert {"1", "2", "3", "8"} == set(ids)  # "d'IA", "IA,", "(IA)" match
    assert "4" not in ids  # HNIA
    assert "5" not in ids  # SOCIAL / sociaux


def test_search_exclusion():
    assert set(_ids("intelligence artificielle -formation")) == {"6"}
    assert set(_ids("IA -formation -hydro")) == {"2", "3", "8"}
    assert "4" in _ids("-formation")  # exclusion alone keeps the rest


def test_search_groups_combine_or_and_and():
    assert _ids('(IA OR "intelligence artificielle") AND données') == ["1", "6"]
    # AND binds tighter than OR
    assert set(_ids("hydro OR gants AND froid")) == {"1", "3"}


def test_search_prefix():
    assert set(_ids("maint*")) == {"4", "9"}
    assert _ids("zzz*") == []


def test_search_case_accents_and_plural_insensitive():
    assert "9" in _ids("MARCHE")  # marchés
    assert "9" in _ids("marches")
    assert _ids("developpement") == ["1"]
    assert "7" in _ids("formations")


def test_search_fields():
    assert _ids("title:solution") == []
    assert _ids("content:solution") == ["8"]
    assert set(_ids("title:(IA OR hydro)")) == {"1", "2", "3"}
    assert _ids('content:"traitement de données"') == ["6"]
    # no field: both title and content are searched
    assert _ids("données") == ["1", "6"]


def test_search_keeps_entries_untouched_and_ids_stable():
    full = ET.fromstring(_feed())
    filtered = ET.fromstring(sf.filter_feed_content(_feed(), "IA"))
    by_id = {_entry_id(e): ET.tostring(e) for e in full.findall(ATOM_NS + "entry")}
    kept = filtered.findall(ATOM_NS + "entry")
    assert kept
    for e in kept:
        assert ET.tostring(e) == by_id[_entry_id(e)]


def test_search_blank_query_returns_original():
    assert sf.filter_feed_content(_feed(), "   ") == _feed()


def test_search_output_is_valid_atom_with_default_namespace():
    out = sf.filter_feed_content(_feed(), "hydro")
    assert out.startswith("<?xml")
    assert "<feed xmlns=" in out  # not ns0:feed


def test_search_invalid_queries_raise():
    import pytest

    for bad in [
        '"abc',
        "(IA",
        "IA)",
        "IA OR",
        "OR IA",
        "IA OR OR x",
        "()",
        "-",
        "- IA",
        "***",
        "title:",
        "x" * 501,
    ]:
        with pytest.raises(sf.QuerySyntaxError):
            sf.filter_feed_content(_feed(), bad)


def test_search_lowercase_or_is_an_ordinary_word():
    assert _ids("or") == []  # the French word, not an operator


def test_get_feed_400_on_invalid_query_and_full_feed_on_blank():
    resp = sf.get_feed(_feed(), q="(IA")
    assert resp.status_code == 400
    assert b"Invalid search query" in resp.body
    for blank in (None, "", "  "):
        ok = sf.get_feed(_feed(), q=blank)
        assert ok.status_code == 200
        assert ok.body.decode() == _feed()


def test_get_feed_filters_with_utf8_and_encoded_spaces():
    # FastAPI hands us the decoded value, so %20 and a plain space are the same query.
    a = sf.get_feed(_feed(), q="intelligence artificielle OR IA")
    assert a.status_code == 200
    assert b"urn:1" in a.body and b"urn:6" in a.body and b"urn:4" not in a.body


def test_rss_search_uses_same_engine():
    out = sf.filter_feed_content(RSS_FEED, "title:intelligence OR autre")
    assert len(_channel(out).findall("item")) == 2


def _channel(xml: str) -> ET.Element:
    channel = ET.fromstring(xml).find("channel")
    assert channel is not None
    return channel


# --------------------------------------------------------------------- /health


def _health_setup(monkeypatch, tmp_path, *, age_hours=1.0, content=None):
    import os
    import time

    content = _feed() if content is None else content
    files = {}
    for name in ("bpi", "gnius", "idf", "projet-achat"):
        path = tmp_path / f"{name}.xml"
        path.write_text(content, encoding="utf-8")
        mtime = time.time() - age_hours * 3600
        os.utime(path, (mtime, mtime))
        files[name] = str(path)
    monkeypatch.setattr(sf, "FEED_FILES", files)
    return files


def test_health_ok_when_all_feeds_fresh_and_non_empty(monkeypatch, tmp_path):
    _health_setup(monkeypatch, tmp_path, age_hours=1)
    report = sf.feed_health()
    assert report["status"] == "ok"
    assert all(f["ok"] and f["entries"] == len(TITLES) for f in report["feeds"].values())


def test_health_flags_a_stale_feed(monkeypatch, tmp_path):
    files = _health_setup(monkeypatch, tmp_path, age_hours=1)
    import os
    import time

    old = time.time() - 30 * 3600
    os.utime(files["idf"], (old, old))
    report = sf.feed_health()
    assert report["status"] == "unhealthy"
    assert report["feeds"]["idf"]["ok"] is False
    assert "stale" in report["feeds"]["idf"]["problem"]
    assert report["feeds"]["bpi"]["ok"] is True


def test_health_flags_an_empty_feed_even_if_fresh(monkeypatch, tmp_path):
    empty = '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><id>x</id></feed>'
    _health_setup(monkeypatch, tmp_path, age_hours=0.1, content=empty)
    report = sf.feed_health()
    assert report["status"] == "unhealthy"
    assert "no entries" in report["feeds"]["bpi"]["problem"]


def test_health_flags_a_missing_file(monkeypatch, tmp_path):
    files = _health_setup(monkeypatch, tmp_path)
    import os

    os.remove(files["gnius"])
    report = sf.feed_health()
    assert report["status"] == "unhealthy"
    assert "unreadable" in report["feeds"]["gnius"]["problem"]


def test_health_threshold_is_configurable(monkeypatch, tmp_path):
    _health_setup(monkeypatch, tmp_path, age_hours=5)
    assert sf.feed_health(max_age_hours=8)["status"] == "ok"
    assert sf.feed_health(max_age_hours=4)["status"] == "unhealthy"


def test_health_route_returns_503_when_unhealthy(monkeypatch, tmp_path):
    import asyncio
    import json

    _health_setup(monkeypatch, tmp_path, age_hours=1)
    ok = asyncio.run(sf.get_health())
    assert ok.status_code == 200 and json.loads(ok.body)["status"] == "ok"

    _health_setup(monkeypatch, tmp_path, age_hours=100)
    bad = asyncio.run(sf.get_health())
    assert bad.status_code == 503
    assert bad.headers["cache-control"] == "no-store"
    assert json.loads(bad.body)["status"] == "unhealthy"
