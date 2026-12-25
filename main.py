import os
import random
import requests
import feedparser
import urllib.parse
import asyncio
import io
import time
import sys
import json
import base64
import re
import shutil
import subprocess
import math
import unicodedata
import wave
import numpy as np
from PIL import Image, ImageOps, ImageFilter, ImageDraw, ImageFont

# === MOVIEPY / PILLOW FIX ===
import PIL.Image
if not hasattr(PIL.Image, 'ANTIALIAS'):
    PIL.Image.ANTIALIAS = PIL.Image.LANCZOS
# ============================

import edge_tts
from moviepy.editor import (VideoClip, ImageClip, VideoFileClip, AudioFileClip, CompositeAudioClip,
                            CompositeVideoClip, concatenate_videoclips, concatenate_audioclips)
from moviepy.video.fx.all import crop, loop

# --- Environment Variables ---
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
HF_API_KEY = os.environ.get("HF_API_KEY")
FB_PAGE_ACCESS_TOKEN = os.environ.get("FB_PAGE_ACCESS_TOKEN")
PEXELS_API_KEY = os.environ.get("PEXELS_API_KEY")
PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY")
ELEVENLABS_API_KEY = os.environ.get("ELEVENLABS_API_KEY") if os.environ.get("USE_ELEVENLABS") == "1" else None
ELEVENLABS_MODEL = os.environ.get("ELEVENLABS_MODEL") or "eleven_v3"
ELEVENLABS_VOICE_ID = os.environ.get("ELEVENLABS_VOICE_ID") or "pNInz6obpgDQGcFmaJgB"
EDGE_VOICE = os.environ.get("EDGE_VOICE") or "ml-IN-MidhunNeural"  # or ml-IN-SobhanaNeural

PAGE_NAME = os.environ.get("PAGE_NAME") or "കുട്ടേട്ടൻ"
PAGE_AUDIENCE = os.environ.get("PAGE_AUDIENCE") or (
    "Malayali Facebook users in Kerala and the Gulf, age 18-45, who follow trending news, politics, cricket and cinema")
REEL_GOAL = (os.environ.get("REEL_GOAL") or "followers").strip().lower()
GOAL_TEXT = {
    "followers": "GAIN NEW FOLLOWERS: viewers must feel that following the page keeps giving them this kind of value",
    "comments": "GET GENUINE COMMENTS: end with one easy but meaningful question about this story",
    "saves": "GET SAVES: make the reel worth coming back to",
    "shares": "GET SHARES: viewers should immediately think of who to send it to",
    "leads": "LEADS/SALES: a natural next step without sounding desperate",
}.get(REEL_GOAL, "GAIN NEW FOLLOWERS")

VOICE_PROVIDER = (os.environ.get("VOICE_PROVIDER") or
                  ("elevenlabs" if os.environ.get("USE_ELEVENLABS") == "1" else "edge")).strip().lower()
SARVAM_API_KEY = os.environ.get("SARVAM_API_KEY")
SARVAM_SPEAKER = os.environ.get("SARVAM_SPEAKER") or "anushka"
SARVAM_MODEL = os.environ.get("SARVAM_MODEL") or "bulbul:v2"
GEMINI_TTS_API_KEY = os.environ.get("GEMINI_TTS_API_KEY")          # optional legacy 2nd key just for the narrator
GEMINI_TTS_MODEL = os.environ.get("GEMINI_TTS_MODEL") or ""        # empty = auto-detect & rotate all TTS models
GEMINI_TTS_VOICE = os.environ.get("GEMINI_TTS_VOICE") or "Kore"
GEMINI_TTS_STYLE = (os.environ.get("GEMINI_TTS_STYLE") or "promote").strip().lower()
FB_API = "https://graph.facebook.com/v18.0"
UA = {"User-Agent": "Mozilla/5.0"}
COMMONS_UA = {"User-Agent": "ReelsBot/1.0 (https://github.com/nikhil4fx; reelsbot@users.noreply.github.com)"}
W, H = 1080, 1920
MAX_REEL_SECONDS = 88
USED_VIDEO_IDS = set()
USED_IMG_URLS = set()
NEWS_LINK = {"url": None}
WIKI_CACHE = {}
USE_NEWS_IMAGES = os.environ.get("USE_NEWS_IMAGES") == "1"
USE_GEMINI_IMAGE = os.environ.get("USE_GEMINI_IMAGE") == "1"


def load_gemini_keys():
    """Collects GEMINI_API_KEY_4U, _TG, _FX, _FX1, _FX2 (and any legacy keys) in priority order."""
    priority = ["4U", "TG", "FX", "FX1", "FX2"]
    found = {}
    for env_name, val in os.environ.items():
        val = (val or "").strip()
        if not val:
            continue
        if env_name.startswith("GEMINI_API_KEY_"):
            tag = env_name.split("GEMINI_API_KEY_", 1)[1] or "EXTRA"
            found[tag] = val
        elif env_name == "GEMINI_TTS_API_KEY":
            found["TTS"] = val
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


GEMINI_KEYS = load_gemini_keys()  # list of (tag, api_key), e.g. [("4U", "AIza..."), ("TG", "AIza..."), ...]


# ======================================================================
# Facebook connection check
# ======================================================================
FB_LAST_ERROR = {"text": ""}


def fb_problem_text():
    """Short, readable reason for the last Facebook problem (never contains the token)."""
    return FB_LAST_ERROR["text"] or "കാരണം അറിയില്ല"


def check_facebook_permissions():
    print("\n[1] ഫേസ്ബുക്ക് കണക്ഷൻ പരിശോധിക്കുന്നു...")
    FB_LAST_ERROR["text"] = ""
    if not FB_PAGE_ACCESS_TOKEN:
        print("❌ FB_PAGE_ACCESS_TOKEN നൽകിയിട്ടില്ല!")
        FB_LAST_ERROR["text"] = "GitHub secret FB_PAGE_ACCESS_TOKEN ഇല്ല."
        return False
    try:
        res = requests.get(f"{FB_API}/me",
                           params={"fields": "name", "access_token": FB_PAGE_ACCESS_TOKEN},
                           timeout=30).json()
        if 'name' in res:
            print(f"✅ പേജ് കണക്ട് ആയി: {res['name']}")
            return True
        print(f"❌ FB error: {res}")
        err = res.get("error", {}) if isinstance(res, dict) else {}
        code, sub = err.get("code"), err.get("error_subcode")
        msg = str(err.get("message", ""))[:160]
        if code == 190:
            hint = "ടോക്കൺ കാലഹരണപ്പെട്ടു / അസാധുവാണ്. പുതിയ Page access token ഉണ്ടാക്കി secret മാറ്റൂ."
        elif code in (10, 200, 283):
            hint = "ടോക്കണിന് ആവശ്യമായ അനുമതികൾ (pages_manage_posts, pages_read_engagement) ഇല്ല."
        else:
            hint = "Facebook-ന്റെ മറുപടി ലോഗിൽ കാണാം."
        FB_LAST_ERROR["text"] = f"[code {code}{'/' + str(sub) if sub else ''}] {msg}\n{hint}"
    except Exception as e:
        print(f"❌ FB exception: {e}")
        FB_LAST_ERROR["text"] = f"Facebook-ലേക്ക് കണക്ട് ചെയ്യാൻ കഴിഞ്ഞില്ല: {str(e)[:100]}"
    return False


# ======================================================================
# Topic
# ======================================================================
def get_trending_topic():
    print("\n[2] ട്രെൻഡിങ് വിഷയം തിരയുന്നു...")
    keywords = ["കേരളം", "ഇന്ത്യൻ ഫുട്ബോൾ", "സഞ്ജു സാംസൺ", "ടെക്നോളജി", "സിനിമ",
                "കേരള രാഷ്ട്രീയം", "ദുബായ് വാർത്തകൾ", "വിചിത്രമായ വാർത്തകൾ"]
    q = urllib.parse.quote(random.choice(keywords))
    rss_url = f"https://news.google.com/rss/search?q={q}&hl=ml&gl=IN&ceid=IN:ml"
    try:
        feed = feedparser.parse(requests.get(rss_url, timeout=30).content)
        if feed.entries:
            entry = random.choice(feed.entries[:5])
            topic = entry.title
            NEWS_LINK["url"] = entry.get("link")
            print(f"✅ വിഷയം: {topic}")
            return topic
    except Exception:
        pass
    return "ഇന്നത്തെ പ്രധാന വാർത്തകൾ"


# ======================================================================
# Gemini: scenes (narration + keywords + image prompt)
# ======================================================================
_MODELS_BY_KEY = {}
_EXHAUSTED_TEXT = set()


def get_available_models(api_key=None):
    key = api_key or (GEMINI_KEYS[0][1] if GEMINI_KEYS else GEMINI_API_KEY)
    if not key:
        return []
    if key in _MODELS_BY_KEY:
        return _MODELS_BY_KEY[key]
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"
    out = []
    try:
        for m in requests.get(url, timeout=30).json().get('models', []):
            if 'generateContent' in m.get('supportedGenerationMethods', []):
                out.append(m['name'].split('/')[-1])
    except Exception:
        pass
    _MODELS_BY_KEY[key] = out
    return out


def _ordered_text_models(api_key):
    available = get_available_models(api_key)
    prefs = ['gemini-3.8-flash', 'gemini-3.1-pro-preview', 'gemma-4-31b-it', 'gemma-4-26b-a4b-it']
    return [m for m in prefs if m in available] + [m for m in available if m not in prefs]


def as_text(v):
    """Gemini sometimes returns a list instead of a string: always work with plain text."""
    if isinstance(v, (list, tuple)):
        return " ".join(str(x) for x in v if x)
    return str(v or "")


