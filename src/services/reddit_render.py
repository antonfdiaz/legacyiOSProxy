"""HTML rendering for the legacy-friendly Reddit frontend.

Pure functions: they take Reddit API JSON (already parsed) and return HTML
strings, so they can be unit-tested without a proxy flow.  Everything coming
from Reddit is escaped; Reddit's own pre-rendered markdown (``body_html``) is
unescaped once and passed through a small sanitizer.
"""
import datetime
import html
import re
from urllib.parse import parse_qsl,urlencode,urlsplit

SORTS = ("hot","new","top","controversial","rising")
TIME_FILTERS = ("hour","day","week","month","year","all")
COMMENT_SORTS = ("best","top","new","controversial","old","qa")
IMAGE_EXTENSIONS = (".jpg",".jpeg",".png",".gif",".webp")
PREVIEW_MAX_WIDTH = 640
MAX_GALLERY_IMAGES = 12
MAX_COMMENT_DEPTH = 10


# ---------------------------------------------------------------- helpers

def esc(value):
    """Escape text from the API (which may arrive already HTML-escaped)."""
    return html.escape(html.unescape(str(value or "")),quote=True)


def safe_url(value):
    """Only http(s) and site-relative URLs are allowed in href/src."""
    value = html.unescape(str(value or "")).strip()
    if value.startswith(("http://","https://")) or (
            value.startswith("/") and not value.startswith("//")):
        return html.escape(value,quote=True)
    return ""


