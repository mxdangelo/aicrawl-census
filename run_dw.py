"""Stage 5 — Data warehouse layer (star schema) on top of staging.

Usage: python run_dw.py
Three-layer architecture, per BI convention:
  source   — domains.csv + fetches (raw bodies/headers, provenance in `client`)
  staging  — files, verdicts, robots_meta, llms_meta, tdmrep_meta, site_meta
             (validated, typed, one grain each)
  DW       — dw_dim_domain, dw_dim_crawler, dw_fact_policy (this script)
The fact grain is domain × crawler; everything analytical joins on surrogate
keys. Rebuilt idempotently from staging on every run.
"""
import config
from censuslib import db, net

DDL = """
DROP TABLE IF EXISTS dw_fact_policy;
DROP TABLE IF EXISTS dw_dim_domain;
DROP TABLE IF EXISTS dw_dim_crawler;

CREATE TABLE dw_dim_crawler (
    crawler_key INTEGER PRIMARY KEY,
    crawler TEXT UNIQUE, operator TEXT, purpose TEXT
);
CREATE TABLE dw_dim_domain (
    domain_key INTEGER PRIMARY KEY,
    domain TEXT UNIQUE, sector TEXT,
    tier TEXT,                    -- pa only: central | regional | local
    cms TEXT, seo_plugin TEXT, cdn TEXT,
    observable INTEGER,           -- robots.txt reachable, served by this site
    unobservable_reason TEXT,     -- blocked | server_error | offsite | NULL when observable
    robots_present INTEGER, llms_present INTEGER,
    llms_full_present INTEGER, tdmrep_present INTEGER,
    llms_origin TEXT,             -- hand | generated | none
    llms_has_instructions INTEGER,
    ai_template_cluster TEXT, ai_cluster_size INTEGER
);
CREATE TABLE dw_fact_policy (
    domain_key INTEGER REFERENCES dw_dim_domain(domain_key),
    crawler_key INTEGER REFERENCES dw_dim_crawler(crawler_key),
    mentioned INTEGER, verdict TEXT, verdict_source TEXT,
    cloudflare_block INTEGER,     -- 1 = blocked by name only by Cloudflare's rules
    PRIMARY KEY (domain_key, crawler_key)
);
"""


def _mark_offsite(con):
    """Label why each unobservable site is out, then add the offsite ones: a
    robots.txt that ends on another site (a rebrand, or a geo-redirect to the
    site's Italian edition) was not this domain's own."""
    shielded_in = ",".join(str(s) for s in config.SHIELDED_STATUS)
    con.execute(f"""UPDATE dw_dim_domain SET unobservable_reason =
                      CASE WHEN (SELECT status >= 500 AND status NOT IN ({shielded_in})
                                 FROM fetches WHERE domain = dw_dim_domain.domain
                                   AND resource = 'robots')
                           THEN 'server_error' ELSE 'blocked' END
                    WHERE NOT COALESCE(observable, 0)""")
    rows = con.execute("""SELECT domain, final_url FROM fetches
                          WHERE resource = 'robots'""").fetchall()
    offsite = [d for d, url in rows if url and not net.same_site(d, url)]
    con.executemany("""UPDATE dw_dim_domain
                       SET observable = 0, robots_present = 0,
                           unobservable_reason = COALESCE(unobservable_reason, 'offsite')
                       WHERE domain = ?""", [(d,) for d in offsite])


