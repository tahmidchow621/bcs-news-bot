"""BCS Daily News -> RSS bot.

1. Collect real article links from newspaper RSS feeds (code, never the AI).
2. Ask Gemini to score each headline for BCS relevance (AI sees only IDs + text).
3. Map accepted IDs back to the real URLs and write docs/bcs-daily.xml.
"""
import json, os, re, signal, sys, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import feedparser
from feedgen.feed import FeedGenerator
from google import genai

# ---------------------------------------------------------------- settings
# Verify each URL once in a browser. Dead feeds are skipped automatically.
FEEDS = {
    "The Daily Star":   "https://www.thedailystar.net/frontpage/rss.xml",
    "The Daily Star (Bangladesh)": "https://www.thedailystar.net/news/bangladesh/rss.xml",
    "Prothom Alo":      "https://www.prothomalo.com/feed/",
    "Dhaka Tribune (Business)": "https://www.dhakatribune.com/feed/business",
    "Dhaka Tribune (Others)":   "https://www.dhakatribune.com/feed/others",
    "Dhaka Tribune (Bangladesh)": "https://www.dhakatribune.com/feed/bangladesh",
    "Dhaka Tribune (World)":    "https://www.dhakatribune.com/feed/world",
    "The Business Standard": "https://www.tbsnews.net/rss.xml",
    "New Age":          "https://www.newagebd.net/rss",
    "BBC World":        "http://feeds.bbci.co.uk/news/world/rss.xml",
    "Al Jazeera":       "https://www.aljazeera.com/xml/rss/all.xml",
}
# Tried in order; if one is retired/unavailable (404) the next is used automatically.
# Model names verified against https://ai.google.dev/gemini-api/docs/models
MODELS = [m for m in [os.environ.get("GEMINI_MODEL"), "gemini-4-hydrogen",
                      "gemini-4-neon", "gemini-3.5-flash-lite",
                      "gemini-3.1-flash-lite"] if m]
MIN_SCORE = int(os.environ.get("MIN_SCORE", "3"))   # keep items scoring >= this
MAX_AGE_HOURS = 36
BATCH_SIZE = 60
KEEP_DAYS = 3                                       # feed shows the last N days
WHY_LANGUAGE = os.environ.get("WHY_LANGUAGE", "Bangla")  # or "English"
SITE_URL = os.environ.get("SITE_URL", "https://YOUR-USERNAME.github.io/bcs-news-bot/")

ROOT = Path(__file__).parent
STATE_FILE = ROOT / "data" / "state.json"
FEED_FILE = ROOT / "docs" / "bcs-daily.xml"

PROMPT = """You are an expert BCS (Bangladesh Civil Service) preliminary and written exam coach.
Below is a numbered list of today's news headlines. Score each for how likely it is
to matter for BCS preparation.

BCS syllabus areas: Bangladesh affairs (history, constitution, government, economy,
budget, development projects, geography, environment, culture), International affairs
(UN, treaties, organisations, summits, major world events, awards), Economy & business
(GDP, inflation, trade, banking, major reports/indexes), Science & technology/ICT,
Current events (appointments, new laws, policies, records, rankings, days/themes).

Scoring: 5 = very likely exam material, 4 = relevant current affairs,
3 = background only, 2 = marginal, 1 = irrelevant.
Score LOW: crime/accident reports, celebrity, sports match chatter, opinion fluff,
local trivia, clickbait.

Return ONLY a JSON array, no markdown, no commentary. One object per headline:
{{"id": <int>, "score": <1-5>, "category": "<short category>", "why": "<one line, max 20 words, in {lang}, why it matters for BCS>"}}

Headlines:
{items}
"""

# ---------------------------------------------------------------- helpers
def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"seen": {}, "items": []}

def save_state(state):
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")

def clean(text, limit=300):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]

