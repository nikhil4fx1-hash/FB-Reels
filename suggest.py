"""Hourly trending-topic suggestions -> Telegram.
Needs only: requests, feedparser.  Run:  python suggest.py"""
import os
import re
import sys
import json
import time
import subprocess
import requests
import feedparser
from datetime import datetime, timedelta

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
CHAT = os.environ.get("TELEGRAM_CHAT_ID")
STATE_FILE = "pending.json"
BUSY = {"waiting_media", "planning", "posting"}   # a reel is in progress: don't disturb
MAX_TOPICS = 8
MAX_SEEN = 60
UA = {"User-Agent": "Mozilla/5.0"}


def load_gemini_keys():
    """Collects GEMINI_API_KEY_4U, _TG, _FX, _FX1, _FX2 (and legacy GEMINI_API_KEY) in priority order."""
    priority = ["4U", "TG", "FX", "FX1", "FX2"]
    found = {}
    for env_name, val in os.environ.items():
        val = (val or "").strip()
        if not val:
            continue
        if env_name.startswith("GEMINI_API_KEY_"):
            tag = env_name.split("GEMINI_API_KEY_", 1)[1] or "EXTRA"
            found[tag] = val
        elif env_name == "GEMINI_API_KEY":
            found["MAIN"] = val

    ordered = []
    seen_vals = set()
    for tag in priority + [t for t in found if t not in priority]:
        key = found.get(tag)
        if key and key not in seen_vals:
            seen_vals.add(key)
            ordered.append((tag, key))
    return ordered


GEMINI_KEYS = load_gemini_keys()


# ---------------- helpers ----------------
def tg_send(text):
    ok = True
    for i in range(0, len(text), 3800):
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                          data={"chat_id": CHAT, "text": text[i:i + 3800]}, timeout=60).json()
        if not r.get("ok"):
            print(f"❌ Telegram send failed: {r}")
            ok = False
    return ok


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


def pull_latest_state():
    """Fetches latest origin/main so we never overwrite an active reel started seconds ago."""
    if os.path.isdir(".git"):
        try:
            subprocess.run(["git", "fetch", "origin", "main"], check=True, capture_output=True)
            subprocess.run(["git", "reset", "--hard", "origin/main"], check=True, capture_output=True)
        except Exception:
            pass
    return load_state() or {"status": "idle", "offset": 0}


def sync_state_to_git(state, manual=False):
    """Pushes pending.json to origin/main BEFORE sending the Telegram list."""
    save_state(state)
    if not os.path.isdir(".git"):
        return True
    try:
        subprocess.run(["git", "config", "user.name", "reels-bot"], check=True)
        subprocess.run(["git", "config", "user.email", "reels-bot@users.noreply.github.com"], check=True)
        for _ in range(3):
            subprocess.run(["git", "fetch", "origin", "main"], check=True)
            subprocess.run(["git", "reset", "--hard", "origin/main"], check=True)
            latest = load_state() or {}
            if latest.get("status") in BUSY or (not manual and latest.get("status") == "choosing"):
                print(f"⏸️ ഇതിനിടയിൽ മറ്റൊരു റീൽ തുടങ്ങി ({latest.get('status')}), സജഷൻ നിർത്തുന്നു.")
                return False
            latest["status"] = "choosing"
            latest["suggestions"] = state["suggestions"]
            latest["suggested_at"] = state["suggested_at"]
            latest["seen_topics"] = state["seen_topics"]
            save_state(latest)
            subprocess.run(["git", "add", STATE_FILE], check=True)
            if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
                return True
            subprocess.run(["git", "commit", "-m", "reels: update state"], check=True)
            if subprocess.run(["git", "push", "origin", "main"]).returncode == 0:
                return True
            time.sleep(2)
    except Exception as e:
        print(f"⚠️ Git sync before send: {e}")
    return False


def norm(s):
    return re.sub(r"\s+", " ", (s or "").strip().lower())


# ---------------- data sources (no API keys) ----------------
def fetch_google_trends():
    urls = ["https://trends.google.com/trending/rss?geo=IN",
            "https://trends.google.com/trends/trendingsearches/daily/rss?geo=IN"]
    for u in urls:
        try:
            r = requests.get(u, headers=UA, timeout=30)
            feed = feedparser.parse(r.content)
            items = []
            for e in feed.entries[:25]:
                extra = " | ".join(x for x in (e.get("ht_approx_traffic", ""), e.get("ht_news_item_title", "")) if x)
                items.append(f"{e.title}" + (f"  ({extra})" if extra else ""))
            if items:
                return items
        except Exception as ex:
            print(f"   ⚠️ Trends {u}: {ex}")
    return []


