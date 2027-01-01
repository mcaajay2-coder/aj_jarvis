"""Read public search and news feeds and the best pages they name, so that Jarvis can answer about today. No key is needed."""

import html
import http.client
import ipaddress
import re
import socket
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPSHandler, Request, build_opener
from xml.etree import ElementTree

from jarvis.providers import NoRedirect

REGION = "IN"  # Which country's news comes first.
SECONDS = 4  # For one feed or page.
ENOUGH_AFTER = 2.0  # A feed that is later than this is left out when the others found a page that can be read.
PAGE_SECONDS = 2.5
MOST = 2_000_000
MOST_ROWS = 8
GOOGLE = {"hl": f"en-{REGION}", "gl": REGION, "ceid": f"{REGION}:en"}
# The news first: it is newer than the pages a web search finds.
FEEDS = (
    ("https://www.bing.com/news/search?", {"format": "rss", "cc": REGION}, 6),
    ("https://news.google.com/rss/search?", GOOGLE, 6),
    ("https://www.bing.com/search?", {"format": "rss", "cc": REGION}, 5),
)
HEADLINES = ("https://news.google.com/rss?", GOOGLE, 10)
# Words of a question that no page is about. A search for "next ... starts" finds the shop called Next.
FILLER = re.compile(
    r"\b(?:when|what|who|whom|where|which|how|much|many|is|are|was|were|does|do|did|will|the|a|an|and|for|to|in|of|on|at|by|next|upcoming|latest|"
    r"recent|current|currently|now|today'?s?|tonight|start(?:s|ing|ed)?|begin(?:s|ning)?|dates?|schedules?|tell|me|about|eppo|yeppo|enna|yaaru|evlo|sollu)\b", re.I)
DATED = re.compile(r"\b(?:when|next|upcoming|start(?:s|ing)?|begin(?:s|ning)?|dates?|schedules?|eppo|yeppo)\b|எப்போ|எப்பொழுது", re.I)
# Words that say "news" and no subject. A search for them finds the front pages of news sites, not the news.
NO_SUBJECT = re.compile(r"\b(?:the|latest|recent|current|top|breaking|main|important|today'?s?|now|news|headlines?|updates?|in|of|from|about|on)\b", re.I)

# A question whose answer changes with time. What a model remembers about it is likely to be old.
TIMELY = re.compile(
    r"\b(?:latest|newest|recent(?:ly)?|news|headlines?|upcoming|next|today'?s?|tonight|tomorrow|yesterday|now|current(?:ly)?|"
    r"this (?:week|month|year|season)|last (?:night|week|month|year|match|game)|live|schedule[ds]?|fixtures?|release(?:d|s| date)?|"
    r"scores?|prices?|rates?|weather|forecast|temperature|elections?|when(?:'s| is| are| does| do| did| will| the)|who(?:'s| is| are| won)|"
    r"eppo|yeppo|eppodhu|yaaru|innaikku|nalaikku|ippo|seithi(?:gal)?|20[2-9]\d)\b|செய்தி|எப்போ|எப்பொழுது|இன்று|இன்றைய|இன்னைக்கு|நாளை|யார்|விலை|வானிலை|இப்போ|தற்போதைய", re.I)
# About the person, Jarvis or this PC: nothing that the web knows.
PERSONAL = re.compile(r"\b(?:i|i'm|my|me|mine|we|our|us|you|your|screen|window|pc|computer|laptop|file|folder|note|chat|naan|en|enakku|nee|unga)\b|நான்|என்|எனக்கு|நீ|உன்", re.I)


# A sum with times or amounts in it, such as when a train arrives, holds its own answer.
SUM = re.compile(r"\b\d+(?:\.\d+)?\s*(?:hours?|hrs?|minutes?|mins?|seconds?|km|kmph|kg|metres?|meters?|litres?|liters?)\b", re.I)


def timely(words):
    """Whether this is a question for the web, whatever a model thinks it knows."""
    return bool(len(words) <= 300 and TIMELY.search(words) and not PERSONAL.search(words) and not SUM.search(words))


