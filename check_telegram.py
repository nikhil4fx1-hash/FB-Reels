"""Lightweight Telegram listener (needs only `requests`).
Reads your new Telegram messages and tells the workflow what to do: plan | publish | none."""
import os
import re
import json
import time
import subprocess
import requests

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
CHAT = os.environ.get("TELEGRAM_CHAT_ID")
STATE_FILE = "pending.json"
EXPIRE_HOURS = 24
REEL_WORDS = ("reel", "/reel", "post", "/post", "done", "/done")
CANCEL_WORDS = ("cancel", "/cancel")
AUTO_WORDS = ("auto", "/auto", "ai", "/ai")
PREVIEW_WORDS = ("pick", "/pick", "preview", "/preview")
STYLE_WORDS = {"photos": "photos", "/photos": "photos", "slides": "slides", "/slides": "slides"}
DEFAULT_STYLE = (os.environ.get("REEL_STYLE") or "slides").strip().lower()


def style_of(state):
    return "photos" if ((state.get("style") or DEFAULT_STYLE) == "photos") else "slides"


PICK_RE = re.compile(r"^\s*\d{1,2}\s*[:=]\s*\d(?:\+\d)*(?:[\s,;]+\d{1,2}\s*[:=]\s*\d(?:\+\d)*)*\s*$")
QUICK_PICK_RE = re.compile(r"^/?([ph])(\d{1,2})$", re.I)
SUGGEST_WORDS = ("trends", "/trends", "trending", "/trending", "news", "/news", "suggest", "/suggest")
IGNORE = {"yes", "y", "no", "n", "hi", "hii", "hello", "hey", "ok", "okay", "thanks", "thank you", "/start", "/help"}
WORKER_URL = (os.environ.get("WORKER_URL") or "").rstrip("/")
WORKER_API_KEY = os.environ.get("WORKER_API_KEY") or ""
FACT_WORDS = ("fact", "facts", "/fact", "/facts")
NOTEXT_WORDS = ("notext", "/notext")
IDLE = {"choosing", "idle", "posted", "failed", "expired", "cancelled", "posting", "waiting", None}


def tg(method, **params):
    return requests.post(f"https://api.telegram.org/bot{TOKEN}/{method}", data=params, timeout=60).json()


def get_updates(offset):
    """Reads messages from the Cloudflare Worker (instant mode) or straight from Telegram (polling mode)."""
    if WORKER_URL:
        r = requests.get(f"{WORKER_URL}/updates", params={"offset": offset},
                         headers={"Authorization": f"Bearer {WORKER_API_KEY}"}, timeout=30)
        if r.status_code != 200:
            print(f"❌ Worker /updates returned {r.status_code}: {r.text[:200]}")
            say(f"⚠️ Worker-ൽ നിന്ന് സന്ദേശങ്ങൾ എടുക്കാൻ കഴിഞ്ഞില്ല (HTTP {r.status_code}). "
                "GitHub secret WORKER_API_KEY, Cloudflare API_KEY എന്നിവ ഒരുപോലെയാണോ എന്ന് നോക്കൂ.")
            return []
        return r.json().get("result", [])
    res = tg("getUpdates", offset=offset, timeout=0, allowed_updates=json.dumps(["message"]))
    if not res.get("ok"):
        print(f"❌ Telegram getUpdates failed: {res}")
        if "webhook" in str(res.get("description", "")).lower():
            say("⚠️ ടെലിഗ്രാമിൽ webhook സെറ്റ് ചെയ്തിരിക്കുന്നു, പക്ഷേ GitHub secrets-ൽ WORKER_URL, "
                "WORKER_API_KEY ഇല്ല. അവ ചേർക്കൂ (അല്ലെങ്കിൽ deleteWebhook ചെയ്യൂ).")
        return []
    return res.get("result", [])


def say(text):
    tg("sendMessage", chat_id=CHAT, text=text)


def save(state, sync_now=False):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    if sync_now and os.path.isdir(".git"):
        try:
            subprocess.run(["git", "config", "user.name", "reels-bot"], check=True)
            subprocess.run(["git", "config", "user.email", "reels-bot@users.noreply.github.com"], check=True)
            for _ in range(3):
                subprocess.run(["git", "fetch", "origin", "main"], check=True)
                subprocess.run(["git", "reset", "--hard", "origin/main"], check=True)
                with open(STATE_FILE, "w", encoding="utf-8") as f:
                    json.dump(state, f, ensure_ascii=False, indent=1)
                subprocess.run(["git", "add", STATE_FILE], check=True)
                if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
                    return
                subprocess.run(["git", "commit", "-m", "reels: update state"], check=True)
                if subprocess.run(["git", "push", "origin", "main"]).returncode == 0:
                    return
                time.sleep(2)
        except Exception as e:
            print(f"⚠️ Immediate state sync: {e}")