def fetch_news():
    feeds = ["https://news.google.com/rss?hl=ml&gl=IN&ceid=IN:ml",
             "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en"]
    out = []
    for u in feeds:
        try:
            feed = feedparser.parse(requests.get(u, headers=UA, timeout=30).content)
            out += [e.title for e in feed.entries[:12]]
        except Exception as ex:
            print(f"   ⚠️ News {u}: {ex}")
    return out


# ---------------- Gemini ----------------
_MODELS_CACHE = {}
_EXHAUSTED = set()


def gemini_models(api_key):
    if api_key in _MODELS_CACHE:
        return _MODELS_CACHE[api_key]
    prefs = ['gemini-3.8-flash', 'gemini-3.1-pro-preview', 'gemma-4-31b-it', 'gemma-4-26b-a4b-it']
    try:
        data = requests.get(f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}",
                            timeout=30).json()
        avail = [m['name'].split('/')[-1] for m in data.get('models', [])
                 if 'generateContent' in m.get('supportedGenerationMethods', [])]
    except Exception:
        avail = []
    ordered = [m for m in prefs if m in avail] + [m for m in avail if m not in prefs]
    _MODELS_CACHE[api_key] = ordered
    return ordered


def call_gemini(prompt):
    for tag, api_key in GEMINI_KEYS:
        for model in gemini_models(api_key):
            if (tag, model) in _EXHAUSTED:
                continue
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            for use_search in (True, False):
                payload = {"contents": [{"parts": [{"text": prompt}]}]}
                if use_search:
                    payload["tools"] = [{"google_search": {}}]
                try:
                    data = requests.post(url, json=payload, timeout=90).json()
                    if "candidates" not in data:
                        err = data.get("error", {}) if isinstance(data, dict) else {}
                        if err.get("code") == 429 or err.get("status") == "RESOURCE_EXHAUSTED":
                            _EXHAUSTED.add((tag, model))
                            break
                        continue
                    parts = data["candidates"][0]["content"]["parts"]
                    text = "".join(p.get("text", "") for p in parts).strip()
                    a, b = text.find("{"), text.rfind("}")
                    if a >= 0 and b > a:
                        return json.loads(text[a:b + 1], strict=False)
                except Exception as e:
                    print(f"   ⚠️ ({tag}, {model}): {e}")
    return None


def pick_topics(trends, news, seen):
    now_ist = datetime.utcnow() + timedelta(hours=5, minutes=30)
    prompt = f"""
You help a Malayalam Facebook page that posts short news/explainer reels for Kerala and Indian audiences.
Current time (IST): {now_ist:%Y-%m-%d %H:%M}.

Use Google Search to check what is trending RIGHT NOW on social media and in the news (X/Twitter, YouTube,
Instagram, Facebook, Google Trends) in Kerala and India. These are extra signals already collected:

GOOGLE TRENDS INDIA:
{chr(10).join('- ' + t for t in trends[:25]) or '- (none)'}

TOP HEADLINES:
{chr(10).join('- ' + t for t in news[:24]) or '- (none)'}

TOPICS ALREADY SUGGESTED EARLIER (do not repeat them):
{chr(10).join('- ' + t for t in seen[-30:]) or '- (none)'}

Choose the {MAX_TOPICS} topics with the highest chance of getting views and opinions from Malayalam readers
(mix: Kerala, India, cricket/football, cinema, tech, viral stories). Skip tragedies with victims, communal or
hate-related topics, and unverified rumours.

Respond ONLY with one valid JSON object, no markdown:
{{"topics": [{{"topic": "short Malayalam title, max 10 words",
              "context": "one Malayalam line: what happened / why it is trending",
              "where": "where it is trending, e.g. Google Trends, X, YouTube, news"}}]}}
"""
    data = call_gemini(prompt)
    topics = []
    if data:
        for t in data.get("topics", []):
            if t.get("topic"):
                topics.append({"topic": t["topic"].strip(), "context": (t.get("context") or "").strip(),
                               "where": (t.get("where") or "").strip()})
    if not topics:
        print("⚠️ Gemini കിട്ടിയില്ല, Google Trends പട്ടിക നേരിട്ട് ഉപയോഗിക്കുന്നു")
        for t in trends:
            title = t.split("  (")[0].strip()
            topics.append({"topic": title, "context": t[len(title):].strip(" ()"), "where": "Google Trends"})
    fresh, used = [], set(norm(s) for s in seen)
    for t in topics:
        if norm(t["topic"]) not in used:
            used.add(norm(t["topic"]))
            fresh.append(t)
    return fresh[:MAX_TOPICS]


