import re
import copy
import json
import time
import base64
import asyncio
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit
from mitmproxy import http
from patchright.async_api import async_playwright
import platform
from . import reddit_render as render

REDDIT_WEB_HOSTS = {"reddit.com","www.reddit.com"}
REDDIT_API_HOSTS = {
    "gateway.reddit.com",
    "oauth.reddit.com",
    "gql.reddit.com",
    "api.reddit.com",
}
REDDIT_IMAGE_HOSTS = {
    "preview.redd.it",
    "external-preview.redd.it",
    "i.redd.it",
    "v.redd.it",
    "b.thumbs.redditmedia.com",
    "a.thumbs.redditmedia.com",
}
REDDIT_HOSTS = REDDIT_WEB_HOSTS | REDDIT_API_HOSTS | REDDIT_IMAGE_HOSTS

# Reddit 2.2's ABExperimentManager.parseConfig reads global, experiments
# and buckets. Keep the optional experiments off for the guest client.
REDDIT_APP_CONFIG_JSON = json.dumps({
    "global": {
        "app_version_check": {"min_version": 0},
        "upload": {"image_url": {"image_url": "", "client_id": "", "disclaimer": ""}},
        "info_url": {
            "user_agreement": "https://www.reddit.com/policies/user-agreement",
            "content_policy": "https://www.reddit.com/policies/content-policy",
            "privacy_policy": "https://www.reddit.com/policies/privacy-policy",
        },
    },
    "experiments": {
        "content_type": {},
        "domain_name": {"domain_aliases": {}},
        "push_notification": {"cadance": 0},
        "ads": {"mopub": {"active": False}},
        "onboarding_random": {"active": False, "randomize": False},
        "mainfeed_recommendation_tabs": {"active": False},
        "mainfeed_content_carousel": {"active": False},
        "login_enhancements": {"show_skip": True, "show_fb": False},
    },
    "buckets": [],
    "reddit_url": "https://www.reddit.com",
}).encode("utf-8")
REDDIT_APP_AUTH_TOKEN_JSON = b'{"access_token":"legacy_proxy_token","token_type":"bearer","expires_in":86400,"scope":"*"}'

REDDIT_APP_USER_AGENTS = (
    "Reddit/",
    "com.reddit.Reddit",
    "RedditMobile",
    "AlienBlue",
    "Apollo",
    "iReddit",
)

#headers a browser adds to page navigations that must not reach oauth.reddit.com
BROWSER_NAVIGATION_HEADERS = (
    "Referer",
    "Origin",
    "Cookie",
    "Upgrade-Insecure-Requests",
    "Sec-Fetch-Site",
    "Sec-Fetch-Mode",
    "Sec-Fetch-Dest",
    "Sec-Fetch-User",
)

#public Reddit archive (no account needed); used when Reddit blocks anonymous
#tokens from reading comments
ARCHIVE_API = "https://arctic-shift.photon-reddit.com/api"
ARCHIVE_USER_AGENT = "legacyiOSProxy (reddit comments fallback)"
ARCHIVE_CACHE_SECONDS = 300
SEARCH_PATH_RE = re.compile(r"^(?:/r/([^/]+))?/search/?$",re.IGNORECASE)
SUBREDDIT_NAME_RE = re.compile(r"^[A-Za-z0-9_]{2,21}$")
SEARCH_NOTICE = (
    "Search comes from a public Reddit archive: newest matches first, "
    "and only inside one subreddit."
)
COMMENTS_PATH_RE = re.compile(r"^(?:/r/[^/]+)?/comments/([a-z0-9]+)(?:/|$)",re.IGNORECASE)

ARCHIVE_NOTICE = (
    "Comments come from a public Reddit archive (Arctic Shift), so they can be "
    "a little out of date and sorted by score."
)

MODERN_USER_AGENT = "Mozilla/5.0 (iPhone; CPU iPhone OS 16_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.5 Mobile/15E148 Safari/604.1"

