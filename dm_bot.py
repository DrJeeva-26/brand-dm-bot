"""Cloud comment-to-DM bot (GitHub Actions, every 5 min). The Mac (system/dm_cloud.py sync) keeps reels.json current
with every scheduled Reel that has a keyword, as soon as it's scheduled. A Reel with no Instagram id yet (posted by the
cloud poster while the Mac was off) is found here: the account's own Reel posted from 15 min before its slot to 24 h
after, whose caption has the keyword. So DMs work with the Mac off. This answers keyword comments on those Reels from the last 7 days with one private DM (the guide link) and a short
public reply, then records the comment in replied.json so it's never answered twice. Same rules as system/meta.py replies.

Secrets (GitHub Actions): TOKEN_NUTRITION, TOKEN_PHARMA_AI (Facebook Page tokens; the Page's linked Instagram account).
Run locally: TOKEN_NUTRITION=... python dm_bot.py [--go] [--selftest]
"""
import datetime as dt, json, os, re, sys, time
from pathlib import Path

import requests

G = "https://graph.facebook.com/v27.0"
HERE = Path(__file__).resolve().parent
REELS, REPLIED = HERE / "reels.json", HERE / "replied.json"
PUBLIC = ("Sent it to your DMs 📩", "Check your DMs, it's there", "Done, it's in your inbox")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def call(method, url, **kw):
    for i in range(3):
        try: r = requests.request(method, url, timeout=60, **kw)
        except requests.RequestException as e:
            if i == 2: raise RuntimeError(f"{method} failed: {type(e).__name__}")
            time.sleep(5); continue
        if r.status_code < 500 or i == 2: break
        time.sleep(5)
    d = r.json() if r.headers.get("content-type", "").startswith(("application/json", "text/javascript")) else {}
    if r.status_code >= 400:
        e = d.get("error", {}) if isinstance(d, dict) else {}
        raise RuntimeError(f"{r.status_code} {e.get('message')} (code {e.get('code')}/{e.get('error_subcode')})")
    return d


def near(word, key):
    """The keyword, or one slip off it (THYRIOD, THROID, TYROID): edit distance <= 1 for keywords of 5+ letters."""
    if word == key: return True
    if len(key) < 5 or abs(len(word) - len(key)) > 1: return False
    if len(word) == len(key):
        d = [i for i in range(len(key)) if word[i] != key[i]]
        if len(d) == 2 and d[1] == d[0] + 1 and word[d[0]] == key[d[1]] and word[d[1]] == key[d[0]]: return True
    prev = list(range(len(key) + 1))
    for i, a in enumerate(word, 1):
        cur = [i]
        for j, b in enumerate(key, 1): cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a != b)))
        prev = cur
    return prev[-1] <= 1


def wants(text, key):
    return any(near(w, key.upper()) for w in re.findall(r"[A-Za-z]+", text.upper()))


# Paid ebook, offered softly at the end of FREE-guide DMs only (Jeeva 2026-12-14: visible but not pushed; no promo
# Reels or ebook CTAs until an account passes 1,000 followers). DMs that already link the store get nothing added.
FULL_VERSION = {
    "nutrition": "Want the full version? Plate & Pill puts every new food-and-medicine study from 2025-2026 in one dated guide: https://topmate.io/jeevak_chander_t_r/2459420",
    "pharma-ai": "Want the full version? My 2025-2026 guide to AI in drug safety has every FDA, EMA and CIOMS move in one place: https://topmate.io/jeevak_chander_t_r/2459434",
    "archaeology": "Want the full version? The AI Film Prompt Pack has every prompt and fix behind the series: https://topmate.io/jeevak_chander_t_r/2459408",
}


def dm_text(r):
    text = r.get("dm_text") or (f"Here's your {r.get('guide_name') or 'free guide'} 👇\n{r['guide_link']}\n"
                                "It's general information, not medical advice. Please talk to your doctor before changing any medicine.")
    line = FULL_VERSION.get(r.get("brand"))
    if not line or "topmate.io" in text or str(r.get("name")).startswith("bd-"): return text   # breakdown guides are complete: no ebook line
    text = text.replace(" Want a full guide on the method? Reply EBOOK so I know.", "")   # old waitlist ask, now a real book
    return text.rstrip() + "\n\n" + line


def find_media(r, media):
    """The Instagram post for a Reel without an id: posted near its slot, caption has the keyword."""
    slot = dt.datetime.fromisoformat(r["slot"])
    for m in media:
        t = dt.datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        if slot - dt.timedelta(minutes=15) <= t <= slot + dt.timedelta(hours=24) and r["keyword"].upper() in (m.get("caption") or "").upper():
            return m["id"]


