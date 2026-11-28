# <img height="120" alt="legacyproxy-banner" src="https://github.com/user-attachments/assets/e1cf10e7-55da-4c6b-aa39-49d88f2606b1" />
legacyiOSProxy is a MITM proxy that fixes some websites & apps on legacy iOS devices.

Currently it fixes Reddit, Google Search (website and app), Wikipedia image loading, GitHub, the IMDb app, Google Earth, YouTube, Twitter 5.12 and The New York Times app.
Tested on iOS 3 (iPhone 3G), iOS 5 (iPhone 4S), iOS 6 (iPhone 4S), iOS 7 (iPhone 4S), iOS 8 (iPod touch 5) and iOS 9 (iPhone 4S). It works with every browser that uses WebKit on iOS (Chrome, Opera Mini, Safari, etc).

<img height="250" alt="IMG_0040" src="https://github.com/user-attachments/assets/0d1ca776-de72-4435-ac21-155876e0d7ac" />
<img height="250" alt="IMG_0038" src="https://github.com/user-attachments/assets/cd1d3bde-5b5b-4bee-9d2e-505c51ef8ce1" />
<img height="250" alt="IMG_0037" src="https://github.com/user-attachments/assets/e890473c-9b1c-4ca9-86d1-ea236d2992de" />
<img height="250" alt="IMG_0035" src="https://github.com/user-attachments/assets/f3e8866e-9720-49ff-b224-52bd9391024d" />

*(click the screenshots for zoom)*

## Layout Patches
legacyiOSProxy adapts the CSS and HTML of the websites you visit in real time, so it fixes the layout a bit on old Safari/WebKit. It isn't perfect, but most sites look better thanks to this.

## Website Fixes

### Reddit
Uses a custom frontend made for old devices that gets the data from the Reddit API using the website token. The token is updated every 24 hours automatically so Reddit doesn't stop working in the device.
- Subreddit and front page lists with thumbnails, flairs, NSFW/pinned tags, sorting (hot, new, top, controversial, rising) and a time filter for top/controversial.
- Posts show images, galleries, videos and link previews. Comments keep their formatting and links, can be collapsed by tapping them, and can be sorted.
- User pages and subreddit search work too.

**Comments and search**: Reddit doesn't let the automatic guest token read comments or search. Without a Reddit account the proxy gets them from a public Reddit archive instead, so comments can be a bit out of date, and search only works inside one subreddit (newest first). If you have a Reddit account you can create a free app at `reddit.com/prefs/apps` (type *script*) and put its id and secret in `config.json` as `reddit_client_id` and `reddit_client_secret`. Then everything comes straight from Reddit.

### Google Search
Scrapes Google Search results and builds the results page from a local *HTML template*.
The CSS applied is like the modern Google search.
- The All, Images and Videos tabs all work. Images loads up to 150 pictures per search. Videos shows the thumbnail, duration, source and a link to the video.
- Google looks better on iOS 5+.

**Notes**:
- If Google Search doesn't work, **uncheck** "Chrome Headless" in the proxy settings.
- If Google asks for a CAPTCHA, solve it once in the Chrome window that the proxy opens and try again a bit later.

### Wikipedia
Rewrites Wikimedia image URLs through the proxy and removes the unsupported `srcset`, `loading`, and `decoding` attributes from Wikipedia pages so images load correctly on legacy iOS Safari.
Wikipedia works correctly on every version I've tested.

### GitHub
Injects custom CSS and JS into GitHub pages. Repo headers, navigation, file listings, README files and sidebars use a simple single-column layout that doesn't depend on modern CSS grid or flexbox support.  
GitHub works better on iOS 6+.

## App Fixes

### Google Search app
Tested with Google 3.2.1 on iOS 6.1.3 (iPod touch 5).
- Web results show up instead of Google's "update your browser" message.
- The Images tab works and shows the pictures in the app's own grid. Opening a picture shows the small preview, not the full-size image.
- Turn on Google in the proxy settings for it to work.

### Reddit
Fixes iReddit, Alien Blue and the modern Reddit app. Uses the Reddit token for the API calls and fixes some other stuff. Login not tested.
Comments in the apps come from the same public archive described above when no Reddit app is configured. This part is not tested on a real device yet.

<img height="350" alt="IMG_0221" src="https://github.com/user-attachments/assets/3a1864d3-cc32-4d6a-98b1-97e820b4d3fb" />
<img height="350" alt="IMG_0219" src="https://github.com/user-attachments/assets/bc0d3e37-41c8-479b-8c8f-7cb72063b75d" />
<img height="350" alt="IMG_0220" src="https://github.com/user-attachments/assets/00ff439f-74a7-4d5f-b569-32703612030f" />

