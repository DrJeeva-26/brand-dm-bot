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
ANSWERED = HERE / "answered.json"   # {comment id: Reel media id}: tells an answered comment Instagram stopped listing from an unseen one
FAILED = HERE / "failed.json"   # {comment id: [brand, Reel, error]}: the Mac's sync sends each one to Telegram once
PUBLIC = ("Sent! If you don't see it, look in your Message requests", "It's in your DMs. Not there? Check Message requests",
          "Done, sent it to you. It may be under Message requests")
PUBLIC_TANGLISH = ("Anuppiyaachchu! DM la kaanom na, Message requests la paarunga", "Unga DM la irukku. Illaiyaa? Message requests la paarunga",
                   "Guide ah DM la anuppitten. Message requests la irukkalaam")   # Food Meets Meds types only in Tanglish (Jeeva 26 + 31 Dec 2026)
HINTS = HERE / "hints.json"   # {Reel media id: {"since": first seen, "id": our comment}}: the one public comment below
LOOKED = HERE / "looked.json"   # {Reel media id: gap}: what the Mac job looked at and left (no guide word in it)
HINT = "Guide varalaiyaa? Bio la irukkira link la ella guides um irukku"   # Jeeva's OK 31 Dec 2026: "Yes, add it"; Food Meets Meds only
HINT_AFTER = dt.timedelta(minutes=30)   # Mac off = normal (Jeeva 31 Dec 2026); if it is on, its 15-minute job sends the real guide first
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


# How people really type GUIDE when it is more than one slip away (31 Dec 2026, after "Guied"), Tamil and Hindi letters included
ALIASES = {"GUIDE": {"GAID", "GAIDE", "GUAID", "GUAIDE", "GAIDU", "GUIEDE", "GUDE", "GYDE", "கைடு", "கைட்", "गाइड"}}


def wants(text, key):
    key = key.upper(); words = re.findall(r"[^\W\d_](?:[^\W\d_]|[\u0900-\u0D7F])*", text.upper())
    return any(near(w, key) or w in ALIASES.get(key, ()) for w in words)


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


def message(r):
    """What the DM carries. Live test 23 Dec 2026, to an account that doesn't follow us: the long text with two links landed
    in Hidden requests, one line + one button landed in normal Requests with a badge. So a guide on Drive goes out as one
    line + one button (no ebook line, no second link). A DM whose text IS the content (link elsewhere) stays text."""
    if "drive.google.com" not in (r.get("guide_link") or ""): return {"text": dm_text(r)}
    nut = r.get("brand") == "nutrition"
    text = f"Here's the guide you asked for: {r.get('guide_name') or 'free guide'}"
    if nut: text = f"Neenga ketta guide idho: {r.get('guide_name') or 'free guide'}\nIdhu podhuvaana thagaval, maruththuva aalosanai illa. Endha maathiraiyaiyum maaththuradhukku munnaadi doctor kitta pesunga."
    return {"attachment": {"type": "template", "payload": {"template_type": "button", "text": text[:640],
            "buttons": [{"type": "web_url", "url": r["guide_link"], "title": "Guide ah paarunga" if nut else "Open the guide"}]}}}


def find_media(r, media, taken=(), slots=()):
    """The Instagram post for a Reel without an id: the one closest to its slot whose caption has the keyword. `taken`: posts
    that belong to another Reel; `slots`: the other Reels' slots with the same word (a post closer to one of those is theirs). Food Meets Meds uses the word GUIDE on two Reels a day, so "any match" would mix up their guides."""
    slot = dt.datetime.fromisoformat(r["slot"]); hits = []
    for m in media:
        if m["id"] in taken: continue
        t = dt.datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        if slot - dt.timedelta(minutes=15) <= t <= slot + dt.timedelta(hours=24) and r["keyword"].upper() in (m.get("caption") or "").upper():
            if not any(abs(t - dt.datetime.fromisoformat(s)) < abs(t - slot) for s in slots): hits.append((abs(t - slot), m["id"]))
    return min(hits)[1] if hits else None


def run(go):
    """One pass over every account. An account with a problem is logged and skipped, so it never stops the others
    (23 Dec 2026: an error on Insights or Food Meets Meds would have silenced RealityFx, which runs last)."""
    data = json.loads(REELS.read_text()); done = set(json.loads(REPLIED.read_text())) if REPLIED.exists() else set()
    failed = json.loads(FAILED.read_text()) if FAILED.exists() else {}; before = dict(failed); sent = 0
    for brand, acct in data["accounts"].items():
        try: sent += account(go, brand, acct, data["reels"], done, failed); failed.pop(brand, None)
        except Exception as e:
            print(f"{brand}: ACCOUNT ERROR, skipped: {type(e).__name__} {e}"); failed[brand] = [brand, "the whole account", str(e)[:200]]
    if go and failed != before: FAILED.write_text(json.dumps(failed, indent=1) + "\n")
    print(f"done: {sent} DMs sent")


