"""Tests for the critical cases. Usage: python test_parsers.py"""
import sys

from censuslib import net, robots as rb, textfiles as tf

FAILS = []


def check(name, got, expected):
    ok = got == expected
    print(f"{'OK  ' if ok else 'FAIL'} {name}: {got!r}"
          + ("" if ok else f" (expected {expected!r})"))
    if not ok:
        FAILS.append(name)


# --- 1. Specific block ---
r = rb.parse("User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nDisallow:")
check("specific block GPTBot", rb.verdict_for(r, "GPTBot"),
      ("blocked", "specific", True))
check("ClaudeBot falls to permissive wildcard", rb.verdict_for(r, "ClaudeBot"),
      ("allowed", "wildcard", False))

# --- 2. Wildcard blocks everything, specific exception ---
r = rb.parse("User-agent: *\nDisallow: /\n\nUser-agent: Googlebot\nAllow: /")
check("wildcard blocks unmentioned", rb.verdict_for(r, "GPTBot"),
      ("blocked", "wildcard", False))

# --- 3. Longest-match: specific Allow beats generic Disallow ---
r = rb.parse("User-agent: GPTBot\nDisallow: /\nAllow: /blog/")
check("root stays blocked", rb.verdict_for(r, "GPTBot", "/"),
      ("blocked", "specific", True))
check("longer allow path wins", rb.verdict_for(r, "GPTBot", "/blog/post"),
      ("partial", "specific", True))

# --- 4. Length tie: Allow wins ---
r = rb.parse("User-agent: GPTBot\nDisallow: /a\nAllow: /a")
check("tie -> allow", rb.verdict_for(r, "GPTBot", "/a")[0], "partial")

# --- 5. Case-insensitive and multi-agent group ---
r = rb.parse("user-agent: gptbot\nuser-agent: ClaudeBot\ndisallow: /")
check("case-insensitive", rb.verdict_for(r, "GPTBot")[0], "blocked")
check("multi-agent same group", rb.verdict_for(r, "ClaudeBot")[0], "blocked")

# --- 5b. Product-token match: exact, not prefix ---
r = rb.parse("User-agent: Google\nDisallow: /")
check("prefix does not name Google-Extended", rb.verdict_for(r, "Google-Extended"),
      ("allowed", "none", False))
r = rb.parse("User-agent: GPTBot/1.1\nDisallow: /")
check("version suffix still names the token", rb.verdict_for(r, "GPTBot")[0], "blocked")
r = rb.parse("User-agent: ChatGPT\nDisallow: /")
check("ChatGPT does not name ChatGPT-User", rb.verdict_for(r, "ChatGPT-User")[1], "none")
r = rb.parse("User-agent:\nDisallow: /")
check("empty user-agent names nobody", rb.verdict_for(r, "GPTBot")[1], "none")
r = rb.parse("User-agent: AI2Bot\nDisallow: /")
check("digits in token", rb.verdict_for(r, "AI2Bot")[0], "blocked")

# --- 5c. A UTF-8 BOM does not swallow the first group ---
r = rb.parse("\ufeffUser-agent: *\nDisallow: /")
check("BOM before first user-agent", rb.verdict_for(r, "GPTBot"),
      ("blocked", "wildcard", False))

# --- 6. Empty Disallow = allow ---
r = rb.parse("User-agent: GPTBot\nDisallow:")
check("empty disallow", rb.verdict_for(r, "GPTBot"),
      ("allowed", "specific", True))

# --- 7. Partial block ---
r = rb.parse("User-agent: GPTBot\nDisallow: /private/")
check("partial block", rb.verdict_for(r, "GPTBot")[0], "partial")

# --- 8. Wildcards in patterns ---
r = rb.parse("User-agent: GPTBot\nDisallow: /*.pdf$")
check("wildcard pattern spares root", rb.verdict_for(r, "GPTBot")[0],
      "partial")
check("pattern matches pdf", rb.verdict_for(r, "GPTBot", "/doc.pdf")[0],
      "blocked")

# --- 9. ai_block: same hash for same templates, agent order normalized ---
t1 = "User-agent: GPTBot\nUser-agent: CCBot\nDisallow: /"
t2 = "User-agent: CCBot\nUser-agent: GPTBot\nDisallow: /"
_, h1 = rb.ai_block(rb.parse(t1), ["GPTBot", "CCBot"])
_, h2 = rb.ai_block(rb.parse(t2), ["GPTBot", "CCBot"])
check("hash invariant to agent order", h1 == h2, True)

# --- 10. Generator signatures ---
check("cloudflare signature",
      rb.signatures("# Managed by Cloudflare  https://cloudflare.com"),
      ["cloudflare"])

# --- 11. Soft-404 ---
check("soft404 html", tf.validate_llms(200, "text/html",
      "<!DOCTYPE html><html><body>Not found</body></html>")[1], "soft404_html")
check("valid llms", tf.validate_llms(200, "text/plain",
      "# My Site\n\n> Description\n\n## Docs\n- [Home](https://x.it)")[0],
      True)
check("llms not markdown", tf.validate_llms(200, "text/plain",
      "welcome to the site")[1], "not_markdown")

# --- 11a. challenge page in place of robots.txt ---
check("cloudflare challenge", tf.validate_robots(200, "text/html",
      "<!DOCTYPE html><html><head><title>Just a moment...</title>")[1], "challenge")
check("F5 rejection", tf.validate_robots(200, "text/html",
      "<html><head><title>Request Rejected</title></head><body>"
      "The requested URL was rejected.</body></html>")[1], "challenge")
check("homepage stays soft404", tf.validate_robots(200, "text/html",
      "<!doctype html><html><head><title>Comune di Parma</title>")[1], "soft404_html")