def research_dossier(topic, models=None):
    """Pass 1: a long, detailed fact sheet about the topic (uses Google Search several times)."""
    prompt = f"""
Research this news topic thoroughly with Google Search (several searches, several different recent sources):
'{topic}'

Write a detailed FACT DOSSIER in plain text (no JSON), 500 to 900 words. Include everything a reader needs to
understand the story completely:
- exactly what happened, step by step (timeline), who / where / when
- all exact numbers, names, places, dates, amounts
- ALL the reasons and causes, each one explained (the "why"), and how it works (the "how")
- background and earlier related events
- official statements and the reaction of each side (supporters, critics, experts, public)
- impact on ordinary people and what happens next
- at the end: "SOURCES:" followed by the names of the publications/sites you used
Use only facts you actually found. Mark anything unconfirmed as "unconfirmed". Never invent anything.
"""
    for tag, api_key in GEMINI_KEYS:
        for model in _ordered_text_models(api_key):
            if (tag, model) in _EXHAUSTED_TEXT:
                continue
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            payload = {"contents": [{"parts": [{"text": prompt}]}], "tools": [{"google_search": {}}],
                       "generationConfig": {"temperature": 0.3, "maxOutputTokens": 8192}}
            try:
                data = requests.post(url, json=payload, timeout=90).json()
                if "candidates" not in data:
                    err = data.get("error", {}) if isinstance(data, dict) else {}
                    if err.get("code") == 429 or err.get("status") == "RESOURCE_EXHAUSTED":
                        _EXHAUSTED_TEXT.add((tag, model))
                    print(f"   ⚠️ research ({tag}, {model}): {str(err.get('message', data))[:100]}")
                    continue
                parts = data["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts).strip()
                if len(text) > 400:
                    print(f"   📚 ഗവേഷണ കുറിപ്പ് തയ്യാർ ({tag}, {len(text)} അക്ഷരം)")
                    return text
            except Exception as e:
                print(f"   ⚠️ research ({tag}, {model}): {str(e)[:100]}")
    return None


def get_gemini_scenes(topic):
    """Returns (scenes, caption, cover, extra). Two passes: (1) deep research dossier with Google Search,
    (2) script + long caption written strictly from that dossier."""
    print("\n[1/2] വിഷയത്തെക്കുറിച്ച് ആഴത്തിൽ ഗവേഷണം ചെയ്യുന്നു...")
    dossier = research_dossier(topic)
    research_part = (f"RESEARCH DOSSIER (use ONLY these facts):\n{dossier}\n" if dossier else
                     "Use Google Search several times first and collect the complete story.\n")

    prompt = f"""
You are an expert Malayalam Reels strategist and news-explainer writer for the Facebook page '{PAGE_NAME}'.
Target audience: {PAGE_AUDIENCE}
Goal of this reel: {GOAL_TEXT}
Topic given by the page owner: '{topic}'

{research_part}
RULES FOR THE NEWS CONTENT
- Use only the facts above. Never invent numbers, quotes, names or dates.
  If something is unconfirmed say "റിപ്പോർട്ടുകൾ പ്രകാരം". Keep facts separate from opinions. Be fair and non-defamatory.
- The news must be COMPLETE: who, what, when, where, every number, ALL the reasons (why) and how it works,
  background, reactions of each side, what happens next. A reader must understand the whole story from the post alone.
- No vague filler such as "വലിയ ചർച്ചയായി" without saying what exactly was discussed.
- NEVER ask "why", "who", or "how" questions in the narration or hook (no "എന്തുകൊണ്ട്?", "ആര്?", "എങ്ങനെ?" asked by the narrator). Instead, state a hidden/curious statement so the VIEWER naturally wonders inside their own mind ("ഏത് സാധനം?", "അതെന്താ?").

THE HOOK (the first 3 seconds decide whether anyone watches; most people scroll away at once)
First write 5 candidate hooks in Malayalam, one of each type, each at most 12 words, NO greeting or intro
(never "ഹായ് ഗയ്സ്", "ഇന്ന് നമ്മൾ പറയാൻ പോകുന്നത്"), and NEVER ask "why", "who", or "how":
  1. mistake: what people get wrong, or a mistake someone made (stated as a bold reveal, not a question)
  2. number: a specific number or count ("3 കാരണങ്ങൾ", a figure from the facts)
  3. result: the shocking outcome / result first, the explanation after
  4. hidden_item: state that specific items/benefits/details are available or hidden, while withholding the exact name/detail so viewers ask themselves "ഏത് സാധനം / അതെന്താ?"
  5. secret: what most people do not know about this story
Then choose the ONE strongest hook for this story. It must be TRUE to the facts, specific (a name or number),
hide or tease the key item/detail so the viewer feels curiosity ("ഏത് സാധനം / അതെന്താ?") that is PAID OFF later in the reel, and be speakable in about 3 seconds.
The reel uses three hooks together: the verbal hook (first spoken sentence = the chosen hook), the text hook
(the headline on the cover poster, same promise as the verbal hook) and the visual hook (the most striking real
photo for the first frame).

STRUCTURE (HOOK -> VALUE -> SOLUTION -> CTA)
- Scene 1 = the HOOK (the chosen verbal hook that hides/teases the exact item or core detail so the viewer wonders "ഏത് സാധനം / അതെന്താ?" without the narrator asking why/who/how).
- Middle scenes = VALUE: reveal the hidden item/detail and what happened, the reasons, the numbers. Every scene brings a NEW fact, no filler.
  Short spoken sentences of 8 to 16 words. Pay off the viewer's curiosity in the middle scenes before the end.
- Second last scene = SOLUTION / TAKEAWAY: what this means for the viewer or what to understand from it.
- Last scene = CTA (see the rules below).
- Length: 5 to 7 scenes, about 35 to 50 seconds of speech in total (shorter reels are watched to the end more often).

CTA RULES: keep the ending VERY short and natural (only 1-2 seconds, max 4-6 words).
- NEVER say long, repetitive lines like "ദിവസവും ഇതുപോലെ 60 സെക്കൻഡിൽ വിശദീകരണം കിട്ടാൻ {PAGE_NAME} ഫോളോ ചെയ്യൂ".
- Just end naturally on the final news point, OR add a tiny 1-2 second reminder such as "{PAGE_NAME} ഫോളോ ചെയ്യാൻ മറക്കല്ലേ" / "സബ്സ്ക്രൈബ് ചെയ്യാൻ മറക്കല്ലേ".
- Never beg, no fake urgency, no long outro.

STEP - Respond ONLY with one valid JSON object (no markdown fences, nothing outside the JSON).
Inside JSON strings write line breaks as \\n.

"key_facts": 8 to 12 short Malayalam strings with the most important concrete facts (who/what/when/where/numbers/reasons).

"hooks": the 5 candidate hooks: [{{"type": "mistake|number|result|question|secret", "text": "..."}}]
"chosen_hook": {{"type": "...", "verbal": "the hook as spoken in scene 1", "text": "the same promise as 2 to 5
  on-screen words for the cover"}}

"scenes": 5 to 7 scenes following the STRUCTURE above (about 35-50 seconds). Each scene has:
  - "narration": 1-2 short spoken-style Malayalam sentences carrying REAL information
    (a fact, number or reason in every scene, except the CTA scene). Scene 1 starts with the chosen verbal hook.
    The narration is read aloud by a speech engine, so write it exactly as it is SPOKEN: numbers, years, amounts,
    percentages and abbreviations as Malayalam words (2000-ൽ -> രണ്ടായിരത്തിൽ, ICC -> ഐസിസി), the modern chillu
    letters (ൽ ൻ ർ ൾ ൺ), no digits and no symbols. (Digits are fine in "points" and in the cover texts.)
    The LAST scene is the CTA, following the CTA RULES.
  - "keywords": 2-3 simple English words for stock footage matching THAT narration
  - "image_prompt": detailed English prompt for an AI image matching that scene
  - "wiki_title": exact English Wikipedia article title of the MAIN real person, team, place,
    organisation or event of that scene (e.g. "Sanju Samson", "Kerala"). Use "" if generic.
  - "search_queries": 2 to 3 PRECISE English photo-search phrases for THAT scene, each naming the real person,
    place, organisation or object plus context (e.g. "Guruvayur temple Kerala", "apartment building Thrissur",
    "Kapil Dev former Indian captain"). Never a single vague word. Avoid graphic or violent images.
  - "title": a 1 to 3 word label shown above the points (e.g. "കാരണം 1", "പശ്ചാത്തലം", "ഇനി എന്ത്?")
  - "badge": optional short corner badge word (e.g. "BREAKING", "UPDATE", "ALERT", or "")
  - "location": optional short place/district tag in Malayalam or English (e.g. "കൊച്ചി", "തിരുവനന്തപുരം", "ദുബായ്", or "")
  - "points": 2 to 3 ON-SCREEN lines that viewers READ while they listen, each at most 6 words, crisp and punchy,
    the strongest fact or number first. They are headline facts, NOT a copy of the narration. In the CTA scene keep it super brief, e.g. ["{PAGE_NAME}", "ഫോളോ ചെയ്യാൻ മറക്കല്ലേ"].

ENGAGEMENT RULES: the first sentence of scene 1 must contain a specific number, a stake or a surprising claim (never a greeting or "welcome"). Each scene must add a new visible fact or number, so the points change every scene.

"caption": the Facebook post text in Malayalam, a complete mini news article, 1700 to 2000 characters in total
  (hashtags included, never more than 2000):
  - Line 1: the TEXT HOOK as a headline with one emoji (the core fact / the promise of the reel)
  - Paragraph: what happened (who / what / when / where) with all key numbers
  - Paragraph: WHY it happened, every reason and cause clearly explained
  - Paragraph: how it works / important details people usually miss
  - Paragraph: background and earlier events
  - Paragraph: reactions and the different sides of the issue
  - Paragraph: what may happen next and how it affects ordinary people
  - ENDING (after ALL the details above): 1-2 sentences that bring readers into the discussion with a question or
    dilemma that comes naturally out of THIS story, in a warm conversational tone, so people feel like sharing their
    own view in the comments. It must be different for every post and specific to the story. Do NOT use a generic
    stock line such as "നിങ്ങളുടെ അഭിപ്രായം കമന്റ് ചെയ്യൂ", do not sound forced or begging, and never ask for
    likes, shares or tags. The ending question must never replace details: the news must already be complete.
  - Do NOT include any subscribe, follow, or promotional call-to-action line (such as "ഫോളോ ചെയ്യൂ", "സബ്സ്ക്രൈബ് ചെയ്യൂ", or 📲 lines) in the caption text; keep that exclusively inside the reel video and use all available caption characters for the actual news details.
  - 5 to 8 relevant hashtags at the very end

"cover": the TEXT HOOK as a news-channel style thumbnail poster, in Malayalam, very short and punchy. Use a number
  or the shocking fact whenever the facts allow, and keep the same promise as the verbal hook:
  - "top": first line, max 4 words (where / who / what)
  - "big": the biggest word or short phrase, max 2 words (the core event)
  - "highlight": the shocking fact, max 3 words, may include a number (e.g. "2 മരണം!")
  - "teaser": a short hook, max 6 words, ending with "..."
  - "tag": one word label such as "ബ്രേക്കിംഗ്"
  - "art_prompt": an English prompt (max 40 words) for a dramatic, cinematic, TEXT-FREE poster background
    illustration that represents this story: no people or faces, no text, no logos, no gore

"sources": names of 2 to 4 publications or sites you used.

Exact structure:
{{"key_facts": ["..."],
  "hooks": [{{"type": "mistake", "text": "..."}}, {{"type": "number", "text": "..."}}, {{"type": "result", "text": "..."}},
            {{"type": "question", "text": "..."}}, {{"type": "secret", "text": "..."}}],
  "chosen_hook": {{"type": "...", "verbal": "...", "text": "..."}},
  "scenes": [{{"narration": "...", "keywords": "...", "image_prompt": "...", "wiki_title": "...",
               "search_queries": ["...", "..."], "title": "...", "points": ["...", "..."]}}],
  "caption": "...", "cover": {{"top": "...", "big": "...", "highlight": "...", "teaser": "...", "tag": "...", "art_prompt": "..."}},
  "sources": ["..."]}}
"""
    print("[2/2] സ്ക്രിപ്റ്റും ക്യാപ്ഷനും എഴുതുന്നു...")
    for tag, api_key in GEMINI_KEYS:
        for model in _ordered_text_models(api_key):
            if (tag, model) in _EXHAUSTED_TEXT:
                continue
            print(f"\n[{tag}] {model} ഉപയോഗിച്ച് എഴുതുന്നു...")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            for use_search in ((False,) if dossier else (True, False)):
                payload = {"contents": [{"parts": [{"text": prompt}]}],
                           "generationConfig": {"temperature": 0.5, "maxOutputTokens": 8192}}
                if use_search:
                    payload["tools"] = [{"google_search": {}}]
                try:
                    data = requests.post(url, json=payload, timeout=90).json()
                    if 'candidates' not in data:
                        err = data.get("error", {}) if isinstance(data, dict) else {}
                        print(f"   ⚠️ {'search' if use_search else 'plain'}: {str(err.get('message', data))[:150]}")
                        if err.get("code") == 429 or err.get("status") == "RESOURCE_EXHAUSTED":
                            _EXHAUSTED_TEXT.add((tag, model))
                            break
                        continue
                    parts = data['candidates'][0]['content']['parts']
                    text = "".join(p.get("text", "") for p in parts).strip()
                    a, b = text.find("{"), text.rfind("}")
                    if a < 0 or b < 0:
                        continue
                    parsed = json.loads(text[a:b + 1], strict=False)
                    scenes = [s for s in parsed.get("scenes", []) if s.get("narration")]
                    for s in scenes:
                        for key in ("narration", "keywords", "image_prompt", "wiki_title"):
                            s[key] = as_text(s.get(key)).strip()
                        sq = s.get("search_queries")
                        sq = [sq] if isinstance(sq, str) else (sq or [])
                        s["search_queries"] = [as_text(x).strip() for x in sq if as_text(x).strip()][:3]
                        s["title"] = as_text(s.get("title")).strip()[:30]
                        s["badge"] = as_text(s.get("badge")).strip()[:18]
                        s["location"] = as_text(s.get("location")).strip()[:22]
                        pts = s.get("points")
                        pts = [pts] if isinstance(pts, str) else (pts or [])
                        s["points"] = [as_text(x).strip()[:60] for x in pts if as_text(x).strip()][:3]
                    raw_cover = parsed.get("cover") if isinstance(parsed.get("cover"), dict) else {}
                    cover = {k: as_text(raw_cover.get(k)).strip()[:40] for k in ("tag", "top", "big", "highlight", "teaser")}
                    cover["art_prompt"] = as_text(raw_cover.get("art_prompt")).strip()[:400]
                    ch = parsed.get("chosen_hook") if isinstance(parsed.get("chosen_hook"), dict) else {}
                    extra = {"chosen_hook": {k: as_text(ch.get(k)).strip() for k in ("type", "verbal", "text")},
                             "hooks": [{"type": as_text(h.get("type")).strip(), "text": as_text(h.get("text")).strip()}
                                       for h in (parsed.get("hooks") or []) if isinstance(h, dict)][:5],
                             "goal": REEL_GOAL}
                    caption = (parsed.get("caption") or "").strip()
                    sources = [x for x in parsed.get("sources", []) if isinstance(x, str) and x.strip()]
                    if sources:
                        src_line = "\n\nഉറവിടം: " + ", ".join(sources[:4])
                        if len(caption) + len(src_line) <= 2200:
                            caption += src_line
                    if len(scenes) >= 3 and caption:
                        print(f"✅ [{tag}] {len(scenes)} സീനുകൾ ലഭിച്ചു! (ക്യാപ്ഷൻ {len(caption)} അക്ഷരം)")
                        return scenes, caption, cover, extra
                except Exception as e:
                    print(f"   ⚠️ {e}")
    return [], None, None, {}


# ======================================================================
# Visual sources
# ======================================================================
def save_fitted(img_bytes, filename):
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    if img.width / img.height > 1.2:
        # Landscape photo: blurred full-screen backdrop + smooth feathered-edge blend so there is no sharp cut
        bg = ImageOps.fit(img, (W, H), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(42))
        fg = img.resize((W, int(img.height * W / img.width)), Image.Resampling.LANCZOS).convert("RGBA")
        fw, fh = fg.size
        fy = (H - fh) // 2

        # Build a smooth alpha mask with soft top/bottom fade and gentle left/right feathering
        alpha_1d_y = np.ones((fh,), dtype=np.float32)
        fade_v = max(24, int(fh * 0.24))
        for y in range(fade_v):
            t = y / fade_v
            smooth_t = t * t * (3.0 - 2.0 * t)  # smoothstep
            alpha_1d_y[y] = smooth_t
            alpha_1d_y[fh - 1 - y] = smooth_t

        alpha_1d_x = np.ones((fw,), dtype=np.float32)
        fade_h = max(16, int(fw * 0.08))
        for x in range(fade_h):
            t = x / fade_h
            smooth_t = t * t * (3.0 - 2.0 * t)
            alpha_1d_x[x] = smooth_t
            alpha_1d_x[fw - 1 - x] = smooth_t

        mask_arr = np.clip(alpha_1d_y[:, None] * alpha_1d_x[None, :] * 255.0, 0, 255).astype(np.uint8)
        mask_img = Image.fromarray(mask_arr, mode="L").filter(ImageFilter.GaussianBlur(10))
        fg.putalpha(mask_img)

        canvas = bg.convert("RGBA")
        canvas.alpha_composite(fg, (0, fy))
        img = canvas.convert("RGB")
    else:
        img = ImageOps.fit(img, (W, H), Image.Resampling.LANCZOS)
    img.save(filename, quality=92)


def pexels_video(keywords, filename):
    if not PEXELS_API_KEY:
        return False
    try:
        res = requests.get("https://api.pexels.com/videos/search",
                           headers={"Authorization": PEXELS_API_KEY},
                           params={"query": keywords, "orientation": "portrait", "per_page": 15},
                           timeout=30).json()
        videos = [v for v in res.get("videos", []) if ("px", v["id"]) not in USED_VIDEO_IDS]
        random.shuffle(videos)
        for v in videos:
            files = [f for f in v.get("video_files", [])
                     if f.get("file_type") == "video/mp4" and f.get("height", 0) >= f.get("width", 0)]
            if not files:
                continue
            files.sort(key=lambda f: abs(f["width"] - 1080))
            data = requests.get(files[0]["link"], timeout=120).content
            with open(filename, "wb") as fh:
                fh.write(data)
            USED_VIDEO_IDS.add(("px", v["id"]))
            return True
    except Exception as e:
        print(f"   ⚠️ Pexels video: {e}")
    return False


def pixabay_video(keywords, filename):
    if not PIXABAY_API_KEY:
        return False
    try:
        res = requests.get("https://pixabay.com/api/videos/",
                           params={"key": PIXABAY_API_KEY, "q": keywords[:100],
                                   "per_page": 20, "safesearch": "true"},
                           timeout=30).json()
        hits = [h for h in res.get("hits", []) if ("pb", h["id"]) not in USED_VIDEO_IDS]
        random.shuffle(hits)
        for h in hits:
            vids = h.get("videos", {})
            info = vids.get("medium") or vids.get("small") or vids.get("large")
            if not info or not info.get("url"):
                continue
            data = requests.get(info["url"], timeout=120).content
            with open(filename, "wb") as fh:
                fh.write(data)
            USED_VIDEO_IDS.add(("pb", h["id"]))
            return True
    except Exception as e:
        print(f"   ⚠️ Pixabay video: {e}")
    return False


def commons_video(keywords, filename):
    """No API key needed. Returns the saved path (webm/ogv) or None."""
    try:
        res = requests.get(
            "https://commons.wikimedia.org/w/api.php", headers=COMMONS_UA, timeout=30,
            params={"action": "query", "format": "json", "generator": "search",
                    "gsrsearch": f"{keywords} filetype:video", "gsrnamespace": 6,
                    "gsrlimit": 15, "prop": "imageinfo", "iiprop": "url|mime|size"}).json()
        pages = list(res.get("query", {}).get("pages", {}).values())
        random.shuffle(pages)
        for p in pages:
            info = (p.get("imageinfo") or [{}])[0]
            size = info.get("size", 0)
            if not info.get("url") or size > 25_000_000 or size < 100_000:
                continue
            if ("cm", p["pageid"]) in USED_VIDEO_IDS:
                continue
            r = requests.get(info["url"], headers=COMMONS_UA, timeout=120)
            if r.status_code == 200:
                ext = ".ogv" if "ogg" in info.get("mime", "") else ".webm"
                path = filename.replace(".mp4", ext)
                with open(path, "wb") as f:
                    f.write(r.content)
                USED_VIDEO_IDS.add(("cm", p["pageid"]))
                return path
    except Exception as e:
        print(f"   ⚠️ Commons video: {e}")
    return None


def pexels_photo(keywords, filename):
    if not PEXELS_API_KEY:
        return False
    try:
        res = requests.get("https://api.pexels.com/v1/search",
                           headers={"Authorization": PEXELS_API_KEY},
                           params={"query": keywords, "orientation": "portrait", "per_page": 10},
                           timeout=20).json()
        photos = res.get("photos", [])
        if photos:
            url = random.choice(photos)["src"]["large2x"]
            save_fitted(requests.get(url, timeout=20).content, filename)
            return True
    except Exception as e:
        print(f"   ⚠️ Pexels photo: {e}")
    return False


def commons_photo(keywords, filename):
    """No API key needed. Real photos from Wikimedia Commons."""
    try:
        res = requests.get(
            "https://commons.wikimedia.org/w/api.php", headers=COMMONS_UA, timeout=20,
            params={"action": "query", "format": "json", "generator": "search",
                    "gsrsearch": f"{keywords} filetype:bitmap", "gsrnamespace": 6,
                    "gsrlimit": 12, "prop": "imageinfo", "iiprop": "url|mime",
                    "iiurlwidth": 1200}).json()
        pages = list(res.get("query", {}).get("pages", {}).values())
        random.shuffle(pages)
        for p in pages:
            info = (p.get("imageinfo") or [{}])[0]
            if info.get("mime") not in ("image/jpeg", "image/png"):
                continue
            url = info.get("thumburl") or info.get("url")
            if not url:
                continue
            r = requests.get(url, headers=COMMONS_UA, timeout=20)
            if r.status_code == 200:
                save_fitted(r.content, filename)
                return True
    except Exception as e:
        print(f"   ⚠️ Commons photo: {e}")
    return False


POLLINATIONS_API_KEY = os.environ.get("POLLINATIONS_API_KEY")
_POLLINATIONS_BLOCKED = {"flag": False}


def try_pollinations(prompt, filename):
    if _POLLINATIONS_BLOCKED["flag"]:
        return False
    q = urllib.parse.quote(f"{prompt}, hyper-realistic, vertical 9:16")
    seed = random.randint(1, 99999)
    if POLLINATIONS_API_KEY:
        url = f"https://gen.pollinations.ai/image/{q}?model=flux&width={W}&height={H}&seed={seed}"
        headers = {"Authorization": f"Bearer {POLLINATIONS_API_KEY}", **UA}
    else:
        url = f"https://image.pollinations.ai/prompt/{q}?width={W}&height={H}&nologo=true&seed={seed}"
        headers = UA
    try:
        r = requests.get(url, headers=headers, timeout=60)
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
            save_fitted(r.content, filename)
            return True
        print(f"      Pollinations status {r.status_code}")
        if r.status_code == 402:
            _POLLINATIONS_BLOCKED["flag"] = True
    except Exception:
        pass
    return False


def try_huggingface(prompt, filename):
    if not HF_API_KEY:
        return False
    url = "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell"
    try:
        r = requests.post(url, headers={"Authorization": f"Bearer {HF_API_KEY}", "Accept": "image/png"},
                          json={"inputs": f"{prompt}, vertical 9:16, detailed"}, timeout=90)
        if r.status_code == 200:
            save_fitted(r.content, filename)
            return True
        print(f"      HF status {r.status_code}")
    except Exception:
        pass
    return False


def try_gemini_image(prompt, filename):
    """Disabled by default (free-tier API keys have limit: 0 for image generation)."""
    if not USE_GEMINI_IMAGE or not GEMINI_KEYS:
        return False
    model = os.environ.get('GEMINI_IMAGE_MODEL') or 'gemini-2.5-flash-image'
    payload = {"contents": [{"parts": [{"text": f"{prompt}. Vertical 9:16 composition."}]}],
               "generationConfig": {"responseModalities": ["IMAGE"]}}
    for tag, api_key in GEMINI_KEYS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        try:
            r = requests.post(url, json=payload, timeout=90)
            data = r.json()
            for c in data.get("candidates", []):
                for p in c.get("content", {}).get("parts", []):
                    inline = p.get("inlineData") or p.get("inline_data")
                    if inline and inline.get("data"):
                        save_fitted(base64.b64decode(inline["data"]), filename)
                        return True
        except Exception:
            pass
    return False


def make_gradient(filename):
    c1 = tuple(random.randint(20, 120) for _ in range(3))
    c2 = tuple(random.randint(100, 230) for _ in range(3))
    img = Image.new("RGB", (W, H))
    px = img.load()
    for y in range(H):
        t = y / (H - 1)
        row = tuple(int(c1[i] * (1 - t) + c2[i] * t) for i in range(3))
        for x in range(W):
            px[x, y] = row
    img.save(filename)


BAD_FILE_WORDS = ("logo", "icon", "flag", "map", "symbol", "signature", "commons-", "question_book",
                  "edit-", "ambox", "wiki", "stub", "disambig", "padlock", "folder")


CHART_WORDS = ("graph", "chart", "plot", "diagram", "statistic", "scorecard", "timeline", "infobox",
               "histogram", "table", "screenshot", "poster")
MIN_LONG, MIN_SHORT = 700, 400          # smaller pictures look blurry when stretched to a full-screen reel
CONTEXT = {"topic": ""}
_MODEL_ORDER = {"list": None}


def _img_key(url):
    """Same Wikipedia/Commons file at different sizes -> same key."""
    return re.sub(r"^\d+px-", "", url.rsplit("/", 1)[-1]).lower()


def wiki_entity_urls(entity):
    """Image URLs from the English Wikipedia article about `entity`: the article's MAIN picture first
    (a portrait for a person, the logo for an organisation), then the other photos (no charts/maps)."""
    if entity in WIKI_CACHE:
        return WIKI_CACHE[entity]
    urls, lead = [], None
    api = "https://en.wikipedia.org/w/api.php"
    try:
        hits, query_text = [], entity
        for _ in range(2):                      # 2nd round = Wikipedia's "did you mean" spelling fix
            sr = requests.get(api, headers=COMMONS_UA, timeout=20,
                              params={"action": "query", "format": "json", "list": "search",
                                      "srsearch": query_text, "srlimit": 1,
                                      "srinfo": "suggestion", "srenablerewrites": 1}).json()
            hits = sr.get("query", {}).get("search", [])
            if hits:
                break
            query_text = sr.get("query", {}).get("searchinfo", {}).get("suggestion")
            if not query_text:
                break
        if hits:
            title = hits[0]["title"]
            im = requests.get(api, headers=COMMONS_UA, timeout=20,
                              params={"action": "query", "format": "json", "titles": title,
                                      "prop": "images|pageimages", "imlimit": 30,
                                      "piprop": "thumbnail", "pithumbsize": 1200}).json()
            files = []
            for p in im.get("query", {}).get("pages", {}).values():
                th = p.get("thumbnail") or {}
                if th.get("source"):
                    lead = th["source"]
                for f in p.get("images", []):
                    name = f["title"]
                    low = name.lower()
                    if low.endswith((".jpg", ".jpeg", ".png")) and \
                            not any(w in low for w in BAD_FILE_WORDS + CHART_WORDS):
                        files.append(name)
            files.sort(key=lambda n: 0 if n.lower().endswith((".jpg", ".jpeg")) else 1)
            files = files[:15]
            if files:
                info = requests.get(api, headers=COMMONS_UA, timeout=20,
                                    params={"action": "query", "format": "json", "titles": "|".join(files),
                                            "prop": "imageinfo", "iiprop": "url|size", "iiurlwidth": 1200}).json()
                for p in info.get("query", {}).get("pages", {}).values():
                    ii = (p.get("imageinfo") or [{}])[0]
                    w, h = ii.get("width", 0), ii.get("height", 0)
                    if ii.get("thumburl") and max(w, h) >= MIN_LONG and min(w, h) >= MIN_SHORT:
                        urls.append(ii["thumburl"])
    except Exception as e:
        print(f"   ⚠️ Wikipedia: {e}")
    random.shuffle(urls)
    if lead:
        urls = [lead] + [u for u in urls if _img_key(u) != _img_key(lead)]
    WIKI_CACHE[entity] = urls
    return urls


def wiki_photo(entity, filename):
    for url in wiki_entity_urls(entity):
        if url in USED_IMG_URLS:
            continue
        try:
            r = requests.get(url, headers=COMMONS_UA, timeout=20)
            if r.status_code == 200:
                save_fitted(r.content, filename)
                USED_IMG_URLS.add(url)
                return True
        except Exception:
            continue
    return False


def fetch_news_image(filename="news_img.jpg"):
    """OPTIONAL (USE_NEWS_IMAGES=1): the main photo of the news article itself."""
    if not USE_NEWS_IMAGES or not NEWS_LINK["url"]:
        return False
    try:
        url = NEWS_LINK["url"]
        try:
            from googlenewsdecoder import gnewsdecoder
            d = gnewsdecoder(url, interval=1)
            if d.get("status") and d.get("decoded_url"):
                url = d["decoded_url"]
        except Exception as e:
            print(f"   ⚠️ link decoder: {e}")
        html = requests.get(url, headers=UA, timeout=20).text
        m = (re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', html) or
             re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', html))
        if m:
            img_url = m.group(1).replace("&amp;", "&")
            r = requests.get(img_url, headers=UA, timeout=20)
            if r.status_code == 200:
                save_fitted(r.content, filename)
                return True
    except Exception as e:
        print(f"   ⚠️ News image: {e}")
    return False


def openverse_photo(keywords, filename):
    """No key needed (anonymous, rate-limited). Creative-Commons photos."""
    try:
        res = requests.get("https://api.openverse.org/v1/images/", headers=COMMONS_UA, timeout=20,
                           params={"q": keywords, "page_size": 15, "license_type": "commercial",
                                   "mature": "false", "aspect_ratio": "tall"}).json()
        results = res.get("results", [])
        random.shuffle(results)
        for r in results[:5]:
            url = r.get("url")
            if not url:
                continue
            try:
                resp = requests.get(url, headers=UA, timeout=20)
                if resp.status_code == 200 and resp.headers.get("content-type", "").startswith("image"):
                    save_fitted(resp.content, filename)
                    return True
            except Exception:
                continue
    except Exception as e:
        print(f"   ⚠️ Openverse: {e}")
    return False


def loremflickr_photo(keywords, filename):
    """No key needed. Random Flickr photo matching the tags."""
    try:
        tags = ",".join(keywords.replace(",", " ").split()[:2])
        url = f"https://loremflickr.com/{W}/{H}/{urllib.parse.quote(tags)}?random={random.randint(1, 99999)}"
        r = requests.get(url, headers=UA, timeout=25)
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
            save_fitted(r.content, filename)
            return True
    except Exception as e:
        print(f"   ⚠️ LoremFlickr: {e}")
    return False


LAST_GOOD_IMAGE = {"path": None}


def keyword_variants(kw):
    words = [w for w in kw.replace(",", " ").split() if w]
    variants = [kw]
    if len(words) > 1:
        variants += [" ".join(words[:2]), words[-1], words[0]]
    seen, out = set(), []
    for v in variants:
        if v and v not in seen:
            seen.add(v)
            out.append(v)
    return out


def scene_search_queries(scene):
    """Top 2 precise phrases for this scene so scraping + AI check finishes quickly."""
    qs = list(scene.get("search_queries") or [])
    for extra in (as_text(scene.get("wiki_title")), as_text(scene.get("keywords"))):
        if extra.strip():
            qs.append(extra.strip())
    return list(dict.fromkeys(q for q in qs if q))[:2]


def get_scene_visual(i, scene, mode=None, images_only=False):
    """Returns (path, 'video' | 'image'). Uses fast Flash AI image filtering so mismatched
    images are rejected without hanging, and falls back to earlier verified photos instead of random ones."""
    kw = as_text(scene.get("keywords")).strip() or "news"
    prompt = as_text(scene.get("image_prompt")).strip() or kw
    vpath = f"scene_{i}.mp4"
    ipath = f"scene_{i}.jpg"
    variants = keyword_variants(kw)

    def done(src):
        print(f"   ✅ ചിത്രം: {src}")
        LAST_GOOD_IMAGE["path"] = ipath
        return ipath, "image"

    if mode == "ai":
        for name, fn in (("Gemini", try_gemini_image), ("Pollinations", try_pollinations)):
            if name == "Gemini" and not USE_GEMINI_IMAGE:
                continue
            print(f"   -> AI ചിത്രം: {name}...")
            if fn(prompt, ipath):
                return done(name)
            time.sleep(2)

    # ---- topic-specific pictures with fast Flash AI verification ----
    if i == 0:
        print("   -> വാർത്തയുടെ ചിത്രം...")
        if fetch_news_image("news_img.jpg"):
            shutil.copy("news_img.jpg", ipath)
            return done("News article")
    entity = as_text(scene.get("wiki_title")).strip()
    if entity:
        print(f"   -> Wikipedia ('{entity}')...")
        if wiki_photo(entity, ipath):
            return done("Wikipedia")
    for qi, q in enumerate(scene_search_queries(scene)):
        print(f"   -> തിരയൽ + AI പരിശോധന ('{q}')...")
        got = fetch_query_images(q, 1, f"auto{i}_{qi}", as_text(scene.get("narration")), CONTEXT["topic"], use_ai=True)
        if got:
            shutil.copy(got[0][0], ipath)
            return done("Search + AI check")

    # ---- videos (skipped in slides mode since only still images are used) ----
    if not images_only:
        for v in variants[:2]:
            if PEXELS_API_KEY:
                print(f"   -> Pexels വീഡിയോ ('{v}')...")
                if pexels_video(v, vpath):
                    return vpath, "video"
            if PIXABAY_API_KEY:
                print(f"   -> Pixabay വീഡിയോ ('{v}')...")
                if pixabay_video(v, vpath):
                    return vpath, "video"
        print(f"   -> Commons വീഡിയോ ('{kw}')...")
        cv = commons_video(kw, vpath)
        if cv:
            return cv, "video"

    # ---- reuse an earlier AI-verified scene picture instead of inserting random unrelated photos ----
    prev = LAST_GOOD_IMAGE["path"]
    if prev and os.path.exists(prev):
        shutil.copy(prev, ipath)
        print("   ♻️ മുൻ സീനിലെ ചിത്രം വീണ്ടും ഉപയോഗിക്കുന്നു")
        return ipath, "image"

    # ---- only if no earlier verified image exists at all: check broad keyword with AI ----
    if variants:
        got = fetch_query_images(variants[0], 1, f"auto{i}_fb", as_text(scene.get("narration")), CONTEXT["topic"], use_ai=True)
        if got:
            shutil.copy(got[0][0], ipath)
            return done("Fallback Search + AI check")

    # ---- AI images (only when mode is None) ----
    for name, fn in (() if mode else (("Gemini", try_gemini_image), ("Pollinations", try_pollinations))):
        if name == "Gemini" and not USE_GEMINI_IMAGE:
            continue
        print(f"   -> {name}...")
        if fn(prompt, ipath):
            return done(name)
        time.sleep(2)

    print("   -> ഗ്രേഡിയന്റ് (അവസാന മാർഗം)")
    make_gradient(ipath)
    return ipath, "image"


# ======================================================================
# Voice (Gemini multi-model/multi-key, Sarvam, ElevenLabs, edge-tts fallback)
# ======================================================================
def eleven_tts(text, filename):
    payload = {"text": text, "model_id": ELEVENLABS_MODEL}
    if ELEVENLABS_MODEL != "eleven_v3":
        payload["language_code"] = "ml"
    try:
        r = requests.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVENLABS_VOICE_ID}",
            headers={"xi-api-key": ELEVENLABS_API_KEY, "Content-Type": "application/json"},
            json=payload, timeout=90)
        if r.status_code == 200:
            with open(filename, "wb") as f:
                f.write(r.content)
            return True
        print(f"   ⚠️ ElevenLabs {r.status_code}: {r.text[:150]}")
    except Exception as e:
        print(f"   ⚠️ ElevenLabs: {e}")
    return False


async def edge_tts_save(text, filename):
    comm = edge_tts.Communicate(text, EDGE_VOICE, rate="+8%", pitch="-2Hz")
    await comm.save(filename)


def sarvam_tts(text, filename):
    """Sarvam AI Bulbul: natural Indian-language voices (Malayalam supported)."""
    if not SARVAM_API_KEY:
        return False
    try:
        r = requests.post("https://api.sarvam.ai/text-to-speech",
                          headers={"api-subscription-key": SARVAM_API_KEY, "Content-Type": "application/json"},
                          json={"text": text, "target_language_code": "ml-IN", "speaker": SARVAM_SPEAKER,
                                "model": SARVAM_MODEL}, timeout=90)
        if r.status_code == 200:
            audios = r.json().get("audios") or []
            if audios:
                with open(filename, "wb") as f:
                    f.write(base64.b64decode(audios[0]))
                return True
        print(f"   ⚠️ Sarvam {r.status_code}: {r.text[:160]}")
    except Exception as e:
        print(f"   ⚠️ Sarvam: {e}")
    return False


_TTS_MODELS_CACHE = {}
_EXHAUSTED_TTS = set()


def get_tts_models(api_key):
    """Returns all TTS models available on this API key, prioritizing flash/3.8 models first."""
    if GEMINI_TTS_MODEL:
        return [GEMINI_TTS_MODEL]
    if api_key in _TTS_MODELS_CACHE:
        return _TTS_MODELS_CACHE[api_key]
    prefs = [
        "gemini-3.8-flash-tts",
        "gemini-3.8-flash-lite-tts",
        "gemini-2.5-flash-preview-tts",
        "gemini-2.5-pro-preview-tts",
    ]
    try:
        data = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            params={"key": api_key, "pageSize": 200},
            timeout=30,
        ).json()
        names = [
            x["name"].split("/")[-1]
            for x in data.get("models", [])
            if "tts" in x.get("name", "").lower()
            and "generateContent" in x.get("supportedGenerationMethods", [])
        ]
        models = [m for m in prefs if m in names] + [m for m in names if m not in prefs] or prefs
    except Exception as e:
        print(f"   ⚠️ TTS മോഡൽ പട്ടിക: {e}")
        models = prefs
    _TTS_MODELS_CACHE[api_key] = models
    return models


def gemini_tts(text, filename):
    """Speaks pure Malayalam text directly so English style instructions are never read aloud."""
    return _gemini_tts_once(text, filename)


