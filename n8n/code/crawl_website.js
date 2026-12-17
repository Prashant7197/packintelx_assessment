// Polite research crawler for ONE party's official website (runs once per item).
//
// Access policy:
//  * robots.txt is fetched first and honoured (Allow/Disallow, longest match, wildcards,
//    Crawl-delay). If robots.txt disallows a page it is skipped and recorded.
//  * No cookies, no credentials, no JS execution. 401/403/paywall/login pages are recorded as
//    "access restricted" and never retried or worked around.
//  * Same-site pages only, capped page count, >= 1 s between requests (or Crawl-delay),
//    per-request timeout and an overall time budget.
const { URL } = require('url'); // not a global in n8n's Code-node sandbox

const UA = 'PackIntelResearchBot/1.0 (competitive-analysis proof of concept; respects robots.txt)';
const MAX_PAGES = Math.min(Number($env.RESEARCH_MAX_PAGES_PER_COMPANY || 6), 10);
// Politeness delay between requests to the same site (Crawl-delay from robots.txt wins if larger).
const MIN_DELAY_MS = Math.max(Number($env.RESEARCH_REQUEST_DELAY_MS ?? 1000), 0);
const REQUEST_TIMEOUT_MS = 15000;
const BUDGET_MS = 90000;
const MAX_TEXT = 6000;
const helpers = this.helpers;
const started = Date.now();

const target = $json;
const research = {
  role: target.role,
  name: target.name,
  website: target.website,
  robots: 'not_checked',
  pages: [],
  skipped: [],
  errors: [],
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function decodeEntities(s) {
  return s
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;|&apos;/g, "'")
    .replace(/&#(\d+);/g, (_, n) => {
      const code = Number(n);
      return code > 0 && code < 0x110000 ? String.fromCodePoint(code) : ' ';
    })
    .replace(/&#x([0-9a-f]+);/gi, (_, h) => {
      const code = parseInt(h, 16);
      return code > 0 && code < 0x110000 ? String.fromCodePoint(code) : ' ';
    });
}