LISTING_TEMPLATE = (Path(__package__).parent / "html" / "reddit_listing.html").read_text(encoding="utf-8")
COMMENTS_TEMPLATE = (Path(__package__).parent / "html" / "reddit_comments.html").read_text(encoding="utf-8")
REDDIT_CSS = (Path(__package__).parent / "css" / "reddit.css").read_text(encoding="utf-8")
REDDIT_APP_CSS = (Path(__package__).parent / "css" / "reddit_app.css").read_text(encoding="utf-8")
REDDIT_MOBILE_CSS = f"""
<style id="legacy-proxy-mobile">
{REDDIT_CSS}
</style>
"""

if platform.system() == "Darwin":
    CHROME_PATH = Path("/Applications/Google Chrome.app")
elif platform.system() == "Linux":
    CHROME_PATH = Path("/usr/bin/google-chrome")
else:
    CHROME_PATH = Path()
    
REDDIT_PROFILE_PATH = Path.home() / ".legacyProxy-reddit-profile"

def decode_jwt_exp(token: str) -> float:
    try:
        parts = token.split(".")
        if len(parts) >= 2:
            padded = parts[1]+"="*(4-len(parts[1])%4)
            payload = json.loads(base64.b64decode(padded))
            exp = payload.get("exp")
            return float(exp) if exp else 0.0
    except Exception:
        pass
    return 0.0

def archive_get(path,attempts=3):
    """GET from the archive API (blocking; run in an executor).

    The archive answers 422 "Timeout. Maybe slow down a bit" (or 429/5xx) when it
    is busy, so retry a couple of times with a short growing pause.
    """
    request = urllib.request.Request(
        f"{ARCHIVE_API}/{path}",headers={"User-Agent": ARCHIVE_USER_AGENT})
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request,timeout=25) as response:
                return json.loads(response.read().decode("utf-8")).get("data") or []
        except urllib.error.HTTPError as e:
            retryable = e.code in (422,429) or e.code >= 500
            if not retryable or attempt == attempts-1:
                raise
            time.sleep(1.5*(attempt+1))