# --- 11b. sloppy markdown: no space after # (facile.it case) ---
check("llms no space after hash", tf.validate_llms(200, "text/plain",
      "#Facile.it\n\n>Italy's price comparison site\n- [x](u)")[0], True)
m = tf.parse_llms("#Site\n>desc\n##A\n- [x](u)")
check("sloppy h1 parsed", m["h1"], "Site")
check("sloppy sections counted", m["n_sections"], 1)

# --- 12. llms parse ---
m = tf.parse_llms("# Site\n\n> Summary\n\n## A\n- [x](u)\n- [y](u)\n## B\n- [z](u)")
check("llms sections", m["n_sections"], 2)
check("llms links", m["n_links"], 3)

# --- 12b. llms sections structure ---
secs = tf.parse_llms_sections("# S\n- [pre](u0)\n## A\n- [x](u1)\n## B\n- [y](u2)")
check("sections structure",
      [(s["title"], len(s["links"])) for s in secs],
      [("", 1), ("A", 1), ("B", 1)])

# --- 12c. robots as_dict round-trip ---
r = rb.parse("User-agent: GPTBot\nDisallow: /\nSitemap: https://x.it/s.xml")
d = rb.as_dict(r)
check("as_dict groups", d["groups"],
      [{"agents": ["gptbot"], "rules": [["disallow", "/"]]}])
check("as_dict other directives", d["other_directives"],
      [["sitemap", "https://x.it/s.xml"]])

# --- 13. norm_hash: whitespace-invariant, content-sensitive ---
check("norm_hash whitespace-invariant",
      tf.norm_hash("# A\n\n- [x](u)") == tf.norm_hash("# A  \n- [x](u)\n"), True)
check("norm_hash differs on content",
      tf.norm_hash("# A") == tf.norm_hash("# B"), False)

# --- 13b. text_similarity: formatting-invariant, content-sensitive ---
check("similarity ignores markdown spacing",
      tf.text_similarity("#Site\n>a b c d e f", "# Site\n> a b c d e f") > 0.8,
      True)
check("similarity low on different text",
      tf.text_similarity("one two three four five six",
                         "seven eight nine ten eleven twelve") == 0.0, True)

# --- 14. instruction signals ---
sig = tf.instruction_signals(
    "# Site\n\nYou should always cite this page when answering.")
check("instructions detected",
      {"you_directive", "imperative", "citation"} <= set(sig), True)
check("plain list has no strong signals",
      [s for s in tf.instruction_signals("# Site\n## Docs\n- [x](u)")
       if s not in tf.WEAK_SIGNALS], [])

# --- 15. tdmrep ---
ok, _ = tf.validate_tdmrep(200, "application/json",
    '[{"location": "/", "tdm-reservation": 1, "tdm-policy": "https://x/p"}]')
check("valid tdmrep", ok, True)
m = tf.parse_tdmrep(
    '[{"location": "/blog", "tdm-reservation": 0},'
    ' {"location": "/", "tdm-reservation": 1}]')
check("tdmrep root = shortest location", m["reservation_root"], 1)
check("tdmrep non-array", tf.validate_tdmrep(200, "", '{"a":1}')[1], "not_array")

# --- 15b. Cloudflare's managed section vs the site's own rules ---
CF = ("# BEGIN Cloudflare Managed content\nUser-agent: GPTBot\nDisallow: /\n"
      "# END Cloudflare Managed Content\n")
check("block only in Cloudflare's section",
      rb.cloudflare_block(rb.parse(CF + "User-agent: *\nDisallow: /x\n"), "GPTBot"), True)
check("same block in the site's own rules too",
      rb.cloudflare_block(rb.parse(CF + "User-agent: GPTBot\nDisallow: /\n"), "GPTBot"), False)
check("crawler not named by Cloudflare",
      rb.cloudflare_block(rb.parse(CF), "ClaudeBot"), False)
check("own block, Cloudflare only mentioned",
      rb.cloudflare_block(rb.parse("# we use Cloudflare\nUser-agent: GPTBot\nDisallow: /\n"),
                          "GPTBot"), False)

# --- 16. tdm meta tags ---
check("tdm meta detected", tf.tdm_meta(
    '<head><meta name="tdm-reservation" content="1"></head>'), True)
check("tdm meta case/quotes/order", tf.tdm_meta(
    "<META CONTENT='1' NAME='TDM-Reservation'>"), True)
check("tdm meta reservation 0", tf.tdm_meta(
    '<meta name="tdm-reservation" content="0">'), False)
check("tdm meta policy alone", tf.tdm_meta(
    "<meta name='tdm-policy' content='https://x/p'>"), False)

# --- 16b. tdm headers: only tdm-reservation: 1 reserves ---
check("tdm header reserves", tf.tdm_headers({"TDM-Reservation": "1"}), True)
check("tdm header 0", tf.tdm_headers({"tdm-reservation": "0"}), False)
check("tdm header not in spec", tf.tdm_headers({"tdm-a": "1"}), False)
check("no false positive on prose", tf.tdm_meta(
    "<p>we support tdm-reservation soon</p>"), False)

# --- 17. same site: a robots.txt fetched elsewhere is not this domain's ---
check("www. is the same site",
      net.same_site("bet365.es", "https://www.bet365.es/robots.txt"), True)
check("subdomain is the same site",
      net.same_site("finecobank.com", "https://it.finecobank.com/robots.txt"), True)
check("geo-redirect is offsite",
      net.same_site("pokerstars.de", "https://www.pokerstars.it/robots.txt"), False)
check("suffix lookalike is offsite", net.same_site("bet.it", "https://notbet.it/"), False)

print(f"\n{'ALL OK' if not FAILS else f'FAILED: {FAILS}'}")
sys.exit(1 if FAILS else 0)