def run(go):
    data = json.loads(REELS.read_text()); done = set(json.loads(REPLIED.read_text())) if REPLIED.exists() else set()
    t0 = dt.datetime.now(IST); sent = 0
    for brand, acct in data["accounts"].items():
        tok = os.environ.get("TOKEN_" + brand.upper().replace("-", "_"))
        if not tok: print(f"{brand}: no token secret, skipped"); continue
        me = call("GET", f"{G}/me", params={"fields": "id,instagram_business_account{id,username}", "access_token": tok})
        ig = (me.get("instagram_business_account") or {})
        if ig.get("id") != acct["ig_id"]: print(f"{brand}: token is for a different account, skipped"); continue
        media = None
        for r in data["reels"]:
            slot = dt.datetime.fromisoformat(r["slot"])
            if r["brand"] != brand or t0 - slot > dt.timedelta(days=7) or slot > t0 + dt.timedelta(minutes=5): continue
            if not r.get("ig_media"):
                if media is None:
                    media = call("GET", f"{G}/{acct['ig_id']}/media", params={"fields": "id,timestamp,caption", "limit": 50, "access_token": tok}).get("data", [])
                r["ig_media"] = find_media(r, media)
                if not r["ig_media"]: print(f"{brand}: {r['name']} not on Instagram yet"); continue
                print(f"{brand}: found {r['name']} on Instagram")
            cs = comments(r["ig_media"], tok, brand, r["name"])
            for c in cs:
                if c["id"] in done or (c.get("username") or "").lower() == acct["ig_user"] or not wants(c.get("text", ""), r["keyword"]): continue
                if not go: print(f"would DM @{c.get('username')} on {r['name']}: {c.get('text')!r}"); continue
                body = {"recipient": {"comment_id": c["id"]}, "message": {"text": dm_text(r)}}
                try: call("POST", f"{G}/{acct['ig_id']}/messages", params={"access_token": tok}, json=body)
                except RuntimeError:
                    try: call("POST", f"{G}/{me['id']}/messages", params={"access_token": tok}, json=body)
                    except RuntimeError as e:
                        print(f"FAILED DM on {r['name']}: {e}")
                        if "(code 10/2534022)" in str(e) or "already" in str(e).lower(): done.add(c["id"])   # already answered elsewhere
                        continue
                try: call("POST", f"{G}/{c['id']}/replies", data={"message": PUBLIC[int(c["id"][-1:] or 0, 36) % len(PUBLIC)], "access_token": tok})
                except RuntimeError as e: print(f"public reply failed on {r['name']}: {e}")
                done.add(c["id"]); sent += 1
                REPLIED.write_text(json.dumps(sorted(done)) + "\n")
                print(f"{brand}: DM sent for {r['name']}")
        # watch_all accounts (@jeevaa_offl): every Reel of the last 7 days answers the keyword with no list kept up to date by
        # the Mac; a Reel with its own pack in reels.json uses that link (handled above), the rest get the default pack.
        if acct.get("watch_all") and acct.get("default"):
            listed = {r.get("ig_media") for r in data["reels"] if r["brand"] == brand}
            recent = call("GET", f"{G}/{acct['ig_id']}/media", params={"fields": "id,timestamp,media_product_type", "limit": 25, "access_token": tok}).get("data", [])
            for m in recent:
                t = dt.datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
                if m["id"] in listed or m.get("media_product_type") != "REELS" or t0 - t > dt.timedelta(days=7): continue
                r = {**acct["default"], "brand": brand, "name": m["id"], "ig_media": m["id"]}
                cs = comments(m["id"], tok, brand, m["id"])
                for c in cs:
                    if c["id"] in done or (c.get("username") or "").lower() == acct["ig_user"] or not wants(c.get("text", ""), r["keyword"]): continue
                    if not go: print(f"would DM @{c.get('username')} on {m['id']}: {c.get('text')!r}"); continue
                    if dm(acct, me, tok, c, r): done.add(c["id"]); sent += 1; REPLIED.write_text(json.dumps(sorted(done)) + "\n")
    print(f"done: {sent} DMs sent")


def comments(media_id, tok, brand, name):
    """Comments on one Reel. A Reel that was deleted or can't be read is skipped (logged), so one bad Reel never stops
    the run for every other Reel and account."""
    try: return call("GET", f"{G}/{media_id}/comments", params={"fields": "id,text,username", "limit": 100, "access_token": tok}).get("data", [])
    except RuntimeError as e:
        print(f"{brand}: skipped {name}, can't read its comments ({e})"); return []


def dm(acct, me, tok, c, r):
    """Private DM + short public reply for one comment (watch_all path). True when sent or already answered elsewhere."""
    body = {"recipient": {"comment_id": c["id"]}, "message": {"text": dm_text(r)}}
    try: call("POST", f"{G}/{acct['ig_id']}/messages", params={"access_token": tok}, json=body)
    except RuntimeError:
        try: call("POST", f"{G}/{me['id']}/messages", params={"access_token": tok}, json=body)
        except RuntimeError as e:
            print(f"FAILED DM on {r['name']}: {e}")
            return "(code 10/2534022)" in str(e) or "already" in str(e).lower()
    try: call("POST", f"{G}/{c['id']}/replies", data={"message": PUBLIC[int(c["id"][-1:] or 0, 36) % len(PUBLIC)], "access_token": tok})
    except RuntimeError as e: print(f"public reply failed on {r['name']}: {e}")
    print(f"{r['brand']}: DM sent for {r['name']}")
    return True


def selftest():
    for w in ("THYROID", "Thyriod!", "throid", "TYROID"): assert wants(w, "THYROID"), w
    for w in ("thyroxine", "hydroid tablet"): assert not wants(w, "THYROID"), w
    assert wants("iron please", "IRON") and not wants("irony", "IRON")
    media = [{"id": "1", "timestamp": "2026-12-15T06:31:02+0000", "caption": "list...\nComment COURSES and I'll send it"},
             {"id": "2", "timestamp": "2026-12-14T06:30:00+0000", "caption": "Comment COURSES"}]
    assert find_media({"slot": "2026-12-15T12:00:00+05:30", "keyword": "COURSES"}, media) == "1"
    assert find_media({"slot": "2026-12-16T12:00:00+05:30", "keyword": "COURSES"}, media) is None
    assert find_media({"slot": "2026-12-15T12:00:00+05:30", "keyword": "SERIOUS"}, media) is None
    assert "guide.pdf" in dm_text({"guide_link": "guide.pdf", "guide_name": "card"})
    print("selftest ok")


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else run("--go" in sys.argv)
