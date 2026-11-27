import asyncio
import hashlib
import html as htmllib
import json
import re
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qs,parse_qsl,urlencode,urljoin,urlparse
from patchright.async_api import async_playwright
import bs4

TEMPLATE_PATH = Path(__package__).parent/"html"/"google.html"
IMAGE_TEMPLATE_PATH = Path(__package__).parent/"html"/"google_imgs.html"
PROFILE_PATH = Path.home()/".legacyProxy-google-profile"
CHROME_PATH = Path("/Applications/Google Chrome.app")
CACHE_TTL_SECONDS = 300
IMAGE_TARGET = 150
IMAGE_SCROLL_ROUNDS = 12

class GoogleCaptchaError(RuntimeError):
    pass

class GoogleScraper:
    def __init__(self,chrome_headless):
        self.playwright = None
        self.context = None
        self.page = None
        self.lock = asyncio.Lock()
        self._tab_slots = asyncio.Semaphore(4)
        self.cache = {}
        self.image_cache = {}
        self.image_items = {}
        self.html_template = TEMPLATE_PATH.read_text(encoding="utf-8")
        self.image_home = IMAGE_TEMPLATE_PATH.read_text(encoding="utf-8")
        self.chrome_headless = chrome_headless

    async def start(self):
        if self.context:
            return

        self.playwright = await async_playwright().start()
        launch_options = {
            "user_data_dir": str(PROFILE_PATH),
            "headless": self.chrome_headless,
            "no_viewport": True,
            "chromium_sandbox": True,
        }
        if CHROME_PATH.exists():
            launch_options["channel"] = "chrome"

        self.context = await self.playwright.chromium.launch_persistent_context(
            **launch_options
        )
        self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()

    async def _captcha_present(self):
        if "/sorry/" in self.page.url:
            return True
        return bool(await self.page.locator(
            'iframe[src*="recaptcha"],#captcha,form[action*="/sorry/"]'
        ).count())

    async def search(self,url):
        query = parse_qs(urlparse(url).query).get("q",[""])[0]
        tbm = parse_qs(urlparse(url).query).get("tbm",[""])[0]
        if not query:
            return []

        cache_key = (query,tbm)
        cached = self.cache.get(cache_key)
        if cached and monotonic()-cached[0] < CACHE_TTL_SECONDS:
            print(f"using cached Google results for: {query}")
            return cached[1]

        async with self.lock:
            cached = self.cache.get(cache_key)
            if cached and monotonic()-cached[0] < CACHE_TTL_SECONDS:
                return cached[1]

            await self.start()
            if await self._captcha_present():
                raise GoogleCaptchaError(
                    "Google requires a manual CAPTCHA in the Patchright window"
                )

            if self.page.url == "about:blank":
                await self.page.goto(
                    "https://www.google.com/",
                    wait_until="domcontentloaded",
                    timeout=30000,
                )

                for label in ("Aceptar todo","Accept all"):
                    button = self.page.get_by_role("button",name=label)
                    if await button.count():
                        await button.first.click()
                        break

            search_params = {"q": query}
            if tbm == "isch":
                search_params["udm"] = "2"
            elif tbm == "vid":
                search_params["udm"] = "7"
            await self.page.goto(
                "https://www.google.com/search?"+urlencode(search_params),
                wait_until="domcontentloaded",
                timeout=30000,
            )
            await self.page.wait_for_function(
                """params =>
                    location.pathname.indexOf('/sorry') === 0 ||
                    (
                        new URL(location.href).searchParams.get('q') === params.query &&
                        (
                            (!params.images && !params.videos) ||
                            (params.images && (
                                new URL(location.href).searchParams.get('tbm') === 'isch' ||
                                new URL(location.href).searchParams.get('udm') === '2'
                            )) ||
                            (params.videos && (
                                new URL(location.href).searchParams.get('tbm') === 'vid' ||
                                new URL(location.href).searchParams.get('udm') === '7'
                            ))
                        )
                    )
                """,
                arg={"query": query,"images": tbm == "isch","videos": tbm == "vid"},
                timeout=30000,
            )
            await self.page.wait_for_load_state("domcontentloaded")
            if await self._captcha_present():
                raise GoogleCaptchaError(
                    "google requires a manual captcha in the patchright window"
                )
            if tbm == "isch":
                return await self.image_results(query,cache_key)
            if tbm == "vid":
                return await self.video_results(query,cache_key)

            # The first <h3> on the page can be a hidden heading, so wait for
            # a result title (an <h3> inside a link) to exist, not be visible.
            await self.page.locator("a h3").first.wait_for(
                state="attached",timeout=30000)
            
            results = await self.page.locator("h3").evaluate_all(
                """
                titles => titles.flatMap(title => {
                    const link = title.closest("a")
                    if (!link) return []

                    const result = title.closest(".MjjYud") || title.closest(".g")
                    const snippet = result?.querySelector(
                        ".VwiC3b,.aCOpRe,.IsZvec"
                    )
                    return [{
                        title: title.innerText.trim(),
                        link: link.href,
                        snippet: snippet?.innerText.trim() || "",
                    }]
                })
                """
            )
            
            #generate html from template in ./html/google.html
            soup = bs4.BeautifulSoup(self.html_template,"html.parser")
            results_container = soup.find(id="results")
            soup.find("input",attrs={"name":"q"})["value"] = query
            self._set_search_tabs(soup,query)
            
            for result in results:
                result_div = soup.new_tag("div",**{"class":"result"})
                title_h3 = soup.new_tag("h3")
                title_a = soup.new_tag("a",href=result["link"])
                title_a.string = result["title"]
                title_h3.append(title_a)
                domain = soup.new_tag("cite")
                domain.string = urlparse(result["link"]).netloc.removeprefix("www.")
                snippet_p = soup.new_tag("p")
                snippet_p.string = result["snippet"]
                result_div.append(title_h3)
                result_div.append(domain)
                result_div.append(snippet_p)
                results_container.append(result_div)
                
            html_results = str(soup)
            self.cache[cache_key] = (monotonic(),html_results)
            
            return html_results

    async def image_results(self,query,cache_key):
        images = self.page.locator(
            'img.YQ4gaf,img[src*="encrypted-tbn"],img[data-src*="encrypted-tbn"],'
            'a[href*="imgurl="] img,a[href*="imgrefurl="] img,a[href^="/imgres"] img'
        )
        await images.first.wait_for(state="attached",timeout=30000)
        try:
            # thumbnails are lazy-loaded; wait for real (http) ones to appear
            await self.page.wait_for_function(
                """() => document.querySelector(
                    'img.YQ4gaf[src^="http"],'
                    + 'img[src^="https://encrypted-tbn"]:not([src*="/faviconV2"])')""",
                timeout=10000,
            )
        except Exception:
            pass
        await self._load_more_images()
        candidate_count = await images.count()
        results = await images.evaluate_all(
            """
            images => images.flatMap(image => {
                const src = image.getAttribute("data-src") || image.currentSrc || image.src
                const card = image.closest("[data-id]") || image.parentElement
                const anchor = image.closest("a[href]") || card?.querySelector("a[href]")
                let imageUrl = src
                let link = anchor?.href || src
                let anchorUrl = null
                try {
                    anchorUrl = new URL(link)
                    if (!imageUrl?.startsWith("http")) {
                        imageUrl = anchorUrl.searchParams.get("imgurl") || imageUrl
                    }
                    link = anchorUrl.searchParams.get("imgrefurl") ||
                        anchorUrl.searchParams.get("url") ||
                        link
                } catch (_) {}
                let sourceHost = ""
                try {
                    sourceHost = new URL(imageUrl).hostname
                } catch (_) {}
                const isResult =
                    image.classList.contains("YQ4gaf") ||
                    sourceHost.startsWith("encrypted-tbn") ||
                    anchorUrl?.pathname === "/imgres" ||
                    anchorUrl?.searchParams.has("imgurl") ||
                    anchorUrl?.searchParams.has("imgrefurl")
                if (
                    !imageUrl ||
                    !imageUrl.startsWith("http") ||
                    imageUrl.includes("faviconV2") ||
                    /[?&]size=16(&|$)/.test(imageUrl) ||
                    (image.naturalWidth > 0 && image.naturalWidth < 48) ||
                    !isResult ||
                    image.closest("header,nav,form,[role=banner],[role=navigation]")
                ) return []

                return [{
                    image: imageUrl,
                    link: link,
                    title: image.alt || image.getAttribute("aria-label") || "",
                    width: image.naturalWidth || image.width || 0,
                    height: image.naturalHeight || image.height || 0,
                }]
            })
            """
        )
        print(
            f"Google Images candidates for {query}: "
            f"{candidate_count}, accepted: {len(results)}"
        )

        soup = bs4.BeautifulSoup(self.image_home,"html.parser")
        results_container = soup.find(id="results")
        soup.find("input",attrs={"name":"q"})["value"] = query
        self._set_search_tabs(soup,query,True)
        seen = set()
        items = []

        for result in results:
            if len(items) >= IMAGE_TARGET:
                break
            if result["image"] in seen:
                continue
            seen.add(result["image"])
            items.append(result)

            result_div = soup.new_tag("div",**{"class":"image-result"})
            result_a = soup.new_tag("a",href=result["link"])
            result_img = soup.new_tag(
                "img",
                src="/legacy-proxy-google-image?"+urlencode({"url":result["image"]}),
                alt=result["title"],
            )
            result_a.append(result_img)
            result_div.append(result_a)
            if result["title"]:
                title = soup.new_tag("p")
                title.string = result["title"]
                result_div.append(title)
            results_container.append(result_div)

        html_results = str(soup)
        if seen:
            self.cache[cache_key] = (monotonic(),html_results)
            self.image_items[query] = (monotonic(),items)
        return html_results

    async def _load_more_images(self):
        """Scroll so Google lazy-loads more thumbnails (it starts with ~20)."""
        thumbs = self.page.locator(
            'img.YQ4gaf[src^="http"],'
            'img[src^="https://encrypted-tbn"]:not([src*="/faviconV2"])')
        previous = -1
        stalled = 0
        for _ in range(IMAGE_SCROLL_ROUNDS):
            count = await thumbs.count()
            if count >= IMAGE_TARGET:
                break
            stalled = stalled + 1 if count == previous else 0
            if stalled >= 2:
                # maybe a "show more results" button is blocking the scroll
                more = self.page.locator(
                    'input[value*="Mostrar más"],input[value*="Show more"],'
                    '[role="button"]:has-text("Mostrar más resultados"),'
                    '[role="button"]:has-text("Show more results")')
                if await more.count():
                    try:
                        await more.first.click(timeout=2000)
                        stalled = 0
                    except Exception:
                        break
                else:
                    break
            previous = count
            await self.page.evaluate(
                "window.scrollTo(0, document.body.scrollHeight)")
            await self.page.wait_for_timeout(700)
        print(f"Google Images loaded {await thumbs.count()} thumbnails")

    async def image_metadata(self,query):
        """Scraped image results for the Google Search iOS app's native grid."""
        cached = self.image_items.get(query)
        if cached and monotonic()-cached[0] < CACHE_TTL_SECONDS:
            return cached[1]
        self.cache.pop((query,"isch"),None)
        await self.search("/search?"+urlencode({"q":query,"tbm":"isch"}))
        cached = self.image_items.get(query)
        return cached[1] if cached else []

    @staticmethod
    def build_gsamd(items,base="http://www.google.com"):
        """HTML fragment the Google Search iOS app (GSA 3.x) parses for images.

        The app scans top-level <div>s: the one with id="gsamd" holds a JSON
        array of image metadata (keys: id, ou/ow/oh original url/size, tu/tw/th
        thumbnail url/size, pt page title, ru page url, rh host, s snippet).
        """
        metadata = []
        for item in items:
            thumb = base+"/legacy-proxy-google-image?"+urlencode({"url":item["image"]})
            width = int(item.get("width") or 0) or 150
            height = int(item.get("height") or 0) or 150
            link = item.get("link","")
            if not link.startswith(("http://","https://")):
                link = ""
            metadata.append({
                "id": hashlib.md5(item["image"].encode("utf-8")).hexdigest()[:16],
                "ou": thumb,
                "ow": width,
                "oh": height,
                "tu": thumb,
                "tw": width,
                "th": height,
                "pt": item.get("title",""),
                "ru": link,
                "rh": urlparse(link).netloc.removeprefix("www."),
                "s": item.get("title",""),
            })
        payload = json.dumps(metadata,ensure_ascii=True,separators=(",",":"))
        payload = (payload.replace("&","\\u0026")
                   .replace("<","\\u003c").replace(">","\\u003e"))
        return (
            '<div style="display:none" id="gsamd">'+payload+'</div>'
            '<div style="display:none" data-piv="1" id="is_gsa_flags"></div>'
        )

    def _set_search_tabs(self,soup,query,images=False,videos=False):
        tabs = soup.select(".search-tab")
        tabs[0]["href"] = "/search?"+urlencode({"q":query})
        tabs[1]["href"] = "/search?"+urlencode({"q":query,"tbm":"isch"})
        tabs[2]["href"] = "/search?"+urlencode({"q":query,"tbm":"vid"})
        for tab in tabs:
            tab["class"] = [name for name in tab.get("class",[]) if name != "active"]
        tabs[2 if videos else 1 if images else 0]["class"].append("active")

    @staticmethod
    def is_redirect_wrapper(href):
        parsed = urlparse(href)
        return (parsed.scheme in {"http","https"}
                and parsed.hostname in {"google.com","www.google.com"}
                and parsed.path in {"/goto","/url"})

    async def _quick_resolve(self,href):
        """Resolve a Google /goto link without opening any tab, or None."""
        if not self.is_redirect_wrapper(href):
            return href
        try:
            response = await self.context.request.get(
                href,max_redirects=0,timeout=8000,
                headers={"Referer":"https://www.google.com/"})
            if 300 <= response.status < 400:
                return urljoin(href,response.headers.get("location",href))
        except Exception as e:
            print(f"Google redirect resolve failed: {type(e).__name__}: {e}")
        return None

    async def resolve_redirect(self,href):
        """Full resolution for one clicked link (may open a tab)."""
        await self.start()
        quick = await self._quick_resolve(href)
        if quick:
            return quick
        return await self._resolve_redirect(href)

    async def _resolve_redirect(self,href):
        """Follow Google's /goto and /url wrappers to the real destination."""
        if not self.is_redirect_wrapper(href):
            return href
        try:
            response = await self.context.request.get(
                href,max_redirects=0,timeout=10000,
                headers={"Referer":"https://www.google.com/"})
            if 300 <= response.status < 400:
                return urljoin(href,response.headers.get("location",href))
        except Exception as e:
            print(f"Google redirect resolve failed: {type(e).__name__}: {e}")

        # Some links go through an interstitial page that only a real browser
        # follows: open it in a throwaway tab and read where it ends up.
        async with self._tab_slots:
            tab = None
            try:
                tab = await self.context.new_page()
                await tab.goto(href,wait_until="commit",timeout=15000)
                for _ in range(40):
                    current = urlparse(tab.url)
                    if current.hostname not in {None,"","google.com","www.google.com"}:
                        return tab.url
                    await asyncio.sleep(0.25)
            except Exception as e:
                final = tab.url if tab else ""
                if final and urlparse(final).hostname not in {None,"","google.com","www.google.com"}:
                    return final
                print(f"Google redirect tab failed: {type(e).__name__}: {e}")
            finally:
                if tab:
                    await tab.close()
        return href

    @staticmethod
    def _video_thumbnail(url,inline):
        """Prefer a YouTube thumbnail; fall back to Google's inline preview."""
        parsed = urlparse(url)
        video_id = ""
        if parsed.hostname in {"youtube.com","www.youtube.com","m.youtube.com"}:
            video_id = dict(parse_qsl(parsed.query)).get("v","")
        elif parsed.hostname == "youtu.be":
            video_id = parsed.path.strip("/")
        if re.fullmatch(r"[\w-]{6,20}",video_id):
            return "/legacy-proxy-google-image?"+urlencode(
                {"url":f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"})
        return inline if inline.startswith("data:image") else ""

    async def video_results(self,query,cache_key):
        await self.page.locator("a h3").first.wait_for(
            state="attached",timeout=30000)
        for y in (800,1600,2400,3200,0):
            await self.page.evaluate(f"window.scrollTo(0,{y})")
            await self.page.wait_for_timeout(250)
        await self.page.wait_for_timeout(500)
        raw = await self.page.locator("a h3").evaluate_all(
            """
            titles => titles.flatMap(title => {
                const link = title.closest("a")
                if (!link) return []
                let card = link
                while (card.parentElement &&
                       card.parentElement.querySelectorAll("a h3").length === 1) {
                    card = card.parentElement
                }
                const lines = card.innerText.split("\\n")
                    .map(line => line.replace(/\\u00a0/g," ").trim()).filter(Boolean)
                const image = [...card.querySelectorAll("img")].find(img =>
                    /^(data:image|http)/.test(img.currentSrc || img.src || "") &&
                    img.naturalWidth > 40)
                return [{
                    title: title.innerText.trim(),
                    href: link.href,
                    lines: lines,
                    thumb: image ? (image.currentSrc || image.src) : "",
                }]
            })
            """
        )
        # No tabs here: Google shows a "verifying" page per link, which made
        # the search take very long. Links that can't be resolved instantly
        # go through /legacy-proxy-goto and are resolved only when clicked.
        quick = await asyncio.gather(*(self._quick_resolve(r["href"]) for r in raw))
        urls = [
            q or "/legacy-proxy-goto?"+urlencode({"href":r["href"]})
            for q,r in zip(quick,raw)
        ]

        soup = bs4.BeautifulSoup(self.html_template,"html.parser")
        results_container = soup.find(id="results")
        soup.find("input",attrs={"name":"q"})["value"] = query
        soup.find("form",class_="search-form").insert(
            0,soup.new_tag("input",attrs={"type":"hidden","name":"tbm","value":"vid"}))
        self._set_search_tabs(soup,query,videos=True)

        count = 0
        for result,url in zip(raw,urls):
            if not url.startswith(("http://","https://","/legacy-proxy-goto")):
                continue
            lines = [l for l in result["lines"][1:] if l != result["title"]]
            breadcrumb = lines.pop(0) if lines else ""
            duration = next(
                (l for l in lines if re.fullmatch(r"\d{1,2}(:\d{2}){1,2}",l)),"")
            rest = [l for l in lines if l != duration]
            meta = rest.pop() if len(rest) > 1 and " · " in rest[-1] else ""
            snippet = rest[0] if rest else ""
            thumb = self._video_thumbnail(url,result["thumb"])

            card = soup.new_tag("div",**{"class":"result video-result"})
            if thumb:
                thumb_a = soup.new_tag("a",href=url,**{"class":"video-thumb"})
                thumb_a.append(soup.new_tag("img",src=thumb,alt=""))
                if duration:
                    badge = soup.new_tag("span",**{"class":"video-duration"})
                    badge.string = duration
                    thumb_a.append(badge)
                card.append(thumb_a)
            info = soup.new_tag("div",**{"class":"video-info"})
            title_h3 = soup.new_tag("h3")
            title_a = soup.new_tag("a",href=url)
            title_a.string = result["title"]
            title_h3.append(title_a)
            info.append(title_h3)
            cite = soup.new_tag("cite")
            cite.string = breadcrumb or urlparse(url).netloc.removeprefix("www.")
            info.append(cite)
            for text in (meta,snippet):
                if text:
                    paragraph = soup.new_tag("p")
                    paragraph.string = text
                    info.append(paragraph)
            card.append(info)
            card.append(soup.new_tag("div",style="clear:both"))
            results_container.append(card)
            count += 1

        print(f"Google Videos for {query}: {len(raw)} found, {count} shown")
        html_results = str(soup)
        if count:
            self.cache[cache_key] = (monotonic(),html_results)
        return html_results

    async def fetch_image(self,url):
        cached = self.image_cache.get(url)
        if cached:
            return cached

        await self.start()
        response = await self.context.request.get(
            url,
            headers={
                "Accept": "image/jpeg,image/png,image/gif,image/*;q=0.8,*/*;q=0.5",
                "Referer": "https://www.google.com/",
            },
            timeout=30000,
        )
        content_type = response.headers.get("content-type","").split(";",1)[0]
        if not response.ok or not content_type.startswith("image/"):
            print(
                f"Google image fetch failed: {response.status} "
                f"{content_type or 'unknown'} {url}"
            )
            return None

        image = (await response.body(),content_type)
        self.image_cache[url] = image
        return image
        
    async def close(self):
        if self.context:
            await self.context.close()
        if self.playwright:
            await self.playwright.stop()
        self.context = None
        self.page = None
        self.playwright = None
