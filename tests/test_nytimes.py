import gzip
import json
import unittest
from unittest.mock import MagicMock
from mitmproxy import http
from src.services import nytimes
from src.services.nytimes import NYTimesProxy

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel><title>NYT</title>
<item>
  <title>Big &amp; Important News</title>
  <link>https://www.nytimes.com/2026/11/28/us/politics/story.html</link>
  <description>A summary &amp; more.</description>
  <dc:creator>Jane Doe and John Roe</dc:creator>
  <pubDate>Sat, 28 Nov 2026 05:19:36 +0000</pubDate>
  <category>Politics</category>
  <media:content height="1800" medium="image" url="https://static01.nyt.com/images/2026/11/28/x/x-mediumSquareAt3X.jpg" width="1800"/>
  <media:description>A caption</media:description>
  <media:credit>Some Photographer/The New York Times</media:credit>
</item>
<item>
  <title>No image story</title>
  <link>https://www.nytimes.com/2026/11/28/world/other.html</link>
  <description>Plain.</description>
  <pubDate>Sat, 28 Nov 2026 06:00:00 +0000</pubDate>
</item>
<item><title>No link, skipped</title></item>
</channel></rss>"""


def make_flow(url):
    flow = MagicMock(spec=http.HTTPFlow)
    request = MagicMock(spec=http.Request)
    request.url = url
    flow.request = request
    flow.response = None
    return flow


class TestFeedFormat(unittest.TestCase):
    def test_parse_rss_skips_items_without_link_and_reads_media(self):
        items = nytimes.parse_rss(RSS)
        self.assertEqual(len(items),2)
        first = items[0]
        self.assertEqual(first["title"],"Big & Important News")
        self.assertEqual(first["author"],"Jane Doe and John Roe")
        self.assertEqual(first["published"],1795843176)
        self.assertEqual(first["image"]["width"],1800)
        self.assertIsNone(items[1]["image"])

    def test_article_uses_keys_the_app_parser_reads(self):
        article = nytimes.build_article(nytimes.parse_rss(RSS)[0],"homepage")
        for key in ("type","id","url","tinyUrl","alternateUrl","title","sub_title","summary","kicker",
                    "tagline","authors","byline","section","firstPublishedTs","updatedDate",
                    "showTimestamp","adSensitivity","body","relatedAssets"):
            self.assertIn(key,article)
        self.assertEqual(article["type"],"article")
        self.assertEqual(article["section"],"homepage")
        self.assertEqual(article["authors"],["Jane Doe","John Roe"])
        self.assertEqual(article["byline"],"By Jane Doe and John Roe")
        self.assertIsInstance(article["firstPublishedTs"],int)
        self.assertEqual(article["adSensitivity"],"No Sensitivity")
        self.assertIn("A summary & more.",article["body"].replace("&amp;","&"))
        self.assertIn("nytimes.com/2026/11/28/us/politics/story.html",article["body"])

    def test_article_ids_are_stable_json_numbers(self):
        link = "https://www.nytimes.com/a.html"
        self.assertEqual(nytimes.article_id(link),nytimes.article_id(link))
        self.assertIsInstance(nytimes.article_id(link),int)
        self.assertNotEqual(nytimes.article_id(link),nytimes.article_id(link+"x"))

    def test_asset_ids_are_numbers_in_the_json_the_app_receives(self):
        # the app calls -[NSNumber stringValue] on these; strings crash it
        feed = nytimes.build_section_feed(nytimes.parse_rss(RSS),"homepage")
        decoded = json.loads(json.dumps(feed))
        article = decoded["assets"][0]
        self.assertIsInstance(article["id"],int)
        self.assertIsInstance(article["relatedAssets"][0]["id"],int)
        # fits in a signed 64-bit integer (NSNumber long long)
        self.assertLess(article["id"],2**63)

    def test_image_asset_has_small_crops_with_size(self):
        article = nytimes.build_article(nytimes.parse_rss(RSS)[0],"homepage")
        image = article["relatedAssets"][0]
        self.assertEqual(image["type"],"image")
        self.assertEqual(image["credit"],"Some Photographer/The New York Times")
        crops = image["crops"]
        self.assertEqual(set(crops),{"thumbStandard","thumbLarge","articleLarge"})
        self.assertTrue(crops["thumbStandard"]["url"].endswith("/x-thumbStandard.jpg"))
        for crop in crops.values():
            self.assertIsInstance(crop["width"],int)
            self.assertIsInstance(crop["height"],int)

    def test_image_crops_handle_versioned_variant_names(self):
        # NYT sometimes serves ...-mediumSquareAt3X-v2.jpg; the crop must replace
        # the whole "-mediumSquareAt3X-v2" suffix or the CDN answers 404
        crops = nytimes.image_crops(
            "https://static01.nyt.com/images/2026/11/27/multimedia/00DC-BACKLASH-01-vzhc/00DC-BACKLASH-01-vzhc-mediumSquareAt3X-v2.jpg")
        self.assertEqual(
            crops["thumbLarge"]["url"],
            "https://static01.nyt.com/images/2026/11/27/multimedia/00DC-BACKLASH-01-vzhc/00DC-BACKLASH-01-vzhc-thumbLarge.jpg")
        plain = nytimes.image_crops("https://static01.nyt.com/images/a/b/b-mediumSquareAt3X.jpg")
        self.assertTrue(plain["thumbStandard"]["url"].endswith("/b-thumbStandard.jpg"))

    def test_article_without_image_has_no_related_assets(self):
        article = nytimes.build_article(nytimes.parse_rss(RSS)[1],"world")
        self.assertEqual(article["relatedAssets"],[])
        self.assertEqual(article["authors"],[])

    def test_manifest_lists_all_sections_with_feed_files(self):
        manifest = nytimes.build_manifest(now=1000)
        names = [s["sectionName"] for s in manifest["sections"]]
        self.assertEqual(names[0],"homepage")
        self.assertEqual(len(names),len(nytimes.SECTIONS))
        first = manifest["sections"][0]
        self.assertEqual(first["fullfeed"],"homepage.json.gz")
        self.assertEqual(first["rank"],1)
        self.assertEqual(first["title"],"Top News")
        self.assertTrue(manifest["section info"]["homepage"]["nytselected"])
        ranks = [s["rank"] for s in manifest["sections"]]
        self.assertEqual(ranks,sorted(ranks))

    def test_section_hash_differs_for_every_manifest_but_is_stable_for_one_instant(self):
        self.assertEqual(nytimes.section_hash("homepage",1000),nytimes.section_hash("homepage",1000))
        self.assertNotEqual(nytimes.section_hash("homepage",1000),nytimes.section_hash("homepage",1000.5))
        self.assertNotEqual(nytimes.section_hash("homepage",1000),nytimes.section_hash("world",1000))
        # two real manifests built back to back must not share hashes
        first = nytimes.build_manifest()["sections"][0]["sectionHash"]
        import time as _time
        _time.sleep(0.01)
        second = nytimes.build_manifest()["sections"][0]["sectionHash"]
        self.assertNotEqual(first,second)

    def test_manifest_has_the_sections_the_app_needs_to_leave_its_loading_screen(self):
        names = [s["sectionName"] for s in nytimes.build_manifest()["sections"]]
        self.assertIn("homepage",names)
        self.assertIn("mostemailed",names)

    def test_every_manifest_feed_file_is_routable(self):
        for section in nytimes.build_manifest()["sections"]:
            self.assertIn(section["fullfeed"],nytimes.SECTION_BY_FEED_FILE)


class TestSearch(unittest.TestCase):
    def items(self):
        return nytimes.parse_rss(RSS)

    def test_matches_every_word_in_headline_or_summary(self):
        found = nytimes.search_items(self.items(),"important news")
        self.assertEqual([i["link"].rsplit("/",1)[-1] for i in found],["story.html"])
        self.assertEqual(nytimes.search_items(self.items(),"important zebra"),[])
        self.assertEqual(nytimes.search_items(self.items(),""),[])
        self.assertEqual(nytimes.search_items(self.items(),"   "),[])

    def test_search_is_case_insensitive_and_checks_summary(self):
        self.assertEqual(len(nytimes.search_items(self.items(),"SUMMARY")),1)

    def test_headline_matches_rank_above_summary_matches(self):
        def item(title,summary,published):
            return {"title": title,"link": title,"summary": summary,"author": "","published": published,
                    "category": "","image": None,"caption": "","credit": ""}
        ranked = nytimes.search_items([item("other","about python",300),item("python tips","",100)],"python")
        self.assertEqual([i["title"] for i in ranked],["python tips","other"])

    def test_doc_has_the_fields_the_app_reads(self):
        doc = nytimes.search_doc(nytimes.parse_rss(RSS)[0])
        for key in ("og:title","url","snippet","thumbnail_150","pdate","udate","col","byl","pt"):
            self.assertIn(key,doc)
        self.assertEqual(doc["pt"],"article")          # the app drops any other page type
        self.assertEqual(doc["og:title"],"Big & Important News")
        self.assertTrue(doc["thumbnail_150"].endswith("-thumbLarge.jpg"))
        self.assertEqual(doc["byl"],"By Jane Doe and John Roe")

    def test_dates_use_eastern_time_in_the_apps_formats(self):
        doc = nytimes.search_doc(nytimes.parse_rss(RSS)[0])   # 05:19:36 UTC = 00:19:36 EST
        self.assertEqual(doc["pdate"],"20261128")
        self.assertEqual(doc["udate"],"20261128001936")

    def test_item_without_image_has_empty_thumbnail(self):
        doc = nytimes.search_doc(nytimes.parse_rss(RSS)[1])
        self.assertEqual(doc["thumbnail_150"],"")

    def test_response_is_paginated_and_wrapped_like_the_app_expects(self):
        def item(i):
            return {"title": f"word {i}","link": f"https://x/{i}","summary": "","author": "","published": i,
                    "category": "","image": None,"caption": "","credit": ""}
        items = [item(i) for i in range(25)]
        first = nytimes.build_search_response(items,"word",0)
        self.assertEqual(len(first["response"]["docs"]),nytimes.SEARCH_PAGE_SIZE)
        self.assertEqual(first["response"]["meta"]["hits"],25)
        last = nytimes.build_search_response(items,"word",2)
        self.assertEqual(len(last["response"]["docs"]),5)
        self.assertEqual(nytimes.build_search_response(items,"word",9)["response"]["docs"],[])
        self.assertEqual(nytimes.build_search_response(items,"nothing",0)["response"]["docs"],[])


class TestProxy(unittest.IsolatedAsyncioTestCase):
    async def test_search_endpoint_returns_json_with_matches(self):
        proxy = NYTimesProxy()
        async def fake_all():
            return nytimes.parse_rss(RSS)
        proxy.fetch_all_items = fake_all
        flow = make_flow("http://www.nytimes.com/svc/cse/v2/sitesearch.json?query=important&pt=article:blogs&date_range_lower=20300509&page=0")
        self.assertTrue(await proxy.request(flow))
        self.assertEqual(flow.response.status_code,200)
        self.assertIn("application/json",flow.response.headers["Content-Type"])
        self.assertNotIn("Content-Encoding",flow.response.headers)
        data = json.loads(flow.response.raw_content)
        self.assertEqual(len(data["response"]["docs"]),1)

    async def test_search_with_no_matches_or_bad_page_is_still_valid_json(self):
        proxy = NYTimesProxy()
        async def fake_all():
            return nytimes.parse_rss(RSS)
        proxy.fetch_all_items = fake_all
        for url in ("http://www.nytimes.com/svc/cse/v2/sitesearch.json?query=zzzz&page=0",
                    "http://www.nytimes.com/svc/cse/v2/sitesearch.json?query=important&page=abc",
                    "http://www.nytimes.com/svc/cse/v2/sitesearch.json"):
            flow = make_flow(url)
            self.assertTrue(await proxy.request(flow))
            self.assertIn("docs",json.loads(flow.response.raw_content)["response"])

    async def test_fetch_all_items_merges_every_section_without_duplicates(self):
        proxy = NYTimesProxy()
        asked = []
        async def fake_fetch(name):
            asked.append(name)
            return nytimes.parse_rss(RSS)
        proxy.fetch_rss = fake_fetch
        items = await proxy.fetch_all_items()
        self.assertEqual(len(items),2)          # same two links from every feed
        self.assertEqual(len(asked),len(set(asked)))
        self.assertIn("World",asked)
        self.assertIn("MostEmailed",asked)

    async def test_other_nytimes_pages_are_not_touched(self):
        flow = make_flow("http://www.nytimes.com/2026/11/28/us/politics/story.html")
        self.assertFalse(await NYTimesProxy().request(flow))
        self.assertIsNone(flow.response)


    async def test_latestfeed_served_as_raw_gzip(self):
        flow = make_flow("http://platforms.nytimes.com/mobile/v2/json/iphone/latestfeed.json.gz")
        self.assertTrue(await NYTimesProxy().request(flow))
        self.assertEqual(flow.response.status_code,200)
        # raw gzip bytes, and no Content-Encoding (the app gunzips by itself)
        self.assertNotIn("Content-Encoding",flow.response.headers)
        self.assertEqual(flow.response.raw_content[:2],b"\x1f\x8b")
        data = json.loads(gzip.decompress(flow.response.raw_content))
        self.assertIn("sections",data)
        self.assertIn("Date",flow.response.headers)

    async def test_section_feed_built_from_rss(self):
        proxy = NYTimesProxy()
        asked = []
        async def fake_fetch(rss_name):
            asked.append(rss_name)
            return nytimes.parse_rss(RSS)
        proxy.fetch_rss = fake_fetch
        flow = make_flow("http://platforms.nytimes.com/mobile/v2/json/iphone/world.json.gz")
        self.assertTrue(await proxy.request(flow))
        self.assertEqual(asked,["World"])
        data = json.loads(gzip.decompress(flow.response.raw_content))
        self.assertEqual(len(data["assets"]),2)
        self.assertEqual(data["assets"][0]["section"],"world")

    async def test_sports_merges_feeds_newest_first_without_duplicates(self):
        proxy = NYTimesProxy()
        def item(link,published):
            return {"title": link,"link": link,"summary": "","author": "","published": published,
                    "category": "","image": None,"caption": "","credit": ""}
        feeds = {
            "ProFootball": [item("a",100),item("shared",300)],
            "Soccer": [item("shared",300),item("b",200)],
        }
        async def fake_fetch(name):
            return feeds.get(name)
        proxy.fetch_rss = fake_fetch
        merged = await proxy.fetch_section_items(nytimes.SPORTS_FEEDS)
        self.assertEqual([i["link"] for i in merged],["shared","b","a"])

    async def test_section_items_none_only_when_every_feed_fails(self):
        proxy = NYTimesProxy()
        async def all_fail(name):
            return None
        proxy.fetch_rss = all_fail
        self.assertIsNone(await proxy.fetch_section_items(("A","B")))
        async def one_ok(name):
            return [] if name == "A" else None
        proxy.fetch_rss = one_ok
        self.assertEqual(await proxy.fetch_section_items(("A","B")),[])

    def test_diagnostic_section_removed_and_sections_marked_selected(self):
        sections = nytimes.build_manifest()["sections"]
        self.assertNotIn("proxynews",[s["sectionName"] for s in sections])
        self.assertTrue(all(s["userSelected"] is True for s in sections))

    async def test_section_feed_failure_returns_503(self):
        proxy = NYTimesProxy()
        async def fake_fetch(rss_name):
            return None
        proxy.fetch_rss = fake_fetch
        flow = make_flow("http://platforms.nytimes.com/mobile/v2/json/iphone/us.json.gz")
        self.assertTrue(await proxy.request(flow))
        self.assertEqual(flow.response.status_code,503)

    async def test_unknown_feed_is_404(self):
        flow = make_flow("http://platforms.nytimes.com/mobile/v2/json/iphone/nope.json.gz")
        self.assertTrue(await NYTimesProxy().request(flow))
        self.assertEqual(flow.response.status_code,404)

    async def test_other_hosts_and_paths_are_ignored(self):
        proxy = NYTimesProxy()
        for url in ("https://www.nytimes.com/2026/11/28/us/story.html",
                    "http://platforms.nytimes.com/other/path",
                    "https://example.com/mobile/v2/json/iphone/latestfeed.json.gz"):
            flow = make_flow(url)
            self.assertFalse(await proxy.request(flow))
            self.assertIsNone(flow.response)

    async def test_rss_cached_between_requests(self):
        from unittest.mock import patch
        proxy = NYTimesProxy()
        calls = []
        class FakeResponse:
            def read(self): return RSS.encode()
            def __enter__(self): return self
            def __exit__(self,*a): return False
        def fake_urlopen(request,timeout=None):
            calls.append(request.full_url)
            return FakeResponse()
        with patch.object(nytimes.urllib.request,"urlopen",fake_urlopen):
            first = await proxy.fetch_rss("World")
            second = await proxy.fetch_rss("World")
        self.assertEqual(len(calls),1)
        self.assertEqual(first,second)
        self.assertTrue(calls[0].endswith("/World.xml"))


if __name__ == "__main__":
    unittest.main()