def unseen(total, cs, answered, media_id, hint=None):
    """How many comments Instagram counts on a Reel but doesn't list. 31 Dec 2026: four people wrote "Guide" on one Reel,
    neither list had them, only the account's notifications did. Replies are in the total too; an answered comment that
    dropped off the list is worth 2 (it and our reply)."""
    listed = {c["id"] for c in cs}
    return max(0, total - sum(1 + len((c.get("replies") or {}).get("data", [])) for c in cs)
               - 2 * sum(m == media_id and i not in listed for i, m in answered.items()) - bool(hint and hint not in listed))


def hint(go, r, gap, tok, now):
    """Mac off: Instagram hides who asked, so after 30 min with hidden comments one public comment points to the guides in the bio. Once per Reel."""
    if r["brand"] != "nutrition": return
    h = json.loads(HINTS.read_text()) if HINTS.exists() else {}; m = r["ig_media"]; mine = h.get(m, {}); was = json.dumps(h)
    if mine.get("id"): return
    if not gap or gap == (json.loads(LOOKED.read_text()) if LOOKED.exists() else {}).get(m): h.pop(m, None)
    elif not mine: h[m] = {"since": now.isoformat(timespec="seconds")}
    elif now - dt.datetime.fromisoformat(mine["since"]) >= HINT_AFTER:
        if not go: return print(f"would post the bio comment on {r['name']}")
        h[m]["id"] = "trying"; HINTS.write_text(json.dumps(h, indent=1) + "\n")   # written first: a crash must not post it twice
        try: h[m]["id"] = call_once("POST", f"{G}/{m}/comments", data={"message": HINT, "access_token": tok})["id"]; print(f"bio comment posted on {r['name']}")
        except (RuntimeError, KeyError) as e: print(f"bio comment not posted on {r['name']}: {e}")
    if go and json.dumps(h) != was: HINTS.write_text(json.dumps(h, indent=1) + "\n")


def call_once(method, url, **kw):
    """One try only: call() repeats after a timeout, which could post a public comment twice."""
    try: r = requests.request(method, url, timeout=60, **kw)
    except requests.RequestException as e: raise RuntimeError(type(e).__name__)
    if r.status_code >= 400: raise RuntimeError(f"{r.status_code} {r.text[:150]}")
    return r.json()


def account(go, brand, acct, reels, done, failed):
    answered = json.loads(ANSWERED.read_text()) if ANSWERED.exists() else {}
    t0 = dt.datetime.now(IST); sent = seen = 0
    tok = os.environ.get("TOKEN_" + brand.upper().replace("-", "_"))
    if not tok: raise RuntimeError("no token secret")
    me = call("GET", f"{G}/me", params={"fields": "id,instagram_business_account{id,username}", "access_token": tok})
    if (me.get("instagram_business_account") or {}).get("id") != acct["ig_id"]: raise RuntimeError("the token is for a different account")
    media = call("GET", f"{G}/{acct['ig_id']}/media", params={"fields": "id,timestamp,caption,media_product_type,comments_count", "limit": 50, "access_token": tok}).get("data", [])
    todo = []
    for r in reels:
        slot = dt.datetime.fromisoformat(r["slot"])
        if r["brand"] != brand or t0 - slot > dt.timedelta(days=7) or slot > t0 + dt.timedelta(minutes=5): continue
        if not r.get("ig_media"):
            r["ig_media"] = find_media(r, media, {x.get("ig_media") for x in reels if x is not r},
                                       [x["slot"] for x in reels if x is not r and x["brand"] == brand and x["keyword"].upper() == r["keyword"].upper()])
            if not r["ig_media"]: print(f"{brand}: {r['name']} not on Instagram yet"); continue
            print(f"{brand}: found {r['name']} on Instagram")
        todo.append(r)
    # watch_all accounts (@jeevaa_offl): every other Reel of the last 7 days answers the default keyword with the default pack
    if acct.get("watch_all") and acct.get("default"):
        listed = {r.get("ig_media") for r in reels if r["brand"] == brand}
        for m in media:
            t = dt.datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
            if m["id"] in listed or m.get("media_product_type") != "REELS" or t0 - t > dt.timedelta(days=7): continue
            todo.append({**acct["default"], "brand": brand, "name": m["id"], "ig_media": m["id"]})
    for r in todo:
        cs = comments(r["ig_media"], tok, brand, r["name"]); seen += len(cs)
        total = next((m.get("comments_count") or 0 for m in media if m["id"] == r["ig_media"]), 0)
        gap = unseen(total, cs, answered, r["ig_media"], hint_id(r["ig_media"])); hint(go, r, gap, tok, t0); key = f"gap:{r['ig_media']}:{gap}"
        for k in [k for k in failed if k.startswith(f"gap:{r['ig_media']}:") and k != key]: del failed[k]
        if gap: failed[key] = [brand, r["name"], str(gap)]; print(f"{brand}: {gap} comments on {r['name']} are not in Instagram's list")
        for c in cs:
            if c["id"] in done or (c.get("username") or "").lower() == acct["ig_user"] or not wants(c.get("text") or "", r["keyword"]): continue
            if not go: print(f"would DM @{c.get('username')} on {r['name']}: {c.get('text')!r}"); continue
            err = dm(acct, tok, c, r)
            if err and "10/2534022" not in err and "already" not in err.lower(): failed[c["id"]] = [brand, r["name"], err[:200]]; continue
            done.add(c["id"]); failed.pop(c["id"], None); sent += not err
            REPLIED.write_text(json.dumps(sorted(done)) + "\n")
            answered[c["id"]] = r["ig_media"]; ANSWERED.write_text(json.dumps(answered, indent=1) + "\n")
    print(f"{brand}: checked {len(todo)} Reels, {seen} comments")
    return sent