def _gemini_tts_once(text, filename):
    """Tries every available TTS model across 4U -> TG -> FX -> FX1 -> FX2 before sleeping on rate limits."""
    if not GEMINI_KEYS:
        return False
    payload = {
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": GEMINI_TTS_VOICE}}},
        },
    }
    for attempt in range(3):
        limited = False
        tried_any = False
        for tag, api_key in GEMINI_KEYS:
            for model in get_tts_models(api_key):
                if (tag, model) in _EXHAUSTED_TTS:
                    continue
                tried_any = True
                try:
                    r = requests.post(
                        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                        params={"key": api_key},
                        json=payload,
                        timeout=120,
                    )
                    data = r.json()
                    if "candidates" not in data:
                        err = data.get("error", {}) if isinstance(data, dict) else {}
                        msg = str(err.get("message", data))
                        if err.get("code") == 429 or err.get("status") == "RESOURCE_EXHAUSTED":
                            if "limit: 0" in msg or "PerDay" in msg:
                                _EXHAUSTED_TTS.add((tag, model))
                            else:
                                limited = True
                        print(f"   ⚠️ Gemini TTS (കീ {tag}, {model}): {msg[:130]}")
                        continue
                    part = data["candidates"][0]["content"]["parts"][0]
                    inline = part.get("inlineData") or part.get("inline_data")
                    audio_bytes = base64.b64decode(inline["data"])
                    if audio_bytes[:4] == b"RIFF":
                        with open(filename, "wb") as f:
                            f.write(audio_bytes)
                    else:
                        mt = re.search(r"rate=(\d+)", inline.get("mimeType") or inline.get("mime_type") or "")
                        with wave.open(filename, "wb") as w:
                            w.setnchannels(1)
                            w.setsampwidth(2)
                            w.setframerate(int(mt.group(1)) if mt else 24000)
                            w.writeframes(audio_bytes)
                    print(f"   🔊 ഉപയോഗിച്ച കീ: {tag} ({model})")
                    return True
                except Exception as e:
                    print(f"   ⚠️ Gemini TTS (കീ {tag}, {model}): {str(e)[:120]}")
        if not tried_any or not limited:
            break
        print("   ⏳ എല്ലാ കീകളും താൽക്കാലിക പരിധിയിലെത്തി, 25 സെക്കൻഡ് കാത്തിരിക്കുന്നു...")
        time.sleep(25)
    return False


CHILLU_OLD_TO_NEW = [("\u0d28\u0d4d\u200d", "\u0d7b"), ("\u0d30\u0d4d\u200d", "\u0d7c"), ("\u0d32\u0d4d\u200d", "\u0d7d"),
                     ("\u0d33\u0d4d\u200d", "\u0d7e"), ("\u0d23\u0d4d\u200d", "\u0d7a"), ("\u0d15\u0d4d\u200d", "\u0d7f")]
NEEDS_SPEECH_FIX = re.compile(r"[0-9A-Za-z%\u20b9$&@#+=/]")


def normalize_chillus(text):
    """Old style chillu (ല + ് + ZWJ, e.g. 'ല്\u200d') confuses speech engines: use the single modern letters (ൽ ൻ ർ ൾ ൺ)."""
    for old, new in CHILLU_OLD_TO_NEW:
        text = text.replace(old, new)
    return text


def make_speakable(texts):
    """Text for the narrator: modern chillus, and numbers / years / amounts / abbreviations written the way they
    are SPOKEN in Malayalam (so '2000-ൽ' is read as 'രണ്ടായിരത്തിൽ' and not as nonsense)."""
    texts = [normalize_chillus(t) for t in texts]
    if not GEMINI_KEYS or not any(NEEDS_SPEECH_FIX.search(t) for t in texts):
        return texts
    prompt = f"""You prepare Malayalam sentences for a text-to-speech engine. Rewrite each sentence so it is read correctly:
- write every number, year, date, amount, percentage and symbol as the Malayalam WORDS that are spoken, with the
  correct case ending (2000-ൽ -> രണ്ടായിരത്തിൽ, 2024 -> രണ്ടായിരത്തി ഇരുപത്തിനാല്, 15% -> പതിനഞ്ച് ശതമാനം,
  ₹500 -> അഞ്ഞൂറ് രൂപ, 3 കാരണങ്ങൾ -> മൂന്ന് കാരണങ്ങൾ)
- write English words and abbreviations in Malayalam script as they are pronounced (ICC -> ഐസിസി, IPL -> ഐപിഎൽ)
- use only the modern chillu letters (ൽ ൻ ർ ൾ ൺ), never the old style with a joiner
- keep meaning, order and punctuation. Do not add or remove information.
Return ONLY JSON: {{"speech": [exactly {len(texts)} strings]}}
SENTENCES: {json.dumps(texts, ensure_ascii=False)}"""
    data = gemini_json(prompt)
    out = data.get("speech") if isinstance(data, dict) else None
    if isinstance(out, list) and len(out) == len(texts) and all(isinstance(x, str) and x.strip() for x in out):
        print("   🗣️ അക്കങ്ങളും ചുരുക്കെഴുത്തുകളും ഉച്ചാരണ രൂപത്തിലേക്ക് മാറ്റി")
        return [normalize_chillus(x.strip()) for x in out]
    print("   ⚠️ ഉച്ചാരണ രൂപത്തിലേക്ക് മാറ്റാൻ കഴിഞ്ഞില്ല, ഒറിജിനൽ ടെക്സ്റ്റ് ഉപയോഗിക്കുന്നു")
    return texts


async def make_all_audio(scenes):
    """Returns list of audio file paths (same order as scenes) or None.
    VOICE_PROVIDER = sarvam | gemini | elevenlabs | edge. One voice for the whole reel: if the chosen
    provider fails on any scene, the whole reel falls back to edge-tts."""
    texts = make_speakable([s["narration"] for s in scenes])
    providers = {"sarvam": (sarvam_tts, ".wav"), "gemini": (gemini_tts, ".wav"),
                 "elevenlabs": (eleven_tts, ".mp3")}
    if VOICE_PROVIDER in providers and not (VOICE_PROVIDER == "elevenlabs" and not ELEVENLABS_API_KEY):
        fn_tts, ext = providers[VOICE_PROVIDER]
        print(f"\n   ശബ്ദം: {VOICE_PROVIDER} ശ്രമിക്കുന്നു...")
        files = []
        for i, s in enumerate(scenes):
            fn = f"voice_{i}{ext}"
            if not fn_tts(texts[i], fn):
                files = None
                break
            files.append(fn)
        if files:
            print(f"   ✅ {VOICE_PROVIDER} ശബ്ദം ഉപയോഗിച്ചു")
            return files
        print(f"   ⚠️ {VOICE_PROVIDER} പരാജയപ്പെട്ടു -> edge-tts ഉപയോഗിക്കുന്നു")

    print(f"   ശബ്ദം: edge-tts ({EDGE_VOICE})")
    files = []
    for i, s in enumerate(scenes):
        fn = f"voice_{i}.mp3"
        try:
            await edge_tts_save(texts[i], fn)
            files.append(fn)
        except Exception as e:
            print(f"   ❌ TTS error: {e}")
            return None
    return files


# ======================================================================
# Video building
# ======================================================================
def fill_portrait(clip):
    scale = max(W / clip.w, H / clip.h)
    clip = clip.resize(scale)
    return crop(clip, x_center=clip.w / 2, y_center=clip.h / 2, width=W, height=H)


def build_scene_clip(path, kind, duration):
    if kind == "video":
        v = VideoFileClip(path).without_audio()
        v = fill_portrait(v)
        v = loop(v, duration=duration) if v.duration < duration else v.subclip(0, duration)
        return v.set_duration(duration)
    img = ImageClip(path).set_duration(duration)
    zoomed = img.resize(lambda t: 1 + 0.06 * t / duration).set_position("center")
    return CompositeVideoClip([zoomed], size=(W, H)).set_duration(duration)


def download_bgm(filename="bgm.mp3"):
    links = [f"https://www.soundhelix.com/examples/mp3/SoundHelix-Song-{n}.mp3" for n in (1, 2, 3)]
    try:
        r = requests.get(random.choice(links), headers=UA, timeout=30)
        if r.status_code == 200:
            with open(filename, "wb") as f:
                f.write(r.content)
            return filename
    except Exception:
        pass
    return None


# ======================================================================
# Poster-style cover (shown as the first frames of the reel)
# ======================================================================
COVER_FONTS_MAL = ["/usr/local/share/fonts/NotoSansMalayalam-Bold.ttf",
                   "/usr/share/fonts/truetype/noto/NotoSansMalayalam-Bold.ttf",
                   "/usr/share/fonts/Manjari-Bold.otf",
                   "/usr/share/fonts/opentype/malayalam/Manjari-Bold.otf",
                   "/usr/share/fonts/truetype/malayalam/Manjari-Bold.ttf"]
COVER_FONTS_LATIN = ["/usr/local/share/fonts/Manjari-Bold.otf",
                     "/usr/share/fonts/opentype/malayalam/Manjari-Bold.otf",
                     "/usr/share/fonts/truetype/malayalam/Manjari-Bold.ttf",
                     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
LAST_COVER = {"path": None}


def _first_existing(paths):
    env = os.environ.get("COVER_FONT")
    for p in ([env] if env else []) + paths:
        if p and os.path.exists(p):
            return p
    return None


def _cover_font(text, size):
    """Malayalam text -> Noto Sans Malayalam Bold; text with Latin letters -> Manjari (has both scripts)."""
    latin = bool(re.search(r"[A-Za-z]", text or ""))
    path = _first_existing(COVER_FONTS_LATIN if latin else COVER_FONTS_MAL)
    if not path:
        raise RuntimeError("no Malayalam font found")
    return ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.RAQM)


def _fit_font(draw, text, max_w, start, min_size=40):
    size = start
    while size > min_size:
        f = _cover_font(text, size)
        if draw.textlength(text, font=f) <= max_w:
            return f
        size -= 4
    return _cover_font(text, min_size)


def _framed_photo(path, size, angle, border=12):
    im = ImageOps.fit(Image.open(path).convert("RGB"), size, Image.Resampling.LANCZOS)
    im = ImageOps.expand(im, border=border, fill="white").convert("RGBA")
    shadow = Image.new("RGBA", (im.width + 40, im.height + 40), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rectangle([20, 20, im.width + 20, im.height + 20], fill=(0, 0, 0, 150))
    shadow = shadow.filter(ImageFilter.GaussianBlur(10))
    shadow.paste(im, (10, 10), im)
    return shadow.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)


