"""The New York Times iPhone app (3.9.1 and similar).

The old app downloads its content from ``platforms.nytimes.com``, a server that
no longer exists, so the app sat on "connecting to NYTimes...". This service
answers those requests itself and builds the feeds from NYT's public RSS feeds.

Format (taken from the app's own feed parser):

* ``latestfeed.json.gz``  - manifest with the list of sections.
* ``<fullfeed>``          - one file per section: ``{"assets": [articles...]}``.

Both are gzip-compressed JSON sent as raw bytes. Do not add ``Content-Encoding:
gzip``: the app gunzips the data itself and would fail on already decoded data.
Dates are seconds since 1970. RSS has no article text, so the body is the
summary plus a link, which the app supports ("body synthesized from summary").
"""
import asyncio
import gzip
import hashlib
import html
import json
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime,timezone
from email.utils import formatdate,parsedate_to_datetime
from urllib.parse import parse_qs,urlsplit
from zoneinfo import ZoneInfo

from mitmproxy import http

NYT_FEED_HOSTS = {"platforms.nytimes.com"}
# the app's search: http://www.nytimes.com/svc/cse/v2/sitesearch.json?query=...&page=N
NYT_SEARCH_HOSTS = {"www.nytimes.com","nytimes.com"}
SEARCH_PATH = "/svc/cse/v2/sitesearch.json"
SEARCH_PAGE_SIZE = 10
EASTERN = ZoneInfo("America/New_York")
FEED_PATH_PREFIX = "/mobile/v2/json/iphone/"
RSS_URL = "https://rss.nytimes.com/services/xml/rss/nyt/{}.xml"
RSS_USER_AGENT = "legacyiOSProxy (personal RSS reader)"
CACHE_SECONDS = 300
MAX_ARTICLES = 40

SPORTS_FEEDS = (
    "ProFootball","ProBasketball","Soccer","Baseball","CollegeFootball",
    "CollegeBasketball","Hockey","Tennis","Golf",
)

# (name used by the app, title shown in the app, RSS feed name or tuple of names)
# "homepage" is the name the app itself uses for the US Top News section.
SECTIONS = (
    ("homepage","Top News","HomePage"),
    ("world","World","World"),
    ("us","U.S.","US"),
    ("politics","Politics","Politics"),
    ("nyregion","N.Y. / Region","NYRegion"),
    ("business","Business","Business"),
    ("technology","Technology","Technology"),
    ("science","Science","Science"),
    ("health","Health","Health"),
    # NYT's own "Sports" RSS feed is empty, so combine the per-sport feeds
    ("sports","Sports",SPORTS_FEEDS),
    ("arts","Arts","Arts"),
    ("style","Fashion & Style","FashionandStyle"),
    ("travel","Travel","Travel"),
    ("opinion","Opinion","Opinion"),
    ("realestate","Real Estate","RealEstate"),
    # the app will not leave its "connecting" screen without this section
    ("mostemailed","Most Emailed","MostEmailed"),
)
SECTION_BY_FEED_FILE = {f"{name}.json.gz": (name,title,rss) for name,title,rss in SECTIONS}

MEDIA_NS = "{http://search.yahoo.com/mrss/}"
DC_NS = "{http://purl.org/dc/elements/1.1/}"
IMAGE_VARIANT_RE = re.compile(r"-[A-Za-z][A-Za-z0-9]*(?:-v\d+)?\.(jpg|jpeg|png)$",re.IGNORECASE)

# crop name -> size of the variant on NYT's image server
IMAGE_CROPS = (
    ("thumbStandard",75,75),
    ("thumbLarge",150,150),
    ("articleLarge",600,400),
)


def gzip_json(payload):
    return gzip.compress(json.dumps(payload,separators=(",",":")).encode("utf-8"),mtime=0)


def article_id(link):
    """Stable numeric id for an article or image, derived from its URL.

    It must be a JSON *number*: the app calls -[NSNumber stringValue] on asset
    ids (it crashed with "unrecognized selector" when they were strings).
    """
    return int(hashlib.sha1(link.encode("utf-8")).hexdigest()[:12],16)


def parse_pub_date(text):
    try:
        return int(parsedate_to_datetime(text).timestamp())
    except (TypeError,ValueError):
        return int(time.time())


def image_crops(url,source_width=0,source_height=0):
    """Smaller crops of an RSS image, using NYT's own size suffixes."""
    if not IMAGE_VARIANT_RE.search(url):
        return {"thumbStandard":{"url":url,"width":source_width or 75,"height":source_height or 75}}
    crops = {}
    for name,width,height in IMAGE_CROPS:
        crops[name] = {
            "url": IMAGE_VARIANT_RE.sub(f"-{name}.jpg",url),
            "width": width,
            "height": height,
        }
    return crops