def plural(count,word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def format_count(number):
    try:
        number = int(number)
    except (TypeError,ValueError):
        return "0"
    sign = "-" if number < 0 else ""
    number = abs(number)
    if number < 1000:
        return f"{sign}{number}"
    if number < 10000:
        return f"{sign}{number / 1000:.1f}".rstrip("0").rstrip(".") + "k"
    if number < 1000000:
        return f"{sign}{number // 1000}k"
    return f"{sign}{number / 1000000:.1f}".rstrip("0").rstrip(".") + "m"


def time_ago(created_utc,now=None):
    now = now if now is not None else datetime.datetime.now(
        datetime.timezone.utc).timestamp()
    diff = int(now-(created_utc or 0))
    if diff < 60:
        return "just now"
    if diff < 3600:
        return plural(diff//60,"minute")+" ago"
    if diff < 86400:
        return plural(diff//3600,"hour")+" ago"
    if diff < 86400*30:
        return plural(diff//86400,"day")+" ago"
    if diff < 86400*365:
        return plural(diff//(86400*30),"month")+" ago"
    return plural(diff//(86400*365),"year")+" ago"


_DANGEROUS_BLOCKS = re.compile(
    r"<(script|style|iframe|object|embed|form|svg|math)\b.*?</\1\s*>",
    re.IGNORECASE|re.DOTALL)
_DANGEROUS_TAGS = re.compile(
    r"</?(script|style|iframe|object|embed|form|input|button|link|meta|svg|math)\b[^>]*>",
    re.IGNORECASE)
_EVENT_ATTRS = re.compile(r"""\son\w+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""",re.IGNORECASE)
_JS_URLS = re.compile(r"""(href|src)\s*=\s*(["'])\s*(javascript|data|vbscript):[^"']*\2""",re.IGNORECASE)


def sanitize_html(raw):
    """Unescape Reddit's ``*_html`` field and strip anything active."""
    markup = html.unescape(raw or "")
    markup = _DANGEROUS_BLOCKS.sub("",markup)
    markup = _DANGEROUS_TAGS.sub("",markup)
    markup = _EVENT_ATTRS.sub("",markup)
    markup = _JS_URLS.sub(r'\1="#"',markup)
    return markup


def plain_to_html(text):
    return "<p>"+"<br/>".join(esc(line) for line in (text or "").split("\n"))+"</p>"


def rich_text(item,html_key,text_key):
    """Prefer Reddit's rendered markdown, fall back to escaped plain text."""
    rendered = item.get(html_key)
    if rendered:
        return sanitize_html(rendered)
    text = item.get(text_key) or ""
    return plain_to_html(text) if text else ""


# ------------------------------------------------------------------ media

def _best_resolution(entries,key_url="url",key_w="width"):
    """Largest entry not wider than PREVIEW_MAX_WIDTH, else the smallest."""
    usable = [e for e in entries or [] if e.get(key_url)]
    if not usable:
        return ""
    fitting = [e for e in usable if (e.get(key_w) or 0) <= PREVIEW_MAX_WIDTH]
    chosen = max(fitting,key=lambda e: e.get(key_w) or 0) if fitting else min(
        usable,key=lambda e: e.get(key_w) or 0)
    return chosen[key_url]


def preview_image(post):
    """URL of a reasonably sized preview for a post, or ''."""
    images = (post.get("preview") or {}).get("images") or []
    if not images:
        return ""
    image = images[0]
    entries = list(image.get("resolutions") or [])
    if image.get("source"):
        entries.append(image["source"])
    return _best_resolution(entries)


def _gallery_images(post):
    metadata = post.get("media_metadata") or {}
    items = (post.get("gallery_data") or {}).get("items") or []
    images = []
    for item in items[:MAX_GALLERY_IMAGES]:
        meta = metadata.get(item.get("media_id"),{})
        if meta.get("status") not in (None,"valid"):
            continue
        entries = [{"url":p.get("u"),"width":p.get("x")} for p in meta.get("p") or []]
        source = meta.get("s") or {}
        full = source.get("u") or source.get("gif") or ""
        shown = _best_resolution(entries) or full
        if shown:
            images.append({
                "src": shown,
                "full": full or shown,
                "caption": item.get("caption") or "",
            })
    return images


def render_media(post):
    """Image / gallery / video / link preview for the comments page."""
    url = html.unescape(post.get("url") or "")

    gallery = _gallery_images(post) if post.get("is_gallery") else []
    if gallery:
        parts = ['<div class="rp-gallery">']
        for index,image in enumerate(gallery,start=1):
            caption = (f'<div class="rp-caption">{esc(image["caption"])}</div>'
                       if image["caption"] else "")
            parts.append(
                f'<div class="rp-media"><a href="{safe_url(image["full"])}">'
                f'<img src="{safe_url(image["src"])}" alt="image {index}"/></a>'
                f'{caption}</div>')
        total = len((post.get("gallery_data") or {}).get("items") or [])
        if total > len(gallery):
            parts.append(f'<div class="rp-note">{total-len(gallery)} more images in the gallery</div>')
        parts.append("</div>")
        return "".join(parts)

    reddit_video = ((post.get("secure_media") or post.get("media") or {})
                    .get("reddit_video") or {})
    gif_video = (((post.get("preview") or {}).get("reddit_video_preview")) or {})
    video_src = reddit_video.get("fallback_url") or gif_video.get("fallback_url")
    if video_src:
        poster = preview_image(post)
        poster_attr = f' poster="{safe_url(poster)}"' if poster else ""
        return (
            '<div class="rp-media">'
            f'<video controls="controls" preload="none"{poster_attr} src="{safe_url(video_src)}"></video>'
            f'<div class="rp-note"><a href="{safe_url(video_src)}">open video</a>'
            + ("" if gif_video and not reddit_video else " (no sound in this player)")
            + "</div></div>")

    path = urlsplit(url).path.lower()
    if path.endswith(IMAGE_EXTENSIONS) or post.get("post_hint") == "image":
        shown = url if path.endswith(IMAGE_EXTENSIONS) and not path.endswith(".gif") else (
            preview_image(post) or url)
        if path.endswith(".gif") and preview_image(post):
            shown = preview_image(post)
        return (f'<div class="rp-media"><a href="{safe_url(url)}">'
                f'<img src="{safe_url(shown)}" alt=""/></a></div>')

    thumbnail = preview_image(post)
    oembed = ((post.get("secure_media") or post.get("media") or {}).get("oembed")) or {}
    thumbnail = thumbnail or oembed.get("thumbnail_url") or ""
    if url.startswith("http") and "reddit.com/r/" not in url and thumbnail:
        return (f'<div class="rp-media rp-linkpreview"><a href="{safe_url(url)}">'
                f'<img src="{safe_url(thumbnail)}" alt=""/>'
                f'<span class="rp-linkbar">{esc(post.get("domain") or urlsplit(url).netloc)}</span>'
                "</a></div>")
    return ""


# ----------------------------------------------------------------- context

def parse_context(path,query):
    """Work out what page this is, to build the header and tabs."""
    params = dict(parse_qsl(query,keep_blank_values=True))
    clean = (path or "/").rstrip("/") or "/"
    context = {
        "kind": "other","sub": "","base": "","sort": "","time": params.get("t",""),
        "title": "reddit","params": params,"user": "",
    }

    match = re.match(r"^/r/([^/]+)(?:/(hot|new|top|controversial|rising|best))?$",clean,re.IGNORECASE)
    if match:
        context.update(kind="sub",sub=match.group(1),base="/r/"+match.group(1),
                       sort=(match.group(2) or "hot").lower(),title="r/"+match.group(1))
        if context["sort"] == "best":
            context["sort"] = "hot"
        return context

    match = re.match(r"^/(hot|new|top|controversial|rising|best)$",clean,re.IGNORECASE)
    if clean == "/" or match:
        sort = (match.group(1).lower() if match else "hot")
        context.update(kind="front",base="",sort="hot" if sort == "best" else sort,
                       title="frontpage")
        return context

    match = re.match(r"^/(?:user|u)/([^/]+)(?:/(overview|submitted|comments|gilded|upvoted|saved))?$",clean,re.IGNORECASE)
    if match:
        context.update(kind="user",user=match.group(1),base="/user/"+match.group(1),
                       sort=(match.group(2) or "overview").lower(),title="u/"+match.group(1))
        return context

    match = re.match(r"^(/r/[^/]+)?/search$",clean,re.IGNORECASE)
    if match:
        context.update(kind="search",base=match.group(1) or "",
                       sub=(match.group(1) or "").replace("/r/",""),
                       sort=params.get("sort","relevance"),
                       title="search: "+(params.get("q") or ""))
        return context

    match = re.match(r"^/domain/([^/]+)",clean,re.IGNORECASE)
    if match:
        context.update(title="domain: "+match.group(1))
    return context


def _tab(label,href,selected):
    return (f'<li class="{"rp-selected" if selected else ""}">'
            f'<a href="{href}">{esc(label)}</a></li>')


def render_header(context):
    """Top bar: logo, title, search form, sort tabs, time filter."""
    sub = context["sub"]
    search_action = f"/r/{esc(sub)}/search" if sub and context["kind"] in ("sub","search") else "/search"
    restrict = ('<input type="hidden" name="restrict_sr" value="on"/>'
                if search_action != "/search" else "")
    query = esc(context["params"].get("q",""))
    title_link = esc(context["base"] or "/")
    tabs = []

    if context["kind"] in ("sub","front"):
        base = context["base"]
        for sort in SORTS:
            tabs.append(_tab(sort,f"{esc(base)}/{sort}",context["sort"] == sort))
    elif context["kind"] == "user":
        for sort in ("overview","submitted","comments"):
            tabs.append(_tab(sort,f'{esc(context["base"])}/{sort}',context["sort"] == sort))
    elif context["kind"] == "search":
        base_params = {k: v for k,v in context["params"].items()
                       if k in ("q","restrict_sr")}
        for sort in ("relevance","hot","top","new","comments"):
            href = esc(f'{context["base"]}/search?'+urlencode({**base_params,"sort":sort}))
            tabs.append(_tab(sort,href,context["sort"] == sort))

    time_filter = ""
    if context["kind"] in ("sub","front") and context["sort"] in ("top","controversial"):
        current = context["time"] or "day"
        links = []
        for choice in TIME_FILTERS:
            href = esc(f'{context["base"]}/{context["sort"]}?'+urlencode({"t":choice}))
            links.append(f'<a href="{href}"{" class=rp-on" if choice == current else ""}>{choice}</a>')
        time_filter = f'<div class="rp-timefilter">past: {" ".join(links)}</div>'

    return (
        '<div class="rp-header">'
        '<div class="rp-top"><a class="rp-logo" href="/"><img src="/images/reddit.png" alt="reddit"/></a>'
        f'<a class="rp-title-sub" href="{title_link}">{esc(context["title"])}</a></div>'
        f'<form class="rp-search" action="{search_action}" method="get">'
        f'{restrict}<input class="rp-q" type="text" name="q" value="{query}" placeholder="search"/>'
        '<input class="rp-go" type="submit" value="go"/></form>'
        + (f'<ul class="rp-tabs">{"".join(tabs)}</ul>' if tabs else "")
        + time_filter + "</div>")


# ----------------------------------------------------------------- listing

def _listing_params(params,drop=("after","before","count")):
    return {k: v for k,v in params.items() if k not in drop}


def render_pagination(listing,params,shown):
    after = listing.get("after")
    before = listing.get("before")
    try:
        count = int(params.get("count",0))
    except ValueError:
        count = 0
    base = _listing_params(params)
    parts = []
    if before and count > 0:
        query = urlencode({**base,"count":count+1,"before":before})
        parts.append(f'<a class="rp-prev" rel="nofollow prev" href="?{esc(query)}">&lsaquo; prev</a>')
    if after:
        query = urlencode({**base,"count":count+shown,"after":after})
        parts.append(f'<a class="rp-next" rel="nofollow next" href="?{esc(query)}">next &rsaquo;</a>')
    return f'<div class="rp-pager">{" ".join(parts)}</div>' if parts else ""


def _tags(item):
    tags = []
    if item.get("stickied"):
        tags.append('<span class="rp-tag rp-pinned">pinned</span>')
    if item.get("over_18"):
        tags.append('<span class="rp-tag rp-nsfw">NSFW</span>')
    if item.get("spoiler"):
        tags.append('<span class="rp-tag rp-spoiler">spoiler</span>')
    if item.get("locked"):
        tags.append('<span class="rp-tag">locked</span>')
    flair = item.get("link_flair_text")
    if flair:
        tags.append(f'<span class="rp-tag rp-flair">{esc(flair)}</span>')
    return "".join(tags)


def _thumbnail(post,target):
    thumbnail = html.unescape(post.get("thumbnail") or "")
    if thumbnail.startswith("http"):
        return (f'<a class="rp-thumb" href="{target}">'
                f'<img src="{safe_url(thumbnail)}" width="70" alt=""/></a>')
    label = thumbnail if thumbnail in ("nsfw","spoiler") else (
        "text" if post.get("is_self") else "link")
    return f'<a class="rp-thumb rp-thumb-blank" href="{target}"><span>{label}</span></a>'


def _render_post(post,rank):
    title = esc(post.get("title"))
    permalink = safe_url(post.get("permalink"))
    url = html.unescape(post.get("url") or "")
    is_self = bool(post.get("is_self")) or "reddit.com/r/" in url
    target = permalink if is_self or not safe_url(url) else safe_url(url)
    author = esc(post.get("author"))
    sub = esc(post.get("subreddit"))
    domain = esc(post.get("domain") or f"self.{sub}")
    domain_link = "" if is_self else (
        f' <span class="rp-domain">(<a href="/domain/{domain}/">{domain}</a>)</span>')
    comments = int(post.get("num_comments") or 0)
    hidden = post.get("hide_score")
    return (
        f'<div class="rp-post{" rp-sticky" if post.get("stickied") else ""}" data-fullname="{esc(post.get("name"))}">'
        f'<span class="rp-rank">{rank}</span>'
        f'{_thumbnail(post,target)}'
        '<div class="rp-main">'
        f'<div class="rp-ptitle"><a href="{target}">{title}</a>{domain_link}</div>'
        f'<div class="rp-tags">{_tags(post)}</div>'
        f'<div class="rp-tagline">{"&bull;" if hidden else format_count(post.get("score"))} points'
        f' &middot; {time_ago(post.get("created_utc"))} by '
        f'<a href="/user/{author}">{author}</a> in <a href="/r/{sub}/">r/{sub}</a></div>'
        f'<div class="rp-buttons"><a class="rp-comments" href="{permalink}">{plural(comments,"comment")}</a></div>'
        '</div><div class="rp-clear"></div></div>')


def _render_comment_item(item):
    permalink = safe_url(item.get("permalink"))
    author = esc(item.get("author"))
    sub = esc(item.get("subreddit"))
    return (
        '<div class="rp-post rp-commentitem">'
        '<div class="rp-main">'
        f'<div class="rp-ptitle"><a href="{permalink}">{esc(item.get("link_title"))}</a></div>'
        f'<div class="rp-tagline"><a href="/user/{author}">{author}</a> commented in '
        f'<a href="/r/{sub}/">r/{sub}</a> &middot; {format_count(item.get("score"))} points '
        f'&middot; {time_ago(item.get("created_utc"))}</div>'
        f'<div class="rp-body">{rich_text(item,"body_html","body")}</div>'
        '</div><div class="rp-clear"></div></div>')


def _render_subreddit_item(item):
    name = esc(item.get("display_name"))
    return (
        '<div class="rp-post rp-subitem"><div class="rp-main">'
        f'<div class="rp-ptitle"><a href="/r/{name}/">r/{name}</a></div>'
        f'<div class="rp-tagline">{format_count(item.get("subscribers"))} subscribers</div>'
        f'<div class="rp-body"><p>{esc(item.get("public_description") or item.get("title"))}</p></div>'
        '</div><div class="rp-clear"></div></div>')


def render_listing_items(data,start_rank=1):
    rendered = []
    rank = start_rank
    for child in (data.get("data") or {}).get("children") or []:
        kind = child.get("kind")
        item = child.get("data") or {}
        if kind == "t3" or (kind is None and "title" in item):
            rendered.append(_render_post(item,rank))
        elif kind == "t1":
            rendered.append(_render_comment_item(item))
        elif kind == "t5":
            rendered.append(_render_subreddit_item(item))
        else:
            continue
        rank += 1
    return rendered


def render_listing_content(data,context):
    params = context["params"]
    try:
        start = int(params.get("count",0)) + 1
    except ValueError:
        start = 1
    items = render_listing_items(data,start)
    if not items:
        body = '<div class="rp-empty">nothing here</div>'
    else:
        body = "\n".join(items)
    notice = (f'<div class="rp-notice">{esc(context["notice"])}</div>'
              if context.get("notice") else "")
    return (notice + f'<div class="rp-list">{body}</div>'
            + render_pagination(data.get("data") or {},params,len(items)))


# ---------------------------------------------------------------- comments

def render_more(item,permalink):
    count = int(item.get("count") or 0)
    parent = item.get("parent_id") or ""
    if parent.startswith("t1_"):
        href = f"{permalink}{parent[3:]}/"
        label = "continue this thread &rarr;" if count == 0 else f"load more comments ({count})"
    else:
        href = f"{permalink}?limit=500"
        label = f"load more comments ({count})" if count else "load more comments"
    return f'<div class="rp-more"><a href="{href}">{label}</a></div>'


def render_comment_tree(children,permalink="",depth=0,op=""):
    out = []
    for child in children or []:
        kind = child.get("kind")
        item = child.get("data") or {}
        if kind == "more":
            out.append(render_more(item,permalink))
            continue
        if kind != "t1":
            continue

        author = item.get("author") or "[deleted]"
        author_html = esc(author)
        classes = ["rp-comment",f"rp-d{min(depth,MAX_COMMENT_DEPTH)}"]
        if item.get("collapsed") or (item.get("score") or 0) <= -5:
            classes.append("rp-collapsed")
        is_op = bool(item.get("is_submitter")) or (op and author == op)
        badges = ""
        if is_op:
            badges += ' <span class="rp-op">OP</span>'
        if item.get("distinguished") == "moderator":
            badges += ' <span class="rp-mod">MOD</span>'
        if item.get("stickied"):
            badges += ' <span class="rp-tag rp-pinned">pinned</span>'
        flair = item.get("author_flair_text")
        if flair:
            badges += f' <span class="rp-tag rp-flair">{esc(flair)}</span>'
        score = "&bull;" if item.get("score_hidden") else format_count(item.get("score"))

        replies = item.get("replies")
        children_html = ""
        if isinstance(replies,dict):
            children_html = render_comment_tree(
                (replies.get("data") or {}).get("children"),permalink,depth+1,op)

        author_link = (author_html if author == "[deleted]"
                       else f'<a class="rp-author" href="/user/{author_html}">{author_html}</a>')
        arrow = "[+]" if "rp-collapsed" in classes else "[&ndash;]"
        out.append(
            f'<div class="{" ".join(classes)}" id="{esc(item.get("name"))}">'
            '<div class="rp-chead" onclick="rpToggle(this,event)">'
            f'<span class="rp-arrow">{arrow}</span> '
            f'{author_link}{badges} '
            f'<span class="rp-cscore">{score} points</span> '
            f'<span class="rp-time">{time_ago(item.get("created_utc"))}</span></div>'
            f'<div class="rp-cbody">{rich_text(item,"body_html","body")}</div>'
            f'<div class="rp-children">{children_html}</div></div>')
    return "".join(out)


def render_comment_sort(permalink,params):
    current = params.get("sort","best")
    if current == "confidence":
        current = "best"
    links = []
    for sort in COMMENT_SORTS:
        query = urlencode({**{k: v for k,v in params.items() if k != "sort"},"sort":sort})
        links.append(f'<a href="?{esc(query)}"{" class=rp-on" if sort == current else ""}>{sort}</a>')
    return f'<div class="rp-sortbar">sort: {" ".join(links)}</div>'


def render_comments_content(data,context):
    post = data[0]["data"]["children"][0]["data"]
    comments = data[1]["data"]["children"]
    params = context["params"]

    permalink = safe_url(post.get("permalink"))
    url = html.unescape(post.get("url") or "")
    is_self = bool(post.get("is_self"))
    author = esc(post.get("author"))
    sub = esc(post.get("subreddit"))
    domain = esc(post.get("domain") or "")
    link = ""
    media = render_media(post)
    if not media and not is_self and safe_url(url) and "reddit.com/r/" not in url:
        link = (f'<div class="rp-extlink"><a href="{safe_url(url)}">{esc(url)[:90]}</a>'
                f' <span class="rp-domain">({domain})</span></div>')
    selftext = rich_text(post,"selftext_html","selftext") if post.get("selftext") or post.get("selftext_html") else ""
    hidden = post.get("hide_score")
    count = int(post.get("num_comments") or 0)

    post_html = (
        '<div class="rp-post rp-op-post"><div class="rp-main">'
        f'<div class="rp-ptitle rp-bigtitle"><a href="{safe_url(url) if (not is_self and safe_url(url)) else permalink}">{esc(post.get("title"))}</a></div>'
        f'<div class="rp-tags">{_tags(post)}</div>'
        f'<div class="rp-tagline">{"&bull;" if hidden else format_count(post.get("score"))} points '
        f'({int((post.get("upvote_ratio") or 0)*100)}% upvoted) &middot; {time_ago(post.get("created_utc"))} by '
        f'<a href="/user/{author}">{author}</a> in <a href="/r/{sub}/">r/{sub}</a></div>'
        f'{link}{media}'
        + (f'<div class="rp-body rp-selftext">{selftext}</div>' if selftext else "")
        + f'<div class="rp-buttons">{plural(count,"comment")}</div>'
        '</div><div class="rp-clear"></div></div>')

    tree = render_comment_tree(comments,permalink,0,post.get("author") or "")
    if not tree:
        tree = '<div class="rp-empty">no comments yet</div>'
    notice = (f'<div class="rp-notice">{esc(context["notice"])}</div>'
              if context.get("notice") else "")
    return (post_html + notice + render_comment_sort(permalink,params)
            + f'<div class="rp-commentarea">{tree}</div>')