class RedditProxy:
    def __init__(self,cookie: str = "",token: str = "",client_id: str = "",client_secret: str = "",chrome_headless: bool = True,config = None,archive_fallback: bool = False):
        self.archive_fallback = archive_fallback
        self._archive_cache = {}
        self.cookie = cookie.strip() if isinstance(cookie,str) else ""
        self.token = token.strip() if isinstance(token,str) else ""
        self.client_id = client_id.strip() if isinstance(client_id,str) else ""
        self.client_secret = client_secret.strip() if isinstance(client_secret,str) else ""
        self.chrome_headless = chrome_headless
        self.config = config

        #extract token_v2 from cookie string if not explicitly passed
        if not self.token and "token_v2" in self.cookie:
            match = re.search(r'token_v2="?([^";]+)"?',self.cookie)
            if match:
                self.token = match.group(1)

        self._access_token = self.token
        self._token_expires_at = decode_jwt_exp(self.token) if self.token else 0.0
        self._lock = asyncio.Lock()
        self._is_fetching = False

    def is_token_valid(self) -> bool:
        if not self._access_token:
            return False
        if not self._token_expires_at:
            return True
        return time.time() < self._token_expires_at-300

    async def fetch_guest_token(self) -> str:
        async with self._lock:
            if self.is_token_valid():
                return self._access_token

            print("[INFO] Auto-fetching Reddit guest token_v2 via Chrome...")
            pw = None
            context = None
            try:
                pw = await async_playwright().start()
                REDDIT_PROFILE_PATH.mkdir(parents=True,exist_ok=True)
                launch_opts = {
                    "user_data_dir": str(REDDIT_PROFILE_PATH),
                    "headless": self.chrome_headless,
                    "no_viewport": True,
                    "args": [
                        "--disable-blink-features=AutomationControlled",
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                    ]
                }
                if CHROME_PATH.exists():
                    launch_opts["channel"] = "chrome"

                context = await pw.chromium.launch_persistent_context(
                    **launch_opts,
                    user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                )
                page = context.pages[0] if context.pages else await context.new_page()
                for attempt in range(2):
                    try:
                        await page.goto("https://www.reddit.com", wait_until="domcontentloaded", timeout=15000)
                        await asyncio.sleep(2)
                        break
                    except Exception:
                        if attempt == 0:
                            await asyncio.sleep(1)

                cookies = await context.cookies()
                token = None
                for c in cookies:
                    if c.get("name") == "token_v2":
                        token = c.get("value")
                        break

                if token:
                    self._access_token = token
                    self._token_expires_at = decode_jwt_exp(token) or (time.time()+82800)
                    hours_left = (self._token_expires_at - time.time())/3600
                    print(f"[INFO] Successfully auto-extracted Reddit guest token_v2 (expires in {hours_left:.1f}h)")
                    if self.config:
                        self.config.services.reddit_token = token
                        from src.utils import update_config_file
                        update_config_file(self.config)
                    return token
                else:
                    print("[WARN] token_v2 cookie not found in Reddit cookies")
            except Exception as e:
                print(f"[ERROR] Failed to auto-fetch Reddit guest token: {e}")
            finally:
                if context:
                    await context.close()
                if pw:
                    await pw.stop()

            return self._access_token

    def get_token(self) -> str:
        now = time.time()
        if self._access_token and (not self.client_id or now < self._token_expires_at):
            return self._access_token

        if self.client_id and self.client_secret:
            try:
                auth = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
                req = urllib.request.Request(
                    "https://www.reddit.com/api/v1/access_token",
                    data=b"grant_type=client_credentials",
                    headers={
                        "Authorization": f"Basic {auth}",
                        "User-Agent": MODERN_USER_AGENT,
                        "Content-Type": "application/x-www-form-urlencoded",
                    }
                )
                resp = urllib.request.urlopen(req,timeout=10)
                data = json.loads(resp.read())
                new_token = data.get("access_token")
                if new_token:
                    self._access_token = new_token
                    expires_in = data.get("expires_in",3600)
                    self._token_expires_at = now+expires_in-60
                    print(f"[INFO] automatically fetched/refreshed Reddit OAuth token (valid for {expires_in}s)")
                    return self._access_token
            except Exception as e:
                print(f"[WARN] failed to refresh Reddit token: {e}")

        return self._access_token

    async def get_token_async(self) -> str:
        if not self.is_token_valid():
            if self.client_id and self.client_secret:
                return self.get_token()
            return await self.fetch_guest_token()
        return self.get_token()

    async def start_auto_refresh(self):
        """Background task to periodically refresh the Reddit token before expiration."""
        while True:
            try:
                if not self.is_token_valid():
                    await self.get_token_async()
            except Exception as e:
                print(f"[WARN] Background Reddit token auto-refresh error: {e}")
            await asyncio.sleep(3600)

    async def request(self,flow):
        host = flow.request.pretty_host
        url = flow.request.url

        #fix html-escaped ampersands in urls (common in legacy ab thumbnail urls)
        if "&amp;" in url:
            url = url.replace("&amp;", "&")
            flow.request.url = url

        parts = urlsplit(url)

        #The 2.x app requests its feed from the mobile gateway. Return a
        #Reddit listing by forwarding to the public front-page listing API.
        if (host in (REDDIT_HOSTS | {"old.reddit.com"})
                and flow.request.method == "GET"
                and parts.path.rstrip("/") == "/redditmobile/1/mainfeed"):
            params = urllib.parse.parse_qs(parts.query)
            sort = params.get("sort",["hot"])[0].lower()
            if sort not in {"hot","new","top","rising","controversial"}:
                sort = "hot"
            query = {key: params[key][0] for key in ("after","before","count","limit","t")
                     if params.get(key)}
            query.setdefault("limit","25")
            query.update({"raw_json":"1","sr_detail":"1"})
            path = "/.json" if sort == "hot" else f"/{sort}.json"
            flow.request.url = urlunsplit((
                "https","oauth.reddit.com",path,urllib.parse.urlencode(query),""))
            flow.metadata["reddit_mobile_mainfeed"] = True
            token = await self.get_token_async()
            if token:
                flow.request.headers["Authorization"] = f"Bearer {token}"
            else:
                flow.request.headers.pop("Authorization",None)
            for header in BROWSER_NAVIGATION_HEADERS:
                flow.request.headers.pop(header,None)
            # A cached 304 leaves the old app with no listing to decode.
            for header in ("If-None-Match","If-Modified-Since","Range"):
                flow.request.headers.pop(header,None)
            flow.request.headers["User-Agent"] = MODERN_USER_AGENT
            flow.request.headers["Accept"] = "application/json"
            flow.request.headers["Accept-Encoding"] = "identity"
            print(f"[INFO] forwarding Reddit mobile mainfeed to {path} (sort={sort})")
            return False

        #Handle config and handshake separately from content endpoints.
        if host in (REDDIT_HOSTS | {"old.reddit.com"}) and (
            (parts.path.startswith("/redditmobile/") or parts.path.startswith("/mobile/"))
            and parts.path.rstrip("/").endswith(("/config","/handshake"))
        ):
            print(f"[INFO] serving mocked Reddit mobile config/handshake for: {url}")
            flow.response = http.Response.make(
                200,
                REDDIT_APP_CONFIG_JSON,
                {
                    "Content-Type": "application/json; charset=utf-8",
                    "Cache-Control": "max-age=3600",
                    "Access-Control-Allow-Origin": "*",
                },
            )
            return True

        #handle reddit first party auth token requests (v1.0 - v1.5 guest/login)
        if host in (REDDIT_HOSTS | {"old.reddit.com"}) and parts.path.startswith("/api/fp/"):
            print(f"[INFO] serving mocked Reddit FP auth token for: {url}")
            active_token = (await self.get_token_async()) or "legacy_proxy_token"
            body = f'{{"access_token":"{active_token}","token_type":"bearer","expires_in":86400,"scope":"*"}}'.encode("utf-8")
            flow.response = http.Response.make(
                200,
                body,
                {
                    "Content-Type": "application/json; charset=utf-8",
                    "Cache-Control": "no-store",
                    "Access-Control-Allow-Origin": "*",
                },
            )
            return True

        if host == "old.reddit.com" and parts.path.startswith("/legacy-proxy-image/"):
            #rewrite request to point to the original image
            image_path = "/"+parts.path[len("/legacy-proxy-image/"):]
            flow.request.url = urlunsplit(
                ("https","preview.redd.it",image_path,parts.query,"")
            )
            flow.request.headers["Accept"] = "image/jpeg,image/png,image/*;q=0.8,*/*;q=0.5"
            return True

        user_agent = flow.request.headers.get("User-Agent","")

        #rewrite legacy app user agents to modern browser User-Agent to avoid Reddit 403 blocks
        if any(app_ua in user_agent for app_ua in REDDIT_APP_USER_AGENTS):
            flow.request.headers["User-Agent"] = MODERN_USER_AGENT

        #handle gallery URLs
        if host in REDDIT_WEB_HOSTS|{"old.reddit.com"} and parts.path.startswith("/gallery/"):
            gallery_id = parts.path[len("/gallery/"):].split("/",1)[0]
            if gallery_id:
                redirect_url = urlunsplit(
                    (parts.scheme,"old.reddit.com",f"/comments/{gallery_id}",parts.query,parts.fragment)
                )
                flow.response = http.Response.make(
                    302,
                    b"",
                    {"Location": redirect_url,"Cache-Control": "no-store"},
                )
                return True

        #handle image hosts
        if host in REDDIT_IMAGE_HOSTS or host.endswith(".redd.it") or host.endswith(".redditmedia.com"):
            flow.request.headers["User-Agent"] = MODERN_USER_AGENT
            if "Accept" not in flow.request.headers or "*/*" in flow.request.headers.get("Accept", ""):
                flow.request.headers["Accept"] = "image/jpeg,image/png,image/*;q=0.8,*/*;q=0.5"
            return False

        #check if this is an api/data request (e.g. alien blue, reddit app, json endpoints)
        is_api = host in REDDIT_API_HOSTS or ((host in REDDIT_WEB_HOSTS or host == "api.reddit.com") and self.is_api_request(flow, parts.path))
        if (is_api and self.archive_fallback and flow.request.method == "GET"
                and not (self.client_id and self.client_secret)
                and (host in REDDIT_WEB_HOSTS or host in {"oauth.reddit.com","api.reddit.com"})):
            #Reddit apps: comments are blocked for guest tokens, serve them from the archive
            app_path = parts.path[:-5] if parts.path.endswith(".json") else parts.path
            match = COMMENTS_PATH_RE.match(app_path.rstrip("/")+"/")
            if match:
                thread = await self.fetch_archived_thread(match.group(1).lower())
                if thread:
                    print(f"[INFO] serving Reddit app comments for {match.group(1)} from the archive")
                    flow.response = http.Response.make(
                        200,
                        json.dumps(self._with_html_fields(copy.deepcopy(thread))).encode("utf-8"),
                        {
                            "Content-Type": "application/json; charset=utf-8",
                            "Cache-Control": "no-store",
                            "Access-Control-Allow-Origin": "*",
                        },
                    )
                    return True

        if is_api:
            active_token = await self.get_token_async()
            # Reddit's edge began rejecting the literal /r/<sub>/comments/
            # route with a 403 even though listing endpoints still work.
            # Redlib found that keeping the separator URL-encoded avoids
            # that path rule while Reddit still routes it as a normal slash.
            api_path = re.sub(
                r"(?i)(/r/[^/]+)/(comments/)",
                r"\1%2F\2",
                parts.path,
                count=1,
            )
            if self.cookie:
                existing_cookie = flow.request.headers.get("Cookie","")
                if not existing_cookie:
                    flow.request.headers["Cookie"] = self.cookie
                elif "reddit_session" not in existing_cookie:
                    flow.request.headers["Cookie"] = f"{existing_cookie}; {self.cookie}"

            if active_token:
                if host in REDDIT_WEB_HOSTS or host == "api.reddit.com":
                    flow.request.url = urlunsplit(("https","oauth.reddit.com",api_path,parts.query,parts.fragment))
                elif api_path != parts.path:
                    flow.request.url = urlunsplit((parts.scheme,parts.netloc,api_path,parts.query,parts.fragment))
                flow.request.headers["Authorization"] = f"Bearer {active_token}"

            flow.request.headers["User-Agent"] = MODERN_USER_AGENT
            return False

        #handle web browser navigation on reddit.com/www.reddit.com/old.reddit.com (bypasses reddit's login popup)
        if host in REDDIT_WEB_HOSTS or host == "old.reddit.com":
            flow.metadata["reddit_render_html"] = True
            clean_path = parts.path
            #if redirected to login?reason=lor2, extract destination path
            if clean_path.startswith("/login"):
                dest_match = re.search(r'dest=([^&]+)',parts.query)
                if dest_match:
                    from urllib.parse import unquote
                    dest_url = unquote(dest_match.group(1))
                    dest_parts = urlsplit(dest_url)
                    clean_path = dest_parts.path or "/"

            #Reddit blocks anonymous guest tokens from reading comments and
            #search, so without a Reddit app configured use the public archive
            if (self.archive_fallback and flow.request.method == "GET"
                    and not (self.client_id and self.client_secret)):
                search = SEARCH_PATH_RE.match(clean_path)
                if search:
                    query_text = urllib.parse.parse_qs(parts.query).get("q",[""])[0].strip()
                    subreddit = search.group(1)
                    page = None
                    if subreddit and query_text:
                        posts = await self.fetch_archived_search(subreddit,query_text)
                        if posts is not None:
                            listing = {"kind":"Listing","data":{
                                "children":[{"kind":"t3","data":post} for post in posts],
                                "after":None,"before":None}}
                            page = self._render_listing(
                                listing,clean_path,parts.query,notice=SEARCH_NOTICE)
                    elif not subreddit:
                        page = self._render_search_help(query_text)
                    if page:
                        flow.response = http.Response.make(
                            200,page.encode("utf-8"),
                            {"Content-Type": "text/html; charset=utf-8","Cache-Control": "no-store"})
                        return True

                match = COMMENTS_PATH_RE.match(clean_path)
                if match:
                    thread = await self.fetch_archived_thread(match.group(1).lower())
                    if thread:
                        print(f"[INFO] serving Reddit comments for {match.group(1)} from the archive")
                        flow.response = http.Response.make(
                            200,
                            self._render_comments(
                                thread,clean_path,parts.query,
                                notice=ARCHIVE_NOTICE).encode("utf-8"),
                            {"Content-Type": "text/html; charset=utf-8","Cache-Control": "no-store"},
                        )
                        return True

            active_token = await self.get_token_async()
            api_path = clean_path.rstrip("/") or "/"
            if not api_path.endswith(".json"):
                api_path = f"{api_path}.json" if api_path != "/" else "/.json"

            flow.request.url = urlunsplit(("https","oauth.reddit.com",api_path,parts.query,parts.fragment))
            if active_token:
                flow.request.headers["Authorization"] = f"Bearer {active_token}"
            flow.request.headers["User-Agent"] = MODERN_USER_AGENT
            #this is now an API call, not a page navigation: drop the browser
            #navigation headers. A Referer like "http://reddit.com/" (added by
            #Safari when following a link) makes Reddit's edge answer
            #"403 blocked by network security" on the oauth host.
            for header in BROWSER_NAVIGATION_HEADERS:
                flow.request.headers.pop(header,None)
            flow.request.headers["Accept"] = "application/json"
            return False

        return False

    @staticmethod
    def _sort_comments_by_score(nodes):
        nodes.sort(key=lambda node: -((node.get("data") or {}).get("score") or 0))
        for node in nodes:
            replies = (node.get("data") or {}).get("replies")
            if isinstance(replies,dict):
                RedditProxy._sort_comments_by_score(
                    (replies.get("data") or {}).get("children") or [])

    async def fetch_archived_thread(self,post_id):
        """Post + comment tree from the public archive, in Reddit's JSON shape."""
        cached = self._archive_cache.get(post_id)
        if cached and time.time()-cached[0] < ARCHIVE_CACHE_SECONDS:
            return cached[1]

        loop = asyncio.get_running_loop()
        try:
            posts,tree = await asyncio.gather(
                loop.run_in_executor(None,archive_get,f"posts/ids?ids=t3_{post_id}"),
                loop.run_in_executor(None,archive_get,f"comments/tree?link_id=t3_{post_id}&limit=500"),
            )
        except Exception as e:
            print(f"[WARN] Reddit archive fallback failed for {post_id}: {type(e).__name__}: {e}")
            return None
        if not posts:
            return None
        self._sort_comments_by_score(tree)
        thread = [
            {"kind":"Listing","data":{"children":[{"kind":"t3","data":posts[0]}]}},
            {"kind":"Listing","data":{"children":tree}},
        ]
        self._archive_cache[post_id] = (time.time(),thread)
        return thread

    async def fetch_archived_search(self,subreddit,query):
        """Posts in one subreddit matching a query, newest first, or None."""
        key = ("search",subreddit.lower(),query.lower())
        cached = self._archive_cache.get(key)
        if cached and time.time()-cached[0] < ARCHIVE_CACHE_SECONDS:
            return cached[1]

        params = urllib.parse.urlencode({
            "subreddit": subreddit,"query": query,"limit": 50,"sort": "desc"})

        try:
            posts = await asyncio.get_running_loop().run_in_executor(
                None,archive_get,f"posts/search?{params}")
        except Exception as e:
            print(f"[WARN] Reddit archive search failed: {type(e).__name__}: {e}")
            return None
        self._archive_cache[key] = (time.time(),posts)
        return posts

    def _render_search_help(self,query):
        """Global search isn't possible without Reddit's API: explain and offer a shortcut."""
        import html as htmllib
        shortcut = ""
        if SUBREDDIT_NAME_RE.match(query or ""):
            name = htmllib.escape(query)
            shortcut = f'<p>Open the subreddit <a href="/r/{name}/"><b>r/{name}</b></a>.</p>'
        context = render.parse_context("/search",urllib.parse.urlencode({"q": query}))
        return self._fill_template(LISTING_TEMPLATE,{
            "title": "Reddit search",
            "css": REDDIT_APP_CSS,
            "header": render.render_header(context),
            "content": (
                '<div class="rp-post"><div class="rp-main">'
                '<div class="rp-ptitle">Searching all of Reddit isn&rsquo;t available</div>'
                '<div class="rp-body"><p>Reddit blocks site-wide search for this proxy. '
                "You can still search <b>inside one subreddit</b>: open it and use its search box.</p>"
                f"{shortcut}</div></div></div>"
            ),
        })

    @staticmethod
    def _with_html_fields(thread):
        """Reddit apps read body_html/selftext_html; the archive only has plain text."""
        import html as htmllib

        def to_html(text):
            paragraphs = [
                "<p>"+htmllib.escape(part).replace("\n","<br>")+"</p>"
                for part in (text or "").split("\n\n") if part.strip()
            ]
            return htmllib.escape('<div class="md">'+"".join(paragraphs)+"</div>")

        def walk(nodes):
            for node in nodes or []:
                item = node.get("data") or {}
                if node.get("kind") == "t1":
                    item.setdefault("body_html",to_html(item.get("body")))
                    replies = item.get("replies")
                    if isinstance(replies,dict):
                        walk((replies.get("data") or {}).get("children"))
                elif node.get("kind") == "t3":
                    item.setdefault("selftext_html",
                                    to_html(item.get("selftext")) if item.get("selftext") else None)

        for listing in thread:
            walk((listing.get("data") or {}).get("children"))
        return thread

    def _render_blocked_page(self,status,has_app_credentials):
        """Explain a Reddit 401/403/429 instead of showing its 190 KB block page."""
        if has_app_credentials:
            detail = (
                "<p>Reddit rejected the request even though a Reddit app is configured. "
                "Check that <code>reddit_client_id</code> and <code>reddit_client_secret</code> "
                "in <code>config.json</code> are correct, and wait a few minutes if "
                "you were rate limited (429).</p>"
            )
        else:
            detail = (
                "<p>Reddit only lets its anonymous guest token read listings, so posts and "
                "comments are blocked (&ldquo;blocked by network security&rdquo;). "
                "To fix it, create a free app for your own Reddit account:</p><ol>"
                '<li>Open <b>reddit.com/prefs/apps</b> and press <i>create another app</i>.</li>'
                "<li>Choose type <b>script</b>, any name, and "
                "<code>http://localhost:8080</code> as redirect URI.</li>"
                "<li>Copy the id (under the app name) and the secret into "
                "<code>config.json</code> as <code>reddit_client_id</code> and "
                "<code>reddit_client_secret</code>, then restart the proxy.</li></ol>"
            )
        header = render.render_header(render.parse_context("/",""))
        return self._fill_template(LISTING_TEMPLATE,{
            "title": f"Reddit {status}",
            "css": REDDIT_APP_CSS,
            "header": header,
            "content": (
                '<div class="rp-post"><div class="rp-main">'
                f'<div class="rp-ptitle">Reddit answered {int(status)}</div>'
                f'<div class="rp-body">{detail}</div></div></div>'
            ),
        })

    def _time_ago(self,created_utc):
        return render.time_ago(created_utc)

    def _render_comment_tree(self,comments):
        return render.render_comment_tree(comments)

    @staticmethod
    def _fill_template(template,values):
        """Single-pass {{name}} substitution (user text can't inject markers)."""
        return re.sub(
            r"\{\{(\w+)\}\}",
            lambda match: values.get(match.group(1),match.group(0)),
            template,
        )

    def _render_listing(self,data,current_path,query,notice=""):
        context = render.parse_context(current_path,query)
        context["notice"] = notice
        return self._fill_template(LISTING_TEMPLATE,{
            "title": render.esc(f'{context["title"]} : reddit.com'),
            "css": REDDIT_APP_CSS,
            "header": render.render_header(context),
            "content": render.render_listing_content(data,context),
        })

    def _render_comments(self,data,current_path,query,notice=""):
        context = render.parse_context(current_path,query)
        context["notice"] = notice
        post = data[0]["data"]["children"][0]["data"]
        sub = post.get("subreddit") or ""
        context.update(kind="sub",sub=sub,base=f"/r/{sub}",title=f"r/{sub}",sort="")
        return self._fill_template(COMMENTS_TEMPLATE,{
            "title": render.esc(f'{post.get("title","")} : {sub}'),
            "css": REDDIT_APP_CSS,
            "header": render.render_header(context),
            "content": render.render_comments_content(data,context),
        })

    def is_api_request(self,flow,path):
        accept = flow.request.headers.get("Accept","").lower()
        user_agent = flow.request.headers.get("User-Agent","")
        return (
            flow.request.method not in {"GET","HEAD"}
            or path.startswith("/api/")
            or path.startswith("/redditmobile/")
            or path.startswith("/mobile/")
            or path.startswith("/svc/")
            or path.startswith("/graphql")
            or path.endswith(".json")
            or path.endswith(".xml")
            or "application/json" in accept
            or "application/x-protobuf" in accept
            or "Authorization" in flow.request.headers
            or "X-Reddit-Session" in flow.request.headers
            or any(app_ua in user_agent for app_ua in REDDIT_APP_USER_AGENTS)
        )

    def response(self,flow):
        host = flow.request.pretty_host.lower()
        if host not in REDDIT_HOSTS and not host.endswith(".reddit.com") and not host.endswith(".redd.it"):
            return

        content_type = flow.response.headers.get("Content-Type","").lower()

        status = getattr(flow.response,"status_code",200)
        if getattr(flow,"metadata",{}).get("reddit_mobile_mainfeed"):
            count = None
            try:
                listing = json.loads(flow.response.text)
                children = (listing.get("data") or {}).get("children")
                if isinstance(children,list):
                    count = len(children)
                    # Send plain UTF-8 JSON with a length the legacy client can read.
                    flow.response.headers.pop("Content-Encoding",None)
                    flow.response.headers.pop("Transfer-Encoding",None)
                    flow.response.content = json.dumps(
                        listing,ensure_ascii=True,separators=(",",":")).encode("utf-8")
                    flow.response.headers["Content-Type"] = "application/json; charset=utf-8"
                    flow.response.headers["Cache-Control"] = "no-store"
            except (ValueError,TypeError,AttributeError):
                pass
            print(f"[INFO] Reddit mobile mainfeed response: status={status}, posts={count}")
        if isinstance(status,int) and status in {401,403,429}:
            has_auth = "Authorization" in flow.request.headers
            print(
                f"[WARN] Reddit answered {status} for {flow.request.url} "
                f"(Authorization sent: {has_auth}, proxy token valid: {self.is_token_valid()})"
            )
            if getattr(flow,"metadata",{}).get("reddit_render_html"):
                flow.response.text = self._render_blocked_page(status,bool(self.client_id and self.client_secret))
                flow.response.headers["Content-Type"] = "text/html; charset=utf-8"
                return True

        if "application/json" in content_type:
            #fix &amp; in json responses
            if "&amp;" in flow.response.text:
                flow.response.text = flow.response.text.replace("&amp;","&")

            #only transform to HTML if explicitly marked for web browser rendering
            if getattr(flow, "metadata", {}).get("reddit_render_html"):
                try:
                    data = json.loads(flow.response.text)
                    parts = urlsplit(flow.request.url)
                    path = parts.path
                    if path.endswith(".json"):
                        path = path[:-5]

                    if isinstance(data, list) and len(data) >= 2:
                        flow.response.text = self._render_comments(data, path, parts.query)
                        flow.response.headers["Content-Type"] = "text/html; charset=utf-8"
                        return True
                    elif isinstance(data, dict) and "data" in data:
                        flow.response.text = self._render_listing(data, path, parts.query)
                        flow.response.headers["Content-Type"] = "text/html; charset=utf-8"
                        return True
                except Exception as e:
                    print(f"[WARN] Failed to transform Reddit JSON to HTML: {e}")

            return True

        if flow.request.pretty_host != "old.reddit.com" or "text/html" not in content_type:
            return False

        html = flow.response.text
        html = re.sub(
            r'<link\b(?=[^>]*\bref=["\']applied_subreddit_stylesheet["\'])[^>]*>',
            "",
            html,
            count=1,
            flags=re.IGNORECASE,
        )
        html = html.replace(
            '<meta name="viewport" content="width=1024">',
            '<meta name="viewport" content="width=device-width,initial-scale=1.0">',
            1,
        )
        html = html.replace(
            "https://preview.redd.it/",
            "https://old.reddit.com/legacy-proxy-image/",
        )
        html = html.replace(
            "//preview.redd.it/",
            "https://old.reddit.com/legacy-proxy-image/",
        )
        html = html.replace("</head>",REDDIT_MOBILE_CSS+"</head>",1) #inject custom css
        flow.response.text = html
        return True