class Offline(Exception):
    """No feed answered."""


def _connect(address, timeout=None, source_address=None):
    """A connection that tries IPv4 first and no address for more than a second.

    Some IPv6 addresses of Bing do not answer on every network, and the usual way waits the full time for each of them."""
    last = OSError("No address.")
    places = socket.getaddrinfo(*address, type=socket.SOCK_STREAM)
    for family, kind, proto, _, place in sorted(places, key=lambda found: found[0] != socket.AF_INET)[:4]:
        line = socket.socket(family, kind, proto)
        try:
            line.settimeout(1)
            line.connect(place)
            line.settimeout(timeout)
            return line
        except OSError as error:
            line.close()
            last = error
    raise last


class _Connection(http.client.HTTPSConnection):
    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self._create_connection = _connect


class _Https(HTTPSHandler):
    def https_open(self, request):
        return self.do_open(_Connection, request, context=self._context)


def _fetch(address, kinds="application/rss+xml, text/xml"):
    request = Request(address, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": kinds})
    started, parts, size = time.monotonic(), [], 0
    with build_opener(NoRedirect(), _Https()).open(request, timeout=SECONDS) as response:
        # read1 returns what has arrived. read would wait for a full part and let a slow server hold on for long.
        while part := response.read1(65536):
            parts.append(part)
            size += len(part)
            if size > MOST or time.monotonic() - started > SECONDS:
                raise OSError("The answer was too long or too slow.")
    return b"".join(parts)


def _plain(text, longest):
    text = html.unescape(re.sub(r"<[^>]*>", " ", html.unescape(text or "")))
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:longest]


def _row(item):
    link = (item.findtext("link") or "").strip()
    parts = urlsplit(link)
    if parts.path.endswith("/news/apiclick.aspx"):  # Bing wraps the address of a news page in its own.
        link = parse_qs(parts.query).get("url", [""])[0]
        parts = urlsplit(link)
    title = _plain(item.findtext("title"), 200)
    if parts.scheme not in {"http", "https"} or not parts.hostname or not title or len(link) > 1500:
        return None
    try:
        when = parsedate_to_datetime(item.findtext("pubDate") or "").strftime("%d %b %Y")
    except (TypeError, ValueError):
        when = ""
    site = _plain(item.findtext("source"), 40) or parts.hostname.removeprefix("www.")
    return {"title": title, "url": link, "site": site, "when": when, "text": _plain(item.findtext("description"), 320)}


def _read(feed, words=""):
    address, fixed, most = feed
    try:
        root = ElementTree.fromstring(_fetch(address + urlencode({**({"q": words} if words else {}), **fixed})))
        return [row for item in root.iter("item") if (row := _row(item))][:most]
    except (OSError, ValueError, ElementTree.ParseError):
        return None


class _Text(HTMLParser):
    """The paragraphs, list items, table rows and headings of a page."""
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "form", "aside", "button"}
    BREAK = {"p", "li", "tr", "h1", "h2", "h3", "h4", "div", "section", "article", "br"}

    def __init__(self):
        super().__init__()
        self.blocks, self._now, self._skip = [], [], 0

    def _end(self):
        if text := " ".join("".join(self._now).split()):
            self.blocks.append(text)
        self._now = []

    def handle_starttag(self, tag, attrs):
        self._skip += tag in self.SKIP
        if tag in self.BREAK:
            self._end()
        elif tag in {"td", "th"}:
            self._now.append(" ")

    def handle_endtag(self, tag):
        self._skip = max(0, self._skip - (tag in self.SKIP))
        if tag in self.BREAK:
            self._end()

    def handle_data(self, data):
        if not self._skip:
            self._now.append(data)


def _terms(words):
    return {word for raw in re.split(r"[\s\-–/,]+", words.casefold()) if len(word := raw.strip(".?!:;'\"()")) > 1}


def _score(text, terms):
    text = text.casefold()
    return sum(term in text for term in terms)


