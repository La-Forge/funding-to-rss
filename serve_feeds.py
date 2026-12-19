import json
import os
import time
import xml.etree.ElementTree as ET

import uvicorn
from fastapi import FastAPI, Query
from fastapi.requests import Request
from fastapi.responses import Response
from fastapi.templating import Jinja2Templates

from feed_search import QuerySyntaxError, compile_query, normalize, strip_accents  # noqa: F401
from scrappers.BpifranceScrapper import FEED_PATH as BPI_FEED_PATH
from scrappers.GniusScrapper import FEED_PATH as GNIUS_FEED_PATH
from scrappers.IleDeFranceScrapper import FEED_PATH as IDF_FEED_PATH
from scrappers.ProjetAchatPublicScrapper import FEED_PATH as PROJET_ACHAT_FEED_PATH

app = FastAPI()
templates = Jinja2Templates(directory="templates")


@app.get("/", response_class=Response)
async def read_root(request: Request):
    return templates.TemplateResponse(request, "index.html", {"request": request})


def get_feed(feed_content, q: str | None = None):
    if feed_content is None:
        return Response(status_code=500, content="Internal Server Error: Could not read RSS feed")
    if q and q.strip():
        try:
            feed_content = filter_feed_content(feed_content, q)
        except QuerySyntaxError as e:
            # Never answer an invalid query with an (empty or unfiltered) feed.
            return Response(
                status_code=400,
                content=f"Invalid search query: {e}",
                media_type="text/plain",
                headers={"Content-Type": "text/plain; charset=utf-8"},
            )
        except Exception as e:
            print(f"Filter error: {e}")
            return Response(status_code=500, content="Internal Server Error: Could not filter feed")
    headers = {"Content-Type": "application/rss+xml; charset=utf-8"}
    return Response(content=feed_content, media_type="application/rss+xml", headers=headers)


# A feed older than this is considered stale: the generation task runs every 4 hours, so
# 8 hours tolerates one missed run before alerting.
FEED_MAX_AGE_HOURS = float(os.environ.get("FEED_MAX_AGE_HOURS", "8"))

FEED_FILES = {
    "bpi": BPI_FEED_PATH,
    "gnius": GNIUS_FEED_PATH,
    "idf": IDF_FEED_PATH,
    "projet-achat": PROJET_ACHAT_FEED_PATH,
}


def feed_health(now: float | None = None, max_age_hours: float | None = None) -> dict:
    """Freshness and content check of every generated feed file.

    A feed is healthy when its file exists, was written within ``max_age_hours`` and holds at
    least one entry. The entry check matters because a failed scrape can still rewrite the
    file as an empty feed, which would look fresh.
    """
    now = time.time() if now is None else now
    limit = FEED_MAX_AGE_HOURS if max_age_hours is None else max_age_hours
    feeds = {}
    for name, path in FEED_FILES.items():
        try:
            age_hours = (now - os.stat(path).st_mtime) / 3600
            with open(path, "rb") as f:
                data = f.read()
        except OSError as e:
            feeds[name] = {"ok": False, "problem": f"unreadable: {e.strerror or e}"}
            continue
        entries = data.count(b"<entry>") + data.count(b"<item>")
        problems = []
        if age_hours > limit:
            problems.append(f"stale: written {age_hours:.1f} h ago (max {limit:g} h)")
        if entries == 0:
            problems.append("no entries")
        feeds[name] = {
            "ok": not problems,
            "age_hours": round(age_hours, 2),
            "entries": entries,
            **({"problem": "; ".join(problems)} if problems else {}),
        }
    return {"status": "ok" if all(f["ok"] for f in feeds.values()) else "unhealthy", "feeds": feeds}


@app.get("/health", response_class=Response)
async def get_health():
    report = feed_health()
    return Response(
        content=json.dumps(report, indent=2),
        status_code=200 if report["status"] == "ok" else 503,
        media_type="application/json",
        # Always fresh for a monitor, never cached by a proxy.
        headers={"Cache-Control": "no-store"},
    )


@app.get("/bpi", response_class=Response)
async def get_bpi_feed(q: str | None = Query(None, alias="q")):
    return get_feed(feed_content=get_rss_bpifrance_feed_content(), q=q)


@app.get("/gnius", response_class=Response)
async def get_gnius_feed(q: str | None = Query(None, alias="q")):
    return get_feed(feed_content=get_rss_gnius_feed_content(), q=q)


@app.get("/idf", response_class=Response)
async def get_idf_feed(q: str | None = Query(None, alias="q")):
    return get_feed(feed_content=get_rss_idf_feed_content(), q=q)


@app.get("/projet-achat", response_class=Response)
async def get_projetachat_feed(q: str | None = Query(None, alias="q")):
    return get_feed(feed_content=get_rss_projetachat_feed_content(), q=q)


def get_rss_bpifrance_feed_content():
    return get_rss_feed_content(file_path=BPI_FEED_PATH)


def get_rss_gnius_feed_content():
    return get_rss_feed_content(file_path=GNIUS_FEED_PATH)


def get_rss_idf_feed_content():
    return get_rss_feed_content(file_path=IDF_FEED_PATH)


def get_rss_projetachat_feed_content():
    return get_rss_feed_content(file_path=PROJET_ACHAT_FEED_PATH)


def get_rss_feed_content(file_path):
    try:
        with open(file_path, encoding="utf-8") as file:
            return file.read()
    except Exception as e:
        print(f"Error reading the file: {e}")
        return None


ATOM_NS = "{http://www.w3.org/2005/Atom}"
ET.register_namespace("", "http://www.w3.org/2005/Atom")
ET.register_namespace("content", "http://purl.org/rss/1.0/modules/content/")


_strip_accents = strip_accents
_normalize = normalize


def _texts(parent: ET.Element, tags: tuple[str, ...]) -> str:
    parts = []
    for tag in tags:
        el = parent.find(tag)
        if el is not None:
            # itertext also covers markup nested in an XHTML/HTML content element.
            parts.append("".join(el.itertext()))
    return " \n ".join(parts)


def _entry_fields_atom(entry: ET.Element) -> tuple[str, str]:
    return (
        _texts(entry, (ATOM_NS + "title",)),
        _texts(entry, (ATOM_NS + "summary", ATOM_NS + "content")),
    )


def _entry_fields_rss(item: ET.Element) -> tuple[str, str]:
    return (
        _texts(item, ("title",)),
        _texts(item, ("description", "{http://purl.org/rss/1.0/modules/content/}encoded")),
    )


def filter_feed_content(feed_xml: str, q: str) -> str:
    """Keep only the entries matching ``q`` (syntax: see ``feed_search``).

    Entries are removed from the original tree, never rewritten, so their ids stay stable
    from one query to the next. A feed with no match is still a valid feed, with 0 entries.
    Raises ``QuerySyntaxError`` for an invalid query.
    """
    if not q or not q.strip():
        return feed_xml

    match = compile_query(q)  # parse first: an invalid query must fail even on an empty feed
    root = ET.fromstring(feed_xml)

    is_atom = root.tag.endswith("feed") and root.tag.startswith("{")
    if is_atom:
        for entry in list(root.findall(ATOM_NS + "entry")):
            if not match(*_entry_fields_atom(entry)):
                root.remove(entry)
    else:
        channel = root.find("channel")
        if channel is not None:
            for item in list(channel.findall("item")):
                if not match(*_entry_fields_rss(item)):
                    channel.remove(item)

    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
