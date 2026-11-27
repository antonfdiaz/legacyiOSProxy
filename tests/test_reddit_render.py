import unittest
from src.services import reddit_render as render
from src.services.reddit import RedditProxy

NOW = 1700000000


def listing(children,after=None,before=None):
    return {"kind":"Listing","data":{"children":children,"after":after,"before":before}}


def post(**overrides):
    data = {
        "name": "t3_abc","title": "Hello world","subreddit": "python","author": "alice",
        "score": 1234,"num_comments": 1,"created_utc": NOW-7200,"permalink": "/r/python/comments/abc/hello/",
        "url": "https://example.com/page","domain": "example.com","is_self": False,
        "thumbnail": "https://b.thumbs.redditmedia.com/t.jpg",
    }
    data.update(overrides)
    return {"kind":"t3","data":data}


def comment(body="hi",replies="",**overrides):
    data = {
        "name": "t1_c1","author": "bob","score": 5,"created_utc": NOW-60,
        "body": body,"body_html": f"&lt;div class=\"md\"&gt;&lt;p&gt;{body}&lt;/p&gt;&lt;/div&gt;",
        "replies": replies,
    }
    data.update(overrides)
    return {"kind":"t1","data":data}


class TestHelpers(unittest.TestCase):
    def test_format_count(self):
        self.assertEqual(render.format_count(7),"7")
        self.assertEqual(render.format_count(1234),"1.2k")
        self.assertEqual(render.format_count(2000),"2k")
        self.assertEqual(render.format_count(45678),"45k")
        self.assertEqual(render.format_count(1500000),"1.5m")
        self.assertEqual(render.format_count(-1500),"-1.5k")
        self.assertEqual(render.format_count(None),"0")

    def test_time_ago_pluralisation(self):
        self.assertEqual(render.time_ago(NOW-5,now=NOW),"just now")
        self.assertEqual(render.time_ago(NOW-3600,now=NOW),"1 hour ago")
        self.assertEqual(render.time_ago(NOW-7200,now=NOW),"2 hours ago")
        self.assertEqual(render.time_ago(NOW-86400*3,now=NOW),"3 days ago")
        self.assertEqual(render.time_ago(NOW-86400*400,now=NOW),"1 year ago")

    def test_sanitize_strips_active_content(self):
        dirty = ('&lt;p onclick="x()"&gt;hi&lt;script&gt;alert(1)&lt;/script&gt;'
                 '&lt;a href="javascript:alert(1)"&gt;l&lt;/a&gt;&lt;iframe src="x"&gt;&lt;/iframe&gt;&lt;/p&gt;')
        clean = render.sanitize_html(dirty)
        self.assertNotIn("script",clean)
        self.assertNotIn("onclick",clean)
        self.assertNotIn("javascript:",clean)
        self.assertNotIn("iframe",clean)
        self.assertIn("hi",clean)

    def test_safe_url_blocks_other_schemes(self):
        self.assertEqual(render.safe_url("javascript:alert(1)"),"")
        self.assertEqual(render.safe_url("//evil.com/x"),"")
        self.assertEqual(render.safe_url("/r/python/"),"/r/python/")
        self.assertTrue(render.safe_url("https://a.com/?x=1&y=2").startswith("https://a.com/?x=1&amp;y=2"))


class TestContext(unittest.TestCase):
    def test_subreddit_sort(self):
        context = render.parse_context("/r/python/top","t=week")
        self.assertEqual((context["kind"],context["sub"],context["sort"],context["time"]),("sub","python","top","week"))

    def test_front_page(self):
        self.assertEqual(render.parse_context("/","")["kind"],"front")
        self.assertEqual(render.parse_context("/new","")["sort"],"new")

    def test_user_and_search(self):
        self.assertEqual(render.parse_context("/user/bob/comments","")["kind"],"user")
        context = render.parse_context("/r/python/search","q=asyncio&restrict_sr=on")
        self.assertEqual((context["kind"],context["sub"]),("search","python"))

    def test_header_marks_selected_tab_and_time_filter(self):
        header = render.render_header(render.parse_context("/r/python/controversial","t=month"))
        self.assertIn('<li class="rp-selected"><a href="/r/python/controversial">',header)
        self.assertIn('<li class=""><a href="/r/python/new">',header)
        self.assertIn("rp-timefilter",header)
        self.assertIn("class=rp-on>month",header)

    def test_header_has_no_broken_relative_links(self):
        header = render.render_header(render.parse_context("/r/python",""))
        self.assertNotIn('href="python/',header)


