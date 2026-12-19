import datetime
import xml.etree.ElementTree as ET
from html import unescape

import dateparser
import requests
from bs4 import BeautifulSoup

from scrappers.WebScrapper import WebScrapper

FEED_PATH = "feeds/bpi_feed.xml"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)


class BpifranceScrapper(WebScrapper):
    """
    Classe pour scrapper les données de BpiFrance - appel à projets.

    Reads the public listing page (``?page=N``). No cookie or expiring Drupal token is
    needed, unlike the AJAX view endpoint this scraper used to call.
    """

    ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}

    def __init__(self, feed_path=FEED_PATH):
        super().__init__(
            base_url="https://www.bpifrance.fr/nos-appels-a-projets-concours",
            host="https://www.bpifrance.fr",
            feed_title="BPI - Appels à projets & concours",
            feed_author="Bpifrance",
            feed_link="https://www.bpifrance.fr/nos-appels-a-projets-concours",
        )
        self.feed_path = feed_path

    def scrapPage(self, pageNumber, verbose=False):
        page = requests.get(
            self.base_url,
            params={"page": pageNumber},
            headers={"user-agent": USER_AGENT, "accept-language": "fr-FR,fr;q=0.9"},
            timeout=30,
        )
        # Fail loudly (403, 5xx...) instead of silently producing an empty feed.
        page.raise_for_status()
        soup = BeautifulSoup(page.content, "html.parser")
        scraps = []
        for article in self.get_articles(soup):
            parsed_title_and_link = self.get_article_title_and_link(article=article)
            if parsed_title_and_link is None:
                # Malformed card (no usable <a href>): skip it instead of
                # aborting the whole page.
                continue
            title, link = parsed_title_and_link
            start_date = self.get_start_date(article=article)
            type = self.get_article_type(article=article)
            content = self.get_article_content(article=article)
            description = f"[{type}][{start_date}]\n{content}"

            scraps.append(
                {
                    "title": unescape(title),
                    "link": link,
                    "content": unescape(content),
                    "description": unescape(description),
                    "date": start_date,
                    "type": type,
                    "content_class": "body-content",
                }
            )
        if verbose:
            print(f"{len(scraps)} posts extracted on page {pageNumber}")
        return scraps

    def scrapPages(self, verbose=False, max_pages=50):
        """Scrape the listing, dating each item by when it first appeared in the feed.

        The site exposes no publication date, only the call's start date, which is often
        years old: a feed dated by it never looks "new" to a reader. We keep the date an
        item was first seen, recovered from the previous feed file.
        """
        posts = super().scrapPages(verbose=verbose, max_pages=max_pages)
        first_seen = self.load_first_seen(self.feed_path)
        now = datetime.datetime.now(datetime.UTC)
        for post in posts:
            post["date"] = first_seen.get(post["link"], now)
        return posts

    @classmethod
    def load_first_seen(cls, feed_path) -> dict[str, datetime.datetime]:
        """Map each link of the previous Atom feed to its published date ({} if unreadable)."""
        try:
            root = ET.parse(feed_path).getroot()
        except (OSError, ET.ParseError):
            return {}
        seen: dict[str, datetime.datetime] = {}
        for entry in root.findall("atom:entry", cls.ATOM_NS):
            link = entry.find("atom:link", cls.ATOM_NS)
            published = entry.find("atom:published", cls.ATOM_NS)
            href = link.get("href") if link is not None else None
            if not href or published is None or not published.text:
                continue
            try:
                seen[href] = datetime.datetime.fromisoformat(published.text)
            except ValueError:
                continue
        return seen

    def get_articles(self, content: BeautifulSoup):
        return content.select(".article-card")

    def get_article_title_and_link(self, article: BeautifulSoup) -> tuple[str, str] | None:
        html_title = article.select(".desc-block .desc h3")[0]
        title = html_title.text.strip()
        anchor = html_title.find("a")
        href = anchor.get("href") if anchor is not None else None
        if not isinstance(href, str):
            # Malformed card: no usable link, let the caller skip it.
            return None
        return title, self.host + href

    def get_start_date(self, article: BeautifulSoup) -> str:
        desc_date = article.select(".card-date")[0].text.strip()
        range = desc_date.split(" au ")
        start_date = dateparser.parse(
            range[0],
            languages=["fr"],
            settings={
                "TIMEZONE": "Europe/Paris",
                "RETURN_AS_TIMEZONE_AWARE": True,
            },
        )
        return start_date

    def get_article_type(self, article: BeautifulSoup) -> str:
        return article.select(".rubrique.rubrique-project")[0].text.strip()

    def get_article_content(self, article: BeautifulSoup) -> str:
        p = article.select(".desc-block .desc p")
        content = ""
        if p and len(p):
            content = p[0].text.strip()
        return content
