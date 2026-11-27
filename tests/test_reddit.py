import unittest
from unittest.mock import MagicMock
from mitmproxy import http
from src.services.reddit import RedditProxy,REDDIT_APP_CONFIG_JSON

class TestRedditProxy(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.proxy = RedditProxy()

    def _create_flow(self,url,method="GET",headers=None):
        flow = MagicMock(spec=http.HTTPFlow)
        req = MagicMock(spec=http.Request)
        req.url = url
        req.method = method
        
        #parse host from url
        from urllib.parse import urlsplit
        parts = urlsplit(url)
        req.pretty_host = parts.hostname or ""
        req.path = parts.path
        req.headers = headers or {}
        flow.request = req
        flow.response = None
        flow.metadata = {}
        return flow

    async def test_mobile_config_gateway_post(self):
        """Test POST https://gateway.reddit.com/redditmobile/1/ios/config is intercepted and returns 200 JSON."""
        flow = self._create_flow("https://gateway.reddit.com/redditmobile/1/ios/config", method="POST")
        result = await self.proxy.request(flow)

        self.assertTrue(result)
        self.assertIsNotNone(flow.response)
        self.assertEqual(flow.response.status_code,200)
        self.assertEqual(flow.response.raw_content,REDDIT_APP_CONFIG_JSON)
        self.assertIn("application/json",flow.response.headers.get("Content-Type",""))

    async def test_mobile_config_www_get(self):
        """Test GET https://www.reddit.com/redditmobile/1/ios/config is intercepted and returns 200 JSON."""
        flow = self._create_flow("https://www.reddit.com/redditmobile/1/ios/config",method="GET")
        result = await self.proxy.request(flow)

        self.assertTrue(result)
        self.assertIsNotNone(flow.response)
        self.assertEqual(flow.response.status_code,200)
        self.assertEqual(flow.response.raw_content,REDDIT_APP_CONFIG_JSON)

    async def test_mobile_config_old_reddit_get(self):
        """Test GET https://old.reddit.com/redditmobile/1/ios/config returns 200 JSON instead of 404."""
        flow = self._create_flow("https://old.reddit.com/redditmobile/1/ios/config",method="GET")
        result = await self.proxy.request(flow)

        self.assertTrue(result)
        self.assertIsNotNone(flow.response)
        self.assertEqual(flow.response.status_code,200)
        self.assertEqual(flow.response.raw_content,REDDIT_APP_CONFIG_JSON)

    async def test_mobile_handshake_get(self):
        """Test GET https://www.reddit.com/mobile/ios/1/handshake (v1.0) is intercepted and returns 200 JSON."""
        flow = self._create_flow("https://www.reddit.com/mobile/ios/1/handshake",method="GET")
        result = await self.proxy.request(flow)

        self.assertTrue(result)
        self.assertIsNotNone(flow.response)
        self.assertEqual(flow.response.status_code,200)
        self.assertEqual(flow.response.raw_content,REDDIT_APP_CONFIG_JSON)
        self.assertIn("application/json",flow.response.headers.get("Content-Type",""))

    async def test_fp_access_token_post(self):
        """Test POST https://www.reddit.com/api/fp/1/auth/access_token is intercepted and returns 200 JSON token."""
        flow = self._create_flow("https://www.reddit.com/api/fp/1/auth/access_token", method="POST")
        result = await self.proxy.request(flow)

        self.assertTrue(result)
        self.assertIsNotNone(flow.response)
        self.assertEqual(flow.response.status_code,200)
        self.assertIn(b"access_token",flow.response.raw_content)
        self.assertIn("application/json",flow.response.headers.get("Content-Type",""))

    async def test_browser_web_page_rendered(self):
        """Test standard web browsing to www.reddit.com routes to oauth and transforms JSON to HTML."""
        flow = self._create_flow(
            "https://www.reddit.com/r/technology",
            method="GET",
            headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 8_4_1 like Mac OS X) AppleWebKit/600.1.4 (KHTML, like Gecko) Version/8.0 Mobile/12H321 Safari/600.1.4"}
        )
        proxy = RedditProxy(token="test_token")
        result = await proxy.request(flow)

        self.assertFalse(result)
        self.assertEqual(flow.request.url,"https://oauth.reddit.com/r/technology.json")
        self.assertEqual(flow.request.headers.get("Authorization"),"Bearer test_token")

        # Mock JSON response from oauth.reddit.com
        flow.response = MagicMock(spec=http.Response)
        flow.response.headers = {"Content-Type": "application/json; charset=UTF-8"}
        flow.response.text = '{"kind": "Listing", "data": {"children": [{"data": {"title": "Tech News", "subreddit": "technology", "author": "user1", "score": 100, "num_comments": 20, "created_utc": 1700000000}}]}}'
        resp_result = proxy.response(flow)
        self.assertTrue(resp_result)
        self.assertIn("text/html", flow.response.headers.get("Content-Type", ""))
        self.assertIn("Tech News", flow.response.text)
        self.assertIn("r/technology", flow.response.text)

    async def test_browser_navigation_headers_stripped_for_oauth(self):
        """A Referer from the previous page made Reddit answer 403 'blocked by network security'."""
        flow = self._create_flow(
            "https://www.reddit.com/r/askspain/comments/1y6xv5m/alguien_ha_cambiado_su_voto_a_ra%C3%ADz_del_debate/",
            method="GET",
            headers={
                "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 6_1_3 like Mac OS X)",
                "Referer": "http://reddit.com/",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Upgrade-Insecure-Requests": "1",
                "Cookie": "a=b",
            },
        )
        proxy = RedditProxy(token="test_token")
        await proxy.request(flow)
        self.assertTrue(flow.request.url.startswith("https://oauth.reddit.com/r/askspain/comments/"))
        for header in ("Referer","Upgrade-Insecure-Requests","Cookie"):
            self.assertNotIn(header,flow.request.headers)
        self.assertEqual(flow.request.headers["Accept"],"application/json")
        self.assertEqual(flow.request.headers["Authorization"],"Bearer test_token")

    async def test_blocked_comments_show_explanation_page(self):
        flow = self._create_flow("https://oauth.reddit.com/r/x/comments/abc/title.json")
        flow.metadata["reddit_render_html"] = True
        flow.response = MagicMock(spec=http.Response)
        flow.response.status_code = 403
        flow.response.headers = {"Content-Type": "text/html"}
        flow.response.text = "<body>You've been blocked by network security.</body>"
        self.assertTrue(RedditProxy().response(flow))
        self.assertIn("reddit_client_id",flow.response.text)
        self.assertIn("prefs/apps",flow.response.text)
        self.assertNotIn("blocked by network security.</body>",flow.response.text)
        self.assertIn("text/html",flow.response.headers["Content-Type"])

    async def test_blocked_page_changes_when_app_configured(self):
        flow = self._create_flow("https://oauth.reddit.com/r/x/comments/abc/title.json")
        flow.metadata["reddit_render_html"] = True
        flow.response = MagicMock(spec=http.Response)
        flow.response.status_code = 429
        flow.response.headers = {"Content-Type": "text/html"}
        flow.response.text = "x"
        RedditProxy(client_id="id",client_secret="secret").response(flow)
        self.assertIn("rate limited",flow.response.text)
        self.assertNotIn("prefs/apps",flow.response.text)

    def _archived_thread(self):
        post = {"name":"t3_abc","title":"Archived post","subreddit":"askspain","author":"op",
                "score":5,"num_comments":2,"created_utc":1700000000,"permalink":"/r/askspain/comments/abc/x/",
                "url":"https://www.reddit.com/r/askspain/comments/abc/x/","is_self":True,"selftext":"hello"}
        comment = {"kind":"t1","data":{"name":"t1_c1","author":"bob","score":3,"created_utc":1700000100,
                                       "body":"archived comment","replies":""}}
        return [{"kind":"Listing","data":{"children":[{"kind":"t3","data":post}]}},
                {"kind":"Listing","data":{"children":[comment]}}]

    async def test_comments_served_from_archive_without_reddit_app(self):
        proxy = RedditProxy(token="t",archive_fallback=True)
        async def fake_fetch(post_id):
            self.assertEqual(post_id,"1y6xv5m")
            return self._archived_thread()
        proxy.fetch_archived_thread = fake_fetch
        flow = self._create_flow("https://www.reddit.com/r/askspain/comments/1y6xv5m/alguien_ha_cambiado/")
        flow.request.method = "GET"
        result = await proxy.request(flow)
        self.assertTrue(result)
        self.assertEqual(flow.response.status_code,200)
        body = flow.response.text
        self.assertIn("archived comment",body)
        self.assertIn("Arctic Shift",body)
        self.assertIn("Archived post",body)

    async def test_archive_failure_falls_back_to_reddit(self):
        proxy = RedditProxy(token="t",archive_fallback=True)
        async def fake_fetch(post_id):
            return None
        proxy.fetch_archived_thread = fake_fetch
        flow = self._create_flow("https://www.reddit.com/r/askspain/comments/1y6xv5m/x/")
        result = await proxy.request(flow)
        self.assertFalse(result)
        self.assertTrue(flow.request.url.startswith("https://oauth.reddit.com/r/askspain/comments/"))

    async def test_archive_not_used_with_reddit_app_or_for_listings(self):
        called = []
        async def fake_fetch(post_id):
            called.append(post_id)
            return self._archived_thread()
        with_app = RedditProxy(client_id="i",client_secret="s",archive_fallback=True)
        with_app.fetch_archived_thread = fake_fetch
        await with_app.request(self._create_flow("https://www.reddit.com/r/askspain/comments/abc/x/"))
        listing = RedditProxy(token="t",archive_fallback=True)
        listing.fetch_archived_thread = fake_fetch
        await listing.request(self._create_flow("https://www.reddit.com/r/askspain/"))
        self.assertEqual(called,[])

    async def test_archive_disabled_by_default(self):
        proxy = RedditProxy(token="t")
        flow = self._create_flow("https://www.reddit.com/r/askspain/comments/abc/x/")
        await proxy.request(flow)
        self.assertTrue(flow.request.url.startswith("https://oauth.reddit.com/"))

    async def test_archive_fetch_builds_reddit_shaped_thread_sorted_by_score(self):
        import json as jsonlib
        from unittest.mock import patch
        replies = {"kind":"Listing","data":{"children":[
            {"kind":"t1","data":{"name":"t1_r1","score":1,"replies":""}},
            {"kind":"t1","data":{"name":"t1_r2","score":9,"replies":""}}]}}
        payloads = {
            "posts/ids": {"data":[{"name":"t3_abc","title":"T"}]},
            "comments/tree": {"data":[
                {"kind":"t1","data":{"name":"t1_a","score":2,"replies":replies}},
                {"kind":"t1","data":{"name":"t1_b","score":50,"replies":""}}]},
        }
        class FakeResponse:
            def __init__(self,body): self.body = body
            def read(self): return self.body
            def __enter__(self): return self
            def __exit__(self,*args): return False
        def fake_urlopen(request,timeout=None):
            for key,value in payloads.items():
                if key in request.full_url:
                    return FakeResponse(jsonlib.dumps(value).encode())
            raise AssertionError(request.full_url)
        with patch("src.services.reddit.urllib.request.urlopen",fake_urlopen):
            thread = await RedditProxy().fetch_archived_thread("abc")
        top = [c["data"]["name"] for c in thread[1]["data"]["children"]]
        self.assertEqual(top,["t1_b","t1_a"])
        nested = thread[1]["data"]["children"][1]["data"]["replies"]["data"]["children"]
        self.assertEqual([c["data"]["name"] for c in nested],["t1_r2","t1_r1"])
        self.assertEqual(thread[0]["data"]["children"][0]["kind"],"t3")

    async def test_subreddit_search_served_from_archive(self):
        proxy = RedditProxy(token="t",archive_fallback=True)
        seen = {}
        async def fake_search(subreddit,query):
            seen.update(subreddit=subreddit,query=query)
            return [{"name":"t3_x","title":"Found it","subreddit":subreddit,"author":"a","score":3,
                     "num_comments":1,"created_utc":1700000000,"permalink":"/r/jailbreak/comments/x/f/",
                     "url":"https://example.com","domain":"example.com"}]
        proxy.fetch_archived_search = fake_search
        flow = self._create_flow("https://www.reddit.com/r/jailbreak/search?q=ios+6&restrict_sr=on")
        flow.request.method = "GET"
        self.assertTrue(await proxy.request(flow))
        self.assertEqual(seen,{"subreddit":"jailbreak","query":"ios 6"})
        body = flow.response.text
        self.assertIn("Found it",body)
        self.assertIn("newest matches first",body)

    async def test_global_search_shows_help_with_subreddit_shortcut(self):
        proxy = RedditProxy(token="t",archive_fallback=True)
        flow = self._create_flow("https://www.reddit.com/search?q=python")
        flow.request.method = "GET"
        self.assertTrue(await proxy.request(flow))
        body = flow.response.text
        self.assertIn("isn&rsquo;t available",body)
        self.assertIn('href="/r/python/"',body)

    async def test_global_search_help_escapes_query(self):
        proxy = RedditProxy(token="t",archive_fallback=True)
        flow = self._create_flow("https://www.reddit.com/search?q=%3Cscript%3E")
        flow.request.method = "GET"
        await proxy.request(flow)
        self.assertNotIn("<script>",flow.response.text)

    async def test_search_archive_failure_falls_back_to_reddit(self):
        proxy = RedditProxy(token="t",archive_fallback=True)
        async def fake_search(subreddit,query):
            return None
        proxy.fetch_archived_search = fake_search
        flow = self._create_flow("https://www.reddit.com/r/jailbreak/search?q=x")
        self.assertFalse(await proxy.request(flow))
        self.assertTrue(flow.request.url.startswith("https://oauth.reddit.com/r/jailbreak/search.json"))

    async def test_app_comments_request_served_as_reddit_json(self):
        import json as jsonlib
        proxy = RedditProxy(token="t",archive_fallback=True)
        thread = self._archived_thread()
        calls = []
        async def fake_fetch(post_id):
            calls.append(post_id)
            return thread
        proxy.fetch_archived_thread = fake_fetch
        flow = self._create_flow(
            "https://oauth.reddit.com/comments/1y6xv5m/.json?sort=top&limit=200",
            headers={"User-Agent": "Reddit/1.0 (iPod; iOS 6.1.3)","Authorization": "Bearer x"})
        flow.request.method = "GET"
        self.assertTrue(await proxy.request(flow))
        self.assertEqual(calls,["1y6xv5m"])
        self.assertIn("application/json",flow.response.headers["Content-Type"])
        data = jsonlib.loads(flow.response.text)
        self.assertEqual(len(data),2)
        comment = data[1]["data"]["children"][0]["data"]
        self.assertIn("&lt;div class=",comment["body_html"])
        self.assertIn("archived comment",comment["body_html"])
        #the cached thread used by the web frontend stays untouched
        self.assertNotIn("body_html",thread[1]["data"]["children"][0]["data"])

    async def test_app_listing_requests_not_intercepted(self):
        proxy = RedditProxy(token="t",archive_fallback=True)
        async def fake_fetch(post_id):
            raise AssertionError("must not be called")
        proxy.fetch_archived_thread = fake_fetch
        flow = self._create_flow("https://oauth.reddit.com/.json?limit=25",headers={"User-Agent": "Reddit/1.0"})
        flow.request.method = "GET"
        self.assertFalse(await proxy.request(flow))

    def test_archive_get_retries_busy_server(self):
        import io, json as jsonlib, urllib.error
        from unittest.mock import patch
        from src.services import reddit as reddit_module
        class Ok:
            def read(self): return jsonlib.dumps({"data":[1,2]}).encode()
            def __enter__(self): return self
            def __exit__(self,*a): return False
        attempts = []
        def fake_urlopen(request,timeout=None):
            attempts.append(1)
            if len(attempts) < 3:
                raise urllib.error.HTTPError(request.full_url,422,"busy",{},io.BytesIO(b"{}"))
            return Ok()
        with patch.object(reddit_module.urllib.request,"urlopen",fake_urlopen), \
                patch.object(reddit_module.time,"sleep",lambda s: None):
            self.assertEqual(reddit_module.archive_get("posts/ids?ids=t3_x"),[1,2])
        self.assertEqual(len(attempts),3)

    def test_archive_get_does_not_retry_client_errors(self):
        import io, urllib.error
        from unittest.mock import patch
        from src.services import reddit as reddit_module
        attempts = []
        def fake_urlopen(request,timeout=None):
            attempts.append(1)
            raise urllib.error.HTTPError(request.full_url,400,"bad",{},io.BytesIO(b"{}"))
        with patch.object(reddit_module.urllib.request,"urlopen",fake_urlopen):
            with self.assertRaises(urllib.error.HTTPError):
                reddit_module.archive_get("posts/search?x=1")
        self.assertEqual(len(attempts),1)

    async def test_app_user_agent_not_redirected(self):
        """Test requests with Reddit App User-Agent are not redirected to old.reddit.com."""
        flow = self._create_flow(
            "https://www.reddit.com/r/technology.json",
            method="GET",
            headers={"User-Agent": "Reddit/2.0.1 (iOS 8.4.1)"}
        )
        result = await self.proxy.request(flow)

        self.assertFalse(result)
        self.assertIsNone(flow.response)

    async def test_alien_blue_json_request_rewrites_ua(self):
        """Test Alien Blue requests to .json rewrite User-Agent to modern UA and do not redirect."""
        flow = self._create_flow(
            "https://www.reddit.com/.json?limit=25",
            method="GET",
            headers={"User-Agent": "AlienBlue/2.9.0 (iPhone; iOS 6.1.3; Scale/2.00)"}
        )
        result = await self.proxy.request(flow)

        self.assertFalse(result)
        self.assertIsNone(flow.response)
        self.assertIn("Mozilla/5.0", flow.request.headers["User-Agent"])

    async def test_api_reddit_com_host(self):
        """Test requests to api.reddit.com rewrite UA and do not redirect."""
        flow = self._create_flow(
            "https://api.reddit.com/r/all.json",
            method="GET",
            headers={"User-Agent": "AlienBlue/2.9.0"}
        )
        result = await self.proxy.request(flow)

        self.assertFalse(result)
        self.assertIsNone(flow.response)
        self.assertIn("Mozilla/5.0", flow.request.headers["User-Agent"])

    async def test_oauth_host_not_redirected(self):
        """Test requests to oauth.reddit.com are not redirected to old.reddit.com."""
        flow = self._create_flow("https://oauth.reddit.com/api/v1/me", method="GET", headers={"Authorization": "bearer token123"})
        result = await self.proxy.request(flow)

        self.assertFalse(result)
        self.assertIsNone(flow.response)

    async def test_access_token_post_not_redirected(self):
        """Test OAuth access_token POST is not redirected."""
        flow = self._create_flow("https://www.reddit.com/api/v1/access_token", method="POST")
        result = await self.proxy.request(flow)

        self.assertFalse(result)
        self.assertIsNone(flow.response)

    async def test_image_proxy_rewrite(self):
        """Test old.reddit.com/legacy-proxy-image/ rewriting."""
        flow = self._create_flow("https://old.reddit.com/legacy-proxy-image/xyz.jpg", method="GET")
        result = await self.proxy.request(flow)

        self.assertTrue(result)
        self.assertEqual(flow.request.url, "https://preview.redd.it/xyz.jpg")

    async def test_gallery_redirect(self):
        """Test gallery redirection to comments."""
        flow = self._create_flow("https://www.reddit.com/gallery/abc123", method="GET")
        result = await self.proxy.request(flow)

        self.assertTrue(result)
        self.assertIsNotNone(flow.response)
        self.assertEqual(flow.response.status_code, 302)
        self.assertEqual(flow.response.headers["Location"], "https://old.reddit.com/comments/abc123")

    def test_old_reddit_response_styling(self):
        """Test that old.reddit.com HTML responses receive mobile styling and viewport."""
        flow = self._create_flow("https://old.reddit.com/r/technology", method="GET")
        flow.response = MagicMock(spec=http.Response)
        flow.response.headers = {"Content-Type": "text/html; charset=UTF-8"}
        flow.response.text = '<html><head><meta name="viewport" content="width=1024"></head><body></body></html>'

        result = self.proxy.response(flow)

        self.assertTrue(result)
        self.assertIn('<meta name="viewport" content="width=device-width,initial-scale=1.0">', flow.response.text)
        self.assertIn('id="legacy-proxy-mobile"', flow.response.text)

    async def test_cookie_injection(self):
        """Test that configured reddit_cookie is injected into requests."""
        proxy_with_cookie = RedditProxy(cookie="reddit_session=abc123xyz")
        flow = self._create_flow("https://www.reddit.com/.json?limit=25", method="GET")
        await proxy_with_cookie.request(flow)
        self.assertEqual(flow.request.headers.get("Cookie"), "reddit_session=abc123xyz")

    async def test_token_injection(self):
        """Test that configured reddit_token is injected as Bearer token."""
        proxy_with_token = RedditProxy(token="my_oauth_token")
        flow = self._create_flow("https://oauth.reddit.com/r/technology.json", method="GET")
        await proxy_with_token.request(flow)
        self.assertEqual(flow.request.headers.get("Authorization"), "Bearer my_oauth_token")

    async def test_token_routes_json_to_oauth(self):
        """Test that web JSON requests (e.g. Alien Blue) are routed to oauth.reddit.com with Bearer token."""
        proxy_with_token = RedditProxy(token="my_oauth_token")
        flow = self._create_flow("https://www.reddit.com/.json?limit=25", method="GET", headers={"User-Agent": "AlienBlue/2.9.0"})
        await proxy_with_token.request(flow)
        self.assertEqual(flow.request.url, "https://oauth.reddit.com/.json?limit=25")
        self.assertEqual(flow.request.headers.get("Authorization"), "Bearer my_oauth_token")

    async def test_reddit_image_url_ampersand_unescaping(self):
        """Test that &amp; in image preview URLs is fixed to &."""
        flow = self._create_flow("https://preview.redd.it/7lznj9rec9kh1.jpeg?width=140&amp;height=140&amp;s=abc", method="GET")
        result = await self.proxy.request(flow)
        self.assertFalse(result)
        self.assertEqual(flow.request.url, "https://preview.redd.it/7lznj9rec9kh1.jpeg?width=140&height=140&s=abc")
        self.assertIn("Mozilla/5.0", flow.request.headers.get("User-Agent", ""))
        self.assertIn("image/jpeg", flow.request.headers.get("Accept", ""))

    def test_reddit_json_response_ampersand_unescaping(self):
        """Test that &amp; in JSON API responses is unescaped to &."""
        flow = self._create_flow("https://oauth.reddit.com/.json", method="GET")
        flow.response = MagicMock(spec=http.Response)
        flow.response.headers = {"Content-Type": "application/json; charset=UTF-8"}
        flow.response.text = '{"url": "https://preview.redd.it/xyz.jpg?width=140&amp;height=140&amp;s=123"}'
        result = self.proxy.response(flow)
        self.assertTrue(result)
        self.assertIn("&height=140&s=123", flow.response.text)
        self.assertNotIn("&amp;", flow.response.text)

    async def test_fp_access_token_with_configured_token(self):
        """Test POST /api/fp/1/auth/access_token returns the active token when configured."""
        proxy = RedditProxy(token="my_active_jwt_token")
        flow = self._create_flow("https://www.reddit.com/api/fp/1/auth/access_token", method="POST")
        await proxy.request(flow)
        self.assertIn(b"my_active_jwt_token", flow.response.raw_content)

    async def test_oauth_header_overridden_with_active_token(self):
        """Test that oauth.reddit.com requests always have Authorization overridden with the active token."""
        proxy = RedditProxy(token="my_active_jwt_token")
        flow = self._create_flow(
            "https://oauth.reddit.com/hot.json",
            method="GET",
            headers={"Authorization": "Bearer old_or_dummy_token"}
        )
        await proxy.request(flow)
        self.assertEqual(flow.request.headers.get("Authorization"), "Bearer my_active_jwt_token")

if __name__ == "__main__":
    unittest.main()