# ---------------- main ----------------
def main():
    if not TOKEN or not CHAT:
        print("❌ TELEGRAM secrets missing")
        sys.exit(1)
    manual = len(sys.argv) > 1 and sys.argv[1] == "manual"
    state = pull_latest_state()

    if state.get("status") in BUSY:
        print(f"ഒരു റീൽ പുരോഗമിക്കുന്നു ({state.get('status')}), നിർദ്ദേശങ്ങൾ ഒഴിവാക്കി.")
        if manual:
            tg_send("⏳ ഒരു റീൽ ഇപ്പോൾ തയ്യാറാകുന്നു. കഴിഞ്ഞ ശേഷം 'trends' വീണ്ടും അയക്കൂ, അല്ലെങ്കിൽ 'cancel' അയക്കൂ.")
        return

    # Automatic hourly runs must NEVER overwrite an open suggestion list you are choosing from
    if not manual and state.get("status") == "choosing":
        print("ഉപയോക്താവ് നിലവിലെ ലിസ്റ്റിൽ നിന്ന് തിരഞ്ഞെടുക്കാൻ കാത്തിരിക്കുന്നു, പുതിയ ലിസ്റ്റ് ഒഴിവാക്കി.")
        return

    print("📡 ട്രെൻഡിങ് വിവരങ്ങൾ ശേഖരിക്കുന്നു...")
    trends, news = fetch_google_trends(), fetch_news()
    print(f"   trends: {len(trends)} | news: {len(news)}")
    seen = state.get("seen_topics", [])
    topics = pick_topics(trends, news, [] if manual else seen)
    if not topics:
        print("പുതിയ വിഷയങ്ങളൊന്നുമില്ല.")
        if manual:
            tg_send("ഇപ്പോൾ ട്രെൻഡിങ് വിഷയങ്ങളൊന്നും കിട്ടിയില്ല. കുറച്ച് കഴിഞ്ഞ് വീണ്ടും 'trends' അയക്കൂ.")
        return

    now_ist = datetime.utcnow() + timedelta(hours=5, minutes=30)
    if len(topics) == 1:
        t = topics[0]
        lines = [f"🔥 ട്രെൻഡിങ് ({now_ist:%H:%M})", "", f"1. {t['topic']}"]
        if t["context"]:
            lines.append(f"   ↳ {t['context']}")
        lines += ["", "ഇതിന്റെ റീൽ വേണമെങ്കിൽ  1  അല്ലെങ്കിൽ  yes  എന്ന് അയക്കൂ."]
    else:
        lines = [f"🔥 ട്രെൻഡിങ് വിഷയങ്ങൾ ({now_ist:%H:%M})", ""]
        for i, t in enumerate(topics, 1):
            lines.append(f"{i}. {t['topic']}")
            if t["context"]:
                lines.append(f"   ↳ {t['context']}")
        lines += ["", "റീൽ വേണ്ട വിഷയത്തിന്റെ നമ്പർ മാത്രം അയക്കൂ (ഉദാ: 3).",
                  "വേറെ വിഷയം വേണമെങ്കിൽ അത് ടൈപ്പ് ചെയ്ത് അയക്കൂ."]

    state["status"] = "choosing"
    state["suggestions"] = topics
    state["suggested_at"] = time.time()
    state["seen_topics"] = (seen + [t["topic"] for t in topics])[-MAX_SEEN:]
    if not sync_state_to_git(state, manual=manual):
        print("⏹️ സജഷൻ അയക്കുന്നത് ഒഴിവാക്കി.")
        return

    if not tg_send("\n".join(lines)):
        sys.exit(1)
    print(f"✅ {len(topics)} വിഷയങ്ങൾ അയച്ചു.")


if __name__ == "__main__":
    main()
