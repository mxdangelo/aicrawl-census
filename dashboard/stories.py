"""The headline of each country page: the finding that sets that country apart.

Every story is a rule over the current snapshots of all countries. A rule
returns a dict (headline, dek, hero kind, hero sector) or None when the data no
longer supports it; the page then falls back to the sector that blocks most.
Numbers and ranks come from the data. Which angle a country gets is an
editorial call, recorded in RULES: a claim that stops holding in a later
snapshot drops out instead of printing a stale sentence.

Shares are of observable sites, like everywhere else on the site; the one
exception is the share of sites we could not read, which is of the sample.
"""
import charts
import pagedata

MIN = 15            # a sector smaller than this cannot carry a headline
UNREADABLE_MIN = 25  # % of a sector out of reach before it becomes the story


def _adj(country):
    return pagedata.COUNTRIES[country]["adj"]


def _ranked(agg):
    """Sectors large enough to rank, highest share first."""
    return agg[agg["tot"] >= MIN].sort_values(["pct", "n"], ascending=False)


def _block_by_country(pages, sector):
    """{country: row} for one sector, GPTBot blocked by name."""
    out = {}
    for code, page in pages.items():
        agg = _ranked(charts.block_share(page.facts))
        agg = agg[agg["sector"] == sector]
        if len(agg):
            out[code] = agg.iloc[0]
    return out


def _leads(country, values):
    """The country holds the highest value, alone."""
    return country in values and all(
        values[country] > v for c, v in values.items() if c != country)


def block_press(country, pages):
    """Germany: news and media block more than in any other country."""
    news = {c: r["pct"] for c, r in _block_by_country(pages, "news").items()}
    media = {c: r["pct"] for c, r in _block_by_country(pages, "media_lifestyle").items()}
    if not (_leads(country, news) and _leads(country, media)):
        return None
    low = min(news, key=news.get)
    return {
        "headline": (f"{news[country]:.0f}% of {_adj(country)} news sites block GPTBot "
                     f"by name, and {media[country]:.0f}% of media sites."),
        "dek": (f"Both are the highest shares of any country here. At the other end, "
                f"{_adj(low)} news sites: {news[low]:.0f}%."),
        "hero": "block", "sector": "news"}


def block_public(country, pages):
    """Spain: public bodies block, where elsewhere few do."""
    pa = _block_by_country(pages, "pa")
    others = [r["pct"] for c, r in pa.items() if c != country]
    if not others or not _leads(country, {c: r["pct"] for c, r in pa.items()}) \
            or pa[country]["n"] < 3:
        return None
    news = _block_by_country(pages, "news").get(country)
    cf = int(pa[country]["cf"])
    via = f" {cf} of the {int(pa[country]['n'])} only through Cloudflare’s rules." if cf else ""
    tail = f" News sites block at {news['pct']:.0f}%." if news is not None else ""
    return {
        "headline": (f"{int(pa[country]['n'])} of {int(pa[country]['tot'])} {_adj(country)} "
                     f"public bodies block GPTBot by name."),
        "dek": (f"In the other countries the share runs from {min(others):.0f}% to "
                f"{max(others):.0f}%.{via}{tail} Small numbers: read it as an indication."),
        "hero": "block", "sector": "pa"}


def offer_lead(country, pages):
    """Italy: llms.txt is most common here, led by one sector."""
    shares = {c: p.n_llms / p.n_observed for c, p in pages.items()}
    if not _leads(country, shares):
        return None
    row = _ranked(charts.offer_share(pages[country].sig)).iloc[0]
    n, plain = int(row["n"]), int(row["plain"])
    origin = "none with" if plain == n else f"{n - plain} with"
    return {
        "headline": (f"{row['sector_label']} leads llms.txt in "
                     f"{pagedata.COUNTRIES[country]['name']}: {n} of {int(row['tot'])} "
                     f"sites, {origin} a plugin signature."),
        "dek": (f"Across all sectors {100 * shares[country]:.1f}% of sites publish one, "
                f"the highest share of any country here."),
        "hero": "offer", "sector": row["sector"]}


def reserve_lead(country, pages):
    """France: far more sites reserve their rights than anywhere else."""
    mine = pages[country]
    others = max(p.n_reserve for c, p in pages.items() if c != country)
    if mine.n_reserve < 2 * max(others, 1):
        return None
    by = charts.reserve_by_sector(mine.reserved)
    return {
        "headline": (f"{mine.n_reserve} {_adj(country)} sites reserve their rights under "
                     f"TDMRep. No other country has more than {others}."),
        "dek": " · ".join(f"{sector} {int(n)}" for sector, n in by.items()) + ".",
        "hero": "reserve",
        "sector": _ranked(charts.reserve_share(mine.sig)).iloc[0]["sector"]}


def unreadable_sector(country, pages):
    """UK: a whole sector our crawler could not read."""
    tops = {c: _ranked(charts.unreadable_share(p.sig)).iloc[0] for c, p in pages.items()}
    row = tops[country]
    if row["pct"] < UNREADABLE_MIN or not _leads(
            country, {c: r["pct"] for c, r in tops.items()}):
        return None
    return {
        "headline": (f"{int(row['n'])} of {int(row['tot'])} {_adj(country)} "
                     f"{row['sector_label'].lower()} sites could not be read."),
        "dek": ("They refused our Italian address, failed to answer or sent us to another "
                "site. Every other figure for this sector rests on the sites that did "
                "answer."),
        "hero": "unreadable", "sector": row["sector"]}


RULES = {"IT": offer_lead, "FR": reserve_lead, "DE": block_press,
         "ES": block_public, "UK": unreadable_sector}


def block_default(country, pages):
    """Fallback: the sector that blocks GPTBot most."""
    agg = charts.block_share(pages[country].facts)
    top = charts.top_block_sector(pages[country].facts)
    overall = 100 * agg["n"].sum() / agg["tot"].sum()
    return {"headline": (f"{top['sector_label']} shuts AI crawlers out most: "
                         f"{top['pct']:.0f}% of its sites block GPTBot by name, against "
                         f"{overall:.1f}% across the sample."),
            "dek": "", "hero": "block", "sector": top["sector"]}


def choose(country, pages):
    """The country's own story, or the fallback when its rule no longer holds."""
    rule = RULES.get(country)
    return (rule and rule(country, pages)) or block_default(country, pages)


# hero kind -> (share builder, page attribute it reads, count title, base title,
#               CSV stem, caption)
HEROES = {
    "block": (charts.block_share, "facts", "Blocks GPTBot by name", "Sites observed",
              "block-by-sector",
              "Share of each sector’s observable sites that block GPTBot by name. The lighter "
              "end of a bar is sites that do so only through Cloudflare’s rules."),
    "offer": (charts.offer_share, "sig", "Publish llms.txt", "Sites observed",
              "llmstxt-share-by-sector",
              "Share of each sector’s observable sites that publish an llms.txt."),
    "reserve": (charts.reserve_share, "sig", "Reserve rights", "Sites observed",
                "tdmrep-share-by-sector",
                "Share of each sector’s observable sites that reserve rights through TDMRep."),
    "unreadable": (charts.unreadable_share, "sig", "Could not be read", "Sites in sample",
                   "unreadable-by-sector",
                   "Share of each sector’s sites in the sample that we could not read."),
}


def hero(story, page):
    """(chart, table, csv name, caption): the evidence for the headline."""
    build, source, count, base, stem, caption = HEROES[story["hero"]]
    agg = build(getattr(page, source))
    return (charts.share_bars(agg, story["sector"], count, base),
            charts.share_table(agg, count, base),
            f"{stem}-{page.country.lower()}.csv", caption)