def out(action):
    print(f"action={action}")
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.write(f"action={action}\n")


def parse_replied_list(reply_text):
    """Extracts {1: {'topic': '...', 'context': '...'}, ...} when replying directly to a suggestion message."""
    items = {}
    cur_num = None
    for line in (reply_text or "").splitlines():
        m = re.match(r"^\s*(\d{1,2})\.\s+(.+)$", line)
        if m:
            cur_num = int(m.group(1))
            raw_t = re.sub(r"\s*→\s*/?[ph]\d{1,2}\s*$", "", m.group(2).strip(), flags=re.I)
            raw_t = raw_t.strip().strip('"').strip("“”").strip("'")
            items[cur_num] = {"topic": raw_t, "context": ""}
        elif cur_num is not None and line.strip().startswith("↳"):
            items[cur_num]["context"] = line.strip().lstrip("↳").strip()
    return items


def main():
    if not TOKEN or not CHAT:
        print("Telegram secrets missing")
        return out("none")
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
    except Exception:
        state = {"status": "idle", "offset": 0}
    status = state.get("status")

    if status == "waiting_media" and time.time() - state.get("created", 0) > EXPIRE_HOURS * 3600:
        state["status"] = status = "expired"
        save(state, sync_now=True)
        say("⌛ 24 മണിക്കൂർ കഴിഞ്ഞു, ആ റീൽ ഒഴിവാക്കി. പുതിയ വിഷയം അയക്കാം.")

    updates = get_updates(state.get("offset", 0))
    media_count, last_id = 0, None
    handled = set(state.get("handled", []))

    for u in updates:
        uid = u["update_id"]
        last_id = uid
        if uid in handled:
            continue
        m = u.get("message") or {}
        if str(m.get("chat", {}).get("id")) != str(CHAT):
            continue
        text = (m.get("text") or "").strip()
        low = text.lower()
        is_media = bool(m.get("photo") or m.get("video") or m.get("voice") or m.get("audio") or
                        (m.get("document") or {}).get("mime_type", "").startswith(("image/", "video/", "audio/")))

        # ---- global cancel: always resets any stuck state immediately ----
        if low in CANCEL_WORDS:
            state.update(status="cancelled", offset=uid + 1)
            for k in ("candidates", "image_mode", "text_mode"):
                state.pop(k, None)
            save(state, sync_now=True)
            say("🗑️ റദ്ദാക്കി. പുതിയ വിഷയം അയക്കാം, അല്ലെങ്കിൽ 'trends' / 'fact' അയക്കൂ.")
            return out("none")

        # ---- quick pick: /p1, p1 (current suggestions) or /h1, h1 (history) ----
        qm = QUICK_PICK_RE.match(low)
        if qm:
            kind, idx_str = qm.group(1).lower(), qm.group(2)
            idx = int(idx_str) - 1
            pool = (state.get("suggestions") or []) if kind == "p" else list(reversed(state.get("suggestion_history") or []))
            if 0 <= idx < len(pool):
                picked = pool[idx]
                state.update(status="planning", topic=picked["topic"], context=picked.get("context", ""),
                             offset=uid + 1, created=time.time())
                for k in ("scenes", "caption", "candidates", "cover", "image_mode", "text_mode"):
                    state.pop(k, None)
                save(state, sync_now=True)
                return out("plan")
            # Even if not found locally, forward token to main.py plan() to resolve safely
            state.update(status="planning", topic=text, context="", offset=uid + 1, created=time.time())
            save(state, sync_now=True)
            return out("plan")

        # ---- a number picks one of the suggested trending topics ----
        suggestions = state.get("suggestions") or []
        replied_items = parse_replied_list((m.get("reply_to_message") or {}).get("text")) if status != "waiting_media" else {}
        picked = None
        num = low.rstrip(".)")
        if num.isdigit():
            n_val = int(num)
            if n_val in replied_items:
                picked = replied_items[n_val]
            elif status == "choosing" and 1 <= n_val <= len(suggestions):
                picked = suggestions[n_val - 1]
        elif status == "choosing" and len(suggestions) == 1 and low in ("yes", "y", "ok", "okay"):
            picked = suggestions[0]
        if picked:
            state.update(status="planning", topic=picked["topic"], context=picked.get("context", ""),
                         offset=uid + 1, created=time.time())
            for k in ("scenes", "caption", "candidates", "cover", "image_mode", "text_mode"):
                state.pop(k, None)
            save(state, sync_now=True)
            return out("plan")

        # ---- command: fact ideas (always allowed, does not wait for cancel/reel) ----
        if low in FACT_WORDS:
            state["offset"] = uid + 1
            save(state, sync_now=True)
            return out("factsuggest")

        # ---- command: show the latest trending topics right now (always allowed) ----
        if low in SUGGEST_WORDS:
            state["offset"] = uid + 1
            save(state, sync_now=True)
            return out("suggest")

        # ---- does this message start a new reel? ----
        new_topic = None
        if low.startswith("/new "):
            new_topic = text[5:].strip()
        elif (status in IDLE and text and not text.startswith("/") and low not in IGNORE
              and low not in REEL_WORDS and low not in AUTO_WORDS and low not in PREVIEW_WORDS and low not in STYLE_WORDS and low not in CANCEL_WORDS
              and low not in SUGGEST_WORDS and low not in FACT_WORDS and low not in NOTEXT_WORDS
              and not low.rstrip(".)").isdigit()):
            new_topic = text
        if new_topic is not None:
            state.update(status="planning", topic=new_topic.strip('"').strip("“”"), context="", offset=uid + 1, created=time.time())
            for k in ("scenes", "caption", "candidates", "cover", "image_mode", "text_mode"):
                state.pop(k, None)
            save(state, sync_now=True)
            return out("plan")

        # ---- if user sends reel/auto while NOT in waiting_media, warn instead of silently ignoring ----
        if status != "waiting_media" and (low in REEL_WORDS or low in AUTO_WORDS):
            state["offset"] = uid + 1
            save(state, sync_now=True)
            say("⚠️ ഇപ്പോൾ തയ്യാറായ സ്ക്രിപ്റ്റ് ഒന്നുമില്ല (അല്ലെങ്കിൽ റദ്ദാക്കിയിരിക്കുന്നു). ആദ്യം വിഷയത്തിന്റെ നമ്പറോ പുതിയ വിഷയമോ അയക്കൂ.")
            return out("none")

        # ---- reel already planned, waiting for photos ----
        if status == "waiting_media":
            if is_media:
                media_count += 1
            elif low in STYLE_WORDS:
                state["style"] = STYLE_WORDS[low]
                state["handled"] = (state.get("handled", []) + [uid])[-50:]
                save(state)
                if state["style"] == "photos":
                    say("🖼️ ശൈലി: PHOTOS. ഓരോ സീനിനും കീവേഡ് അയക്കൂ (ഉദാ: 1 Kapil Dev), അല്ലെങ്കിൽ നിങ്ങളുടെ ഫോട്ടോ "
                        "(caption-ൽ സീൻ നമ്പർ), അല്ലെങ്കിൽ  pick . പിന്നെ  reel  അയക്കൂ.")
                else:
                    say("🎞️ ശൈലി: SLIDES. AI പോസ്റ്ററും ടൈപ്പ് ചെയ്തുവരുന്ന പോയിന്റുകളും മാത്രം. നേരെ  reel  എന്ന് അയക്കൂ.")
            elif low in NOTEXT_WORDS:
                state["text_mode"] = "none"
                state["handled"] = (state.get("handled", []) + [uid])[-50:]
                save(state)
                say("🔇 ടെക്സ്റ്റ് സ്ലൈഡ് ഇല്ലാതെ റീൽ ഉണ്ടാക്കും. നിങ്ങളുടെ ഫോട്ടോകൾ അയച്ച ശേഷം 'reel' അയക്കൂ (ബോട്ടിന്റെ ചിത്രങ്ങൾ മതിയെങ്കിൽ 'auto' അയക്കൂ).")
            elif low in PREVIEW_WORDS:
                state["handled"] = (state.get("handled", []) + [uid])[-50:]
                save(state)
                return out("preview")
            elif low in AUTO_WORDS:
                state["image_mode"] = "ai" if low in ("ai", "/ai") else "scrape"
                state["handled"] = (state.get("handled", []) + [uid])[-50:]
                save(state, sync_now=True)
                return out("publish")
            elif low in REEL_WORDS:
                if media_count > 0 or state.get("candidates") or style_of(state) == "slides" or state.get("text_mode") == "none":
                    save(state, sync_now=True)
                    return out("publish")
                state["offset"] = uid + 1
                save(state)
                say("📸 കീവേഡോ ഫോട്ടോയോ ഒന്നും കിട്ടിയില്ല. അവ അയച്ച ശേഷം 'reel' എന്ന് ടൈപ്പ് ചെയ്യൂ. "
                    "ബോട്ടിന്റെ സ്വന്തം കീവേഡ് മതിയെങ്കിൽ 'auto' അയക്കൂ.")
            elif PICK_RE.fullmatch(text or ""):
                pass
            elif (text and not text.startswith("/") and low not in IGNORE
                  and not low.rstrip(".)").isdigit()):
                media_count += 1

    if status == "planning":
        return out("plan")

    if status in IDLE and last_id is not None:
        state["offset"] = last_id + 1
        save(state)
    out("none")


if __name__ == "__main__":
    main()