class TestListing(unittest.TestCase):
    def render(self,children,path="/r/python",query="",**kwargs):
        context = render.parse_context(path,query)
        return render.render_listing_content(listing(children,**kwargs),context)

    def test_post_shows_thumbnail_score_and_comments(self):
        out = self.render([post()])
        self.assertIn('class="rp-thumb"',out)
        self.assertIn("1.2k points",out)
        self.assertIn("1 comment<",out)
        self.assertIn('href="https://example.com/page"',out)
        self.assertIn("(example.com)",out.replace('<a href="/domain/example.com/">',"").replace("</a>",""))

    def test_self_post_links_to_comments(self):
        out = self.render([post(is_self=True,url="https://www.reddit.com/r/python/comments/abc/hello/",thumbnail="self")])
        self.assertIn("<span>text</span>",out)
        self.assertNotIn("<img",out)
        self.assertIn('class="rp-ptitle"><a href="/r/python/comments/abc/hello/">',out)

    def test_flags_and_flair(self):
        out = self.render([post(over_18=True,stickied=True,spoiler=True,link_flair_text="News")])
        for expected in ("NSFW","pinned","spoiler","News","rp-sticky"):
            self.assertIn(expected,out)

    def test_title_is_escaped(self):
        out = self.render([post(title='<img src=x onerror=alert(1)> &lt;b&gt;')])
        self.assertNotIn("<img src=x",out)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;",out)
        self.assertIn("&lt;b&gt;",out)

    def test_pagination_keeps_params_and_counts(self):
        out = self.render([post()],path="/r/python/top",query="t=week&count=25&after=t3_old",after="t3_next",before="t3_first")
        self.assertIn("after=t3_next",out)
        self.assertIn("t=week",out)
        self.assertIn("count=26",out)       # 25 already seen + 1 shown
        self.assertIn("before=t3_first",out)
        self.assertNotIn("after=t3_old",out)

    def test_no_prev_on_first_page(self):
        out = self.render([post()],after="t3_next",before="t3_first")
        self.assertNotIn("prev",out)

    def test_rank_continues_across_pages(self):
        out = self.render([post()],query="count=25")
        self.assertIn('<span class="rp-rank">26</span>',out)

    def test_user_page_shows_comments_and_posts(self):
        out = self.render([comment("nice",link_title="A thread",permalink="/r/x/comments/1/a/c1/",subreddit="x"),post()],path="/user/bob")
        self.assertIn("A thread",out)
        self.assertIn("commented in",out)
        self.assertIn("Hello world",out)

    def test_search_shows_subreddits(self):
        out = self.render([{"kind":"t5","data":{"display_name":"python","subscribers":1200000,"public_description":"All about Python"}}],path="/search",query="q=python")
        self.assertIn('href="/r/python/"',out)
        self.assertIn("1.2m subscribers",out)

    def test_empty_listing(self):
        self.assertIn("nothing here",self.render([]))


class TestMedia(unittest.TestCase):
    def test_direct_image(self):
        out = render.render_media({"url":"https://i.redd.it/a.jpg"})
        self.assertIn('<img src="https://i.redd.it/a.jpg"',out)

    def test_preview_resolution_is_capped(self):
        preview = {"images":[{"source":{"url":"https://p/full.jpg","width":4000},
                              "resolutions":[{"url":"https://p/320.jpg","width":320},
                                             {"url":"https://p/640.jpg","width":640},
                                             {"url":"https://p/1080.jpg","width":1080}]}]}
        self.assertEqual(render.preview_image({"preview":preview}),"https://p/640.jpg")

    def test_gallery(self):
        data = {"is_gallery":True,"gallery_data":{"items":[{"media_id":"a","caption":"first"},{"media_id":"b"}]},
                "media_metadata":{"a":{"status":"valid","s":{"u":"https://p/a-full.jpg"},"p":[{"u":"https://p/a-320.jpg","x":320}]},
                                  "b":{"status":"valid","s":{"u":"https://p/b-full.jpg"},"p":[]}}}
        out = render.render_media(data)
        self.assertIn("https://p/a-320.jpg",out)
        self.assertIn("https://p/b-full.jpg",out)
        self.assertIn("first",out)

    def test_reddit_video(self):
        data = {"media":{"reddit_video":{"fallback_url":"https://v.redd.it/x/DASH_720.mp4"}}}
        out = render.render_media(data)
        self.assertIn("<video",out)
        self.assertIn("DASH_720.mp4",out)

    def test_link_preview(self):
        data = {"url":"https://news.example.com/a","domain":"news.example.com",
                "preview":{"images":[{"source":{"url":"https://p/s.jpg","width":500},"resolutions":[]}]}}
        out = render.render_media(data)
        self.assertIn("rp-linkpreview",out)
        self.assertIn("news.example.com",out)

    def test_no_media_for_plain_text_post(self):
        self.assertEqual(render.render_media({"url":"https://www.reddit.com/r/python/comments/x/","is_self":True}),"")