def parse_rss(xml_text):
    """Items of an NYT RSS feed as plain dicts."""
    channel = ET.fromstring(xml_text).find("channel")
    items = []
    for item in (channel.findall("item") if channel is not None else []):
        def text(tag):
            node = item.find(tag)
            return (node.text or "").strip() if node is not None and node.text else ""

        link = text("link")
        if not link:
            continue
        image = None
        for node in item.findall(MEDIA_NS+"content"):
            if node.get("medium") == "image" and node.get("url"):
                image = {
                    "url": node.get("url"),
                    "width": int(node.get("width") or 0),
                    "height": int(node.get("height") or 0),
                }
                break
        items.append({
            "title": text("title"),
            "link": link,
            "summary": text("description"),
            "author": text(DC_NS+"creator"),
            "published": parse_pub_date(text("pubDate")),
            "category": text("category"),
            "image": image,
            "caption": text(MEDIA_NS+"description"),
            "credit": text(MEDIA_NS+"credit"),
        })
    return items


def build_article(item,section_name):
    """One RSS item as an 'article' asset of the app's feed format."""
    link = item["link"]
    summary = html.unescape(item["summary"])
    body = (
        f"<p>{html.escape(summary)}</p>"
        f'<p><a href="{html.escape(link)}">Read the full article on nytimes.com</a></p>'
    )
    author = item["author"]
    article = {
        "type": "article",
        "id": article_id(link),
        "url": link,
        "tinyUrl": link,
        "alternateUrl": link,
        "title": html.unescape(item["title"]),
        "sub_title": "",
        "summary": summary,
        "kicker": item["category"],
        "tagline": "",
        "authors": [re.sub(r"^By\s+","",part.strip(),flags=re.IGNORECASE)
                    for part in re.split(r",| and ",author) if part.strip()],
        "byline": f"By {author}" if author and not author.lower().startswith("by ") else author,
        "section": section_name,
        "firstPublishedTs": item["published"],
        "updatedDate": item["published"],
        "showTimestamp": True,
        "adSensitivity": "No Sensitivity",
        "body": body,
        "relatedAssets": [],
    }
    image = item.get("image")
    if image:
        article["relatedAssets"].append({
            "type": "image",
            "id": article_id(image["url"]),
            "credit": item["credit"],
            "caption": html.unescape(item["caption"]),
            "crops": image_crops(image["url"],image["width"],image["height"]),
        })
    return article


def build_section_feed(items,section_name):
    return {"assets": [build_article(item,section_name) for item in items[:MAX_ARTICLES]]}


def section_hash(name,now=None):
    """Different on every manifest, so the app always re-downloads fresh news.

    The app skips a section whose hash equals the one it stored last time,
    which left it showing stale (or no) content.
    """
    stamp = now if now is not None else time.time()
    return hashlib.sha1(f"{name}:{stamp!r}".encode("utf-8")).hexdigest()[:16]


def build_manifest(now=None):
    """Body of latestfeed.json.gz: the list of sections the app should load."""
    sections = []
    section_info = {}
    for rank,(name,title,_) in enumerate(SECTIONS,start=1):
        sections.append({
            "sectionName": name,
            "title": title,
            "rank": rank,
            "sectionHash": section_hash(name,now),
            "fullfeed": f"{name}.json.gz",
            "userSelected": True,
        })
        section_info[name] = {"nytselected": True,"access level": 0}
    return {"sections": sections,"blogs": [],"section info": section_info}


def _words(text):
    return re.findall(r"\w+",html.unescape(text or "").lower())


def search_items(items,query):
    """Items containing every word of the query, best matches first.

    Words in the headline count more than words in the summary or section.
    """
    words = _words(query)
    if not words:
        return []
    scored = []
    for item in items:
        title = " ".join(_words(item["title"]))
        rest = " ".join(_words(item["summary"]+" "+item["category"]+" "+item["author"]))
        if not all(word in title or word in rest for word in words):
            continue
        score = sum(3 for word in words if word in title) + sum(1 for word in words if word in rest)
        scored.append((score,item["published"],item))
    scored.sort(key=lambda entry: (entry[0],entry[1]),reverse=True)
    return [item for _,_,item in scored]