def collect(seen):
    """Fetch every feed; return fresh, unseen, de-duplicated articles."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)
    out, urls = [], set()
    for source, url in FEEDS.items():
        try:
            parsed = feedparser.parse(url, request_headers={"User-Agent": "Mozilla/5.0 bcs-news-bot"})
            if not parsed.entries:
                print(f"[warn] no entries: {source}", file=sys.stderr)
                continue
        except Exception as e:
            print(f"[warn] {source} failed: {e}", file=sys.stderr)
            continue
        for e in parsed.entries:
            link, title = e.get("link"), clean(e.get("title"), 200)
            if not link or not title or link in seen or link in urls:
                continue
            ts = e.get("published_parsed") or e.get("updated_parsed")
            if ts:
                published = datetime.fromtimestamp(time.mktime(ts), timezone.utc)
                if published < cutoff:
                    continue
            else:
                published = datetime.now(timezone.utc)
            urls.add(link)
            out.append({"source": source, "title": title, "link": link,
                        "snippet": clean(e.get("summary")), "published": published.isoformat()})
    print(f"collected {len(out)} new articles")
    return out

def score_batch(client, batch):
    lines = "\n".join(f"{i}. [{a['source']}] {a['title']} -- {a['snippet'][:150]}"
                      for i, a in enumerate(batch))
    prompt = PROMPT.format(lang=WHY_LANGUAGE, items=lines)
    models = list(MODELS)
    for rnd in range(4):                       # 503 "high demand" is temporary: wait and retry
        for model in list(models):
            try:
                resp = client.models.generate_content(
                    model=model, contents=prompt,
                    config={"response_mime_type": "application/json", "temperature": 0.2,
                            "http_options": {"timeout": 90_000}})  # 90 s hard cap per call
                text = re.sub(r"^```(?:json)?|```$", "", resp.text.strip(), flags=re.M).strip()
                return json.loads(text)
            except Exception as e:
                msg = str(e)
                print(f"[warn] {model} round {rnd+1} failed: {msg[:120]}", file=sys.stderr)
                if "404" in msg or "NOT_FOUND" in msg:
                    models.remove(model)       # retired model: stop using it
        if not models:
            break
        time.sleep(20 * (rnd + 1))             # 20s, 40s, 60s, 80s
    return []

def build_feed(items):
    fg = FeedGenerator()
    fg.id(SITE_URL)
    fg.title("BCS Daily News")
    fg.link(href=SITE_URL, rel="alternate")
    fg.description("AI-filtered daily news that matters for BCS preparation")
    fg.language("en")
    fg.image(url=SITE_URL + "bcs-logo-144.png", title="BCS Daily News", link=SITE_URL)
    for it in sorted(items, key=lambda x: x["published"], reverse=True):
        fe = fg.add_entry()
        fe.id(it["link"])
        fe.title(f"[{it['category']}] {it['title']}")
        fe.link(href=it["link"])
        fe.description(f"{it['why']}  (Source: {it['source']}, relevance {it['score']}/5)")
        fe.category(term=it["category"])
        fe.pubDate(datetime.fromisoformat(it["published"]))
    FEED_FILE.parent.mkdir(exist_ok=True)
    fg.rss_file(str(FEED_FILE), pretty=True)

# ---------------------------------------------------------------- main
def main():
    # Hard kill after 25 minutes — prevents the GitHub Actions 6 h timeout
    # (cron job should finish in under 5 minutes normally)
    signal.signal(signal.SIGALRM, lambda s, f: sys.exit("[error] script exceeded 25-minute wall-clock limit"))
    signal.alarm(25 * 60)

    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        sys.exit("Set GEMINI_API_KEY")
    client = genai.Client(api_key=key)
    state = load_state()
    today = datetime.now(timezone.utc).date().isoformat()

    articles = collect(state["seen"])
    total_scored = 0
    for start in range(0, len(articles), BATCH_SIZE):
        batch = articles[start:start + BATCH_SIZE]
        results = score_batch(client, batch)
        time.sleep(3)
        scored_ids = set()
        for r in results:
            try:
                i, score = int(r["id"]), int(r["score"])
                a = batch[i]                       # URL comes from OUR data, never the AI
            except (KeyError, ValueError, IndexError, TypeError):
                continue
            scored_ids.add(i)
            total_scored += 1
            if score >= MIN_SCORE:
                state["items"].append({**a, "score": score,
                                       "category": clean(r.get("category"), 40) or "General",
                                       "why": clean(r.get("why"), 200), "added": today})
        # mark as seen only what the AI actually scored, so failures retry tomorrow
        for i in scored_ids:
            state["seen"][batch[i]["link"]] = today

    if articles and total_scored == 0:
        sys.exit(f"[error] scoring failed for all {len(articles)} articles — Gemini API unreachable or all models retired")

    # prune old state
    keep_from = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).date().isoformat()
    state["items"] = [i for i in state["items"] if i["added"] >= keep_from]
    seen_from = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS * 2)).date().isoformat()
    state["seen"] = {u: d for u, d in state["seen"].items() if d >= seen_from}

    build_feed(state["items"])
    save_state(state)
    print(f"feed has {len(state['items'])} items -> {FEED_FILE}")

if __name__ == "__main__":
    main()