class TestComments(unittest.TestCase):
    def thread(self,comments,**post_overrides):
        fields = {"is_self":True,"selftext":"body text",**post_overrides}
        return [listing([post(**fields)]),listing(comments)]

    def context(self,query=""):
        return render.parse_context("/r/python/comments/abc/hello",query)

    def test_markdown_body_is_rendered_not_escaped(self):
        out = render.render_comments_content(self.thread([comment("a <a href=\"https://x.com\">link</a>")]),self.context())
        self.assertIn('<a href="https://x.com">link</a>',out)

    def test_plain_text_fallback_is_escaped(self):
        child = comment("x")
        child["data"]["body_html"] = None
        child["data"]["body"] = "<b>bold</b>\nline2"
        out = render.render_comments_content(self.thread([child]),self.context())
        self.assertIn("&lt;b&gt;bold&lt;/b&gt;<br/>line2",out)

    def test_nested_replies_and_depth_classes(self):
        inner = comment("inner",name="t1_c2",author="carol")
        outer = comment("outer",replies=listing([inner]))
        out = render.render_comments_content(self.thread([outer]),self.context())
        self.assertIn("rp-d0",out)
        self.assertIn("rp-d1",out)
        self.assertLess(out.index("outer"),out.index("inner"))

    def test_op_badge_and_collapsed_low_score(self):
        out = render.render_comments_content(
            self.thread([comment("mine",author="alice"),comment("bad",name="t1_c9",score=-12)]),self.context())
        self.assertIn('class="rp-op">OP',out)
        self.assertIn("rp-collapsed",out)
        self.assertIn("[+]",out)

    def test_more_children_links(self):
        more_t1 = {"kind":"more","data":{"count":4,"parent_id":"t1_c1","children":["x"]}}
        more_t3 = {"kind":"more","data":{"count":30,"parent_id":"t3_abc","children":["y"]}}
        out = render.render_comments_content(self.thread([more_t3,comment("a",replies=listing([more_t1]))]),self.context())
        self.assertIn("/r/python/comments/abc/hello/c1/",out)
        self.assertIn("load more comments (4)",out)
        self.assertIn("?limit=500",out)

    def test_sort_bar_marks_current(self):
        out = render.render_comments_content(self.thread([comment()]),self.context("sort=top"))
        self.assertIn("class=rp-on>top",out)

    def test_deleted_author_not_linked(self):
        out = render.render_comments_content(self.thread([comment("x",author="[deleted]")]),self.context())
        self.assertNotIn('href="/user/[deleted]"',out)

    def test_external_link_hidden_when_media_is_shown(self):
        image = render.render_comments_content(
            self.thread([],is_self=False,url="https://i.redd.it/a.jpg"),self.context())
        self.assertNotIn("rp-extlink",image)
        plain = render.render_comments_content(
            self.thread([],is_self=False,selftext="",url="https://example.com/x"),self.context())
        self.assertIn("rp-extlink",plain)

    def test_no_comments_message(self):
        out = render.render_comments_content(self.thread([]),self.context())
        self.assertIn("no comments yet",out)

    def test_post_header_shows_selftext_and_ratio(self):
        out = render.render_comments_content(self.thread([comment()],upvote_ratio=0.93),self.context())
        self.assertIn("body text",out)
        self.assertIn("93% upvoted",out)


class TestProxyIntegration(unittest.TestCase):
    def setUp(self):
        self.proxy = RedditProxy()

    def test_template_injection_from_user_text_is_inert(self):
        data = listing([post(title="{{content}} {{css}}")])
        out = self.proxy._render_listing(data,"/r/python","")
        self.assertEqual(out.count("Legacy-friendly Reddit frontend"),1)
        self.assertEqual(out.count('<div class="rp-list">'),1)
        self.assertIn("{{content}} {{css}}",out)

    def test_comments_page_has_toggle_script_and_working_links(self):
        data = [listing([post(is_self=True)]),listing([comment()])]
        out = self.proxy._render_comments(data,"/r/python/comments/abc/hello","")
        self.assertIn("function rpToggle",out)
        self.assertIn('href="/r/python/hot"',out)
        self.assertNotIn('href="python/',out)

    def test_title_in_page_title_is_escaped(self):
        data = [listing([post(title="</title><script>x</script>",is_self=True)]),listing([])]
        out = self.proxy._render_comments(data,"/r/python/comments/abc/hello","")
        self.assertNotIn("<title></title><script>",out)


if __name__ == "__main__":
    unittest.main()
