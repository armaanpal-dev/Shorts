const seeds = [
  ['Practical AI for everyday work', 'AI tools productivity tutorials', 'Practical AI Guide', 'Simple AI workflows, tool demos, and honest tests that help people save time at work.'],
  ['Small-space gardening', 'balcony gardening small spaces beginners', 'The Small Space Garden', 'Grow useful plants in a small space with beginner-friendly projects and seasonal tips.'],
  ['Budget home cooking', 'budget home cooking easy meals', 'The Budget Kitchen', 'Affordable meals, practical cooking skills, and simple recipes for everyday life.'],
  ['Repair and reuse at home', 'home repair reuse beginner projects', 'Fix and Reuse', 'Approachable repair and reuse projects that help everyday items last longer.'],
  ['Digital skills for beginners', 'digital skills tutorials beginners', 'Digital Skills Made Simple', 'Clear, step-by-step digital skills tutorials for people starting from scratch.']
];

function ideas(interest) {
  if (!interest) return seeds;
  const short = interest.slice(0, 42).replace(/[\s.,-]+$/, '');
  return [
    [`${interest} for beginners`, `${interest} beginner guide tutorials`, `${short} Made Simple`, `Beginner-friendly ${interest} guides, clear explanations, and practical first steps.`],
    [`Budget-friendly ${interest}`, `${interest} budget affordable tips`, `${short} on a Budget`, `Useful ${interest} ideas and projects that work with a smaller budget.`],
    [`${interest} tools and techniques`, `${interest} tools techniques how to`, `The ${short} Toolkit`, `Hands-on ${interest} tutorials, tool comparisons, and repeatable workflows.`],
    [`${interest} explained`, `${interest} questions explained how it works`, `${short} Explained`, `Straightforward answers to common ${interest} questions, with examples you can use.`]
  ];
}

function unescapeXML(value) {
  return value.replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, '$1').replace(/&#(x[0-9a-f]+|\d+);|&(amp|lt|gt|quot|apos);/gi, (all, number, named) => {
    if (named) return {amp:'&',lt:'<',gt:'>',quot:'"',apos:"'"}[named.toLowerCase()];
    const n = number[0].toLowerCase() === 'x' ? parseInt(number.slice(1), 16) : parseInt(number, 10);
    return n > 0 && n <= 0x10ffff ? String.fromCodePoint(n) : '';
  });
}

function field(item, name) {
  const match = item.match(new RegExp(`<${name}(?:\\s[^>]*)?>([\\s\\S]*?)<\\/${name}>`, 'i'));
  return match ? unescapeXML(match[1]).trim() : '';
}

function parseFeed(xml) {
  return [...xml.matchAll(/<item(?:\s[^>]*)?>([\s\S]*?)<\/item>/gi)].slice(0, 8).map(([, item]) => {
    const title = field(item, 'title').replace(/\s+/g, ' ').slice(0, 180);
    const url = field(item, 'link');
    let host;
    try { const parsed = new URL(url); if (parsed.protocol !== 'https:') return null; host = parsed.hostname; } catch { return null; }
    const date = field(item, 'pubDate');
    return title && host ? {title, url, source:field(item, 'source').slice(0, 80) || host,
      date:date && !Number.isNaN(Date.parse(date)) ? new Date(date).toISOString().slice(0, 10) : null} : null;
  }).filter(Boolean);
}