function extract(html) {
  const title = decodeEntities((html.match(/<title[^>]*>([\s\S]*?)<\/title>/i) || [])[1] || '')
    .replace(/\s+/g, ' ')
    .trim();
  const metaDesc = decodeEntities(
    (html.match(/<meta[^>]+name=["']description["'][^>]*content=["']([^"']*)["']/i) || [])[1] || '',
  ).trim();
  let body = html;
  const main = html.match(/<main[\s\S]*?<\/main>/i);
  if (main && main[0].length > 2000) body = main[0];
  const text = decodeEntities(
    body
      .replace(/<(script|style|noscript|svg|template|iframe)[\s\S]*?<\/\1>/gi, ' ')
      .replace(/<!--[\s\S]*?-->/g, ' ')
      .replace(/<\/(p|div|li|h[1-6]|section|article|tr|br)>/gi, '. ')
      .replace(/<[^>]+>/g, ' '),
  )
    .replace(/\s+/g, ' ')
    .replace(/(\.\s*){2,}/g, '. ')
    .replace(/([!?])\s*\.\s/g, '$1 ')
    .trim();
  const full = (metaDesc ? `${metaDesc}${/[.!?]$/.test(metaDesc) ? '' : '.'} ` : '') + text;
  return { title, text: full.slice(0, MAX_TEXT) };
}

function detectPrices(text) {
  const re =
    /(?:[$€£₹]\d[\d,]*(?:\.\d{1,2})?|\b\d[\d,]*(?:\.\d{1,2})?\s?(?:USD|EUR|GBP|INR)\b)(?:\s?(?:\/|per)\s?(?:user|seat|member|editor|month|mo|year|yr|annum))*/gi;
  return [...new Set((text.match(re) || []).map((p) => p.replace(/\s+/g, ' ').trim()))].slice(0, 25);
}

// ---------------------------------------------------------------- robots.txt
function parseRobots(txt) {
  const groups = [];
  let current = null;
  let lastWasAgent = false;
  for (const raw of txt.split(/\r?\n/)) {
    const line = raw.replace(/#.*$/, '').trim();
    if (!line) continue;
    const idx = line.indexOf(':');
    if (idx < 0) continue;
    const key = line.slice(0, idx).trim().toLowerCase();
    const value = line.slice(idx + 1).trim();
    if (key === 'user-agent') {
      if (!lastWasAgent) {
        current = { agents: [], rules: [], delay: null };
        groups.push(current);
      }
      current.agents.push(value.toLowerCase());
      lastWasAgent = true;
      continue;
    }
    lastWasAgent = false;
    if (!current) continue;
    if (key === 'allow' || key === 'disallow') current.rules.push({ allow: key === 'allow', path: value });
    if (key === 'crawl-delay' && Number.isFinite(Number(value))) current.delay = Number(value);
  }
  const mine = groups.filter((g) => g.agents.some((a) => a !== '*' && 'packintelresearchbot'.includes(a)));
  const chosen = mine.length ? mine : groups.filter((g) => g.agents.includes('*'));
  return {
    rules: chosen.flatMap((g) => g.rules),
    delay: chosen.map((g) => g.delay).find((d) => d !== null) ?? null,
  };
}

function ruleMatches(rulePath, path) {
  if (rulePath === '') return false;
  const anchored = rulePath.endsWith('$');
  const pattern = (anchored ? rulePath.slice(0, -1) : rulePath)
    .split('*')
    .map((s) => s.replace(/[.+?^${}()|[\]\\]/g, '\\$&'))
    .join('.*');
  return new RegExp('^' + pattern + (anchored ? '$' : '')).test(path);
}

function allowedByRobots(robots, url) {
  if (!robots) return true;
  const u = new URL(url);
  const path = u.pathname + u.search;
  let best = null;
  for (const r of robots.rules) {
    if (ruleMatches(r.path, path) && (!best || r.path.length > best.path.length || (r.path.length === best.path.length && r.allow))) {
      best = r;
    }
  }
  return !best || best.allow;
}

// ---------------------------------------------------------------- fetching
let lastRequestAt = 0;
let delayMs = MIN_DELAY_MS;

async function fetchUrl(url) {
  const wait = lastRequestAt + delayMs - Date.now();
  if (wait > 0) await sleep(wait);
  lastRequestAt = Date.now();
  return helpers.httpRequest({
    method: 'GET',
    url,
    headers: {
      'User-Agent': UA,
      Accept: 'text/html,application/xhtml+xml;q=0.9,text/plain;q=0.5',
      'Accept-Language': 'en',
    },
    returnFullResponse: true,
    ignoreHttpStatusErrors: true,
    timeout: REQUEST_TIMEOUT_MS,
    json: false,
  });
}

const RESTRICTED_PATH = /\/(login|log-in|signin|sign-in|sso|auth|account|checkout|paywall|subscribe)(\/|$|\?)/i;

const CATEGORY_PATTERNS = [
  ['pricing', /(pricing|plans|price|packages)/i],
  ['features', /(features|capabilit)/i],
  ['product', /(product|platform|overview|how-it-works|tour)/i],
  ['customers', /(customers|case-stud|stories|testimonials)/i],
  ['solutions', /(solutions|use-cases|industries|teams|enterprise)/i],
  ['about', /(about|company|mission)/i],
  ['blog', /(blog|news|press|newsroom)/i],
];
const CATEGORY_PRIORITY = ['pricing', 'features', 'product', 'customers', 'solutions', 'about', 'blog'];

function categorize(url, anchor) {
  const hay = `${new URL(url).pathname} ${anchor}`.toLowerCase();
  for (const [cat, re] of CATEGORY_PATTERNS) if (re.test(hay)) return cat;
  return null;
}

function sameSite(a, b) {
  const strip = (h) => h.replace(/^www\./, '');
  return strip(new URL(a).hostname) === strip(new URL(b).hostname);
}

async function fetchPage(url, category) {
  if (RESTRICTED_PATH.test(new URL(url).pathname)) {
    research.skipped.push({ url, reason: 'login/account page (not accessed)' });
    return null;
  }
  if (!allowedByRobots(robots, url)) {
    research.skipped.push({ url, reason: 'disallowed by robots.txt' });
    return null;
  }
  let res;
  try {
    res = await fetchUrl(url);
  } catch (e) {
    research.errors.push({ url, error: String(e.message || e).slice(0, 200) });
    return null;
  }
  const status = res.statusCode;
  const ctype = String((res.headers || {})['content-type'] || '');
  if (status === 401 || status === 402 || status === 403 || status === 407) {
    research.skipped.push({ url, reason: `access restricted (HTTP ${status}); not bypassed` });
    return null;
  }
  if (status === 429) {
    research.skipped.push({ url, reason: 'rate limited by site (HTTP 429); backing off' });
    delayMs = Math.max(delayMs, 5000);
    return null;
  }
  if (status >= 400) {
    research.skipped.push({ url, reason: `HTTP ${status}` });
    return null;
  }
  if (ctype && !/html|text\/plain/i.test(ctype)) {
    research.skipped.push({ url, reason: `unsupported content type ${ctype.split(';')[0]}` });
    return null;
  }
  const html = typeof res.body === 'string' ? res.body : String(res.body || '');
  const { title, text } = extract(html);
  if (text.length < 80) {
    research.skipped.push({ url, reason: 'no readable text (client-side rendered or empty)' });
    return { html, page: null };
  }
  const page = {
    url,
    category,
    title,
    text,
    prices: detectPrices(text),
    status,
    retrieved_at: new Date().toISOString(),
  };
  research.pages.push(page);
  return { html, page };
}

// ---------------------------------------------------------------- main
let robots = null;

async function main() {
  if (!target.website) {
    research.errors.push({ url: null, error: 'no website provided' });
    return;
  }

  const start = new URL(target.website);
  const basePath = start.pathname.replace(/\/$/, '');

  try {
    const robotsRes = await fetchUrl(`${start.origin}/robots.txt`);
    if (robotsRes.statusCode >= 200 && robotsRes.statusCode < 300 && typeof robotsRes.body === 'string') {
      robots = parseRobots(robotsRes.body);
      research.robots = 'honoured';
      if (robots.delay) delayMs = Math.min(Math.max(MIN_DELAY_MS, robots.delay * 1000), 10000);
    } else {
      research.robots = `absent (HTTP ${robotsRes.statusCode})`;
    }
  } catch (e) {
    research.robots = 'unreachable';
  }

  const home = await fetchPage(start.href, 'homepage');

  // Discover candidate pages from the landing page's links.
  const candidates = new Map(); // url -> {category, score}
  if (home && home.html) {
    const linkRe = /<a\b[^>]*?href\s*=\s*["']([^"'#]+)["'][^>]*>([\s\S]*?)<\/a>/gi;
    let m;
    while ((m = linkRe.exec(home.html)) !== null) {
      let abs;
      try {
        abs = new URL(decodeEntities(m[1]), start.href);
      } catch (e) {
        continue;
      }
      if (!/^https?:$/.test(abs.protocol) || !sameSite(abs.href, start.href)) continue;
      abs.hash = '';
      abs.search = '';
      const href = abs.href.replace(/\/$/, '');
      if (href === start.href.replace(/\/$/, '')) continue;
      const anchor = decodeEntities(m[2].replace(/<[^>]+>/g, ' ')).replace(/\s+/g, ' ').trim();
      const category = categorize(href, anchor);
      if (!category) continue;
      let score = 10 - CATEGORY_PRIORITY.indexOf(category);
      if (basePath && abs.pathname.startsWith(basePath)) score += 5; // product-specific sub-pages
      score -= abs.pathname.split('/').filter(Boolean).length * 0.5; // prefer shallow pages
      const prev = candidates.get(href);
      if (!prev || prev.score < score) candidates.set(href, { category, score });
    }
  }
  // Conventional locations as a fallback when links did not reveal them.
  for (const [cat, path] of [['pricing', '/pricing'], ['features', '/features'], ['about', '/about']]) {
    if (![...candidates.values()].some((c) => c.category === cat)) {
      const href = new URL((basePath || '') + path, start.origin).href;
      candidates.set(href, { category: cat, score: 1 });
    }
  }

  // Pick the best page per category first, then fill remaining slots by score.
  const sorted = [...candidates.entries()].sort((a, b) => b[1].score - a[1].score);
  const picked = [];
  const seenCats = new Set();
  for (const [url, c] of sorted) {
    if (!seenCats.has(c.category)) {
      picked.push([url, c.category]);
      seenCats.add(c.category);
    }
  }
  for (const [url, c] of sorted) {
    if (!picked.some(([u]) => u === url)) picked.push([url, c.category]);
  }

  for (const [url, category] of picked) {
    if (research.pages.length >= MAX_PAGES) break;
    if (Date.now() - started > BUDGET_MS) {
      research.skipped.push({ url, reason: 'time budget exhausted' });
      break;
    }
    await fetchPage(url, category);
  }
}

try {
  await main();
} catch (e) {
  // One unreachable/odd website must not abort the whole analysis.
  research.errors.push({ url: target.website, error: `crawler error: ${String(e.message || e).slice(0, 200)}` });
}
research.duration_ms = Date.now() - started;
return { json: { ...target, research } };