def _banner(canvas, box, color, angle, text, font_, text_color, stroke=0):
    x0, y0, x1, y1 = box
    layer = Image.new("RGBA", (x1 - x0 + 120, y1 - y0 + 120), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rectangle([60, 60, 60 + x1 - x0, 60 + y1 - y0], fill=color)
    tw = d.textlength(text, font=font_)
    bb = font_.getbbox(text)
    d.text((60 + (x1 - x0 - tw) / 2, 60 + (y1 - y0 - (bb[3] - bb[1])) / 2 - bb[1]), text, font=font_,
           fill=text_color, stroke_width=stroke, stroke_fill=(0, 0, 0))
    layer = layer.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    canvas.alpha_composite(layer, (x0 - 60 - (layer.width - (x1 - x0 + 120)) // 2,
                                   y0 - 60 - (layer.height - (y1 - y0 + 120)) // 2))


def make_cover(images, cover, out="cover.jpg"):
    """Photos from the reel + big headline text like a news-channel thumbnail. Returns the path or None."""
    cover = cover or {}
    top, big, highlight = cover.get("top", ""), cover.get("big", ""), cover.get("highlight", "")
    if not images or not (top or big or highlight):
        return None
    try:
        _cover_font("ക", 40)
        base = ImageOps.fit(Image.open(images[0]).convert("RGB"), (W, H), Image.Resampling.LANCZOS)
        canvas = Image.blend(base, Image.new("RGB", (W, H), (10, 10, 20)), 0.45).convert("RGBA")
        d = ImageDraw.Draw(canvas)
        pics = [images[i % len(images)] for i in range(1, 4)] if len(images) > 1 else [images[0]] * 3
        for p, size, ang, pos in ((pics[0], (500, 360), -4, (W - 540, 70)),
                                  (pics[1], (500, 380), 3, (24, H - 520)),
                                  (pics[2], (500, 380), -3, (W - 540, H - 470))):
            canvas.alpha_composite(_framed_photo(p, size, ang), pos)
        tag = cover.get("tag") or "ബ്രേക്കിംഗ്"
        tag_f = _cover_font(tag, 46)
        d.rounded_rectangle([30, 90, 380, 170], 14, fill=(214, 20, 20))
        d.text((30 + (350 - d.textlength(tag, font=tag_f)) / 2, 100), tag, font=tag_f, fill="white")
        maxw = W - 100
        if top:
            _banner(canvas, (40, 520, W - 40, 680), (255, 222, 0, 255), -3, top,
                    _fit_font(d, top, maxw - 60, 100), (150, 10, 10))
        if big:
            f = _fit_font(d, big, maxw, 230, 90)
            bb = f.getbbox(big)
            d.text(((W - d.textlength(big, font=f)) / 2, 700 - bb[1]), big, font=f, fill="white",
                   stroke_width=10, stroke_fill=(0, 0, 0))
        if highlight:
            _banner(canvas, (60, 1000, W - 60, 1210), (200, 0, 0, 255), -2, highlight,
                    _fit_font(d, highlight, maxw - 80, 190, 80), (255, 240, 0), stroke=6)
        teaser = cover.get("teaser", "")
        if teaser:
            _banner(canvas, (40, 1250, 640, 1350), (250, 250, 250, 255), 2, teaser,
                    _fit_font(d, teaser, 560, 64, 36), (200, 0, 0))
        canvas.convert("RGB").save(out, quality=92)
        return out
    except Exception as e:
        print(f"   ⚠️ കവർ ഉണ്ടാക്കാൻ കഴിഞ്ഞില്ല: {e}")
        return None


# ======================================================================
# Burned-in subtitles (most people watch with the sound off)
# ======================================================================
def split_subtitle(text, max_chars=36):
    """Narration -> short readable chunks (sentence / comma / length based)."""
    parts = re.split(r"(?<=[.!?।])\s+|(?<=,)\s+", (text or "").strip())
    chunks = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        cur = ""
        for w in p.split():
            if cur and len(cur) + len(w) + 1 > max_chars:
                chunks.append(cur)
                cur = w
            else:
                cur = (cur + " " + w).strip()
        if cur:
            chunks.append(cur)
    merged = []
    for c in chunks:                              # very short chunks flash by: join them to the previous one
        if merged and len(c) < 12:
            merged[-1] += " " + c
        else:
            merged.append(c)
    return merged or [(text or "").strip()]


def render_subtitle(text, max_w=None):
    """White bold Malayalam text with a dark outline on a soft dark box. Returns an RGBA numpy array."""
    max_w = max_w or (W - 140)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    for size in (64, 56, 48, 42):
        f = _cover_font(text, size)
        lines, cur = [], ""
        for w in text.split():
            trial = (cur + " " + w).strip()
            if cur and probe.textlength(trial, font=f) > max_w:
                lines.append(cur)
                cur = w
            else:
                cur = trial
        if cur:
            lines.append(cur)
        if len(lines) <= 2 or size == 42:
            break
    line_h = int(size * 1.45)
    pad = 26
    w_img = int(min(max(probe.textlength(l, font=f) for l in lines) + 2 * pad + 12, W - 40))
    h_img = line_h * len(lines) + 2 * pad
    img = Image.new("RGBA", (w_img, h_img), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, w_img - 1, h_img - 1], 22, fill=(0, 0, 0, 150))
    for k, line in enumerate(lines):
        tw = d.textlength(line, font=f)
        d.text(((w_img - tw) / 2, pad + k * line_h), line, font=f, fill="white", stroke_width=4, stroke_fill=(0, 0, 0))
    return np.array(img)


def add_subtitles(clip, narration, duration):
    """Overlays the narration as timed subtitle chunks on a scene clip (silently skipped if anything fails)."""
    if os.environ.get("USE_SUBTITLES", "1") == "0":
        return clip
    try:
        chunks = split_subtitle(narration)
        total = float(sum(len(c) for c in chunks)) or 1.0
        t, subs = 0.15, []
        usable = max(0.5, duration - 0.15)
        for c in chunks:
            d = max(0.8, usable * len(c) / total)
            d = min(d, duration - t) if duration - t > 0.3 else 0
            if d <= 0:
                break
            sc = ImageClip(render_subtitle(c)).set_start(t).set_duration(d).set_position(("center", int(H * 0.70)))
            subs.append(sc)
            t += d
        if not subs:
            return clip
        return CompositeVideoClip([clip] + subs, size=(W, H)).set_duration(duration)
    except Exception as e:
        print(f"   ⚠️ സബ്ടൈറ്റിൽ ചേർക്കാൻ കഴിഞ്ഞില്ല: {e}")
        return clip


# ======================================================================
# Text-first reel: animated slides (typed key points) + multi-theme poster
# ======================================================================
REEL_STYLE = (os.environ.get("REEL_STYLE") or "slides").strip().lower()   # slides | photos

PALETTES = [
    {"bg1": (60, 0, 14), "bg2": (14, 12, 26), "acc": [(255, 214, 0), (255, 255, 255), (255, 120, 60)]},      # dramatic red
    {"bg1": (18, 22, 70), "bg2": (92, 28, 140), "acc": [(255, 214, 0), (0, 224, 200), (255, 99, 132)]},      # navy / purple
    {"bg1": (0, 62, 84), "bg2": (10, 18, 60), "acc": [(255, 190, 0), (120, 255, 200), (255, 120, 120)]},     # teal / blue
    {"bg1": (0, 74, 54), "bg2": (8, 24, 30), "acc": [(255, 235, 59), (0, 229, 255), (255, 138, 101)]},       # emerald
    {"bg1": (34, 20, 96), "bg2": (150, 20, 92), "acc": [(255, 214, 0), (80, 255, 220), (255, 255, 255)]},    # indigo / magenta
    {"bg1": (30, 30, 38), "bg2": (124, 52, 10), "acc": [(255, 170, 0), (255, 255, 255), (0, 200, 255)]},     # charcoal / orange
]


def text_clusters(s):
    """Splits Malayalam text into letter units (base + vowel signs, conjuncts) so typing never breaks a glyph."""
    out = []
    for ch in s:
        cat = unicodedata.category(ch)
        if out and (cat in ("Mn", "Mc", "Me") or ch in ("\u200d", "\u200c") or out[-1].endswith("\u0d4d")):
            out[-1] += ch
        else:
            out.append(ch)
    return out


def _ease_out(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def current_style(state):
    """slides = AI poster + animated text slides; photos = image search / your photos."""
    s = ((state or {}).get("style") or REEL_STYLE or "slides").strip().lower()
    return "photos" if s == "photos" else "slides"


def fallback_points(scene):
    """If the script has no on-screen points (old script), take the first words of the narration chunks."""
    pts = []
    for c in split_subtitle(as_text(scene.get("narration")), 30)[:3]:
        pts.append(" ".join(c.split()[:6]))
    return pts


SLIDE_TINT = float(os.environ.get("SLIDE_TINT") or 0.48)


def make_slide_bg(pal, bg_path=None, size=(W, H), tint=None):
    tw, th = size
    ys = np.linspace(0, 1, th, dtype=np.float32)[:, None, None]
    c1 = np.array(pal["bg1"], dtype=np.float32)[None, None, :]
    c2 = np.array(pal["bg2"], dtype=np.float32)[None, None, :]
    grad = (c1 * (1 - ys) + c2 * ys) * np.ones((1, tw, 1), dtype=np.float32)
    bg = Image.fromarray(grad.astype(np.uint8), "RGB")
    if bg_path and os.path.exists(bg_path):            # photo behind the text with lighter tint so photo stays clear
        alpha = SLIDE_TINT if tint is None else tint
        photo = ImageOps.fit(Image.open(bg_path).convert("RGB"), (tw, th), Image.Resampling.LANCZOS)
        bg = Image.blend(photo, Image.new("RGB", (tw, th), pal["bg1"]), alpha)
    return bg


def _glow_sprite(size, color, alpha=70):
    spr = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(spr).ellipse([size * 0.1, size * 0.1, size * 0.9, size * 0.9], fill=color + (alpha,))
    return spr.filter(ImageFilter.GaussianBlur(size * 0.12))


def _wrap_lines(text, max_w, sizes=(70, 62, 54, 46)):
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    for size in sizes:
        f = _cover_font(text, size)
        lines, cur = [], ""
        for w in text.split():
            trial = (cur + " " + w).strip()
            if cur and probe.textlength(trial, font=f) > max_w:
                lines.append(cur)
                cur = w
            else:
                cur = trial
        if cur:
            lines.append(cur)
        if len(lines) <= 2 or size == sizes[-1]:
            return f, size, lines
    return f, size, lines


LOGO_PATH = os.environ.get("LOGO_PATH") or "logo.png"
OUTRO_PATH = os.environ.get("OUTRO_PATH") or "outro.mp4"
_LOGO_SPRITE_CACHE = {"key": None, "img": None}


def _get_logo_sprite(size=108):
    """Loads logo.png (or logo.jpg), fits into a neat circular badge with soft shadow & white rim."""
    candidates = [LOGO_PATH, "logo.png", "logo.jpg", "logo.jpeg", "logo.webp"]
    path = next((p for p in candidates if p and os.path.exists(p)), None)
    if not path:
        return None
    mtime = os.path.getmtime(path)
    cache_key = (path, mtime, size)
    if _LOGO_SPRITE_CACHE["key"] == cache_key:
        return _LOGO_SPRITE_CACHE["img"]
    try:
        raw = Image.open(path).convert("RGBA")
        # Fit inside square without cutting off edges, then mask to clean circle
        im = ImageOps.fit(raw, (size, size), Image.Resampling.LANCZOS)
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
        pad = 12
        badge = Image.new("RGBA", (size + pad * 2, size + pad * 2), (0, 0, 0, 0))
        sh = Image.new("RGBA", badge.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).ellipse([pad - 2, pad + 2, pad + size + 2, pad + size + 6], fill=(0, 0, 0, 140))
        sh = sh.filter(ImageFilter.GaussianBlur(4))
        badge = Image.alpha_composite(badge, sh)
        ImageDraw.Draw(badge).ellipse([pad - 3, pad - 3, pad + size + 3, pad + size + 3], fill=(255, 255, 255, 225))
        badge.paste(im, (pad, pad), mask)
        # Slightly translucent (92% opacity) so it looks like a sleek broadcast bug
        alpha = badge.split()[3].point(lambda a: int(a * 0.92))
        badge.putalpha(alpha)
        _LOGO_SPRITE_CACHE["key"] = cache_key
        _LOGO_SPRITE_CACHE["img"] = badge
        return badge
    except Exception as e:
        print(f"   ⚠️ ലോഗോ ലോഡ് ചെയ്യാൻ കഴിഞ്ഞില്ല: {e}")
        return None


SLIDE_PATTERNS = ("all_left", "all_right", "zigzag_lr", "zigzag_rl", "mixed_chaos")
_SLIDE_RNG = random.SystemRandom()


def _pick_card_dirs(scene_idx, n_cards, pattern=None):
    """Returns per-card slide directions ('left' or 'right') for rich random variety."""
    pat = pattern or _SLIDE_RNG.choice(SLIDE_PATTERNS)
    if pat == "all_left":
        return ["left"] * n_cards
    if pat == "all_right":
        return ["right"] * n_cards
    if pat == "zigzag_lr":
        return ["left" if k % 2 == 0 else "right" for k in range(n_cards)]
    if pat == "zigzag_rl":
        return ["right" if k % 2 == 0 else "left" for k in range(n_cards)]
    # mixed_chaos: genuinely random per card, guaranteeing at least one left and one right when n_cards >= 2
    dirs = [_SLIDE_RNG.choice(("left", "right")) for _ in range(n_cards)]
    if n_cards >= 2 and len(set(dirs)) == 1:
        flip_i = _SLIDE_RNG.randrange(n_cards)
        dirs[flip_i] = "right" if dirs[flip_i] == "left" else "left"
    return dirs


def build_slide_clip(scene, idx, duration, t_start, total_dur, lead=0.0, bg_path=None):
    """One animated slide: random motion/card layout/directions + typed key-point cards."""
    pal_idx = (idx + _SLIDE_RNG.randrange(len(PALETTES))) % len(PALETTES)
    pal = PALETTES[pal_idx]
    has_bg_photo = bool(bg_path and os.path.exists(bg_path))
    motion_mode = _SLIDE_RNG.choice(("zoom_in", "zoom_out", "pan_lr", "pan_rl"))
    zw, zh = (int(W * 1.16), int(H * 1.16)) if has_bg_photo else (W, H)
    bg = make_slide_bg(pal, bg_path, size=(zw, zh))

    glow_phase_a = _SLIDE_RNG.uniform(0.0, 6.28)
    glow_phase_b = _SLIDE_RNG.uniform(0.0, 6.28)
    glow = [(_glow_sprite(900, pal["acc"][0], 55), glow_phase_a), (_glow_sprite(700, pal["acc"][1], 45), glow_phase_b)]
    points = [p for p in (scene.get("points") or []) if as_text(p).strip()][:3] or fallback_points(scene)
    title = as_text(scene.get("title")).strip()
    card_w, x0 = 960, 60
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))

    # Randomize accent order & subtle card width/alignment per card
    acc_pool = list(pal["acc"])
    _SLIDE_RNG.shuffle(acc_pool)
    card_dirs = _pick_card_dirs(idx, len(points))
    card_aligns = ["center"] * len(points)

    cards = []
    for k, text in enumerate(points):
        text = as_text(text).strip()
        cw_k = _SLIDE_RNG.choice([960, 920, 940])
        cx_k = (W - cw_k) // 2
        f, size, lines = _wrap_lines(text, cw_k - 150)
        line_h = int(size * 1.38)
        h = line_h * len(lines) + 46
        acc = acc_pool[k % len(acc_pool)]
        card = Image.new("RGBA", (cw_k, h), (0, 0, 0, 0))
        cd_ = ImageDraw.Draw(card)
        cd_.rounded_rectangle([0, 0, cw_k - 1, h - 1], 28, fill=(8, 10, 24, 212))
        if card_dirs[k] == "left":
            cd_.rounded_rectangle([0, 0, 24, h - 1], 12, fill=acc + (255,))
        else:
            cd_.rounded_rectangle([cw_k - 24, 0, cw_k - 1, h - 1], 12, fill=acc + (255,))
        clusters = [text_clusters(l) for l in lines]
        cards.append({"img": card, "w": cw_k, "x0": cx_k, "h": h, "font": f, "line_h": line_h,
                      "lines": lines, "clusters": clusters, "total": sum(len(c) for c in clusters),
                      "acc": acc, "dir": card_dirs[k], "align": card_aligns[k]})

    gap = _SLIDE_RNG.choice([24, 28, 34])
    block_h = sum(c["h"] for c in cards) + gap * max(0, len(cards) - 1)
    y_shift = _SLIDE_RNG.randint(-75, 75)
    y_top = int(max(410, min(H - block_h - 350, (H - block_h) / 2 - 40 + y_shift)))
    ys, y = [], y_top
    for c in cards:
        ys.append(y)
        y += c["h"] + gap

    title_img = None
    title_y = int(max(240, y_top - 140))
    title_x = _SLIDE_RNG.choice([60, 120, 200])
    if title:
        tf = _cover_font(title, 54)
        tw = int(probe.textlength(title, font=tf)) + 90
        title_x = min(title_x, max(40, W - tw - 60))
        title_img = Image.new("RGBA", (tw, 100), (0, 0, 0, 0))
        td = ImageDraw.Draw(title_img)
        td.rounded_rectangle([0, 0, tw - 1, 99], 50, fill=pal["acc"][0] + (255,))
        td.text((45, 14), title, font=tf, fill=(20, 10, 10))

    usable = max(1.0, duration - lead)
    n = len(cards)
    starts = [lead + 0.45 + k * ((usable * 0.78 - 0.45) / max(1, n)) for k in range(n)]
    type_time = [min(1.65, max(0.55, ((usable * 0.78 - 0.45) / max(1, n)) * 0.85)) for _ in range(n)]

    def make_frame(t):
        if has_bg_photo:
            prog = min(1.0, max(0.0, t / max(0.1, duration)))
            if motion_mode == "zoom_in":
                z = 1.0 + 0.15 * prog
                cw, ch = int(W / z), int(H / z)
                x0_c = (zw - cw) // 2
                y0_c = (zh - ch) // 2
            elif motion_mode == "zoom_out":
                z = 1.15 - 0.15 * prog
                cw, ch = int(W / z), int(H / z)
                x0_c = (zw - cw) // 2
                y0_c = (zh - ch) // 2
            elif motion_mode == "pan_lr":
                z = 1.10
                cw, ch = int(W / z), int(H / z)
                max_dx = max(1, zw - cw)
                x0_c = int(max_dx * prog)
                y0_c = (zh - ch) // 2
            else:  # pan_rl
                z = 1.10
                cw, ch = int(W / z), int(H / z)
                max_dx = max(1, zw - cw)
                x0_c = int(max_dx * (1.0 - prog))
                y0_c = (zh - ch) // 2
            img = bg.crop((x0_c, y0_c, x0_c + cw, y0_c + ch)).resize((W, H), Image.Resampling.BILINEAR)

        else:
            img = bg.copy()
        for spr, ph in glow:
            gx = int(W * 0.5 + 260 * math.sin(t * 0.35 + ph) - spr.width / 2)
            gy = int(H * 0.42 + 300 * math.cos(t * 0.27 + ph) - spr.height / 2)
            img.paste(spr, (gx, gy), spr)
        d = ImageDraw.Draw(img)
        # progress/timeline bar at the top
        frac = min(1.0, (t_start + t) / max(0.1, total_dur))
        d.rounded_rectangle([60, 78, W - 60, 90], 6, fill=(78, 78, 110))
        d.rounded_rectangle([60, 78, 60 + int((W - 120) * frac), 90], 6, fill=pal["acc"][0])
        # Subtle corner visual accent: alternating breaking/update badge or location tag (top-right, keeps screen clean)
        accent_text = ""
        if idx % 2 == 0 and as_text(scene.get("badge")).strip():
            accent_text = as_text(scene.get("badge")).strip().upper()
            acc_bg = (210, 24, 34, 225)
        elif as_text(scene.get("location")).strip():
            accent_text = "📍 " + as_text(scene.get("location")).strip()
            acc_bg = (15, 23, 42, 210)
        elif as_text(scene.get("badge")).strip():
            accent_text = as_text(scene.get("badge")).strip().upper()
            acc_bg = (210, 24, 34, 225)
        if accent_text:
            af = _cover_font(accent_text, 30)
            aw = int(d.textlength(accent_text, font=af)) + 36
            ax = W - aw - 56
            ay = 122
            d.rounded_rectangle([ax, ay, ax + aw, ay + 52], 14, fill=acc_bg, outline=(255, 255, 255, 160), width=2)
            ab = af.getbbox(accent_text)
            d.text((ax + 18, ay + (52 - (ab[3] - ab[1])) / 2 - ab[1]), accent_text, font=af, fill=(255, 255, 255, 255))
        if title_img is not None:
            e = _ease_out((t - lead - 0.1) / 0.4)
            if e > 0:
                img.paste(title_img, (title_x, int(title_y - 65 * (1 - e))), title_img)
        for k, c in enumerate(cards):
            tk = t - starts[k]
            if tk < 0:
                continue
            e = _ease_out(tk / 0.3)
            card = c["img"]
            mask = card.split()[3].point(lambda v, a=e: int(v * a))
            # Slide from left (-220px) or right (+220px) per card
            slide_dx = -220 if c["dir"] == "left" else 220
            cur_x0 = int(c["x0"] + slide_dx * (1 - e))
            img.paste(card, (cur_x0, ys[k]), mask)
            m = int(c["total"] * min(1.0, max(0.0, (tk - 0.15) / type_time[k])))
            d = ImageDraw.Draw(img)
            shown = m
            text_base_x = cur_x0 + (76 if c["dir"] == "right" else 56)
            avail_text_w = c["w"] - 132
            for li, (cl, line) in enumerate(zip(c["clusters"], c["lines"])):
                part = "".join(cl[:shown]) if shown > 0 else ""
                shown = max(0, shown - len(cl))
                if part:
                    lw = d.textlength(part, font=c["font"])
                    tx = text_base_x + max(0.0, (avail_text_w - lw) / 2.0)
                    ty = ys[k] + 23 + li * c["line_h"]
                    d.text((tx, ty), part, font=c["font"], fill="white",
                           stroke_width=2, stroke_fill=(0, 0, 0))
                    last_line_end = tx + lw
                    last_li = li
            typing = m < c["total"] or (tk - 0.15) < type_time[k] + 0.7
            if typing and m > 0 and int(t * 2.2) % 2 == 0:
                cx = last_line_end + 8
                cy = ys[k] + 25 + last_li * c["line_h"]
                d.rectangle([cx, cy, cx + 8, cy + int(c["line_h"] * 0.78)], fill=c["acc"])
        logo_spr = _get_logo_sprite(108)
        if logo_spr is not None:
            img.paste(logo_spr, (52, 118), logo_spr)
        return np.array(img)

    return VideoClip(make_frame, duration=duration)


# ======================================================================
# 6 Distinct ChatGPT-Style Paint-Brush Cover Poster Templates (Randomized)
# ======================================================================
COVER_LAYOUTS = [
    "classic_spotlight",      # 0: Full-bleed top/bottom visuals + Red/Yellow brush + Hero + White torn-paper brush + Curved arrow
    "parchment_split",        # 1: Left photo + Right aged parchment scroll + Crimson hero brush + Staggered yellow brush + 3D '?'
    "sunburst_stamp",         # 2: Radial sunburst rays + Giant 3D top headline + Yellow brush + Red ink rubber stamp + Hanging plaque
    "editorial_staggered",    # 3: Tilted doc card w/ stamp + Upper yellow brush block + Right tilted red brush + Bottom navy brush
    "diagonal_triple_brush",  # 4: Split dual top photos w/ center 3D '?' + 3 angled diagonal brushes (Red/Yellow/Black) + Bottom '?'
    "royal_framed_hero",      # 5: Top pill badge + Framed hero photo card + Gold brush + Giant outlined text + Crimson brush
]

COVER_THEMES = [
    {"name": "chatgpt_classic", "bg1": (10, 14, 26), "bg2": (18, 28, 52), "glow": (255, 190, 0),
     "tag_bg": (220, 20, 35), "tag_fg": (255, 255, 255),
     "top_bg": (222, 18, 32), "top_fg": (255, 255, 255),
     "big_fg": (255, 232, 0), "big_stroke": (8, 8, 12),
     "hi_bg": (248, 249, 252), "hi_fg": (15, 18, 28), "hi_accent": (218, 16, 32),
     "badge_bg": (255, 222, 0), "badge_fg": (12, 32, 95)},
    {"name": "royal_gold_brush", "bg1": (10, 20, 54), "bg2": (6, 10, 26), "glow": (255, 214, 0),
     "tag_bg": (255, 102, 0), "tag_fg": (255, 255, 255),
     "top_bg": (255, 212, 0), "top_fg": (20, 12, 12),
     "big_fg": (255, 255, 255), "big_stroke": (10, 14, 36),
     "hi_bg": (214, 20, 44), "hi_fg": (255, 255, 255), "hi_accent": (255, 240, 90),
     "badge_bg": (255, 255, 255), "badge_fg": (180, 15, 30)},
    {"name": "emerald_brush", "bg1": (6, 46, 40), "bg2": (8, 20, 22), "glow": (16, 185, 129),
     "tag_bg": (234, 88, 12), "tag_fg": (255, 255, 255),
     "top_bg": (250, 204, 21), "top_fg": (12, 38, 30),
     "big_fg": (255, 255, 255), "big_stroke": (4, 26, 20),
     "hi_bg": (248, 250, 252), "hi_fg": (12, 36, 32), "hi_accent": (215, 24, 42),
     "badge_bg": (250, 204, 21), "badge_fg": (10, 44, 34)},
    {"name": "crimson_spotlight", "bg1": (58, 8, 20), "bg2": (14, 10, 20), "glow": (244, 63, 94),
     "tag_bg": (250, 204, 21), "tag_fg": (20, 10, 10),
     "top_bg": (255, 255, 255), "top_fg": (175, 12, 24),
     "big_fg": (255, 236, 64), "big_stroke": (18, 4, 10),
     "hi_bg": (220, 24, 54), "hi_fg": (255, 255, 255), "hi_accent": (255, 242, 110),
     "badge_bg": (255, 224, 0), "badge_fg": (140, 10, 18)},
    {"name": "indigo_cyan_brush", "bg1": (26, 16, 72), "bg2": (10, 12, 30), "glow": (6, 182, 212),
     "tag_bg": (225, 29, 72), "tag_fg": (255, 255, 255),
     "top_bg": (34, 211, 238), "top_fg": (12, 16, 42),
     "big_fg": (255, 234, 0), "big_stroke": (14, 10, 42),
     "hi_bg": (248, 250, 252), "hi_fg": (18, 20, 48), "hi_accent": (218, 20, 44),
     "badge_bg": (253, 224, 71), "badge_fg": (24, 16, 68)},
]


def _fit_box_text(draw, text, max_w, max_h, start_size, min_size=24, max_lines=3):
    """Shrinks and wraps Malayalam text into 1-3 balanced lines so it NEVER overflows its brush banner."""
    text = (text or "").strip()
    words = text.split()
    for size in range(start_size, min_size - 1, -2):
        f = _cover_font(text, size)
        line_h = int(size * 1.30)
        if draw.textlength(text, font=f) <= max_w and line_h <= max_h:
            return f, [text], line_h
        if max_lines >= 2 and len(words) >= 2 and line_h * 2 <= max_h:
            best = None
            for split_i in range(1, len(words)):
                l1, l2 = " ".join(words[:split_i]), " ".join(words[split_i:])
                w_max = max(draw.textlength(l1, font=f), draw.textlength(l2, font=f))
                if w_max <= max_w and (best is None or w_max < best[0]):
                    best = (w_max, [l1, l2])
            if best:
                return f, best[1], line_h
        if max_lines >= 3 and len(words) >= 3 and line_h * 3 <= max_h:
            best = None
            for i in range(1, len(words) - 1):
                for j in range(i + 1, len(words)):
                    l1 = " ".join(words[:i])
                    l2 = " ".join(words[i:j])
                    l3 = " ".join(words[j:])
                    w_max = max(draw.textlength(l1, font=f), draw.textlength(l2, font=f), draw.textlength(l3, font=f))
                    if w_max <= max_w and (best is None or w_max < best[0]):
                        best = (w_max, [l1, l2, l3])
            if best:
                return f, best[1], line_h
    f = _cover_font(text, min_size)
    return f, [text], int(min_size * 1.30)


def _paint_brush_banner(canvas, cx, y_top, text, bg_color, fg_color, accent_color=None,
                        max_w=960, max_h=340, start_size=84, min_size=26, angle=-1.8,
                        stroke=0, max_lines=3, min_width=0, speed_underline=False):
    """Draws an authentic rough bristle / torn-edge paint-brush banner centered at cx."""
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    pad_x, pad_y = 68, 28
    f, lines, line_h = _fit_box_text(probe, text, max_w - pad_x * 2, max_h - pad_y * 2,
                                     start_size, min_size, max_lines=max_lines)
    tw = max(probe.textlength(ln, font=f) for ln in lines)
    bw = int(min(max_w, max(min_width, tw + pad_x * 2)))
    bh = int(line_h * len(lines) + pad_y * 2)

    pad = 70
    mw, mh = bw + pad * 2, bh + pad * 2
    mask = Image.new("L", (mw, mh), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([pad + 24, pad + 10, pad + bw - 24, pad + bh - 10], 22, fill=250)

    rng = random.Random(sum(ord(ch) for ch in text) * 17 + bw)
    strips = max(28, bh // 4)
    step = bh / strips
    for s in range(strips):
        y0 = int(pad + s * step)
        y1 = int(pad + (s + 1) * step + 2)
        inset_l = rng.randint(0, 46)
        inset_r = rng.randint(0, 46)
        alpha = rng.randint(185, 255)
        md.rounded_rectangle([pad + inset_l, y0, pad + bw - inset_r, y1], 6, fill=alpha)

    for _ in range(34):
        sx = rng.randint(pad + 15, pad + bw - 15)
        sy = rng.choice([pad + rng.randint(-6, 12), pad + bh - rng.randint(-6, 12)])
        rw = rng.randint(18, 52)
        rh = rng.randint(6, 15)
        md.ellipse([sx - rw, sy - rh, sx + rw, sy + rh], fill=rng.randint(180, 255))
    for _ in range(26):
        sy = rng.randint(pad + 8, pad + bh - 8)
        sx = rng.choice([pad + rng.randint(0, 28), pad + bw - rng.randint(0, 28)])
        rw = rng.randint(14, 36)
        rh = rng.randint(2, 6)
        md.ellipse([sx - rw, sy - rh, sx + rw, sy + rh], fill=rng.randint(160, 255))

    mask = mask.filter(ImageFilter.GaussianBlur(0.7))

    layer = Image.new("RGBA", (mw, mh), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (mw, mh), (0, 0, 0, 210))
    shadow.putalpha(mask.point(lambda v: int(v * 0.78)))
    shadow = shadow.filter(ImageFilter.GaussianBlur(16))
    layer.paste(shadow, (0, 14), shadow)

    paint = Image.new("RGBA", (mw, mh), bg_color[:3] + (255,))
    paint.putalpha(mask)
    layer = Image.alpha_composite(layer, paint)

    d = ImageDraw.Draw(layer)
    highlight_line_idx = (len(lines) // 2) if (accent_color and len(lines) >= 2) else -1
    for k, ln in enumerate(lines):
        lw = d.textlength(ln, font=f)
        bb = f.getbbox(ln)
        ty = pad + pad_y + k * line_h + (line_h - (bb[3] - bb[1])) / 2 - bb[1]
        col = accent_color if k == highlight_line_idx else fg_color
        if stroke > 0:
            d.text((pad + (bw - lw) / 2 + 3, ty + 4), ln, font=f, fill=(0, 0, 0, 200))
        d.text((pad + (bw - lw) / 2, ty), ln, font=f, fill=col,
               stroke_width=stroke, stroke_fill=(0, 0, 0))

    if speed_underline:
        uy = pad + bh - 12
        d.rounded_rectangle([pad + int(bw * 0.14), uy, pad + int(bw * 0.86), uy + 9], 4, fill=(225, 20, 35, 245))

    if angle:
        layer = layer.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    canvas.alpha_composite(layer, (int(cx - layer.width / 2), int(y_top - pad)))
    return bh


def _draw_parchment_card(canvas, cx, y_top, text, max_w=540, max_h=390):
    """Draws an aged warm-gold parchment scroll card with curled top/bottom rolls (inspired by 92448.png)."""
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    pad_x, pad_y = 46, 48
    f, lines, line_h = _fit_box_text(probe, text, max_w - pad_x * 2, max_h - pad_y * 2, 68, min_size=28, max_lines=3)
    bw = int(max_w)
    bh = int(max(240, line_h * len(lines) + pad_y * 2))

    pad = 40
    layer = Image.new("RGBA", (bw + pad * 2, bh + pad * 2), (0, 0, 0, 0))
    sh = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([pad + 8, pad + 14, pad + bw + 8, pad + bh + 14], 24, fill=(0, 0, 0, 185))
    sh = sh.filter(ImageFilter.GaussianBlur(14))
    layer = Image.alpha_composite(layer, sh)

    d = ImageDraw.Draw(layer)
    # Main parchment sheet
    d.rounded_rectangle([pad + 12, pad + 16, pad + bw - 12, pad + bh - 16], 18,
                        fill=(242, 214, 152, 250), outline=(165, 118, 52, 255), width=4)
    # Top & bottom scroll rolls
    d.rounded_rectangle([pad, pad + 2, pad + bw, pad + 34], 16,
                        fill=(224, 186, 112, 255), outline=(145, 98, 38, 255), width=3)
    d.rounded_rectangle([pad, pad + bh - 34, pad + bw, pad + bh - 2], 16,
                        fill=(216, 176, 102, 255), outline=(145, 98, 38, 255), width=3)

    for k, ln in enumerate(lines):
        lw = d.textlength(ln, font=f)
        bb = f.getbbox(ln)
        ty = pad + pad_y + k * line_h + (line_h - (bb[3] - bb[1])) / 2 - bb[1]
        d.text((pad + (bw - lw) / 2, ty), ln, font=f, fill=(75, 22, 8, 255))

    # Red brush underline stroke
    uy = pad + bh - 54
    d.rounded_rectangle([pad + 85, uy, pad + bw - 85, uy + 10], 5, fill=(215, 24, 38, 245))
    canvas.alpha_composite(layer, (int(cx - layer.width / 2), int(y_top - pad)))
    return bh


def _draw_rubber_stamp(canvas, cx, cy, label="BREAKING", angle=-14):
    """Draws a tilted red ink rubber stamp box (inspired by 92370.png & 92306.png)."""
    txt = (label or "BREAKING").upper()
    f = _cover_font(txt, 38)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    tw = int(probe.textlength(txt, font=f))
    bw, bh = max(230, tw + 56), 92
    pad = 40
    layer = Image.new("RGBA", (bw + pad * 2, bh + pad * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle([pad, pad, pad + bw, pad + bh], 12, fill=(255, 255, 255, 232),
                        outline=(215, 20, 32, 255), width=7)
    d.rounded_rectangle([pad + 9, pad + 9, pad + bw - 9, pad + bh - 9], 8,
                        outline=(215, 20, 32, 220), width=2)
    bb = f.getbbox(txt)
    d.text((pad + (bw - tw) / 2, pad + (bh - (bb[3] - bb[1])) / 2 - bb[1]),
           txt, font=f, fill=(215, 20, 32, 255))
    layer = layer.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    canvas.alpha_composite(layer, (int(cx - layer.width / 2), int(cy - layer.height / 2)))


def _draw_sunburst_top(canvas, h_rays=820, c1=(185, 16, 28), c2=(235, 130, 16)):
    """Draws radial sunburst rays at top with smooth bottom fade (inspired by 92370.png)."""
    layer = Image.new("RGBA", (W, h_rays), c1 + (255,))
    d = ImageDraw.Draw(layer)
    cx, cy = W // 2, int(h_rays * 0.42)
    radius = 1200
    num_rays = 24
    for i in range(0, num_rays, 2):
        a0 = math.radians(i * (360 / num_rays))
        a1 = math.radians((i + 1) * (360 / num_rays))
        pts = [
            (cx, cy),
            (cx + radius * math.cos(a0), cy + radius * math.sin(a0)),
            (cx + radius * math.cos(a1), cy + radius * math.sin(a1)),
        ]
        d.polygon(pts, fill=c2 + (255,))
    fade = Image.new("L", (W, h_rays), 255)
    fd = ImageDraw.Draw(fade)
    for yy in range(int(h_rays * 0.58), h_rays):
        alpha = int(255 * (1.0 - (yy - h_rays * 0.58) / (h_rays * 0.42)))
        fd.line([(0, yy), (W, yy)], fill=max(0, alpha))
    layer.putalpha(fade)
    canvas.alpha_composite(layer, (0, 0))


def _draw_3d_badge_symbol(canvas, cx, cy, symbol="?", size=190, fill=(228, 22, 36), outline=(255, 232, 60)):
    """Draws a bold glowing 3D '?' or '!' symbol badge (inspired by 92464.png, 92448.png, 92283.png)."""
    f = _cover_font(symbol, size)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    tw = int(probe.textlength(symbol, font=f))
    bb = f.getbbox(symbol)
    th = bb[3] - bb[1]
    pad = 80
    layer = Image.new("RGBA", (tw + pad * 2, th + pad * 2), (0, 0, 0, 0))
    glow = _glow_sprite(max(tw, th) + 120, outline, 130)
    layer.alpha_composite(glow, ((layer.width - glow.width) // 2, (layer.height - glow.height) // 2))
    d = ImageDraw.Draw(layer)
    tx, ty = pad, pad - bb[1]
    # 3D extrusion layers
    for depth in range(10, 0, -2):
        d.text((tx + depth, ty + depth), symbol, font=f, fill=(20, 10, 12, 220))
    d.text((tx, ty), symbol, font=f, fill=fill + (255,), stroke_width=8, stroke_fill=outline + (255,))
    canvas.alpha_composite(layer, (int(cx - layer.width / 2), int(cy - layer.height / 2)))


def _draw_hanging_plaque(canvas, cx, y_top, text, bg_color=(215, 22, 36)):
    """Draws a hanging red signboard badge with two top cords (inspired by 92370.png bottom-right)."""
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    f, lines, line_h = _fit_box_text(probe, text, 320, 140, 48, min_size=26, max_lines=2)
    bw, bh = 370, max(125, line_h * len(lines) + 42)
    pad = 45
    layer = Image.new("RGBA", (bw + pad * 2, bh + pad * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    # Hanging cords
    d.line([(pad + 70, 8), (pad + 70, pad + 6)], fill=(230, 210, 180, 240), width=5)
    d.line([(pad + bw - 70, 8), (pad + bw - 70, pad + 6)], fill=(230, 210, 180, 240), width=5)
    d.rounded_rectangle([pad + 6, pad + 10, pad + bw + 6, pad + bh + 10], 24, fill=(0, 0, 0, 170))
    d.rounded_rectangle([pad, pad, pad + bw, pad + bh], 24, fill=bg_color + (250,),
                        outline=(255, 232, 160, 255), width=5)
    for k, ln in enumerate(lines):
        lw = d.textlength(ln, font=f)
        bb = f.getbbox(ln)
        ty = pad + 21 + k * line_h + (line_h - (bb[3] - bb[1])) / 2 - bb[1]
        d.text((pad + (bw - lw) / 2, ty), ln, font=f, fill=(255, 255, 255, 255))
    canvas.alpha_composite(layer, (int(cx - layer.width / 2), int(y_top - pad)))


def _draw_curved_arrow(canvas, start_xy, end_xy, color=(225, 20, 35)):
    """Draws a bold white-outlined curved pointer arrow."""
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x0, y0 = start_xy
    x1, y1 = end_xy
    pts = []
    steps = 28
    for i in range(steps + 1):
        t = i / steps
        ctrl_x = max(x0, x1) + 75
        ctrl_y = (y0 + y1) / 2
        bx = (1 - t) ** 2 * x0 + 2 * (1 - t) * t * ctrl_x + t ** 2 * x1
        by = (1 - t) ** 2 * y0 + 2 * (1 - t) * t * ctrl_y + t ** 2 * y1
        pts.append((bx, by))
    d.line(pts, fill=(255, 255, 255, 245), width=22, joint="curve")
    d.line(pts, fill=color + (255,), width=13, joint="curve")
    hx, hy = x1, y1
    head_outer = [(hx - 14, hy + 14), (hx + 34, hy + 18), (hx - 4, hy - 32)]
    head_inner = [(hx - 6, hy + 8), (hx + 24, hy + 11), (hx - 1, hy - 21)]
    d.polygon(head_outer, fill=(255, 255, 255, 245))
    d.polygon(head_inner, fill=color + (255,))
    canvas.alpha_composite(layer)


def _photo_card(path, size, radius=30, angle=0):
    """Creates a rounded, white-bordered, drop-shadowed photo card for the cover."""
    im = ImageOps.fit(Image.open(path).convert("RGB"), size, Image.Resampling.LANCZOS)
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius, fill=255)
    card = Image.new("RGBA", (size[0] + 16, size[1] + 16), (0, 0, 0, 0))
    ImageDraw.Draw(card).rounded_rectangle([0, 0, size[0] + 15, size[1] + 15], radius + 6,
                                           fill=(255, 255, 255, 235))
    card.paste(im, (8, 8), mask)

    out = Image.new("RGBA", (card.width + 60, card.height + 60), (0, 0, 0, 0))
    sh = Image.new("RGBA", out.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([30, 38, 30 + card.width, 38 + card.height], radius + 6, fill=(0, 0, 0, 175))
    sh = sh.filter(ImageFilter.GaussianBlur(16))
    out = Image.alpha_composite(out, sh)
    out.paste(card, (30, 26), card)
    if angle:
        out = out.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    return out


def fetch_cover_photos(scenes, count=2):
    """Finds up to 2 AI-verified related photos from the scenes so top and bottom of the cover both have rich visuals."""
    found = []
    if not scenes:
        return found
    for si, sc in enumerate(scenes[:3]):
        if len(found) >= count:
            break
        out = f"cover_photo_{si}.jpg"
        entity = as_text(sc.get("wiki_title")).strip()
        if entity and wiki_photo(entity, out):
            found.append(out)
            continue
        for q in scene_search_queries(sc)[:2]:
            got = fetch_query_images(q, 1, f"cov{si}", as_text(sc.get("narration")), CONTEXT["topic"], use_ai=True)
            if got:
                shutil.copy(got[0][0], out)
                found.append(out)
                break
    return found


def _blend_top_photo(canvas, path, h_top=800):
    im = ImageOps.fit(Image.open(path).convert("RGB"), (W, h_top), Image.Resampling.LANCZOS)
    fade = Image.new("L", (W, h_top), 255)
    fd = ImageDraw.Draw(fade)
    fade_start = int(h_top * 0.55)
    for yy in range(fade_start, h_top):
        alpha = int(255 * (1.0 - (yy - fade_start) / (h_top - fade_start)))
        fd.line([(0, yy), (W, yy)], fill=max(0, alpha))
    rgba = im.convert("RGBA")
    rgba.putalpha(fade)
    canvas.alpha_composite(rgba, (0, 0))


def _blend_bottom_photo(canvas, path, y_start=1120, darken=0.35):
    bh = H - y_start
    im = ImageOps.fit(Image.open(path).convert("RGB"), (W, bh), Image.Resampling.LANCZOS)
    im = Image.blend(im, Image.new("RGB", (W, bh), (6, 8, 16)), darken)
    fade = Image.new("L", (W, bh), 255)
    fd = ImageDraw.Draw(fade)
    fade_len = int(bh * 0.40)
    for yy in range(0, fade_len):
        alpha = int(255 * (yy / fade_len))
        fd.line([(0, yy), (W, yy)], fill=min(255, alpha))
    rgba = im.convert("RGBA")
    rgba.putalpha(fade)
    canvas.alpha_composite(rgba, (0, y_start))


def make_poster(cover, art_path=None, out="cover.jpg", photo_path=None, style_idx=None, extra_photos=None, layout_name=None):
    """Generates a non-repetitive, randomly chosen ChatGPT-style Malayalam thumbnail poster across 6 distinct layouts."""
    cover = cover or {}
    top = as_text(cover.get("top")).strip()
    big = as_text(cover.get("big")).strip()
    highlight = as_text(cover.get("highlight")).strip()
    teaser = as_text(cover.get("teaser")).strip()
    tag = as_text(cover.get("tag")).strip() or "ബ്രേക്കിംഗ്"
    if not (top or big or highlight):
        return None
    try:
        _cover_font("ക", 40)
        rng = random.SystemRandom()
        th = COVER_THEMES[style_idx % len(COVER_THEMES)] if style_idx is not None else rng.choice(COVER_THEMES)
        layout = layout_name if layout_name in COVER_LAYOUTS else rng.choice(COVER_LAYOUTS)

        photos = [p for p in ([photo_path] + list(extra_photos or [])) if p and os.path.exists(p)]
        photos = list(dict.fromkeys(photos))
        p1 = photos[0] if photos else None
        p2 = photos[1] if len(photos) > 1 else p1
        is_question = "?" in (top + big + highlight + teaser)

        canvas = make_slide_bg({"bg1": th["bg1"], "bg2": th["bg2"]}).convert("RGBA")
        cx = W // 2

        # ---------------- LAYOUT 0: classic_spotlight (95084.png / 92464.png) ----------------
        if layout == "classic_spotlight":
            if art_path and os.path.exists(art_path):
                raw = Image.open(art_path).convert("RGB")
                raw = raw.crop((0, 0, raw.width, int(raw.height * 0.93)))
                raw.save("cover_art_clean.jpg")
                _blend_top_photo(canvas, "cover_art_clean.jpg", 820)
            elif p1:
                _blend_top_photo(canvas, p1, 820)
            if p2:
                _blend_bottom_photo(canvas, p2, 1120, 0.32)

            canvas.alpha_composite(_glow_sprite(1020, th["glow"], 65), ((W - 1020) // 2, 430))
            d = ImageDraw.Draw(canvas)
            tag_f = _cover_font(tag, 44)
            tw = int(d.textlength(tag, font=tag_f)) + 76
            d.rounded_rectangle([54, 155, 54 + tw, 233], 39, fill=th["tag_bg"] + (255,),
                                outline=(255, 255, 255, 180), width=3)
            bb = tag_f.getbbox(tag)
            d.text((54 + (tw - d.textlength(tag, font=tag_f)) / 2, 155 + (78 - (bb[3] - bb[1])) / 2 - bb[1]),
                   tag, font=tag_f, fill=th["tag_fg"])

            y = 475
            if top:
                bh = _paint_brush_banner(canvas, cx, y, top, th["top_bg"], th["top_fg"],
                                         max_w=920, max_h=155, start_size=84, min_size=32, angle=-2.0, max_lines=2)
                y += bh + 16
            if big:
                d = ImageDraw.Draw(canvas)
                f, lines, line_h = _fit_box_text(d, big, 960, 310, 195, min_size=68, max_lines=2)
                for ln in lines:
                    lw = d.textlength(ln, font=f)
                    bb = f.getbbox(ln)
                    tx, ty = cx - lw / 2, y - bb[1]
                    d.text((tx + 6, ty + 10), ln, font=f, fill=(0, 0, 0, 220))
                    d.text((tx, ty), ln, font=f, fill=th["big_fg"], stroke_width=14, stroke_fill=th["big_stroke"])
                    y += line_h
                y += 18
            sub_text = " ".join(p for p in (highlight, teaser) if p)
            if sub_text:
                bh = _paint_brush_banner(canvas, cx, y, sub_text, th["hi_bg"], th["hi_fg"],
                                         accent_color=th["hi_accent"], max_w=960, max_h=330,
                                         start_size=76, min_size=30, angle=-1.0, max_lines=3, min_width=760)
                y += bh + 18
            badge_y = min(max(y + 18, 1270), 1345)
            _paint_brush_banner(canvas, 270, badge_y, PAGE_NAME, th["badge_bg"], th["badge_fg"],
                                max_w=430, max_h=105, start_size=52, min_size=28, angle=-2.5, max_lines=1, min_width=260)
            if is_question:
                _draw_3d_badge_symbol(canvas, 830, badge_y + 35, "?", size=175)
            elif y < 1265:
                _draw_curved_arrow(canvas, (615, y - 6), (515, badge_y + 42), color=th["tag_bg"])

        # ---------------- LAYOUT 1: parchment_split (92448.png) ----------------
        elif layout == "parchment_split":
            if p1:
                left_im = ImageOps.fit(Image.open(p1).convert("RGB"), (520, 680), Image.Resampling.LANCZOS).convert("RGBA")
                canvas.alpha_composite(left_im, (0, 0))
            if p2:
                _blend_bottom_photo(canvas, p2, 1060, 0.36)
            canvas.alpha_composite(_glow_sprite(950, th["glow"], 55), (60, 520))

            # Top-right parchment scroll card
            scroll_txt = top or big or PAGE_NAME
            _draw_parchment_card(canvas, 775, 165, scroll_txt, max_w=510, max_h=390)

            # Center full-width crimson paint-brush banner
            y = 605
            hero_banner_txt = " ".join(p for p in (big, highlight) if p) or top
            bh = _paint_brush_banner(canvas, cx, y, hero_banner_txt, (218, 18, 34), (255, 255, 255),
                                     accent_color=(255, 232, 0), max_w=980, max_h=280,
                                     start_size=94, min_size=34, angle=-1.2, stroke=3, max_lines=2, min_width=880)
            y += bh + 28

            # Staggered middle-right yellow brush banner + left curved arrow
            if teaser:
                _paint_brush_banner(canvas, 690, y + 10, teaser, (255, 218, 0), (20, 12, 12),
                                    accent_color=(200, 15, 25), max_w=640, max_h=220,
                                    start_size=62, min_size=28, angle=-2.5, max_lines=2, min_width=460)
                _draw_curved_arrow(canvas, (455, y - 10), (330, y + 95), color=(225, 20, 35))
                y += 235

            # Bottom-left red brush banner + bottom-right 3D '?' / '!' badge
            badge_y = min(max(y + 10, 1235), 1335)
            _paint_brush_banner(canvas, 310, badge_y, PAGE_NAME, (220, 20, 35), (255, 255, 255),
                                max_w=470, max_h=120, start_size=56, min_size=28, angle=-2.0,
                                max_lines=1, min_width=300, speed_underline=True)
            _draw_3d_badge_symbol(canvas, 820, badge_y + 30, "?" if is_question else "!", size=185)

        # ---------------- LAYOUT 2: sunburst_stamp (92370.png) ----------------
        elif layout == "sunburst_stamp":
            _draw_sunburst_top(canvas, h_rays=860, c1=(185, 16, 28), c2=(240, 138, 16))
            if p1:
                _blend_bottom_photo(canvas, p1, 690, 0.22)

            # Giant 3D top headline
            y = 165
            if top:
                d = ImageDraw.Draw(canvas)
                f, lines, line_h = _fit_box_text(d, top, 960, 230, 145, min_size=54, max_lines=2)
                for ln in lines:
                    lw = d.textlength(ln, font=f)
                    bb = f.getbbox(ln)
                    tx, ty = cx - lw / 2, y - bb[1]
                    for depth in range(10, 0, -2):
                        d.text((tx + depth, ty + depth), ln, font=f, fill=(15, 8, 8, 230))
                    d.text((tx, ty), ln, font=f, fill=(255, 232, 0), stroke_width=12, stroke_fill=(12, 10, 14))
                    y += line_h
                y += 16

            # Wide yellow brush banner with multi-line hero + highlight
            main_brush = " ".join(p for p in (big, highlight) if p) or top
            if main_brush:
                bh = _paint_brush_banner(canvas, cx, y, main_brush, (255, 224, 0), (18, 20, 28),
                                         accent_color=(215, 16, 32), max_w=960, max_h=340,
                                         start_size=88, min_size=32, angle=-1.8, max_lines=3, min_width=820)
                # Red rubber ink stamp overlapping right edge of yellow brush
                _draw_rubber_stamp(canvas, 845, y + bh + 28, label=tag, angle=-14)
                y += bh + 35

            # Bottom-right hanging red signboard plaque + downward arrow
            plaque_y = min(max(y + 180, 1210), 1310)
            _draw_curved_arrow(canvas, (450, plaque_y - 30), (635, plaque_y + 65), color=(225, 20, 35))
            _draw_hanging_plaque(canvas, 835, plaque_y, teaser or PAGE_NAME, bg_color=(215, 22, 36))

        # ---------------- LAYOUT 3: editorial_staggered (92306.png) ----------------
        elif layout == "editorial_staggered":
            if p1:
                _blend_top_photo(canvas, p1, 680)
            if p2:
                _blend_bottom_photo(canvas, p2, 860, 0.28)

            # Top-left tilted document stamp card + curved red arrow
            _draw_rubber_stamp(canvas, 270, 270, label=tag, angle=-9)
            _draw_curved_arrow(canvas, (475, 240), (610, 415), color=(225, 20, 35))

            # Upper-center huge yellow brush block
            y = 430
            yellow_txt = " ".join(p for p in (top, big) if p)
            if yellow_txt:
                bh = _paint_brush_banner(canvas, cx, y, yellow_txt, (255, 224, 0), (14, 16, 22),
                                         accent_color=(205, 16, 28), max_w=960, max_h=340,
                                         start_size=86, min_size=32, angle=-1.2, max_lines=3, min_width=860)
                y += bh + 18

            # Middle-right tilted red brush banner
            if highlight:
                bh = _paint_brush_banner(canvas, 695, y, highlight, (215, 18, 32), (255, 255, 255),
                                         max_w=640, max_h=220, start_size=72, min_size=30, angle=-2.2,
                                         max_lines=2, min_width=460, speed_underline=True)
                y += bh + 28

            # Bottom full-width dark navy/black paint-brush banner
            bot_y = min(max(y + 30, 1130), 1240)
            bot_txt = " ".join(p for p in (teaser, PAGE_NAME) if p)
            _paint_brush_banner(canvas, cx, bot_y, bot_txt, (12, 22, 52), (255, 255, 255),
                                accent_color=(255, 226, 0), max_w=960, max_h=240,
                                start_size=62, min_size=28, angle=-1.0, max_lines=2, min_width=860,
                                speed_underline=True)

        # ---------------- LAYOUT 4: diagonal_triple_brush (92283.png) ----------------
        elif layout == "diagonal_triple_brush":
            # Split top dual-photo (left p1, right p2)
            if p1:
                im_l = ImageOps.fit(Image.open(p1).convert("RGB"), (540, 760), Image.Resampling.LANCZOS).convert("RGBA")
                canvas.alpha_composite(im_l, (0, 0))
            if p2:
                im_r = ImageOps.fit(Image.open(p2).convert("RGB"), (540, 760), Image.Resampling.LANCZOS).convert("RGBA")
                canvas.alpha_composite(im_r, (540, 0))
            if p1 or p2:
                # Soft fade at y=600..760
                fade_bar = Image.new("RGBA", (W, 180), (0, 0, 0, 0))
                fd = ImageDraw.Draw(fade_bar)
                for yy in range(180):
                    fd.line([(0, yy), (W, yy)], fill=th["bg1"] + (int(255 * (yy / 180.0)),))
                canvas.alpha_composite(fade_bar, (0, 580))
                _draw_3d_badge_symbol(canvas, cx, 420, "?" if is_question else "!", size=210)
            if p1:
                _blend_bottom_photo(canvas, p1, 1180, 0.35)

            # Three stacked diagonal paint-brush banners
            y = 665
            if top:
                bh = _paint_brush_banner(canvas, cx, y, top, (222, 18, 32), (255, 232, 0),
                                         max_w=960, max_h=190, start_size=92, min_size=34, angle=-3.2,
                                         stroke=3, max_lines=2, min_width=820)
                y += bh + 8
            if big:
                bh = _paint_brush_banner(canvas, cx, y, big, (255, 224, 0), (14, 16, 22),
                                         max_w=960, max_h=200, start_size=96, min_size=36, angle=-3.0,
                                         max_lines=2, min_width=840)
                y += bh + 8
            third_txt = " ".join(p for p in (highlight, teaser) if p)
            if third_txt:
                bh = _paint_brush_banner(canvas, cx, y, third_txt, (16, 18, 26), (255, 255, 255),
                                         accent_color=(255, 226, 0), max_w=960, max_h=220,
                                         start_size=74, min_size=28, angle=-2.8, max_lines=2,
                                         min_width=840, speed_underline=True)
                y += bh + 18

            bot_sym_y = min(max(y + 70, 1280), 1350)
            _draw_3d_badge_symbol(canvas, cx, bot_sym_y, "?" if is_question else "!", size=165,
                                  fill=(255, 224, 0), outline=(218, 18, 32))

        # ---------------- LAYOUT 5: royal_framed_hero (95085.jpg polished) ----------------
        else:
            if p2:
                _blend_bottom_photo(canvas, p2, 1120, 0.38)
            canvas.alpha_composite(_glow_sprite(980, th["glow"], 55), ((W - 980) // 2, 420))
            d = ImageDraw.Draw(canvas)
            tag_f = _cover_font(tag, 44)
            tw = int(d.textlength(tag, font=tag_f)) + 76
            d.rounded_rectangle([64, 155, 64 + tw, 233], 39, fill=th["tag_bg"] + (255,))
            bb = tag_f.getbbox(tag)
            d.text((64 + (tw - d.textlength(tag, font=tag_f)) / 2, 155 + (78 - (bb[3] - bb[1])) / 2 - bb[1]),
                   tag, font=tag_f, fill=th["tag_fg"])

            y = 250
            if p1:
                pcard = _photo_card(p1, (820, 340), radius=32, angle=-1)
                canvas.alpha_composite(pcard, (int(cx - pcard.width / 2), y - 16))
                y += 355
            else:
                y += 120

            if top:
                bh = _paint_brush_banner(canvas, cx, y, top, th["top_bg"], th["top_fg"],
                                         max_w=900, max_h=150, start_size=78, min_size=30, angle=-1.5, max_lines=2)
                y += bh + 18
            if big:
                d = ImageDraw.Draw(canvas)
                f, lines, line_h = _fit_box_text(d, big, 940, 270, 180, min_size=62, max_lines=2)
                for ln in lines:
                    lw = d.textlength(ln, font=f)
                    bb = f.getbbox(ln)
                    d.text((cx - lw / 2, y - bb[1]), ln, font=f, fill=th["big_fg"],
                           stroke_width=12, stroke_fill=th["big_stroke"])
                    y += line_h
                y += 18
            sub_text = " ".join(p for p in (highlight, teaser) if p)
            if sub_text:
                bh = _paint_brush_banner(canvas, cx, y, sub_text, th["hi_bg"], th["hi_fg"],
                                         accent_color=th["hi_accent"], max_w=920, max_h=240,
                                         start_size=70, min_size=28, angle=1.0, max_lines=2, min_width=720)
                y += bh + 18
            badge_y = min(max(y + 16, 1275), 1350)
            _paint_brush_banner(canvas, 270, badge_y, PAGE_NAME, th["badge_bg"], th["badge_fg"],
                                max_w=430, max_h=105, start_size=50, min_size=26, angle=-2.0, max_lines=1, min_width=250)

        canvas.convert("RGB").save(out, quality=94)
        print(f"   🎨 പോസ്റ്റർ ലേഔട്ട്: {layout} | തീം: {th['name']}")
        return out
    except Exception as e:
        print(f"   ⚠️ പോസ്റ്റർ ഉണ്ടാക്കാൻ കഴിഞ്ഞില്ല: {e}")
        return None


def generate_poster_art(art_prompt, out="poster_art.jpg"):
    """AI artwork for the poster background (no text in it: the Malayalam text is drawn by us, so it is always correct)."""
    if not art_prompt:
        return None
    prompt = (f"{art_prompt}. Cinematic, dramatic lighting, vertical 9:16 poster background, no text, no letters, "
              "no logos, no real people or faces, no blood or gore.")
    for name, fn in (("Gemini", try_gemini_image), ("Pollinations", try_pollinations), ("HuggingFace", try_huggingface)):
        if name == "Gemini" and not USE_GEMINI_IMAGE:
            continue
        try:
            if fn(prompt, out):
                print(f"   🎨 AI പോസ്റ്റർ ആർട്ട്: {name}")
                return out
        except Exception as e:
            print(f"   ⚠️ {name}: {e}")
    print("   ⚠️ AI ആർട്ട് കിട്ടിയില്ല, കളർ ബാക്ക്ഗ്രൗണ്ട് ഉപയോഗിക്കുന്നു")
    return None


def decode_mono(path, fps=8000):
    """Decodes any audio file to a mono float array with ffmpeg (independent of moviepy's reader)."""
    exe = "ffmpeg"
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    raw = subprocess.run([exe, "-v", "error", "-i", path, "-f", "s16le", "-ac", "1", "-ar", str(fps), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def detect_scene_cuts(voice_files, scenes, total):
    """Your recording: the longest pauses are taken as the scene boundaries.
    Returns n-1 cut times (seconds) or None if the pauses do not look right (then text length is used)."""
    n = len(scenes)
    if n < 2:
        return []
    try:
        fps, win_s = 8000, 0.05
        mono = np.concatenate([decode_mono(f, fps) for f in voice_files])[:int(total * fps)]
        win = int(fps * win_s)
        k = len(mono) // win
        rms = np.sqrt((mono[:k * win].reshape(k, win) ** 2).mean(axis=1))
        thr = max(float(np.percentile(rms, 95)) * 0.08, 1e-4)
        silent = rms < thr
        gaps, i = [], 0
        while i < k:
            if silent[i]:
                j = i
                while j < k and silent[j]:
                    j += 1
                start_t, end_t = i * win_s, j * win_s
                if start_t > 0.5 and end_t < k * win_s - 0.5 and (end_t - start_t) >= 0.25:
                    gaps.append((end_t - start_t, (start_t + end_t) / 2))
                i = j
            else:
                i += 1
        if len(gaps) < n - 1:
            return None
        cuts = sorted(c for _, c in sorted(gaps, reverse=True)[:n - 1])
        # sanity check against the text length of every scene
        weights = [max(1, len(s["narration"])) for s in scenes]
        ws = float(sum(weights))
        bounds = [0.0] + cuts + [total]
        for idx in range(n):
            seg, expected = bounds[idx + 1] - bounds[idx], total * weights[idx] / ws
            if seg < 1.0 or not (0.35 <= seg / expected <= 2.8):
                return None
        return cuts
    except Exception as e:
        print(f"   ⚠️ pause detection failed: {e}")
        return None


def plan_custom_voice(voice_files, scenes):
    """Your own recording(s) instead of the computer voice. Returns (scenes kept, durations, audio)."""
    clips = [AudioFileClip(f) for f in voice_files]
    n = len(scenes)
    if len(clips) == n:                       # one recording per scene -> exact timing
        keep, durs, used, total = [], [], [], 0.0
        for scene, a in zip(scenes, clips):
            d = a.duration + 0.15
            if total + d > MAX_REEL_SECONDS and keep:
                print("   ⚠️ ദൈർഘ്യ പരിധി: ബാക്കി സീനുകൾ ഒഴിവാക്കി")
                break
            keep.append(scene)
            durs.append(d)
            used.append(a)
            total += d
        starts, t = [], 0.0
        for d in durs:
            starts.append(t)
            t += d
        voice = CompositeAudioClip([a.set_start(s) for a, s in zip(used, starts)]).set_duration(t)
        print(f"   🎙️ ഓരോ സീനിനും ഓരോ റെക്കോർഡിങ് ({len(used)})")
        return keep, durs, voice

    track = clips[0] if len(clips) == 1 else concatenate_audioclips(clips)
    total = min(track.duration, MAX_REEL_SECONDS)
    if track.duration > total:
        print("   ⚠️ റെക്കോർഡിങ് 88 സെക്കൻഡിൽ കൂടുതലാണ്, ബാക്കി മുറിച്ചു")
        track = track.subclip(0, total)
    cuts = detect_scene_cuts(voice_files, scenes, total)
    if cuts is not None:
        bounds = [0.0] + cuts + [total]
        durs = [bounds[i + 1] - bounds[i] for i in range(n)]
        print("   🎙️ നിങ്ങളുടെ ഇടവേളകൾ വെച്ച് സീനുകൾ വിഭജിച്ചു")
    else:
        weights = [max(1, len(s["narration"])) for s in scenes]
        ws = float(sum(weights))
        durs = [total * w / ws for w in weights]
        print("   🎙️ ഇടവേളകൾ വ്യക്തമല്ല, അക്ഷരങ്ങളുടെ എണ്ണം അനുസരിച്ച് സീനുകൾ വിഭജിച്ചു")
    return list(scenes), durs, track.set_duration(total)


def points_overlay_clips(scene, duration):
    """Animated key-point cards for picture scenes: each point pops in one after another over the picture."""
    points = [as_text(p).strip() for p in (scene.get("points") or []) if as_text(p).strip()][:3] \
        or [as_text(p).strip() for p in fallback_points(scene) if as_text(p).strip()]
    if not points:
        return []
    pal = PALETTES[0]
    clips, y = [], int(H * 0.30)
    for k, text in enumerate(points):
        f, size, lines = _wrap_lines(text, 960 - 150)
        line_h = int(size * 1.4)
        h = line_h * len(lines) + 56
        card = Image.new("RGBA", (960, h), (0, 0, 0, 0))
        cd = ImageDraw.Draw(card)
        cd.rounded_rectangle([0, 0, 959, h - 1], 30, fill=(8, 10, 24, 210))
        cd.rounded_rectangle([0, 0, 26, h - 1], 12, fill=pal["acc"][k % len(pal["acc"])] + (255,))
        for j, line in enumerate(lines):
            cd.text((70, 28 + j * line_h), line, font=f, fill=(255, 255, 255, 255))
        start = 0.4 + k * 1.0
        if start < duration - 0.5:
            clips.append(ImageClip(np.array(card)).set_start(start).set_position((60, y))
                         .set_duration(duration - start))
        y += h + 34
    return clips


async def build_reel(scenes, output="final_reel.mp4", scene_media=None, voice_files=None, cover=None, style=None,
                     image_mode=None, text_free=False, cover_style_idx=None, manual_cover_path=None):
    if voice_files:
        print("\n[3] നിങ്ങളുടെ ശബ്ദം ഉപയോഗിക്കുന്നു...")
        keep, durations, voice = plan_custom_voice(voice_files, scenes)
    else:
        print("\n[3] ശബ്ദം തയ്യാറാക്കുന്നു...")
        audio_files = await make_all_audio(scenes)
        if not audio_files:
            return None
        # Keep scenes only while total stays under the reel limit
        audio_clips, keep, total = [], [], 0.0
        for scene, af in zip(scenes, audio_files):
            a = AudioFileClip(af)
            d = a.duration + 0.15
            if total + d > MAX_REEL_SECONDS and keep:
                print("   ⚠️ ദൈർഘ്യ പരിധി: ബാക്കി സീനുകൾ ഒഴിവാക്കി")
                break
            audio_clips.append(a)
            keep.append(scene)
            total += d
        durations = [a.duration + 0.15 for a in audio_clips]
        # Place each voice clip at the exact start time of its scene
        starts, t = [], 0.0
        for d in durations:
            starts.append(t)
            t += d
        voice = CompositeAudioClip([a.set_start(st) for a, st in zip(audio_clips, starts)]).set_duration(t)

    slides = (style or REEL_STYLE) == "slides"
    cover_path, cd = None, 0.0
    LAST_COVER["path"] = None
    if manual_cover_path and os.path.exists(manual_cover_path):
        cover_path = manual_cover_path
        cd = min(float(os.environ.get("COVER_SECONDS") or 0.5), durations[0] * 0.6)
        print(f"   🖼️ നിങ്ങൾ അയച്ച കവർ തംബ്‌നെയിൽ ഉപയോഗിക്കുന്നു ({cd:.1f}s)")
    elif slides and cover and os.environ.get("USE_COVER", "1") != "0":
        art = generate_poster_art(as_text(cover.get("art_prompt"))) if os.environ.get("AI_POSTER", "1") != "0" else None
        own_imgs = [p for ps in (scene_media or []) for (p, k) in (ps or []) if k == "image"]
        fetched = fetch_cover_photos(scenes, count=2) if len(own_imgs) < 2 else []
        all_cov = list(dict.fromkeys(own_imgs + fetched))
        rel_photo = all_cov[0] if all_cov else None
        extra_cov = all_cov[1:] if len(all_cov) > 1 else []
        cover_path = make_poster(cover, art, photo_path=rel_photo, style_idx=cover_style_idx,
                                 extra_photos=extra_cov, layout_name=LAST_COVER.get("next_layout"))
        if cover_path:
            cd = min(float(os.environ.get("COVER_SECONDS") or 0.5), durations[0] * 0.6)
    t_starts = [sum(durations[:j]) for j in range(len(durations))]
    total_dur = sum(durations)
    user_pool = [m for ps in (scene_media or []) for m in (ps or [])]

    print("\n[4] ഓരോ സീനിനും ദൃശ്യം തയ്യാറാക്കുന്നു...")
    video_parts = []
    for i, scene in enumerate(keep):
        print(f"\nസീൻ {i+1}: {scene['narration'][:50]}...")
        duration = durations[i]
        if slides:                         # animated text slide
            own = scene_media[i] if (scene_media and i < len(scene_media) and scene_media[i]) else []
            bg_path = next((p for p, k in own if k == "image"), None)
            if not bg_path and image_mode and i < len(keep) - 1:   # scrape + AI-verify story scenes, skip final CTA slide
                bg_path, kind_ = get_scene_visual(i, scene, image_mode, images_only=True)
                if kind_ != "image":
                    bg_path = None
            video_parts.append(build_slide_clip(scene, i, duration, t_starts[i], total_dur,
                                                lead=cd if i == 0 else 0.0, bg_path=bg_path))
            continue
        chosen = scene_media[i] if (scene_media and i < len(scene_media)) else None
        if not chosen and user_pool:
            chosen = [user_pool[i % len(user_pool)]]
        if chosen:
            sub = duration / len(chosen)
            parts = []
            for p, kind in chosen:
                try:
                    parts.append(build_scene_clip(p, kind, sub))
                except Exception as e:
                    print(f"   ⚠️ ക്ലിപ്പ് പിശക്: {e} -> ഗ്രേഡിയന്റ്")
                    make_gradient("fallback.jpg")
                    parts.append(build_scene_clip("fallback.jpg", "image", sub))
            clip = parts[0] if len(parts) == 1 else concatenate_videoclips(parts, method="compose")
            clip = clip.set_duration(duration)
        else:
            path, kind = get_scene_visual(i, scene)
            try:
                clip = build_scene_clip(path, kind, duration)
            except Exception as e:
                print(f"   ⚠️ ക്ലിപ്പ് പിശക്: {e} -> ഗ്രേഡിയന്റ്")
                make_gradient("fallback.jpg")
                clip = build_scene_clip("fallback.jpg", "image", duration)
        overlay = [] if text_free else points_overlay_clips(scene, duration)
        if overlay:
            clip = CompositeVideoClip([clip] + overlay, size=(W, H)).set_duration(duration)
        clip = add_subtitles(clip, scene["narration"], duration)
        video_parts.append(clip)
        time.sleep(1)

    print("\n[5] വീഡിയോ എഡിറ്റ് ചെയ്യുന്നു...")
    LAST_COVER["path"] = None
    used_images = [p for ps in (scene_media or []) for (p, k) in (ps or []) if k == "image"]
    used_images += [f"scene_{i}.jpg" for i in range(len(video_parts)) if os.path.exists(f"scene_{i}.jpg")]
    used_images += [f for f in sorted(os.listdir(".")) if re.match(r"(kw|pick)_.*\.jpg$", f)]
    used_images = list(dict.fromkeys(p for p in used_images if os.path.exists(p)))
    if manual_cover_path and cover_path:
        first = video_parts[0]
        video_parts[0] = concatenate_videoclips([ImageClip(cover_path).set_duration(cd), first.subclip(cd)],
                                                method="compose").set_duration(durations[0])
        LAST_COVER["path"] = cover_path
        print(f"   🖼️ നിങ്ങളുടെ തംബ്‌നെയിൽ ആദ്യ {cd:.1f} സെക്കൻഡിൽ ചേർത്തു")
    elif slides:
        if cover_path:
            first = video_parts[0]
            video_parts[0] = concatenate_videoclips([ImageClip(cover_path).set_duration(cd), first.subclip(cd)],
                                                    method="compose").set_duration(durations[0])
            LAST_COVER["path"] = cover_path
            print(f"   🖼️ പോസ്റ്റർ ആദ്യ {cd:.1f} സെക്കൻഡിൽ ചേർത്തു")
    elif cover and os.environ.get("USE_COVER", "1") != "0":
        cover_path = make_poster(cover, photo_path=used_images[0] if used_images else None,
                                 style_idx=cover_style_idx, extra_photos=used_images[1:2]) or make_cover(used_images, cover)
        if cover_path:
            cd = min(float(os.environ.get("COVER_SECONDS") or 2.2), durations[0] * 0.6)
            first = video_parts[0]
            cover_clip = ImageClip(cover_path).set_duration(cd)
            video_parts[0] = concatenate_videoclips([cover_clip, first.subclip(cd)], method="compose") \
                .set_duration(durations[0])
            LAST_COVER["path"] = cover_path
            print(f"   🖼️ കവർ ആദ്യ {cd:.1f} സെക്കൻഡിൽ ചേർത്തു")
    if not slides:
        logo_spr = _get_logo_sprite(108)
        if logo_spr is not None:
            logo_arr = np.array(logo_spr)
            video_parts = [
                CompositeVideoClip(
                    [vp, ImageClip(logo_arr).set_duration(vp.duration).set_position((52, 118))],
                    size=(W, H),
                ).set_duration(vp.duration)
                for vp in video_parts
            ]

    final_video = concatenate_videoclips(video_parts, method="compose")

    final_audio = voice
    bgm = download_bgm()
    if bgm:
        try:
            b = AudioFileClip(bgm).volumex(0.08)
            b = b.subclip(0, min(b.duration, voice.duration))
            final_audio = CompositeAudioClip([voice, b])
        except Exception:
            pass

    final_video = final_video.set_audio(final_audio).set_duration(voice.duration)

    # Optional: if outro.mp4 exists in the repo and total length stays <= MAX_REEL_SECONDS, append it cleanly
    outro_file = next((p for p in (OUTRO_PATH, "outro.mp4") if p and os.path.exists(p)), None)
    if outro_file:
        try:
            oc = fill_portrait(VideoFileClip(outro_file))
            if oc.duration > 5.0:
                oc = oc.subclip(0, 5.0)
            if final_video.duration + oc.duration <= MAX_REEL_SECONDS + 2:
                final_video = concatenate_videoclips([final_video, oc], method="compose")
                print(f"   🎬 Outro ക്ലിപ്പ് ചേർത്തു ({oc.duration:.1f}s)")
        except Exception as e:
            print(f"   ⚠️ Outro ചേർക്കാൻ കഴിഞ്ഞില്ല: {e}")
    print(f"ആകെ ദൈർഘ്യം: {voice.duration:.1f}s")
    try:
        final_video.write_videofile(output, fps=24, codec="libx264", audio_codec="aac",
                                    preset="ultrafast", threads=2, logger=None)
    except Exception:
        import traceback
        traceback.print_exc()
        sys.stdout.flush()
        return None
    print("✅ വീഡിയോ തയ്യാർ!")
    return output


# ======================================================================
# Facebook upload (with automatic connection-reset & network retries)
# ======================================================================
def first_comment_text(topic):
    """One low-friction either/or question about this reel, written by Gemini. Returns None if unavailable."""
    data = gemini_json("Write ONE short either/or question in Malayalam about this news topic, so people pick an option in the comments. Two options only, no spam words like 'comment YES', max 20 words. Topic: " + topic + '. Return JSON: {"comment": "..."}')
    text = as_text((data or {}).get("comment")).strip()
    return text or None


def post_first_comment(video_id, text):
    """Posts the first comment on the Reel. Facebook does not let the API pin it: pin it once in the app."""
    if not text:
        return False
    try:
        r = requests.post(f"{FB_API}/{video_id}/comments",
                          data={"message": text, "access_token": FB_PAGE_ACCESS_TOKEN}, timeout=60).json()
        print(f"   first comment: {str(r)[:120]}")
        return bool(r.get("id"))
    except Exception as e:
        print(f"   first comment error: {e}")
        return False


def upload_to_facebook(video_path, caption):
    print("\n[6] ഫേസ്ബുക്കിലേക്ക് അപ്‌ലോഡ് ചെയ്യുന്നു...")
    if not video_path or not os.path.exists(video_path):
        print("❌ വീഡിയോ ഫയൽ കണ്ടെത്തിയില്ല.")
        return False

    reels_url = f"{FB_API}/me/video_reels"
    file_size = str(os.path.getsize(video_path))
    last_err = None

    for attempt in range(1, 5):
        try:
            with requests.Session() as sess:
                res1 = sess.post(
                    reels_url,
                    data={"upload_phase": "start", "access_token": FB_PAGE_ACCESS_TOKEN},
                    timeout=60,
                ).json()
                video_id = res1.get("video_id")
                if not video_id:
                    print(f"❌ Init Failed (ശ്രമം {attempt}/4): {res1}")
                    last_err = str(res1)
                    time.sleep(5 * attempt)
                    continue

                # Re-encode with -movflags +faststart & standard yuv420p/44100Hz so Meta rupload accepts it cleanly
                clean_mp4 = "fb_ready_" + os.path.basename(video_path)
                if not clean_mp4.endswith(".mp4"):
                    clean_mp4 += ".mp4"
                ff_exe = "ffmpeg"
                try:
                    import imageio_ffmpeg
                    ff_exe = imageio_ffmpeg.get_ffmpeg_exe()
                except Exception:
                    pass
                try:
                    subprocess.run(
                        [ff_exe, "-y", "-i", video_path,
                         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-profile:v", "high",
                         "-movflags", "+faststart", "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "128k",
                         clean_mp4],
                        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180
                    )
                    if os.path.exists(clean_mp4) and os.path.getsize(clean_mp4) > 10000:
                        video_path = clean_mp4
                        file_size = str(os.path.getsize(video_path))
                except Exception as fe:
                    print(f"   ⚠️ faststart normalize skipped: {fe}")

                upload_url = f"https://rupload.facebook.com/video-upload/v18.0/{video_id}"
                headers = {
                    "Authorization": f"OAuth {FB_PAGE_ACCESS_TOKEN}",
                    "offset": "0",
                    "file_size": file_size,
                    "Content-Type": "application/octet-stream",
                    "Connection": "close",
                }
                with open(video_path, "rb") as f:
                    res2 = sess.post(upload_url, headers=headers, data=f, timeout=300)

                # Fallback: if binary /video-upload returns 400 ProcessingFailedError, try multipart/form-data on /video_reels
                if res2.status_code != 200 and "ProcessingFailedError" in (res2.text or ""):
                    print("   ↪ binary rupload returned 400; trying direct multipart reels upload...")
                    try:
                        with open(video_path, "rb") as vf:
                            mp_res = sess.post(
                                reels_url,
                                data={
                                    "upload_phase": "upload",
                                    "video_id": video_id,
                                    "description": caption,
                                    "access_token": FB_PAGE_ACCESS_TOKEN,
                                },
                                files={"video_file": (os.path.basename(video_path), vf, "video/mp4")},
                                timeout=300,
                            )
                        if mp_res.status_code == 200 and mp_res.json().get("success"):
                            print("🎉 റീൽസ് വിജയകരമായി പോസ്റ്റ് ചെയ്തു! (multipart)")
                            if LAST_COVER["path"] and os.path.exists(LAST_COVER["path"]):
                                try:
                                    with open(LAST_COVER["path"], "rb") as thumb_f:
                                        th_r = sess.post(
                                            f"{FB_API}/{video_id}/thumbnails",
                                            data={"is_preferred": "true", "access_token": FB_PAGE_ACCESS_TOKEN},
                                            files={"source": thumb_f},
                                            timeout=90,
                                        )
                                    print(f"   thumbnail: {th_r.status_code} {th_r.text[:120]}")
                                except Exception as te:
                                    print(f"   thumbnail: {te}")
                            return video_id
                    except Exception as mpe:
                        print(f"   ⚠️ multipart fallback failed: {mpe}")
                if res2.status_code != 200:
                    print(f"❌ Upload Failed (ശ്രമം {attempt}/4): {res2.status_code} {res2.text[:200]}")
                    last_err = f"HTTP {res2.status_code}"
                    time.sleep(5 * attempt)
                    continue

                ai_disclosure_enabled = (os.environ.get("FB_AI_LABEL", "1").strip().lower() not in ("0", "false", "no", "off"))
                payload = {
                    "upload_phase": "finish",
                    "video_id": video_id,
                    "video_state": "PUBLISHED",
                    "description": caption,
                    "access_token": FB_PAGE_ACCESS_TOKEN,
                }
                if ai_disclosure_enabled:
                    # Meta Graph API AI-generated content disclosure / label parameter
                    payload["ai_generated_content"] = "true"
                    payload["is_ai_generated"] = "true"
                res3 = sess.post(reels_url, data=payload, timeout=60).json()
                if res3.get("success"):
                    print("🎉 റീൽസ് വിജയകരമായി പോസ്റ്റ് ചെയ്തു!")
                    if ai_disclosure_enabled:
                        try:
                            ai_upd = sess.post(
                                f"{FB_API}/{video_id}",
                                data={
                                    "ai_generated_content": "true",
                                    "is_ai_generated": "true",
                                    "access_token": FB_PAGE_ACCESS_TOKEN,
                                },
                                timeout=45,
                            ).json()
                            print(f"   ai_label: {str(ai_upd)[:120]}")
                        except Exception as aie:
                            print(f"   ai_label: {aie}")
                    if LAST_COVER["path"] and os.path.exists(LAST_COVER["path"]):
                        try:
                            with open(LAST_COVER["path"], "rb") as thumb_f:
                                r = sess.post(
                                    f"{FB_API}/{video_id}/thumbnails",
                                    data={"is_preferred": "true", "access_token": FB_PAGE_ACCESS_TOKEN},
                                    files={"source": thumb_f},
                                    timeout=90,
                                )
                            print(f"   thumbnail: {r.status_code} {r.text[:120]}")
                        except Exception as e:
                            print(f"   thumbnail: {e}")
                    return video_id

                print(f"❌ Publish Failed (ശ്രമം {attempt}/4): {res3}")
                last_err = str(res3)
        except Exception as e:
            last_err = str(e)
            print(f"⚠️ ഫേസ്ബുക്ക് അപ്‌ലോഡ് കണക്ഷൻ പിശക് (ശ്രമം {attempt}/4): {last_err[:160]}")

        if attempt < 4:
            wait_s = 5 * attempt
            print(f"   ⏳ {wait_s} സെക്കൻഡ് കഴിഞ്ഞ് വീണ്ടും അപ്‌ലോഡ് ശ്രമിക്കുന്നു...")
            time.sleep(wait_s)

    print(f"❌ 4 ശ്രമങ്ങൾക്ക് ശേഷവും ഫേസ്ബുക്ക് അപ്‌ലോഡ് പരാജയപ്പെട്ടു: {last_err}")
    return False


# ======================================================================
# Keyword mode: you send search keywords, the bot finds the pictures
# ======================================================================
def gemini_json(prompt):
    """Small helper: ask Gemini (no search) across keys/models and return the parsed JSON object, or None."""
    for tag, api_key in GEMINI_KEYS:
        for model in _ordered_text_models(api_key)[:2]:
            if (tag, model) in _EXHAUSTED_TEXT:
                continue
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            try:
                data = requests.post(url, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=45).json()
                if "candidates" not in data:
                    err = data.get("error", {}) if isinstance(data, dict) else {}
                    if err.get("code") == 429 or err.get("status") == "RESOURCE_EXHAUSTED":
                        _EXHAUSTED_TEXT.add((tag, model))
                    continue
                text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
                a, b = text.find("{"), text.rfind("}")
                if a >= 0 and b > a:
                    return json.loads(text[a:b + 1], strict=False)
            except Exception:
                continue
    return None


def to_english_queries(queries):
    """Malayalam (or any non-English) keywords -> short English photo-search phrases."""
    uniq = list(dict.fromkeys(queries))
    if all(q.isascii() for q in uniq):
        return {q: q for q in uniq}
    data = gemini_json("Translate each photo-search phrase into a short English phrase suitable for searching "
                       "photos (keep people's and places' usual English spelling). Return ONLY a JSON object "
                       "mapping every original phrase to its English version.\n"
                       + json.dumps(uniq, ensure_ascii=False))
    out = {}
    for q in uniq:
        v = (data or {}).get(q)
        out[q] = v.strip() if isinstance(v, str) and v.strip() else q
    return out


def parse_keyword_messages(texts):
    """Your keyword messages -> list of (scene number or None, [queries]).  One line = one scene."""
    rows = []
    for t in texts:
        for line in t.splitlines():
            line = line.strip()
            if not line:
                continue
            m = re.match(r'^(\d{1,2})\s*[\.\):\-–]?\s+(.+)$', line)
            num, body = (int(m.group(1)), m.group(2)) if m else (None, line)
            queries = [q.strip() for q in re.split(r'[,;|]', body) if q.strip()]
            if queries:
                rows.append((num, queries))
    return rows


def cand_pexels(q):
    if not PEXELS_API_KEY:
        return []
    res = requests.get("https://api.pexels.com/v1/search", headers={"Authorization": PEXELS_API_KEY},
                       params={"query": q, "orientation": "portrait", "per_page": 10}, timeout=15).json()
    return [p["src"]["large2x"] for p in res.get("photos", [])]


def cand_pixabay(q):
    if not PIXABAY_API_KEY:
        return []
    res = requests.get("https://pixabay.com/api/", timeout=15,
                       params={"key": PIXABAY_API_KEY, "q": q[:100], "image_type": "photo",
                               "orientation": "vertical", "per_page": 12, "safesearch": "true"}).json()
    return [h.get("largeImageURL") or h.get("webformatURL") for h in res.get("hits", [])
            if h.get("largeImageURL") or h.get("webformatURL")]


def cand_wikipedia(q):
    return wiki_entity_urls(q)


def cand_commons(q):
    res = requests.get("https://commons.wikimedia.org/w/api.php", headers=COMMONS_UA, timeout=15,
                       params={"action": "query", "format": "json", "generator": "search",
                               "gsrsearch": f"{q} filetype:bitmap", "gsrnamespace": 6, "gsrlimit": 15,
                               "prop": "imageinfo", "iiprop": "url|mime|size", "iiurlwidth": 1200}).json()
    urls = []
    for p in res.get("query", {}).get("pages", {}).values():
        if any(w in p.get("title", "").lower() for w in CHART_WORDS):
            continue
        ii = (p.get("imageinfo") or [{}])[0]
        w, h = ii.get("width", 0), ii.get("height", 0)
        if ii.get("mime") in ("image/jpeg", "image/png") and (ii.get("thumburl") or ii.get("url")) \
                and max(w, h) >= MIN_LONG and min(w, h) >= MIN_SHORT:
            urls.append(ii.get("thumburl") or ii["url"])
    random.shuffle(urls)
    return urls


def cand_openverse(q):
    res = requests.get("https://api.openverse.org/v1/images/", headers=COMMONS_UA, timeout=15,
                       params={"q": q, "page_size": 12, "license_type": "commercial", "mature": "false"}).json()
    urls = []
    for r in res.get("results", []):
        u = r.get("url") or r.get("thumbnail")
        w, h = r.get("width") or 0, r.get("height") or 0
        if not u or u.lower().endswith((".svg", ".gif")):
            continue
        if w and h and (max(w, h) < MIN_LONG or min(w, h) < MIN_SHORT):
            continue
        urls.append(u)
    random.shuffle(urls)
    return urls


def cand_flickr(q):
    tags = ",".join(q.replace(",", " ").split()[:2])
    return [f"https://loremflickr.com/{W}/{H}/{urllib.parse.quote(tags)}?lock={random.randint(1, 99999)}"
            for _ in range(3)]


def query_variants(q):
    """'vijay tvk vs stalin dmk politics' -> the full phrase, then each side of 'vs', then shorter versions."""
    out = [q]
    parts = re.split(r'\s+(?:vs\.?|v/s|versus|and|&|with)\s+', q, flags=re.I)
    if len(parts) > 1:
        out += [p.strip() for p in parts if p.strip()]
    w = [t for t in q.split() if t.lower().strip(".") not in ("vs", "v/s", "versus", "and", "&", "with")]
    if len(w) > 3:
        out.append(" ".join(w[:3]))
    if len(w) > 2:
        out.append(" ".join(w[:2]))
    if len(w) > 1:
        out.append(w[0])
    return list(dict.fromkeys(out))


def gemini_vision_json(prompt, images):
    """Fast Flash-only vision check on small thumbnails (15s timeout, max 2 quick attempts)."""
    parts = [{"text": prompt}]
    for i, b in enumerate(images):
        parts.append({"text": f"Image {i}:"})
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(b).decode()}})
    tried = 0
    for tag, api_key in GEMINI_KEYS:
        avail = get_available_models(api_key)
        fast_models = [m for m in ("gemini-3.8-flash", "gemini-2.5-flash")
                       if m in avail and (tag, m) not in _EXHAUSTED_TEXT]
        if not fast_models:
            continue
        model = fast_models[0]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        try:
            data = requests.post(url, json={"contents": [{"parts": parts}],
                                            "generationConfig": {"temperature": 0}}, timeout=15).json()
            if "candidates" not in data:
                err = data.get("error", {}) if isinstance(data, dict) else {}
                if err.get("code") == 429 or err.get("status") == "RESOURCE_EXHAUSTED":
                    _EXHAUSTED_TEXT.add((tag, model))
                tried += 1
                if tried >= 2:
                    break
                continue
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
            a, b = text.find("{"), text.rfind("}")
            if a >= 0 and b > a:
                return json.loads(text[a:b + 1], strict=False)
        except Exception:
            tried += 1
            if tried >= 2:
                break
    return None


def refine_queries(topic, entries):
    """Short keywords like 'icc' or 'Bcci' are ambiguous. Gemini rewrites each one using the story context."""
    if not GEMINI_KEYS or not entries:
        return {}
    lines = [f'Scene {no}: narration: "{narr}" | keywords typed: {json.dumps(qs, ensure_ascii=False)}'
             for no, narr, qs in entries]
    prompt = f"""A news reel about: '{topic}'.
For each scene the editor typed short photo-search keywords. Rewrite EVERY keyword into ONE precise English
photo-search phrase that fits THIS story and removes ambiguity. Keep people's names exactly.

{chr(10).join(lines)}

Return ONLY a JSON object that maps each original keyword (exactly as typed) to its refined phrase."""
    data = gemini_json(prompt)
    out = {}
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, str) and v.strip():
                out[k] = v.strip()
    return out


def cand_flickr_limited(q):
    return cand_flickr(q)[:2]


def gather_candidates(query, per_source=2, total=5):
    """Collects up to 5 candidate URLs quickly and stops early."""
    sources = [("Pexels", cand_pexels), ("Pixabay", cand_pixabay), ("Wikipedia", cand_wikipedia),
               ("Commons", cand_commons), ("Openverse", cand_openverse)]
    seen, cands = set(), []
    for name, fn in sources:
        try:
            urls = fn(query)
        except Exception as e:
            print(f"      ⚠️ {name}: {e}")
            continue
        k = 0
        for u in urls:
            if u in USED_IMG_URLS or u in seen:
                continue
            seen.add(u)
            cands.append({"name": name, "url": u})
            k += 1
            if k >= per_source or len(cands) >= total:
                break
        if len(cands) >= total:
            break
    if len(cands) < 2:
        for u in cand_flickr_limited(query):
            if u not in seen:
                cands.append({"name": "Flickr", "url": u})
    return cands[:total]


def download_candidates(cands):
    """Downloads candidates in parallel with a 10s timeout."""
    def load(c):
        try:
            r = requests.get(c["url"], headers=COMMONS_UA, timeout=10)
            if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image"):
                return None
            im = Image.open(io.BytesIO(r.content))
            c2 = dict(c)
            c2.update(data=r.content, w=im.width, h=im.height)
            return c2
        except Exception:
            return None
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=5) as ex:
        return [c for c in ex.map(load, cands) if c]


def rank_images(cands, query, narration, topic):
    """Gemini checks the candidate thumbnails and returns ONLY the numbers that genuinely fit the story."""
    if not GEMINI_KEYS or not cands:
        return None
    thumbs = []
    for c in cands[:4]:
        im = Image.open(io.BytesIO(c["data"])).convert("RGB")
        im.thumbnail((256, 256))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=60)
        thumbs.append(buf.getvalue())
    prompt = f"""You are choosing a photo for one scene of a short news video.
Story topic: {topic}
What the narrator says in this scene: {narration}
Search phrase: {query}

Look at the numbered images. Return ONLY JSON like {{"good": [3, 0]}} = image numbers that fit, best first.
Reject charts, graphs, watermarks, blurry/tiny images, unrelated places/people, or graphic violence. If nothing fits return {{"good": []}}."""
    data = gemini_vision_json(prompt, thumbs)
    if not isinstance(data, dict):
        return None
    good = []
    for i in data.get("good", []):
        try:
            i = int(i)
        except Exception:
            continue
        if 0 <= i < len(thumbs) and i not in good:
            good.append(i)
    return good


def fetch_query_images(query, n, tag, narration="", topic="", use_ai=True):
    """Finds up to n sharp scraped pictures for a phrase and verifies them with fast Flash AI."""
    topic = topic or CONTEXT["topic"]
    got = []
    variants = query_variants(query)[:2]
    for v_i, v in enumerate(variants):
        if len(got) >= n:
            break
        loaded = download_candidates(gather_candidates(v))
        sharp = [c for c in loaded if max(c["w"], c["h"]) >= MIN_LONG and min(c["w"], c["h"]) >= MIN_SHORT]
        pool = sharp if sharp else [c for c in loaded if max(c["w"], c["h"]) >= 500]
        if not pool:
            print(f"      ↪ '{v}': ചിത്രങ്ങളൊന്നും കിട്ടിയില്ല")
            continue
        if use_ai:
            order = rank_images(pool, v, narration, topic)
            if order is None:
                order = [idx for idx, c in enumerate(pool) if c["name"] in ("Pexels", "Pixabay")]
            else:
                print(f"      🤖 AI പരിശോധന: {len(order)}/{min(len(pool), 4)} ചിത്രം യോജിച്ചു ('{v}')")
        else:
            order = list(range(len(pool)))
        for idx in order:
            if len(got) >= n:
                break
            c = pool[idx]
            path = f"kw_{tag}_{len(got)}.jpg"
            save_fitted(c["data"], path)
            USED_IMG_URLS.add(c["url"])
            got.append((path, "image"))
            print(f"      ✅ {c['name']}: '{v}'")
        if len(got) < n and v_i + 1 < len(variants):
            print(f"      ↪ '{v}' മതിയായ ചിത്രം തന്നില്ല, ചെറിയ കീവേഡ് ശ്രമിക്കുന്നു")
    return got


def scene_numbers_from_caption(cap):
    """Photo caption '3' / 'scene 3' / '3, 4'  ->  [3] / [3] / [3, 4]; anything else -> []."""
    m = re.fullmatch(r'\s*(?:scene|സീൻ)?\s*(\d{1,2}(?:\s*[,&/]\s*\d{1,2})*)\s*', cap or "", re.I)
    return [int(x) for x in re.findall(r"\d+", m.group(1))] if m else []


def plan_slots(items, n):
    """Who gets what: your photos and keyword lines assigned to scenes."""
    slots = [{"media": [], "kw": []} for _ in range(n)]
    loose = []
    for it in items:
        if it["type"] == "media":
            if not it.get("path"):
                continue
            f = (it["path"], it["kind"])
            nums = [x for x in scene_numbers_from_caption(it.get("caption")) if 1 <= x <= n]
            if nums:
                for x in nums:
                    slots[x - 1]["media"].append(f)
            else:
                loose.append(("media", f))
        elif it["type"] == "text":
            for num, qs in parse_keyword_messages([it["text"]]):
                if num and 1 <= num <= n:
                    slots[num - 1]["kw"].extend(qs)
                else:
                    loose.append(("kw", qs))

    targets = [i for i in range(n) if not slots[i]["media"] and not slots[i]["kw"]] or list(range(n))
    if loose:
        L, T = len(loose), len(targets)
        for t, i in enumerate(targets):
            a, b = (t * L) // T, ((t + 1) * L) // T
            for kind, payload in (loose[a:b] or [loose[min(L - 1, a)]]):
                if kind == "media":
                    slots[i]["media"].append(payload)
                else:
                    slots[i]["kw"].extend(payload)
    return slots


def build_scene_media(items, n, scenes=None, topic="", preset=None):
    """Mixes your photos/videos and keyword lines into one list of pictures per scene."""
    slots = plan_slots(items, n)

    def narration(i):
        return as_text(scenes[i].get("narration")) if scenes and i < len(scenes) else ""

    preset = preset or {}
    for i in preset:
        if 0 <= i < n:
            slots[i]["kw"] = []
    all_q = [q for s in slots for q in s["kw"]]
    english = to_english_queries(all_q) if all_q else {}
    entries = [(i + 1, narration(i), list(dict.fromkeys(english.get(q, q) for q in slots[i]["kw"])))
               for i in range(n) if slots[i]["kw"]]
    refined = refine_queries(topic or CONTEXT["topic"], entries)

    result, summary = [], []
    for i, s in enumerate(slots):
        imgs = list(s["media"]) + list(preset.get(i, []))
        qs = list(dict.fromkeys(s["kw"]))
        found_kw, shown = 0, []
        if qs:
            n_each = 2 if (len(qs) == 1 and not imgs) else 1
            print(f"\nസീൻ {i+1} കീവേഡ്: {qs}")
            for k, q in enumerate(qs):
                base = english.get(q, q)
                phrase = refined.get(base, base)
                shown.append(q if phrase == q else f"{q} → {phrase}")
                got = fetch_query_images(phrase, n_each, f"{i}_{k}", narration(i), topic, use_ai=True)
                if not got and phrase != base:
                    got = fetch_query_images(base, n_each, f"{i}_{k}b", narration(i), topic, use_ai=True)
                found_kw += len(got)
                imgs += got
        result.append(imgs)
        parts = []
        if s["media"]:
            parts.append(f"📷 {len(s['media'])} ഫയൽ")
        if preset.get(i):
            parts.append(f"🖼️ നിങ്ങൾ തിരഞ്ഞത് ({len(preset[i])})")
        if qs:
            parts.append(f"🔎 {', '.join(shown)}" + ("" if found_kw else " (ചിത്രം കിട്ടിയില്ല)"))
        if imgs:
            summary.append(f"സീൻ {i+1}: " + " + ".join(parts))
        elif parts:
            summary.append(f"സീൻ {i+1}: " + " + ".join(parts) + " → 🤖 auto")
        else:
            summary.append(f"സീൻ {i+1}: 🤖 auto (ബോട്ടിന്റെ കീവേഡ്)")
    return result, "\n".join(summary)


# ======================================================================
# Telegram control (with automatic ConnectionResetError(104) retries)
# ======================================================================
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID")
STATE_FILE = "pending.json"
WORKER_URL = (os.environ.get("WORKER_URL") or "").rstrip("/")
WORKER_API_KEY = os.environ.get("WORKER_API_KEY") or ""


def _net_post(url, **kwargs):
    """POST with automatic retries on ConnectionResetError(104) / transient network drops."""
    last_exc = None
    for attempt in range(1, 5):
        try:
            with requests.Session() as sess:
                return sess.post(url, **kwargs)
        except Exception as e:
            last_exc = e
            if attempt < 4:
                time.sleep(2 * attempt)
    raise last_exc


def _net_get(url, **kwargs):
    """GET with automatic retries on ConnectionResetError(104) / transient network drops."""
    last_exc = None
    for attempt in range(1, 5):
        try:
            with requests.Session() as sess:
                return sess.get(url, **kwargs)
        except Exception as e:
            last_exc = e
            if attempt < 4:
                time.sleep(2 * attempt)
    raise last_exc


def tg(method, **params):
    try:
        r = _net_post(f"https://api.telegram.org/bot{TG_TOKEN}/{method}", data=params, timeout=60)
        return r.json()
    except Exception as e:
        print(f"⚠️ Telegram {method} network error: {str(e)[:140]}")
        return {"ok": False, "description": str(e)}


def tg_send(text):
    """Sends a message (split if long). Returns True only if Telegram accepted every part."""
    ok = True
    for i in range(0, len(text), 3800):
        res = tg("sendMessage", chat_id=TG_CHAT, text=text[i:i + 3800])
        if not res.get("ok"):
            print(f"❌ Telegram send failed: {res}")
            ok = False
    return ok

def tg_send_topics(items, prefix="🧠 സജഷനുകൾ (ഓരോന്നും ഒറ്റ ടാപ്പിൽ കോപ്പി ചെയ്യാം):"):
    """Sends each suggested topic as its own message with tap-to-copy inline code."""
    tg_send(prefix)
    for i, it in enumerate(items, 1):
        topic = as_text(it.get("topic")).strip().replace("`", "")
        if not topic:
            continue
        msg = f"{i}. `{topic}`\nSelector: `/p{i}`"
        res = tg("sendMessage", chat_id=TG_CHAT, text=msg, parse_mode="Markdown")
        if not res.get("ok"):
            tg_send(f'{i}. "{topic}"  →  /p{i}')



def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


NON_KEYWORD = {"photos", "/photos", "slides", "/slides", "pick", "/pick", "preview", "/preview", "reel", "/reel", "post", "/post", "done", "/done", "auto", "/auto", "ai", "/ai", "notext", "/notext", "fact", "/fact", "cancel", "/cancel",
               "trends", "/trends", "trending", "/trending", "news", "/news", "suggest", "/suggest",
               "yes", "y", "no", "n", "hi", "hii", "hello", "hey", "ok", "okay", "thanks", "thank you"}


def collect_media(state):
    """Everything you sent since state['offset'], in order."""
    if WORKER_URL:
        updates = _net_get(f"{WORKER_URL}/updates", params={"offset": state.get("offset", 0)},
                           headers={"Authorization": f"Bearer {WORKER_API_KEY}"},
                           timeout=30).json().get("result", [])
    else:
        updates = tg("getUpdates", offset=state.get("offset", 0), timeout=0,
                     allowed_updates=json.dumps(["message"])).get("result", [])
    items, max_id, command_ids = [], None, []
    for u in updates:
        max_id = u["update_id"]
        m = u.get("message") or {}
        if str(m.get("chat", {}).get("id")) != str(TG_CHAT):
            continue
        if (m.get("text") or "").strip().lower() in ("reel", "/reel", "post", "/post", "done", "/done",
                                                      "auto", "/auto", "ai", "/ai", "notext", "/notext"):
            command_ids.append(max_id)
        cap = (m.get("caption") or "").strip()
        if m.get("photo"):
            items.append({"type": "media", "file_id": m["photo"][-1]["file_id"], "kind": "image", "caption": cap})
        elif m.get("video"):
            items.append({"type": "media", "file_id": m["video"]["file_id"], "kind": "video", "caption": cap})
        elif m.get("voice") or m.get("audio"):
            items.append({"type": "voice", "file_id": (m.get("voice") or m.get("audio"))["file_id"]})
        elif m.get("document"):
            mt = m["document"].get("mime_type", "")
            if mt.startswith("image/"):
                items.append({"type": "media", "file_id": m["document"]["file_id"], "kind": "image", "caption": cap})
            elif mt.startswith("video/"):
                items.append({"type": "media", "file_id": m["document"]["file_id"], "kind": "video", "caption": cap})
            elif mt.startswith("audio/"):
                items.append({"type": "voice", "file_id": m["document"]["file_id"]})
        else:
            text = (m.get("text") or "").strip()
            low = text.lower()
            if text and PICK_RE.fullmatch(text):
                items.append({"type": "pick", "text": text})
            elif text and not text.startswith("/") and low not in NON_KEYWORD and not low.rstrip(".)").isdigit():
                items.append({"type": "text", "text": text})
    return items, max_id, command_ids


def assign_media(i, n, media):
    """Spread the user's media over the scenes."""
    m = len(media)
    a, b = (i * m) // n, ((i + 1) * m) // n
    chosen = media[a:b]
    if not chosen:
        chosen = [media[min(m - 1, a)]]
    return chosen


PICK_RE = re.compile(r"^\s*\d{1,2}\s*[:=]\s*\d(?:\+\d)*(?:[\s,;]+\d{1,2}\s*[:=]\s*\d(?:\+\d)*)*\s*$")


def parse_picks(texts):
    """'1:2 3:1+2' -> {1: [2], 3: [1, 2]}."""
    picks = {}
    for t in texts:
        for scene, opts in re.findall(r"(\d{1,2})\s*[:=]\s*(\d(?:\+\d)*)", t):
            picks[int(scene)] = [int(x) for x in opts.split("+")]
    return picks


def collect_candidates(queries, narration, topic, want=5):
    """Several AI-checked pictures for a scene (used in 'pick' preview mode)."""
    out, seen = [], set()
    for q in queries:
        if len(out) >= want:
            break
        for v in query_variants(q)[:2]:
            loaded = download_candidates(gather_candidates(v))
            sharp = [c for c in loaded if max(c["w"], c["h"]) >= MIN_LONG and min(c["w"], c["h"]) >= MIN_SHORT]
            pool = sharp if len(sharp) >= 2 else [c for c in loaded if max(c["w"], c["h"]) >= 500]
            if not pool:
                continue
            order = rank_images(pool, v, narration, topic)
            if order is None:
                order = list(range(min(3, len(pool))))
            for idx in order:
                c = pool[idx]
                if c["url"] not in seen and len(out) < want:
                    seen.add(c["url"])
                    out.append(c)
            if out:
                break
    return out


def numbered_thumb(data, number):
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((640, 640))
    d = ImageDraw.Draw(im)
    r = 46
    d.ellipse([10, 10, 10 + 2 * r, 10 + 2 * r], fill=(220, 20, 20), outline="white", width=4)
    try:
        f = ImageFont.load_default(size=58)
    except TypeError:
        f = ImageFont.load_default()
    try:
        d.text((10 + r, 10 + r), str(number), fill="white", font=f, anchor="mm")
    except Exception:
        d.text((10 + r - 8, 10 + r - 12), str(number), fill="white", font=f)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def tg_send_album(images, caption):
    if len(images) == 1:
        return tg_post_files("sendPhoto", {"chat_id": TG_CHAT, "caption": caption[:1000]},
                             {"photo": ("p.jpg", images[0], "image/jpeg")})
    files, media = {}, []
    for k, b in enumerate(images[:10]):
        files[f"p{k}"] = (f"p{k}.jpg", b, "image/jpeg")
        item = {"type": "photo", "media": f"attach://p{k}"}
        if k == 0:
            item["caption"] = caption[:1000]
        media.append(item)
    return tg_post_files("sendMediaGroup", {"chat_id": TG_CHAT, "media": json.dumps(media, ensure_ascii=False)}, files)


def tg_post_files(method, data, files):
    for attempt in range(1, 4):
        try:
            for fobj in files.values():
                if hasattr(fobj[1], "seek"):
                    fobj[1].seek(0)
            with requests.Session() as sess:
                r = sess.post(f"https://api.telegram.org/bot{TG_TOKEN}/{method}", data=data, files=files, timeout=120).json()
            if not r.get("ok"):
                print(f"❌ Telegram {method} failed: {r}")
            return r.get("ok", False)
        except Exception as e:
            print(f"⚠️ Telegram {method} (attempt {attempt}/3): {e}")
            if attempt < 3:
                time.sleep(2 * attempt)
    return False


async def preview():
    """Triggered by 'pick': finds AI-checked candidate pictures for every scene and sends them to you."""
    state = load_state()
    if not state or state.get("status") != "waiting_media":
        print("പ്രിവ്യൂ ചെയ്യാൻ ഒന്നുമില്ല.")
        return
    if current_style(state) == "slides":
        tg_send("ℹ️ ഇത് AI-ബാക്ക്ഗ്രൗണ്ട് (slides) ശൈലിയാണ്, ചിത്രങ്ങൾ തിരയേണ്ടതില്ല. നേരെ  reel  എന്ന് അയക്കൂ. "
                "ഇമേജ് സെർച്ച് വേണമെങ്കിൽ  photos  എന്ന് അയക്കൂ, എന്നിട്ട്  pick .")
        return
    items, max_id, command_ids = collect_media(state)
    state["handled"] = (state.get("handled", []) + command_ids + PREVIEW_IDS.get("ids", []))[-50:]
    scenes, topic = state["scenes"], state.get("topic", "")
    n = len(scenes)
    CONTEXT["topic"] = topic
    for it in items:
        if it["type"] == "media":
            it["path"] = "tg:" + it["file_id"]
    slots = plan_slots(items, n)
    tg_send("🔎 ഓരോ സീനിനും ചിത്രങ്ങൾ തിരഞ്ഞ് പരിശോധിക്കുന്നു, ഏതാനും മിനിറ്റ് എടുക്കും...")

    all_q = [q for s in slots for q in s["kw"]]
    english = to_english_queries(all_q) if all_q else {}
    entries = [(i + 1, as_text(scenes[i].get("narration")), list(dict.fromkeys(english.get(q, q) for q in slots[i]["kw"])))
               for i in range(n) if slots[i]["kw"]]
    refined = refine_queries(topic, entries)

    candidates, empty = {}, []
    for i, s in enumerate(slots):
        if s["media"]:
            continue
        narr = as_text(scenes[i].get("narration"))
        if s["kw"]:
            queries = [refined.get(english.get(q, q), english.get(q, q)) for q in dict.fromkeys(s["kw"])]
        else:
            queries = scene_search_queries(scenes[i])[:2]
        found = collect_candidates(queries, narr, topic)
        print(f"സീൻ {i+1}: {len(found)} ചിത്രം ({queries})")
        if not found:
            empty.append(i + 1)
            continue
        candidates[str(i)] = [{"url": c["url"], "name": c["name"]} for c in found]
        thumbs = [numbered_thumb(c["data"], k + 1) for k, c in enumerate(found)]
        tg_send_album(thumbs, f"സീൻ {i+1}: {narr[:90]}\nഓപ്ഷൻ 1 - {len(found)}")

    state["candidates"] = candidates
    save_state(state)
    lines = ["✅ ഇനി തിരഞ്ഞെടുക്കൂ: സീൻ:ഓപ്ഷൻ എന്ന രീതിയിൽ അയക്കൂ, ഉദാഹരണം:  1:2  3:1  4:3",
             "ഒരു സീനിൽ രണ്ട് ചിത്രം വേണമെങ്കിൽ  3:1+2.  തിരഞ്ഞെടുക്കാത്ത സീനിൽ ഓപ്ഷൻ 1 ഉപയോഗിക്കും.",
             "എല്ലാം ശരിയെങ്കിൽ നേരെ  reel  എന്ന് അയക്കൂ."]
    if empty:
        lines.append("യോജിച്ച ചിത്രം കിട്ടാത്ത സീനുകൾ: " + ", ".join(map(str, empty)) +
                     " — നിങ്ങളുടെ ഫോട്ടോ അയക്കൂ (caption-ൽ സീൻ നമ്പർ).")
    lines.append("കീവേഡ് മാറ്റിയാൽ  pick  വീണ്ടും അയക്കൂ.")
    tg_send("\n".join(lines))


PREVIEW_IDS = {"ids": []}


async def plan():
    """Triggered by check_telegram.py when you send a topic. Writes the script and sends it to you."""
    state = load_state() or {}
    raw_topic = (state.get("topic") or "").strip()
    resolved_t, resolved_ctx = _resolve_suggestion_pick(state, raw_topic)
    if resolved_t:
        topic = resolved_t
        state["topic"] = topic
        if resolved_ctx and not (state.get("context") or "").strip():
            state["context"] = resolved_ctx
    else:
        topic = raw_topic.strip('"').strip("“”")
    try:
        if not topic:
            topic = get_trending_topic()
        tg_send(f"🔎 '{topic}' - ഏറ്റവും പുതിയ വിവരങ്ങൾ തിരഞ്ഞ് സ്ക്രിപ്റ്റ് തയ്യാറാക്കുന്നു...")
        context = (state.get("context") or "").strip()
        scenes, caption, cover, extra = get_gemini_scenes(topic + (f" (പശ്ചാത്തലം: {context})" if context else ""))
    except Exception as e:
        print(f"❌ {e}")
        scenes, caption, cover, extra = [], None, None, {}

    if not scenes:
        state.update(status="failed")
        save_state(state)
        tg_send("❌ സ്ക്രിപ്റ്റ് ഉണ്ടാക്കാൻ കഴിഞ്ഞില്ല. വിഷയം ഒന്ന് മാറ്റി വീണ്ടും അയക്കൂ.")
        sys.exit(1)

    state.update(status="waiting_media", topic=topic, scenes=scenes, caption=caption, cover=cover, style=REEL_STYLE,
                 hook=(extra or {}).get("chosen_hook"), hooks=(extra or {}).get("hooks"), created=time.time())
    state.pop("candidates", None)
    state.pop("image_mode", None)
    state.pop("text_mode", None)
    hook = (extra or {}).get("chosen_hook") or {}
    hook_lines = []
    if hook.get("verbal"):
        hook_lines = [f"🎣 ഹുക്ക് ({hook.get('type', '')}): {hook['verbal']}",
                      f"📣 ലക്ഷ്യം: {REEL_GOAL}  |  അവസാന സീൻ = ഒരേയൊരു CTA"]
    instr_photos = [
             "ഇനി ഓരോ സീനിനും ചിത്രം നൽകൂ. രണ്ട് രീതിയും ഒരുമിച്ച് ഉപയോഗിക്കാം:",
             "🔎 കീവേഡ്: സീൻ നമ്പർ + കീവേഡ് അയക്കൂ (ഒരു വരി ഒരു സീനിന്, ഇംഗ്ലീഷ് നല്ലത്):",
             "     1 Sanju Samson batting",
             "     2 Kerala cricket stadium, cheering fans",
             "📷 ഫോട്ടോ/വീഡിയോ: ചിത്രം കിട്ടാൻ സാധ്യതയില്ലാത്ത സീനിന് നിങ്ങളുടെ ഫോട്ടോ അയക്കൂ, "
             "caption-ൽ സീൻ നമ്പർ എഴുതൂ (ഉദാ: 3).",
             "🖼️ സ്വന്തമായി തംബ്‌നെയിൽ ഉണ്ടാക്കിയെങ്കിൽ: ആ ഫോട്ടോയ്ക്ക് caption ആയി  cover  എന്ന് എഴുതി അയക്കൂ (അല്ലെങ്കിൽ ആ 1 ഫോട്ടോ മാത്രം അയച്ച് 'auto' അയക്കൂ).",
             "നമ്പർ ഇല്ലാതെ അയച്ചാൽ അവ ബാക്കി സീനുകളിൽ ക്രമത്തിൽ വരും. ഒന്നും നൽകാത്ത സീനിന് ബോട്ടിന്റെ "
             "സ്വന്തം കീവേഡ് ഉപയോഗിക്കും.",
             "🎙️ സ്വന്തം ശബ്ദത്തിൽ വേണമെങ്കിൽ: ഈ സ്ക്രിപ്റ്റ് വായിച്ച് voice message അയക്കൂ. "
             f"ഒരെണ്ണം മുഴുവൻ സ്ക്രിപ്റ്റിനും (സീനുകൾക്കിടയിൽ ഒരു ചെറിയ ഇടവേള വിടൂ), അല്ലെങ്കിൽ ഓരോ സീനിനും ഓരോന്ന് ({len(scenes)} എണ്ണം). "
             "ഇല്ലെങ്കിൽ കമ്പ്യൂട്ടർ ശബ്ദം ഉപയോഗിക്കും.",
             "👀 ചിത്രങ്ങൾ ആദ്യം കണ്ട് തിരഞ്ഞെടുക്കാൻ:  pick  എന്ന് അയക്കൂ (ഓരോ സീനിനും നമ്പറിട്ട ഓപ്ഷനുകൾ വരും).",
             "എല്ലാം അയച്ച ശേഷം  reel  എന്ന് ടൈപ്പ് ചെയ്യൂ. എല്ലാം ബോട്ടിന് വിടാൻ  auto  എന്ന് അയക്കൂ.",
             "വേറെ വിഷയം: /new വിഷയം   |   ഒഴിവാക്കാൻ: cancel", ""]
    instr_slides = [
        "🖼️ ഈ റീൽ ടെക്സ്റ്റ്-സ്ലൈഡ് ശൈലിയിലാണ്: പെയിന്റ്-ബ്രഷ് പോസ്റ്റർ + ഓരോ സീനിലും ടൈപ്പ് ചെയ്തുവരുന്ന പ്രധാന പോയിന്റുകൾ (താഴെ 🧾 കാണാം).",
        "ഇങ്ങനെ മതിയെങ്കിൽ  reel  എന്ന് അയക്കൂ. ഇന്റർനെറ്റ് ചിത്രങ്ങൾ ബാക്ക്ഗ്രൗണ്ടിൽ വേണമെങ്കിൽ  auto  അയക്കൂ.",
        "🎨 സ്വന്തമായി ChatGPT തംബ്‌നെയിൽ ഉണ്ടാക്കിയെങ്കിൽ: ആ 1 ഫോട്ടോ അയച്ച ശേഷം  auto  അയക്കൂ (അല്ലെങ്കിൽ caption-ൽ cover എന്ന് എഴുതൂ) — അത് കവർ ആക്കി ബാക്കി സീനുകൾ ഓട്ടോയിൽ എടുക്കും!",
        "ഓപ്ഷണൽ: ഏതെങ്കിലും സ്ലൈഡിന്റെ ബാക്ക്ഗ്രൗണ്ടായി നിങ്ങളുടെ ഫോട്ടോ വേണമെങ്കിൽ അയക്കൂ (caption-ൽ സീൻ നമ്പർ).",
        "🎙️ സ്വന്തം ശബ്ദത്തിൽ വേണമെങ്കിൽ: ഈ സ്ക്രിപ്റ്റ് വായിച്ച് voice message അയക്കൂ (സീനുകൾക്കിടയിൽ ഒരു ചെറിയ ഇടവേള വിടൂ).",
        "വേറെ വിഷയം: /new വിഷയം   |   ഒഴിവാക്കാൻ: cancel", ""]
    style_line = ("🎨 ശൈലി: SLIDES (AI ബാക്ക്ഗ്രൗണ്ട് + ടൈപ്പിങ് ടെക്സ്റ്റ്)  |  ഇമേജ് സെർച്ച് വേണമെങ്കിൽ  photos  എന്ന് അയക്കൂ"
                  if REEL_STYLE == "slides" else
                  "🎨 ശൈലി: PHOTOS (ഇമേജ് സെർച്ച്)  |  AI ബാക്ക്ഗ്രൗണ്ട് + ടൈപ്പിങ് ടെക്സ്റ്റ് വേണമെങ്കിൽ  slides  എന്ന് അയക്കൂ")
    lines = [f"🎬 വിഷയം: {topic}"] + hook_lines + [style_line, ""] + (instr_slides if REEL_STYLE == "slides" else instr_photos)
    for i, s in enumerate(scenes, 1):
        lines.append(f"സീൻ {i}: {s['narration']}")
        lines.append("   🧾 " + "  •  ".join(s.get("points") or fallback_points(s)))
        lines.append(f"   🔎 തിരയാൻ: {s.get('wiki_title') or s.get('keywords') or ''}")
    if not tg_send("\n".join(lines)):
        print("❌ ടെലിഗ്രാമിൽ അയക്കാൻ കഴിഞ്ഞില്ല. സ്റ്റേറ്റ് സേവ് ചെയ്തില്ല.")
        sys.exit(1)
    tg_send("📝 പോസ്റ്റ് ടെക്സ്റ്റ് (ക്യാപ്ഷൻ):\n\n" + caption)
    if isinstance(cover, dict) and (cover.get("top") or cover.get("big") or cover.get("highlight")):
        _cgpt_styles = [
            (
                f"Top red paint-brush banner text: '{cover.get('top', '')}'\n"
                f"Huge bold yellow headline text in center: '{cover.get('big', '')}'\n"
                f"Large torn-paper white paint-brush banner below it with bold black & red text: '{cover.get('highlight', '')} {cover.get('teaser', '')}'\n"
                f"Bottom-left yellow brush badge: '{PAGE_NAME}' with a curved red arrow pointing to a relevant bottom visual."
            ),
            (
                f"Top-left dramatic photo + Top-right aged parchment scroll card with dark brown text: '{cover.get('top', '')}'\n"
                f"Center full-width crimson paint-brush banner with huge yellow & white text: '{cover.get('big', '')} {cover.get('highlight', '')}'\n"
                f"Lower-right tilted yellow paint-brush banner: '{cover.get('teaser', '')}' with a red curved arrow pointing left and a glowing 3D '?' badge at the bottom."
            ),
            (
                f"Vibrant crimson-and-gold radial sunburst rays at top with giant 3D yellow headline: '{cover.get('top', '')}'\n"
                f"Wide yellow paint-brush banner across center with bold black & red text: '{cover.get('big', '')} {cover.get('highlight', '')}' and a tilted red rubber ink stamp '{cover.get('tag', 'BREAKING')}' on the right edge.\n"
                f"Dramatic bottom visual + hanging red signboard plaque on bottom-right: '{cover.get('teaser', '') or PAGE_NAME}'."
            ),
            (
                f"Top split dual-photo with a glowing 3D red '?' emblem in the middle.\n"
                f"Three stacked diagonal paint-brush banners in the lower center: 1) Red brush with huge yellow text '{cover.get('top', '')}', "
                f"2) Yellow brush with bold black text '{cover.get('big', '')}', 3) Black brush with bold white text '{cover.get('highlight', '')} {cover.get('teaser', '')}' and red speed lines underneath."
            ),
        ]
        cgpt_prompt = (
            f"Create a high-contrast vertical 9:16 Malayalam YouTube/Facebook Reels news thumbnail poster about: {topic}.\n"
            + random.SystemRandom().choice(_cgpt_styles) + "\n"
            "Ensure accurate, crisp, legible Malayalam script, dramatic lighting, no cut-off text."
        )
        tg_send("🎨 ChatGPT-ൽ തംബ്‌നെയിൽ ഉണ്ടാക്കാൻ ഈ പ്രോംപ്റ്റ് കോപ്പി ചെയ്യാം (ഉണ്ടാക്കിയ ഫോട്ടോ ഇവിടെ അയച്ച് 'auto' അയച്ചാൽ മതി):\n\n" + cgpt_prompt)
    save_state(state)
    if not check_facebook_permissions():
        tg_send("⚠️ മുന്നറിയിപ്പ്: ഫേസ്ബുക്ക് ടോക്കൺ ഇപ്പോൾ പ്രവർത്തിക്കുന്നില്ല, റീൽ പോസ്റ്റ് ആകില്ല.\n"
                + fb_problem_text())
    print("✅ സ്ക്രിപ്റ്റ് അയച്ചു. ഇനി ഫോട്ടോകൾക്കായി കാത്തിരിക്കുന്നു.")


def _suggestion_history_lines(history, limit=8):
    if not history:
        return []
    recent = list(reversed(history[-limit:]))
    out = ["", "📚 പഴയ സജഷനുകൾ (വേഗത്തിൽ തിരഞ്ഞെടുക്കാൻ /h1, /h2 എന്ന് അയക്കൂ):"]
    for idx, it in enumerate(recent, 1):
        t = as_text(it.get("topic")).strip()
        if t:
            out.append(f'/h{idx} — "{t}"')
    return out


def _resolve_suggestion_pick(state, raw_text):
    """Supports:
      - '1'..'8' (latest suggestions)
      - '/p1' or 'p1' (latest suggestions)
      - '/h1'..'h8' or 'h1'..'h8' (past suggestion history)
      - exact or quoted topic text
    Returns (topic, context) or (None, None).
    """
    txt = (raw_text or "").strip()
    low = txt.lower()
    suggestions = state.get("suggestions") or []
    history = list(reversed(state.get("suggestion_history") or []))

    m_h = re.fullmatch(r"/?h(\d{1,2})", low)
    if m_h:
        i = int(m_h.group(1)) - 1
        if 0 <= i < len(history):
            it = history[i]
            return as_text(it.get("topic")).strip(), as_text(it.get("context")).strip()

    m_p = re.fullmatch(r"(?:/p|p)?(\d{1,2})", low)
    if m_p:
        i = int(m_p.group(1)) - 1
        if 0 <= i < len(suggestions):
            it = suggestions[i]
            return as_text(it.get("topic")).strip(), as_text(it.get("context")).strip()

    cleaned = txt.strip('"').strip("“”").strip("'")
    for pool in (suggestions, history):
        for it in pool:
            t = as_text(it.get("topic")).strip()
            if t and t.lower() == cleaned.lower():
                return t, as_text(it.get("context")).strip()
    return None, None


def factsuggest():
    """'fact' / 'trends' command: always continues suggesting regardless of active reel/cancel state,
    keeps history for easy one-command selection, and quotes each topic."""
    state = load_state() or {}
    data = gemini_json(
        "Suggest 8 surprising everyday facts and trending Malayalam news/story angles, each with a curiosity title "
        "in Malayalam that starts with a question like 'എന്തുകൊണ്ട്...?' or a sharp hook. For each, give a one-sentence answer. "
        'Return JSON only: {"facts": [{"topic": "...", "answer": "..."}]}')
    items = []
    for f in (data or {}).get("facts") or []:
        if not isinstance(f, dict):
            continue
        topic, answer = as_text(f.get("topic")).strip(), as_text(f.get("answer")).strip()
        if topic:
            items.append({"topic": topic,
                          "context": "FACT REEL. Answer: " + answer + ". Scene 1 must open with a curiosity "
                                     "question such as 'ഇത് എന്തുകൊണ്ടാണെന്ന് അറിയാമോ?' and tease the answer. "
                                     "Reveal the answer in the middle scenes."})
    items = items[:8]
    if not items:
        tg_send("❌ സജഷനുകൾ കിട്ടിയില്ല. വീണ്ടും 'fact' / 'trends' അയക്കൂ.")
        return

    history = list(state.get("suggestion_history") or [])
    seen_topics = {as_text(x.get("topic")).strip().lower() for x in history}
    for it in items:
        key = it["topic"].lower()
        if key not in seen_topics:
            history.append(it)
            seen_topics.add(key)
    history = history[-30:]

    # Do NOT clobber an active waiting_media / posting workflow; trends/suggestions continue independently.
    prev_status = state.get("status")
    state["suggestions"] = items
    state["suggestion_history"] = history
    if prev_status not in ("waiting_media", "posting"):
        state["status"] = "choosing"
    save_state(state)

    header = (
        "🧠 പുതിയ സജഷനുകൾ (നിലവിലെ റീൽ/കാൻസൽ തടസ്സമില്ലാതെ തുടരും):\n"
        "തിരഞ്ഞെടുക്കാൻ:  1, 2...  അല്ലെങ്കിൽ  /p1, /p2  എന്ന് അയക്കൂ."
    )
    tg_send_topics(items, prefix=header)
    tail_lines = _suggestion_history_lines(history, limit=6)
    if prev_status in ("waiting_media", "posting"):
        tail_lines.append("")
        tail_lines.append("ℹ️ നിലവിലെ റീൽ സ്റ്റേറ്റ് സംരക്ഷിച്ചിട്ടുണ്ട്. പുതിയ ടോപ്പിക് സെലക്ട് ചെയ്താൽ അതിന്റെ സ്ക്രിപ്റ്റ് തയ്യാറാകും.")
    if tail_lines:
        tg_send("\n".join(tail_lines))


def is_cancel_requested(offset):
    """Checks Telegram/Worker mid-run to see if you sent 'cancel' while a reel was building."""
    try:
        if WORKER_URL:
            updates = _net_get(f"{WORKER_URL}/updates", params={"offset": offset},
                               headers={"Authorization": f"Bearer {WORKER_API_KEY}"},
                               timeout=15).json().get("result", [])
        else:
            updates = tg("getUpdates", offset=offset, timeout=0,
                         allowed_updates=json.dumps(["message"])).get("result", [])
        for u in updates:
            m = u.get("message") or {}
            if str(m.get("chat", {}).get("id")) == str(TG_CHAT):
                if (m.get("text") or "").strip().lower() in ("cancel", "/cancel"):
                    return u["update_id"]
    except Exception:
        pass
    return None


async def publish():
    """Triggered by check_telegram.py when you type 'reel' (or 'auto')."""
    state = load_state()
    if not state or state.get("status") != "waiting_media":
        print("പോസ്റ്റ് ചെയ്യാൻ ഒന്നുമില്ല.")
        return
    state["status"] = "posting"
    save_state(state)

    orig_offset = state.get("offset", 0)
    items, max_id, command_ids = collect_media(state)
    scenes = state["scenes"]
    n = len(scenes)
    style = current_style(state)
    text_free = state.get("text_mode") == "none"
    if text_free:
        style = "photos"
        print("ടെക്സ്റ്റ് സ്ലൈഡ് ഇല്ലാതെ ഉണ്ടാക്കുന്നു")
    print(f"ശൈലി: {style}")
    if style == "slides":
        items = [it for it in items if it["type"] in ("media", "voice")]

    n_media = sum(1 for it in items if it["type"] in ("media", "voice"))
    if n_media:
        print(f"\n📥 {n_media} ഫയൽ ഡൗൺലോഡ് ചെയ്യുന്നു...")
    for k, it in enumerate(items):
        if it["type"] not in ("media", "voice"):
            continue
        try:
            info = tg("getFile", file_id=it["file_id"])
            fp = info["result"]["file_path"]
            data = _net_get(f"https://api.telegram.org/file/bot{TG_TOKEN}/{fp}", timeout=120).content
            if it["type"] == "voice":
                path = f"voice_{k}{os.path.splitext(fp)[1] or '.ogg'}"
                with open(path, "wb") as f:
                    f.write(data)
                it["path"] = path
                continue
            if it["kind"] == "image":
                path = f"user_{k}.jpg"
                save_fitted(data, path)
            else:
                path = f"user_{k}.mp4"
                with open(path, "wb") as f:
                    f.write(data)
            it["path"] = path
        except Exception as e:
            print(f"   ⚠️ ഫയൽ {k+1} എടുക്കാൻ കഴിഞ്ഞില്ല (20MB-ൽ കൂടുതലാകാം): {e}")

    # Extract manual cover thumbnail if user sent a photo with caption 'cover'/'thumb' OR 1 uncaptioned photo + 'auto'
    COVER_CAPS = {"cover", "thumb", "thumbnail", "poster", "കവർ", "തംബ്നെയിൽ", "0"}
    manual_cover_path = None
    remaining_items = []
    img_items = [it for it in items if it["type"] == "media" and it.get("kind") == "image" and it.get("path")]
    for it in items:
        if (manual_cover_path is None and it["type"] == "media" and it.get("kind") == "image"
                and it.get("path") and (it.get("caption") or "").strip().lower() in COVER_CAPS):
            manual_cover_path = it["path"]
            continue
        remaining_items.append(it)
    if (manual_cover_path is None and state.get("image_mode") in ("scrape", "ai")
            and len(img_items) == 1 and not (img_items[0].get("caption") or "").strip()):
        manual_cover_path = img_items[0]["path"]
        remaining_items = [it for it in remaining_items if it is not img_items[0]]
    items = remaining_items
    if manual_cover_path:
        tg_send("🖼️ നിങ്ങൾ അയച്ച ഫോട്ടോ കവർ തംബ്‌നെയിൽ ആയി സെറ്റ് ചെയ്തു; ബാക്കി സീനുകൾ ഓട്ടോമാറ്റിക്കായി എടുക്കുന്നു...")

    ok = False
    cancelled_uid = None
    try:
        if not check_facebook_permissions():
            tg_send("❌ ഫേസ്ബുക്ക് ടോക്കൺ പ്രശ്നം, റീൽ പോസ്റ്റ് ചെയ്തില്ല.\n" + fb_problem_text())
        else:
            scene_media = None
            picks = parse_picks([it["text"] for it in items if it["type"] == "pick"])
            preset = {}
            for key, lst in ((state.get("candidates") or {}).items() if style == "photos" else []):
                i = int(key)
                files = []
                for o in picks.get(i + 1, [1]):
                    if 1 <= o <= len(lst) and i < n:
                        try:
                            r = _net_get(lst[o - 1]["url"], headers=COMMONS_UA, timeout=40)
                            path = f"pick_{i}_{o}.jpg"
                            save_fitted(r.content, path)
                            files.append((path, "image"))
                        except Exception as e:
                            print(f"   ⚠️ തിരഞ്ഞ ചിത്രം ({i+1}:{o}) എടുക്കാൻ കഴിഞ്ഞില്ല: {e}")
                if files:
                    preset[i] = files
            voice_files = [it["path"] for it in items if it["type"] == "voice" and it.get("path")] or None
            if voice_files:
                tg_send(f"🎙️ നിങ്ങളുടെ ശബ്ദം ഉപയോഗിക്കുന്നു ({len(voice_files)} റെക്കോർഡിങ്).")
            if preset or any(it["type"] == "text" or (it["type"] == "media" and it.get("path")) for it in items):
                tg_send("🔎 ചിത്രങ്ങൾ തയ്യാറാക്കുന്നു (നിങ്ങളുടെ ഫോട്ടോകളും കീവേഡുകളും)...")
                CONTEXT["topic"] = state.get("topic", "")
                scene_media, summary = build_scene_media(items, n, scenes, state.get("topic", ""), preset)
                tg_send("📋 ചിത്രങ്ങൾ ഇങ്ങനെ ഉപയോഗിക്കുന്നു:\n" + summary)
                if not any(scene_media):
                    scene_media = None

            cancelled_uid = is_cancel_requested(orig_offset)
            if cancelled_uid:
                print("🛑 ഉപയോക്താവ് cancel അയച്ചു, വീഡിയോ നിർമ്മാണം നിർത്തുന്നു.")
            else:
                tg_send("⚙️ റീൽ ഉണ്ടാക്കുന്നു, കുറച്ച് മിനിറ്റ് എടുക്കും...")
                CONTEXT["topic"] = state.get("topic", "")
                _rng = random.SystemRandom()
                style_idx = _rng.randrange(len(COVER_THEMES))
                _prev_layout = state.get("last_cover_layout")
                _avail_layouts = [l for l in COVER_LAYOUTS if l != _prev_layout] or COVER_LAYOUTS
                _chosen_layout = _rng.choice(_avail_layouts)
                state["cover_style_idx"] = style_idx
                state["last_cover_layout"] = _chosen_layout
                LAST_COVER["next_layout"] = _chosen_layout
                video_path = await build_reel(scenes, scene_media=scene_media, voice_files=voice_files,
                                              cover=None if text_free else state.get("cover"), style=style,
                                              image_mode=state.get("image_mode") or ("scrape" if text_free else None),
                                              text_free=text_free, cover_style_idx=style_idx,
                                              manual_cover_path=manual_cover_path)
                cancelled_uid = is_cancel_requested(orig_offset)
                if cancelled_uid:
                    print("🛑 അപ്‌ലോഡിന് തൊട്ടുമുമ്പ് cancel ലഭിച്ചു, ഫേസ്ബുക്കിൽ പോസ്റ്റ് ചെയ്യുന്നില്ല.")
                else:
                    vid = upload_to_facebook(video_path, state["caption"][:2200]) if video_path else None
                    ok = bool(vid)
                    if ok:
                        post_first_comment(vid, first_comment_text(state.get("topic", "")))
                    tg_send("🎉 റീൽ പോസ്റ്റ് ചെയ്തു!" if ok else
                            "❌ റീൽ പോസ്റ്റ് ചെയ്യാൻ കഴിഞ്ഞില്ല (Facebook upload/connection error). GitHub ലോഗ് നോക്കൂ.")
    except Exception as e:
        import traceback
        traceback.print_exc()
        tg_send(f"❌ പിശക്: {str(e)[:200]}")

    if cancelled_uid:
        state["status"] = "cancelled"
        state["offset"] = cancelled_uid + 1
        for k in ("suggestions", "candidates", "image_mode", "text_mode"):
            state.pop(k, None)
        save_state(state)
        tg_send("🗑️ നിങ്ങളുടെ നിർദ്ദേശപ്രകാരം റീൽ നിർമ്മാണം റദ്ദാക്കി. ഫേസ്ബുക്കിൽ പോസ്റ്റ് ചെയ്തിട്ടില്ല.")
        return

    if ok:
        state["status"] = "posted"
        state["offset"] = (max_id + 1) if max_id is not None else orig_offset
    else:
        state["status"] = "waiting_media"
        state["offset"] = orig_offset
        state["handled"] = (state.get("handled", []) + command_ids)[-50:]
        tg_send("ℹ️ നിങ്ങളുടെ കീവേഡുകളും ഫോട്ടോകളും സൂക്ഷിച്ചിട്ടുണ്ട്. പ്രശ്നം ശരിയായ ശേഷം "
                "വീണ്ടും ശ്രമിക്കാൻ  reel  എന്ന് അയക്കൂ.")
    save_state(state)
    if not ok:
        sys.exit(1)


async def main():
    print("🚀 Auto Facebook Reels Bot ആരംഭിക്കുന്നു...\n")
    print(f"Keys -> Gemini: {[t for t, _ in GEMINI_KEYS]} | Pexels: {bool(PEXELS_API_KEY)} | "
          f"Pixabay: {bool(PIXABAY_API_KEY)} | ElevenLabs: {bool(ELEVENLABS_API_KEY)} | HF: {bool(HF_API_KEY)}")
    if not check_facebook_permissions():
        sys.exit(1)

    topic = get_trending_topic()
    CONTEXT["topic"] = topic
    scenes, caption, cover, extra = get_gemini_scenes(topic)
    if not scenes:
        print("❌ ജെമിനിയിൽ നിന്ന് ഡാറ്റ ലഭിച്ചില്ല.")
        sys.exit(1)

    video_path = await build_reel(scenes, cover=cover)
    if not video_path:
        print("❌ വീഡിയോ നിർമ്മിക്കാൻ കഴിഞ്ഞില്ല.")
        sys.exit(1)

    if not upload_to_facebook(video_path, caption):
        sys.exit(1)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "auto"
    if mode == "plan":
        asyncio.run(plan())
    elif mode == "preview":
        asyncio.run(preview())
    elif mode == "factsuggest":
        factsuggest()
    elif mode == "publish":
        asyncio.run(publish())
    else:
        asyncio.run(main())   # old fully-automatic mode