def _public(address):
    """Whether the address is a website and not something on this PC or its network."""
    host = urlsplit(address).hostname or ""
    try:
        return all(ipaddress.ip_address(found[4][0].split("%")[0]).is_global for found in socket.getaddrinfo(host, None))
    except (OSError, ValueError):
        return False


def _page(address, terms, longest=900):
    """The parts of a page that speak about these words, in their order."""
    if not _public(address):
        return ""
    try:
        reader = _Text()
        reader.feed(_fetch(address, "text/html").decode("utf-8", "replace"))
        reader.close()
    except (OSError, ValueError):
        return ""
    blocks = [_plain(block, 400) for block in dict.fromkeys(reader.blocks) if len(block) > 25]
    # Numbers and dates are what people ask for, so they count as much as a word of the question.
    best = sorted(range(len(blocks)), key=lambda n: (-_score(blocks[n], terms) - bool(re.search(r"\d", blocks[n])), n))
    taken, size = [], 0
    for n in best:
        if size + len(blocks[n]) > longest or not _score(blocks[n], terms):
            break
        taken.append(n)
        size += len(blocks[n])
    return " / ".join(blocks[n] for n in sorted(taken))


def _readable(row):
    """Google's addresses lead to its own page, and MSN's pages hold no text without a browser."""
    return row["url"].startswith("https:") and not re.search(r"(?:^|\.)(?:google|msn)\.com$", urlsplit(row["url"]).hostname or "")


def _search(words):
    """Rows from every feed that answers in good time, and whether any did."""
    pool = ThreadPoolExecutor(len(FEEDS))
    jobs = [pool.submit(_read, feed, words) for feed in FEEDS]
    started, late = time.monotonic(), set(wait(jobs, ENOUGH_AFTER).not_done)
    while late and (left := started + SECONDS - time.monotonic()) > 0 and not any(
            _readable(row) for job in jobs if job.done() for row in job.result() or []):
        late = wait(late, left, FIRST_COMPLETED).not_done
    pool.shutdown(wait=False, cancel_futures=True)
    found = [job.result() for job in jobs if job.done() and not job.cancelled()]
    return [row for rows in found for row in rows or []], any(rows is not None for rows in found)


def find(words):
    """Up to ten rows of title, url, site, when and text for these words."""
    words = " ".join(words.split())[:200]
    news = re.search(r"\b(?:news|headlines?)\b", words, re.I)
    if news:
        subject = " ".join(NO_SUBJECT.sub(" ", words).split())
        if subject.casefold() in {"", "india"} and (rows := _read(HEADLINES)):
            return rows
    else:
        subject = " ".join(re.sub(r"[?!.]+(?=\s|$)", " ", FILLER.sub(" ", words)).split())
    terms = _terms(subject) or _terms(words)
    found, answered = _search((subject + " schedule" if subject and not news and DATED.search(words) else subject) or words)
    if not answered:
        raise Offline
    rows, seen = [], set()
    for row in found:
        row["score"] = _score(row["title"] + " " + row["text"], terms)
        # A feed that understood nothing sends well-known sites, so most of the words have to be there.
        if row["score"] * 2 >= len(terms) and not seen & {row["url"], row["title"].casefold()}:
            seen |= {row["url"], row["title"].casefold()}
            rows.append(row)
    if not rows:  # A misspelt name matches nothing here, but Google corrects it.
        rows = [row for row in found if row["url"].startswith("https://news.google.com/")]
    rows = sorted(rows, key=lambda row: -row["score"])[:MOST_ROWS]
    if not news:
        readable = [row for row in rows if _readable(row)][:4]
        if readable:
            pool = ThreadPoolExecutor(len(readable))
            jobs = {pool.submit(_page, row["url"], terms): row for row in readable}
            for job in wait(jobs, PAGE_SECONDS).done:
                jobs[job]["text"] = job.result() or jobs[job]["text"]
            pool.shutdown(wait=False, cancel_futures=True)
    return rows