def hint_id(media_id):
    return (json.loads(HINTS.read_text()) if HINTS.exists() else {}).get(media_id, {}).get("id")


def comments(media_id, tok, brand, name):
    """Every comment on one Reel (Instagram gives 50 a page), read from BOTH of Instagram's lists and joined by id.
    31 Dec 2026: /comments came back empty for a Reel with 1 comment ("Guide"), while /ordered_comments had it, so that
    person got no DM. A list that can't be read is skipped (logged) and the other one still counts."""
    out = {}
    for edge in ("comments", "ordered_comments"):
        params = {"fields": "id,text,username,replies.limit(50){id}", "limit": 50, "access_token": tok}
        try:
            for _ in range(40):
                d = call("GET", f"{G}/{media_id}/{edge}", params=params)
                for c in d.get("data", []): out.setdefault(c["id"], c)
                after = d.get("paging", {}).get("cursors", {}).get("after")
                if not after or not d["paging"].get("next"): break
                params = {**params, "after": after}
        except RuntimeError as e:
            print(f"{brand}: skipped {name}, can't read its {edge} ({str(e)[:90]})")
            if edge == "comments" and "does not exist" in str(e): break   # deleted Reel: the second list would fail too
    return list(out.values())


def dm(acct, tok, c, r):
    """Private DM + short public reply for one comment. Returns None when sent, else Instagram's own error."""
    send = lambda msg: call("POST", f"{G}/{acct['ig_id']}/messages", params={"access_token": tok}, json={"recipient": {"comment_id": c["id"]}, "message": msg})
    msg = message(r)
    try: send(msg)
    except RuntimeError as e:
        err = str(e)
        if "attachment" in msg and "(code 100/" in err:   # Instagram rejected the button itself: send plain text instead
            print(f"{r['brand']}: button refused on {r['name']}, sending text: {err}")
            try: send({"text": dm_text(r)}); err = None
            except RuntimeError as e2: err = f"{err}; as text: {e2}"
        if err: print(f"{r['brand']}: FAILED DM on {r['name']}: {err}"); return err
    try: call("POST", f"{G}/{c['id']}/replies", data={"message": (PUBLIC_TANGLISH if r["brand"] == "nutrition" else PUBLIC)[int(c["id"][-1:] or 0, 36) % len(PUBLIC)], "access_token": tok})
    except RuntimeError as e: print(f"public reply failed on {r['name']}: {e}")
    print(f"{r['brand']}: DM sent for {r['name']}")


