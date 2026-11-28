// GET /api/jobs: everything the page needs in one response (cached at Vercel's edge for 60 s).
const { sb, sbAll } = require("./_lib");

const COLS = "id,platform,platform_id,title,company,url,location,area,address,salary,work_type," +
  "company_url,description,posted_at,posted_precision,roles,resume,emails,phones,dedupe_key," +
  "first_seen,experience,is_active,hidden_reason";
const RANK = { JobStreet: 0, Kalibrr: 1, Indeed: 2, LinkedIn: 3 };
const quote = (s) => '"' + s.replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"';

// Every job she saved or marked applied, whatever its age, whether it is hidden or the ad
// was taken down: the feed only holds the last 15 days, and her lists must not shrink.
// One card per dedupe_key (active copy first, then the same platform order as the feed).
async function markedJobs() {
  const keys = (await sb("/job_status?select=dedupe_key&or=(saved.is.true,applied.is.true)"))
    .map((m) => m.dedupe_key);
  const rows = [];
  for (let i = 0; i < keys.length; i += 80) {
    const inList = encodeURIComponent(`(${keys.slice(i, i + 80).map(quote).join(",")})`);
    rows.push(...(await sbAll(`/postings?select=${COLS}&dedupe_key=in.${inList}`)));
  }
  const by = new Map();
  for (const r of rows) (by.get(r.dedupe_key) || by.set(r.dedupe_key, []).get(r.dedupe_key)).push(r);
  return [...by.values()].map((copies) => {
    copies.sort((a, b) => (b.is_active - a.is_active) || ((RANK[a.platform] ?? 9) - (RANK[b.platform] ?? 9))
      || String(b.posted_at || "").localeCompare(String(a.posted_at || "")));
    const [m, ...rest] = copies;
    return {
      ...m, roles: m.roles || [], description: (m.description || "").slice(0, 6000),
      also_on: rest.map((o) => ({ platform: o.platform, url: o.url })),
    };
  });
}

module.exports = async (req, res) => {
  try {
    const [jobs, hidden, counts, sources, meta, marked] = await Promise.all([
      sbAll("/feed?select=*&order=posted_at.desc.nullslast"),
      sbAll("/hidden?select=*&order=posted_at.desc.nullslast"),
      sb("/hidden_counts?select=*"),
      sb("/source_status?select=*"),
      sb("/meta?key=eq.config&select=value"),
      markedJobs(),
    ]);
    const cfg = (meta[0] && meta[0].value) || { roles: {}, areas: [], links: [] };
    const okTimes = sources.map((s) => s.last_ok_at).filter(Boolean).sort();
    res.setHeader("Cache-Control", "public, s-maxage=60, stale-while-revalidate=600");
    res.status(200).json({
      generated_at: okTimes[okTimes.length - 1] || null,
      sources: Object.fromEntries(sources.map((s) => [s.source, {
        ok: s.ok !== false, at: s.last_ok_at, running: s.finished_at == null, error: s.error || "",
      }])),
      hidden_counts: Object.fromEntries(counts.map((c) => [c.hidden_reason, c.n])),
      roles: cfg.roles,
      areas: cfg.areas,
      links: cfg.links,
      jobs,
      hidden: hidden.map((h) => ({ ...h, roles: h.roles || [] })),
      marked,
    });
  } catch (e) {
    res.status(500).json({ error: String(e.message || e) });
  }
};