### IMDb App
Most things work but there are some blank sections in the homepage. Tested with IMDb 5.9.1.

### Google Earth
Replicates the functionality of the [OpenEarthX](https://github.com/Epixx512/OpenEarthX) tweak directly through the proxy:
- Spoofs the User-Agent on Keyhole servers (`kh.google.com`, etc.) to a modern Safari desktop User-Agent, bypassing Google's `403 Forbidden` response.
- Strips the obsolete `type=embedded` parameter from `/dbRoot.v5` initialization requests, preventing `404 Not Found` errors and network connection failures.
- Allows 3D globe, imagery, and building layers to initialize properly on legacy devices.

### YouTube App
Versions 10.07.11524+ work correctly. Fixes home feed, search, video playback and channels. Still got some things to fix
such as likes, comments, channel tabs, etc but the rest works well. Login not tested, probably won't work.

<img height="350" alt="IMG_0016" src="https://github.com/user-attachments/assets/3cc4f29a-24a3-4e7b-be7e-d27f8735cf57" />
<img height="350" alt="IMG_0014" src="https://github.com/user-attachments/assets/e8a2fb75-7215-40ac-939c-a0cdbaceacb2" />
<img height="350" alt="IMG_0013" src="https://github.com/user-attachments/assets/dcad3bf1-c390-46c8-a5fc-910f0813c07b" />

### The New York Times App
Tested with NYTimes 3.9.1 on iOS 6.1.3 (iPod touch 5). **Some things fail, but in general it works.**
- The old NYT servers no longer exist, so the app got stuck on "connecting to NYTimes...". The proxy now builds the news itself from NYT's public RSS feeds.
- The front page and the section tabs load, with headlines, summaries and pictures. Open an article to read its summary and a link to the full story on nytimes.com. NYT doesn't give the full text for free, so you won't get it in the app.
- Search is limited to the recent headlines, not the whole NYT archive.
- Known problems: search can still crash the app, and I haven't tested every section or screen. Login and subscriptions don't work.

### Twitter App
Tested with Twitter 5.12 on iOS 7 (iPhone 4S).
- Requires disabling client-side SSL Certificate Pinning.
- Configure the account's `auth_token` and `ct0` session cookies as `twitter_auth_token` and `twitter_ct0` in `config.json`. A separate bearer token can be set as `twitter_bearer_token`.
- Uses one persistent HTTP GraphQL session for the home timeline, search, profiles, tweets, followers, following and favorites. Chrome is only a fallback when no cookies are configured.
- The Home timeline can be empty when followed accounts have no recent tweets. Posting and other write actions are not yet translated.

## Requirements
- Python 3
- Linux or macOS (Windows support soon)
  
## Usage
### How to run
- Make a venv inside the proxy folder: `python -m venv .venv`
- Activate it: `source .venv/bin/activate` (`.venv/Scripts/activate` on Windows)
- Install libraries: `pip install -r requirements.txt`
- Install Chrome: `patchright install chrome`
- Start the proxy: `python main.py`

### Configure Device
There is no jailbreak needed (but it's recommended). You just need to do it like this:  
Go to Settings -> Wi-Fi -> The button next to the selected network -> Go to the bottom -> HTTP Proxy:
- Set it to `Manual`
- Server: Your PC's IP address
- Port: `8080`
- Authentication: OFF

Then open Safari, go to `mitm.it` and install the iOS certificate.

That's it! You can now use Google, Reddit, GitHub and more on your old iDevice!

### Apps that can't be fixed
Some apps can't be fixed with a proxy because the company shut down the server they talk to. For example the old Amazon app (iOS 6) shows an error because Amazon turned off its service, so there is nothing to translate.

## TODO
To-do for website & app fixing. I will not be fixing websites that already work well with an app, such as YouTube, Instagram, etc.
- [x] Google Search
  - [x] Modern homepage
  - [x] Web search
  - [x] Image search
  - [x] Video search
  - [x] Google Search app (web results and images)
  - [ ] Full-size pictures in the Google app
- [x] Reddit
  - [x] Browse Reddit
  - [x] Posts, comments and user pages
  - [x] Search inside a subreddit
  - [ ] Search all of Reddit
  - [ ] Test comments in the Reddit apps
- [x] Wikipedia
  - [x] Image loading
  - [x] Fix CSS
  - [x] Fix JavaScript
- [x] GitHub
  - [x] Repo page
  - [x] Releases/Tags
  - [x] Issue pages
  - [x] PRs page
  - [x] User page
  - [ ] Home page
- [x] IMDb App
- [x] Google Earth App
- [x] YouTube App
- [x] Twitter App
- [x] New York Times App (some things still fail)
  - [x] Front page, sections and articles
  - [ ] Search crashes the app
- [ ] Stack Overflow
