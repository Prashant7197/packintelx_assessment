// Merge Tavily search results (one response per party, same order) into each party's research.
const crawled = $('Crawl Official Website').all();
const responses = $input.all();

return crawled.map((item, i) => {
  const res = (responses[i] && responses[i].json) || {};
  const research = { ...item.json.research };
  if (res.error) {
    research.search = { status: 'failed', error: String(res.error.message || res.error).slice(0, 200), results: [] };
  } else {
    research.search = {
      status: 'ok',
      results: (res.results || []).slice(0, 5).map((r) => ({
        url: r.url,
        title: String(r.title || '').slice(0, 300),
        content: String(r.content || '').slice(0, 2000),
      })),
    };
  }
  return { json: { ...item.json, research } };
});