def selftest():
    for w in ("THYROID", "Thyriod!", "throid", "TYROID"): assert wants(w, "THYROID"), w
    for w in ("thyroxine", "hydroid tablet"): assert not wants(w, "THYROID"), w
    assert wants("iron please", "IRON") and not wants("irony", "IRON")
    media = [{"id": "1", "timestamp": "2026-12-15T06:31:02+0000", "caption": "list...\nComment COURSES and I'll send it"},
             {"id": "2", "timestamp": "2026-12-14T06:30:00+0000", "caption": "Comment COURSES"}]
    assert find_media({"slot": "2026-12-15T12:00:00+05:30", "keyword": "COURSES"}, media) == "1"
    assert find_media({"slot": "2026-12-16T12:00:00+05:30", "keyword": "COURSES"}, media) is None
    assert find_media({"slot": "2026-12-15T12:00:00+05:30", "keyword": "SERIOUS"}, media) is None
    two = [{"id": "late", "timestamp": "2026-12-28T13:30:40+0000", "caption": "b. Comment GUIDE"}, {"id": "early", "timestamp": "2026-12-28T10:30:40+0000", "caption": "a. Comment GUIDE"}]
    assert find_media({"slot": "2026-12-28T16:00:00+05:30", "keyword": "GUIDE"}, two) == "early" and find_media({"slot": "2026-12-28T19:00:00+05:30", "keyword": "GUIDE"}, two) == "late"
    assert find_media({"slot": "2026-12-28T19:00:00+05:30", "keyword": "GUIDE"}, two[1:], {"early"}) is None
    assert find_media({"slot": "2026-12-28T16:00:00+05:30", "keyword": "GUIDE"}, two[:1], (), ["2026-12-28T19:00:00+05:30"]) is None   # 16:00 never went out
    assert "guide.pdf" in dm_text({"guide_link": "guide.pdf", "guide_name": "card"})
    b = message({"brand": "nutrition", "guide_link": "https://drive.google.com/x", "guide_name": "card"})["attachment"]["payload"]
    assert b["buttons"][0]["url"].endswith("/x") and "maruththuva aalosanai illa" in b["text"] and "Here" not in b["text"] and "http" not in b["text"]
    assert "text" in message({"guide_link": "https://support.claude.com/x", "dm_text": "4 prompts"})
    global call   # 31 Dec 2026: /comments empty, /ordered_comments has the comment; one in both lists is counted once
    real, lists = call, {"comments": [{"id": "a", "text": "hi"}], "ordered_comments": [{"id": "a", "text": "hi"}, {"id": "b", "text": "Guide"}]}
    try:
        call = lambda method, url, **kw: {"data": lists[url.rsplit("/", 1)[1]]}
        assert [c["id"] for c in comments("m", "t", "nutrition", "r")] == ["a", "b"]
        lists["comments"] = []; assert [c["id"] for c in comments("m", "t", "nutrition", "r")] == ["a", "b"]
    finally: call = real
    for w in ("Guide", "Guied", "guid pls", "gide", "GAID", "guaid", "Guide👍", "guide123", "கைடு", "गाइड"): assert wants(w, "GUIDE"), w
    for w in ("Weight loss ana", "good", "gud", "Chips mang raha hai", "🔥🔥", "சூப்பர்", ""): assert not wants(w, "GUIDE"), w
    two = [{"id": "a", "replies": {"data": [{"id": "x"}]}}, {"id": "b"}]   # 3 listed with the reply
    assert unseen(3, two, {}, "m") == 0 and unseen(7, two, {}, "m") == 4 and unseen(2, two, {}, "m") == 0
    assert unseen(5, two, {"c": "m", "a": "m", "d": "other"}, "m") == 0   # c was answered, then dropped off the list
    assert unseen(4, two, {}, "m", "h1") == 0 and unseen(4, two + [{"id": "h1"}], {}, "m", "h1") == 0   # our own bio comment, hidden or listed
    import tempfile
    global HINTS, LOOKED, call_once
    keep, d, posted = (HINTS, LOOKED, call_once), Path(tempfile.mkdtemp()), []
    try:
        HINTS, LOOKED = d / "h.json", d / "l.json"; call_once = lambda *a, **k: posted.append(k["data"]["message"]) or {"id": "c1"}
        r, t = {"brand": "nutrition", "name": "x", "ig_media": "m"}, dt.datetime(2026, 12, 31, 12, tzinfo=IST); h = dt.timedelta(hours=1)
        hint(True, r, 2, "", t); hint(True, r, 2, "", t + h / 3); assert not posted                # waits 30 min
        hint(True, r, 0, "", t + h / 2); hint(True, r, 1, "", t + 2 * h); hint(True, r, 1, "", t + 2.4 * h); assert not posted   # answered meanwhile: the clock restarts
        hint(True, r, 1, "", t + 4 * h); hint(True, r, 3, "", t + 9 * h); assert posted == [HINT] and hint_id("m") == "c1"   # once per Reel
        LOOKED.write_text('{"n": 1}'); hint(True, {**r, "ig_media": "n"}, 1, "", t); hint(True, {**r, "ig_media": "n"}, 1, "", t + 5 * h); assert len(posted) == 1   # the Mac saw it: no guide word
        hint(True, {**r, "brand": "archaeology", "ig_media": "z"}, 1, "", t); hint(True, {**r, "brand": "archaeology", "ig_media": "z"}, 1, "", t + 5 * h); assert len(posted) == 1
    finally: HINTS, LOOKED, call_once = keep
    print("selftest ok")


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else run("--go" in sys.argv)