def search_doc(item):
    """One result in the format the app's search parser reads (CSE provider)."""
    published = datetime.fromtimestamp(item["published"],timezone.utc).astimezone(EASTERN)
    image = item.get("image")
    byline = item["author"]
    return {
        "og:title": html.unescape(item["title"]),
        "url": item["link"],
        "snippet": html.unescape(item["summary"]),
        "thumbnail_150": image_crops(image["url"])["thumbLarge"]["url"] if image else "",
        "pdate": published.strftime("%Y%m%d"),
        "udate": published.strftime("%Y%m%d%H%M%S"),
        "col": item["category"],
        "byl": f"By {byline}" if byline and not byline.lower().startswith("by ") else byline,
        "pt": "article",
    }


def build_search_response(items,query,page):
    ordered = search_items(items,query)
    start = max(page,0)*SEARCH_PAGE_SIZE
    docs = [search_doc(item) for item in ordered[start:start+SEARCH_PAGE_SIZE]]
    return {"response": {"docs": docs,"meta": {"hits": len(ordered),"offset": start}}}


class NYTimesProxy:
    def __init__(self):
        self._cache = {}

    async def fetch_rss(self,rss_name):
        cached = self._cache.get(rss_name)
        if cached and time.time()-cached[0] < CACHE_SECONDS:
            return cached[1]

        def get():
            request = urllib.request.Request(
                RSS_URL.format(rss_name),headers={"User-Agent": RSS_USER_AGENT})
            with urllib.request.urlopen(request,timeout=20) as response:
                return response.read().decode("utf-8")

        try:
            items = parse_rss(await asyncio.get_running_loop().run_in_executor(None,get))
        except Exception as e:
            print(f"[WARN] NYTimes RSS {rss_name} failed: {type(e).__name__}: {e}")
            return cached[1] if cached else None
        self._cache[rss_name] = (time.time(),items)
        return items

    async def fetch_section_items(self,rss_names):
        """Items for a section; several feeds are merged, newest first."""
        names = (rss_names,) if isinstance(rss_names,str) else tuple(rss_names)
        results = await asyncio.gather(*(self.fetch_rss(name) for name in names))
        if all(items is None for items in results):
            return None
        merged = {}
        for items in results:
            for item in items or []:
                merged.setdefault(item["link"],item)
        return sorted(merged.values(),key=lambda item: item["published"],reverse=True)

    async def fetch_all_items(self):
        """Every article of every section (duplicates removed)."""
        names = []
        for _,_,rss in SECTIONS:
            names.extend((rss,) if isinstance(rss,str) else rss)
        results = await asyncio.gather(*(self.fetch_rss(name) for name in dict.fromkeys(names)))
        merged = {}
        for items in results:
            for item in items or []:
                merged.setdefault(item["link"],item)
        return list(merged.values())

    @staticmethod
    def _gzip_response(payload):
        return http.Response.make(
            200,
            gzip_json(payload),
            {
                "Content-Type": "application/x-gzip",
                "Cache-Control": "no-cache",
                # the app reads this to check the device clock
                "Date": formatdate(usegmt=True),
            },
        )

    async def request(self,flow):
        parts = urlsplit(flow.request.url)
        host = (parts.hostname or "").lower()

        if host in NYT_SEARCH_HOSTS and parts.path == SEARCH_PATH:
            params = parse_qs(parts.query)
            query = params.get("query",[""])[0]
            try:
                page = int(params.get("page",["0"])[0])
            except ValueError:
                page = 0
            items = await self.fetch_all_items()
            print(f"[INFO] NYTimes search {query!r} page {page}: "
                  f"{len(search_items(items,query))} matches")
            flow.response = http.Response.make(
                200,
                json.dumps(build_search_response(items,query,page)).encode("utf-8"),
                {"Content-Type": "application/json; charset=utf-8","Cache-Control": "no-cache"},
            )
            return True

        if host not in NYT_FEED_HOSTS or not parts.path.startswith("/mobile/"):
            return False

        name = parts.path[len(FEED_PATH_PREFIX):] if parts.path.startswith(FEED_PATH_PREFIX) else ""
        if name == "latestfeed.json.gz":
            print("[INFO] serving NYTimes section list: "
                  + ", ".join(name for name,_,_ in SECTIONS))
            flow.response = self._gzip_response(build_manifest())
            return True

        section = SECTION_BY_FEED_FILE.get(name)
        if section:
            section_name,_,rss_name = section
            items = await self.fetch_section_items(rss_name)
            if items is None:
                flow.response = http.Response.make(503,b"",{"Content-Type": "text/plain"})
                return True
            print(f"[INFO] serving NYTimes section {section_name} ({len(items)} articles)")
            flow.response = self._gzip_response(build_section_feed(items,section_name))
            return True

        print(f"[WARN] NYTimes app asked for an unknown feed: {parts.path}")
        flow.response = http.Response.make(404,b"",{"Content-Type": "text/plain"})
        return True
