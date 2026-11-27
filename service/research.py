"""Small, source-linked public web scan for channel ideas."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlparse
import re
import xml.etree.ElementTree as ET

import requests


SEEDS = [
    ('Practical AI for everyday work', 'AI tools productivity tutorials', 'Practical AI Guide', 'Simple AI workflows, tool demos, and honest tests that help people save time at work.'),
    ('Small-space gardening', 'balcony gardening small spaces beginners', 'The Small Space Garden', 'Grow useful plants in a small space with beginner-friendly projects and seasonal tips.'),
    ('Budget home cooking', 'budget home cooking easy meals', 'The Budget Kitchen', 'Affordable meals, practical cooking skills, and simple recipes for everyday life.'),
    ('Repair and reuse at home', 'home repair reuse beginner projects', 'Fix and Reuse', 'Approachable repair and reuse projects that help everyday items last longer.'),
    ('Digital skills for beginners', 'digital skills tutorials beginners', 'Digital Skills Made Simple', 'Clear, step-by-step digital skills tutorials for people starting from scratch.'),
]


class ResearchUnavailable(RuntimeError):
    pass


def candidates(interest):
    if not interest:
        return SEEDS
    topic = interest.strip()
    short = topic[:42].strip(' -.,')
    return [
        (f'{topic} for beginners', f'{topic} beginner guide tutorials', f'{short} Made Simple', f'Beginner-friendly {topic} guides, clear explanations, and practical first steps.'),
        (f'Budget-friendly {topic}', f'{topic} budget affordable tips', f'{short} on a Budget', f'Useful {topic} ideas and projects that work with a smaller budget.'),
        (f'{topic} tools and techniques', f'{topic} tools techniques how to', f'The {short} Toolkit', f'Hands-on {topic} tutorials, tool comparisons, and repeatable workflows.'),
        (f'{topic} explained', f'{topic} questions explained how it works', f'{short} Explained', f'Straightforward answers to common {topic} questions, with examples you can use.'),
    ]


def feed_items(xml, limit=8):
    root = ET.fromstring(xml)
    result = []
    for item in root.findall('./channel/item')[:limit]:
        title = ' '.join((item.findtext('title') or '').split())
        link = (item.findtext('link') or '').strip()
        host = urlparse(link).hostname or ''
        if not title or not link.startswith('https://') or not host:
            continue
        published = item.findtext('pubDate') or ''
        try:
            date = parsedate_to_datetime(published).astimezone(timezone.utc).date().isoformat()
        except (TypeError, ValueError, OverflowError):
            date = None
        source = item.find('source')
        result.append({'title': title[:180], 'url': link, 'source': (source.text or '').strip()[:80] if source is not None else host, 'date': date})
    return result


def fetch_feed(kind, query, market='US', language='en'):
    if kind == 'news':
        url = 'https://news.google.com/rss/search?' + urlencode({'q': query + ' when:30d', 'hl': language+'-'+market, 'gl': market, 'ceid': market+':'+language})
    else:
        url = 'https://www.bing.com/search?' + urlencode({'q': query, 'format': 'rss'})
    response = requests.get(url, timeout=5, headers={'User-Agent': 'ShortlistChannelResearch/1.0'})
    response.raise_for_status()
    if len(response.content) > 1_000_000:
        raise ValueError('Search feed is too large.')
    return feed_items(response.content)


def clip_evidence(title):
    """Bounded international search coverage; source IDs are assigned locally."""
    query = ' '.join(str(title).split())[:180]
    markets = [('US', 'en'), ('IN', 'en'), ('GB', 'en'), ('IN', 'hi'), ('BR', 'pt'), ('MX', 'es')]
    result = {'status':'unavailable', 'checked_at':datetime.now(timezone.utc).isoformat(timespec='seconds'),
              'query':query, 'markets':[], 'sources':[], 'warnings':[],
              'method':'Sampled Google News results from six market/language editions and Bing web RSS. Headlines and links only; articles are not read. Coverage is not worldwide demand or a prediction of views.'}
    if not query:
        result['warnings'].append('No source topic was available for current research.')
        return result
    tasks = [('news', market, language) for market, language in markets] + [('web','US','en')]
    seen = set()
    succeeded = 0
    with ThreadPoolExecutor(max_workers=7) as pool:
        futures = {pool.submit(fetch_feed, kind, query, market, language):(kind,market,language) for kind,market,language in tasks}
        for future in as_completed(futures):
            kind, market, language = futures[future]
            try:
                items = future.result()
            except (requests.RequestException, ET.ParseError, ValueError, OSError):
                result['warnings'].append(f'{kind.title()} research was unavailable for {market}/{language}.')
                continue
            succeeded += 1
            result['markets'].append({'kind':kind, 'country':market, 'language':language, 'results':len(items)})
            for item in [item for item in items if clip_source_relevant(item,query)][:3]:
                if item['url'] in seen:
                    continue
                seen.add(item['url'])
                result['sources'].append({**item, 'country':market, 'language':language})
    # Stable order makes source IDs reproducible despite concurrent requests.
    result['sources'].sort(key=lambda s:(s['country'],s['language'],s['url']))
    result['sources'] = [dict(item, id=f'source-{i+1}') for i,item in enumerate(result['sources'][:18])]
    result['markets'].sort(key=lambda m:(m['kind'],m['country'],m['language']))
    result['status'] = ('complete' if succeeded == len(tasks) else 'partial') if result['sources'] else 'unavailable'
    if not result['sources']:
        result['warnings'].append('No current research evidence was returned. No trend conclusions are available.')
    return result


def clip_source_relevant(item, query):
    """Do not feed unrelated search-provider fallback results to the editor."""
    stop = {'how','the','to','a','an','and','or','of','for','in','on','with','from','by',
            'is','are','your','you','can','new','this','that','video','videos','full','episode'}
    def terms(value):
        words = re.findall(r'[^\W_]+',str(value).casefold())
        return {re.sub(r'(ing|ed|es|s)$','',word).rstrip('e') if len(word)>4 else word
                for word in words if len(word)>2 and word not in stop}
    wanted = terms(query)
    return bool(wanted and wanted.intersection(terms(item.get('title',''))))


def research(interest=''):
    ideas = candidates(interest)
    fetched = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(fetch_feed, kind, idea[1]): (index, kind)
                   for index, idea in enumerate(ideas) for kind in ('news', 'web')}
        for future in as_completed(futures):
            index, kind = futures[future]
            try:
                fetched[index, kind] = future.result()
            except (requests.RequestException, ET.ParseError, ValueError):
                fetched[index, kind] = []
    rows = []
    for index, (niche, query, channel_title, description) in enumerate(ideas):
        news = [item for item in fetched[index, 'news'] if relevant(item, interest, niche)]
        web = [item for item in fetched[index, 'web'] if relevant(item, interest, niche)]
        seen = set()
        sources = []
        for item in web + news:
            key = (item['title'].casefold(), item['url'])
            if key not in seen:
                seen.add(key)
                sources.append(item)
        rows.append({'niche': niche, 'channel_title': channel_title[:100], 'description': description,
                     'recent_articles': len(news), 'web_results': len(web), 'sources': sources[:4],
                     '_signal': len(news) * 2 + len(web)})
    if not any(row['_signal'] for row in rows):
        raise ResearchUnavailable('Live web research is unavailable right now. Please try again later.')
    rows.sort(key=lambda row: row['_signal'], reverse=True)
    for row in rows:
        del row['_signal']
    return {'checked_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'method': 'Sampled recent Google News and Bing web search RSS results in English. Result counts show coverage in these feeds, not audience demand, competition, or predicted views.',
            'recommendation': rows[0], 'alternatives': rows[1:]}


def validate_interest(value):
    if not isinstance(value, str) or len(value) > 80 or re.search(r'[\r\n<>]', value):
        raise ValueError('Interest must be a single line of at most 80 characters.')
    return ' '.join(value.split())


def relevant(item, interest, niche):
    title = item['title'].lower()
    if 'garden' in interest.lower() or niche == 'Small-space gardening':
        return bool(re.search(r'\bgardening\b|\bplanting\b|\bhorticultur\w*\b|\bgarden(?:s|er|ers)?\s+(?:tips|tools|beds|soil|plants|ideas|design|projects|guide|vegetables)\b|\b(?:grow|growing)\s+(?:tomatoes|vegetables|herbs|plants|flowers)\b', title))
    if not interest:
        terms = {
            'Practical AI for everyday work': r'\bai\b.*\b(tools?|work|productivity|automation|tutorial|guide|business)\b|\b(tools?|work|productivity|automation|tutorial|guide|business)\b.*\bai\b|artificial intelligence.*\b(tools?|work|business)\b',
            'Small-space gardening': r'garden|plant|balcony',
            'Budget home cooking': r'cook|recipe|meal|kitchen',
            'Repair and reuse at home': r'repair|reuse|fixing|fix it',
            'Digital skills for beginners': r'digital skills|computer (skills|basics|tutorial)|software (tutorial|beginner|skills)|learn (computers|technology)',
        }
        return bool(re.search(terms[niche], title))
    words = [word for word in re.split(r'\W+', interest.lower()) if word and word not in {'the', 'for', 'with', 'home', 'and'}]
    for word in words:
        stem = re.sub(r'(ing|ed|s)$', '', word)[:5] if len(word) > 4 else word
        if (re.search(r'\b' + re.escape(stem) + r'\b', title) if len(stem) <= 2 else stem in title):
            return True
    return False
