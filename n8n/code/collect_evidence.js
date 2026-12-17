// Normalise all research into a single, citable evidence list (S1, S2, ...).
// Each evidence item records: source URL, company, research category, extracted text,
// detected prices and retrieval timestamp.
const req = $('Verify Signature & Payload').first().json.request;
const parties = $input.all().map((i) => i.json);
const now = new Date().toISOString();

const evidence = [];
const summary = {};
let n = 0;

for (const p of parties) {
  const r = p.research || {};
  const pages = r.pages || [];
  const search = (r.search && r.search.results) || [];
  for (const page of pages) {
    evidence.push({
      id: `S${++n}`,
      company_role: p.role,
      company_name: p.name,
      category: page.category,
      source_type: 'official_website',
      url: page.url,
      title: page.title || '',
      extracted_text: page.text,
      detected_prices: page.prices || [],
      retrieved_at: page.retrieved_at,
    });
  }
  for (const s of search) {
    if (!s.url || !s.content) continue;
    evidence.push({
      id: `S${++n}`,
      company_role: p.role,
      company_name: p.name,
      category: 'search_result',
      source_type: 'web_search',
      url: s.url,
      title: s.title || '',
      extracted_text: s.content,
      detected_prices: [],
      retrieved_at: now,
    });
  }
  summary[p.role] = {
    name: p.name,
    website: p.website,
    robots: r.robots,
    pages_collected: pages.length,
    search_results: search.length,
    search_status: r.search ? r.search.status : 'disabled',
    skipped: (r.skipped || []).slice(0, 20),
    errors: (r.errors || []).slice(0, 10),
    duration_ms: r.duration_ms || null,
  };
}

const missing = parties.filter((p) => !evidence.some((e) => e.company_role === p.role)).map((p) => p.name);
const sufficient = evidence.length > 0;

return [
  {
    json: {
      request: req,
      evidence,
      research_summary: { parties: summary, evidence_count: evidence.length, parties_without_evidence: missing },
      sufficient,
      failure_reason: sufficient
        ? null
        : 'No public information could be collected for any of the companies (sites unreachable, blocked by robots.txt or access-restricted).',
    },
  },
];