function relevant(item, interest, niche) {
  const title = item.title.toLowerCase();
  const gardening = /\bgardening\b|\bplanting\b|\bhorticultur\w*\b|\bgarden(?:s|er|ers)?\s+(?:tips|tools|beds|soil|plants|ideas|design|projects|guide|vegetables)\b|\b(?:grow|growing)\s+(?:tomatoes|vegetables|herbs|plants|flowers)\b/i;
  if (interest.toLowerCase().includes('garden') || niche === 'Small-space gardening') return gardening.test(title);
  if (!interest) {
    const groups = [/\bai\b.*\b(tools?|work|productivity|automation|tutorial|guide|business)\b|\b(tools?|work|productivity|automation|tutorial|guide|business)\b.*\bai\b|artificial intelligence.*\b(tools?|work|business)\b/i,
      /garden|plant|balcony/i, /cook|recipe|meal|kitchen/i, /repair|reuse|fixing|fix it/i,
      /digital skills|computer (skills|basics|tutorial)|software (tutorial|beginner|skills)|learn (computers|technology)/i];
    const group = seeds.findIndex(seed => seed[0] === niche);
    return groups[group]?.test(title) || false;
  }
  const tokens = interest.toLowerCase().split(/\W+/).filter(word => word && !['the','for','with','home','and'].includes(word));
  return tokens.some(word => {
    const stem = word.length > 4 ? word.replace(/(ing|ed|s)$/,'').slice(0, 5) : word;
    return stem.length <= 2 ? new RegExp(`(^|\\W)${stem}(\\W|$)`, 'i').test(title) : title.includes(stem);
  });
}

async function fetchFeed(kind, query) {
  const url = kind === 'news'
    ? `https://news.google.com/rss/search?${new URLSearchParams({q:query + ' when:30d', hl:'en-US', gl:'US', ceid:'US:en'})}`
    : `https://www.bing.com/search?${new URLSearchParams({q:query, format:'rss'})}`;
  try {
    const response = await fetch(url, {signal:AbortSignal.timeout(5000), headers:{'User-Agent':'ShortlistChannelResearch/1.0'}});
    if (!response.ok || Number(response.headers.get('content-length') || 0) > 1000000) return [];
    const body = await response.text();
    return body.length <= 1000000 ? parseFeed(body) : [];
  } catch { return []; }
}

async function scan(interest) {
  const topics = ideas(interest);
  const feeds = await Promise.all(topics.flatMap(topic => ['news', 'web'].map(kind => fetchFeed(kind, topic[1]))));
  const rows = topics.map(([niche, , channel_title, description], index) => {
    const news = feeds[index * 2].filter(item => relevant(item, interest, niche));
    const web = feeds[index * 2 + 1].filter(item => relevant(item, interest, niche));
    const seen = new Set();
    const sources = [...web, ...news].filter(item => {
      const key = item.title.toLowerCase() + '|' + item.url;
      if (seen.has(key)) return false;
      seen.add(key); return true;
    }).slice(0, 4);
    return {niche, channel_title:channel_title.slice(0, 100), description,
      recent_articles:news.length, web_results:web.length, sources};
  });
  if (!rows.some(row => row.recent_articles || row.web_results)) return null;
  rows.sort((a, b) => (b.recent_articles * 2 + b.web_results) - (a.recent_articles * 2 + a.web_results));
  return {checked_at:new Date().toISOString(),
    method:'Sampled recent Google News and Bing web search RSS results in English. Result counts show coverage in these feeds, not audience demand, competition, or predicted views.',
    recommendation:rows[0], alternatives:rows.slice(1)};
}

module.exports = async function handler(req, res) {
  res.setHeader('Cache-Control', 'no-store');
  res.setHeader('X-Content-Type-Options', 'nosniff');
  if (req.method !== 'POST') return res.status(405).json({error:'Use POST.'});
  const interest = req.body?.interest;
  if (typeof interest !== 'string' || interest.length > 80 || /[\r\n<>]/.test(interest))
    return res.status(400).json({error:'Interest must be a single line of at most 80 characters.'});
  const result = await scan(interest.trim().replace(/\s+/g, ' '));
  if (!result) return res.status(503).json({error:'Live web research is unavailable right now. Please try again later.'});
  return res.status(200).json(result);
};

module.exports.parseFeed = parseFeed;
module.exports.scan = scan;
module.exports.relevant = relevant;