def main():
    con = db.connect(config.DB_PATH)  # also adds columns older databases lack
    con.executescript(DDL)

    for crawler, (operator, purpose) in config.AI_CRAWLERS.items():
        con.execute(
            "INSERT INTO dw_dim_crawler (crawler, operator, purpose) "
            "VALUES (?,?,?)", (crawler, operator, purpose))

    shielded_in = ",".join(str(s) for s in config.SHIELDED_STATUS)
    con.execute(f"""
        INSERT INTO dw_dim_domain (domain, sector, tier, cms, seo_plugin, cdn,
            observable, robots_present, llms_present, llms_full_present,
            tdmrep_present, llms_origin, llms_has_instructions,
            ai_template_cluster, ai_cluster_size)
        SELECT s.domain, s.sector, s.tier, s.cms, s.seo_plugin, s.cdn,
            -- A 5xx is no policy: RFC 9309 has crawlers treat it as a full
            -- disallow, but the site declared nothing we could read.
            (SELECT status NOT IN ({shielded_in}) AND status < 500 FROM fetches
              WHERE domain=s.domain AND resource='robots')
              -- a challenge page served with a 200 is a block as well
              AND COALESCE((SELECT reason != 'challenge' FROM files
                            WHERE domain=s.domain AND resource='robots'), 1),
            COALESCE((SELECT present FROM files
                      WHERE domain=s.domain AND resource='robots'), 0),
            COALESCE((SELECT present FROM files
                      WHERE domain=s.domain AND resource='llms'), 0),
            COALESCE((SELECT present FROM files
                      WHERE domain=s.domain AND resource='llms_full'), 0),
            -- files gates the *_meta tables: they may hold rows of files
            -- that have since disappeared (databases parsed before the fix).
            -- reserving, not merely present: the file must say
            -- tdm-reservation 1 for its widest location
            COALESCE((SELECT (t.valid=1 AND t.reservation_root=1
                              AND COALESCE(f.present, 0)=1)
                             OR t.via_header=1 OR t.via_meta=1
                      FROM tdmrep_meta t LEFT JOIN files f
                        ON f.domain=t.domain AND f.resource='tdmrep'
                      WHERE t.domain=s.domain), 0),
            CASE
              WHEN COALESCE((SELECT valid FROM llms_meta WHERE domain=s.domain), 0)=0
                   OR COALESCE((SELECT present FROM files
                                WHERE domain=s.domain AND resource='llms'), 0)=0
                THEN 'none'
              WHEN (SELECT signatures != ''
                        OR COALESCE(full_similarity,0) >= 0.9
                    FROM llms_meta WHERE domain=s.domain)
                THEN 'generated' ELSE 'hand' END,
            COALESCE((SELECT has_instructions FROM llms_meta
                      WHERE domain=s.domain), 0),
            (SELECT cluster_id FROM clusters WHERE domain=s.domain),
            (SELECT cluster_size FROM clusters WHERE domain=s.domain)
        FROM site_meta s""")
    _mark_offsite(con)

    # An unobservable site has no verdict: whatever run_parse derived from a
    # block page or another site's robots.txt is replaced, so it can never be
    # counted as "allowed".
    con.execute("""
        INSERT INTO dw_fact_policy
        SELECT d.domain_key, c.crawler_key,
               CASE WHEN d.observable THEN v.mentioned END,
               CASE WHEN d.observable THEN v.verdict END,
               CASE WHEN d.observable THEN v.source ELSE 'unobservable' END,
               CASE WHEN d.observable THEN v.cloudflare_block END
        FROM verdicts v
        JOIN dw_dim_domain d ON d.domain = v.domain
        JOIN dw_dim_crawler c ON c.crawler = v.crawler""")

    con.commit()
    for t in ("dw_dim_crawler", "dw_dim_domain", "dw_fact_policy"):
        n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        print(f"  {t}: {n} rows")
    # smoke: a BI-style query through the star only
    print("\nBI smoke query — blocked share by sector x purpose (top 5):")
    for r in con.execute("""
        SELECT d.sector, c.purpose,
               ROUND(100.0 * SUM(f.verdict='blocked' AND f.verdict_source='specific')
                     / COUNT(*), 1) pct
        FROM dw_fact_policy f
        JOIN dw_dim_domain d USING (domain_key)
        JOIN dw_dim_crawler c USING (crawler_key)
        WHERE c.purpose IN ('training','search')
        GROUP BY d.sector, c.purpose ORDER BY pct DESC LIMIT 5"""):
        print(f"  {r[0]} / {r[1]}: {r[2]}%")


if __name__ == "__main__":
    main()
