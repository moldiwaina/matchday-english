"""その日のサッカーニュースから、やさしい英語の記事を1本作って news.json に足す。

GitHub Actions で毎朝動かす（.github/workflows/daily-news.yml）。手元でも動く:
  GEMINI_API_KEY=... python3 -X utf8 tools/daily_news.py [--dry-run | --force]
  --dry-run … 作って表示するだけ（保存しない）
  --force   … 今日の記事がもうあっても作り直して置き換える

流れ:
  1. BBC Sport（サッカー）のRSSから最近の話題を集める
  2. Gemini に、最近の記事と重ならない話題を1つ選んでもらう
  3. その記事ページの本文を読み、Gemini にやさしい英語の記事と表現6つを書いてもらう
  4. アプリ（index.html の toNews）と同じ決まりで確かめ、だめなら書き直してもらう
  5. 日本の日付で news.json の先頭に足す（同じ日付がもうあれば何もしない）
"""
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NEWS = os.path.join(ROOT, 'news.json')
FEEDS = [
    ('BBC Sport', 'https://feeds.bbci.co.uk/sport/football/rss.xml'),
]
UA = 'matchday-english/1.0'
JST = dt.timezone(dt.timedelta(hours=9))


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')


def gemini(prompt, temperature=0.8):
    key = os.environ['GEMINI_API_KEY']
    models = os.environ.get('GEMINI_MODEL') or 'gemini-flash-latest,gemini-flash-lite-latest'
    body = json.dumps({
        'contents': [{'parts': [{'text': prompt}]}],
        'generationConfig': {'responseMimeType': 'application/json', 'temperature': temperature},
    }).encode('utf-8')
    last = None
    for m in [x.strip() for x in models.split(',') if x.strip()]:
        url = f'https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent'
        req = urllib.request.Request(url, data=body, method='POST', headers={
            'Content-Type': 'application/json', 'User-Agent': UA, 'x-goog-api-key': key})
        for wait in (0, 20, 40):
            time.sleep(wait)
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    res = json.loads(r.read().decode('utf-8'))
                out = json.loads(res['candidates'][0]['content']['parts'][0]['text'])
                print(f'[info] {m} で生成', file=sys.stderr)
                return out
            except urllib.error.HTTPError as e:
                last = e
                print(f'[warn] {m} 失敗: {e}', file=sys.stderr)
                if e.code not in (429, 500, 503):
                    break
            except Exception as e:  # noqa: BLE001
                last = e
                print(f'[warn] {m} 失敗: {e}', file=sys.stderr)
                break
    raise RuntimeError(f'Gemini がすべて失敗: {last}')


def load_news():
    if not os.path.exists(NEWS):
        return []
    return json.load(open(NEWS, encoding='utf-8'))


def save_news(items):
    # 1記事1行（差分が見やすい）
    lines = [json.dumps(n, ensure_ascii=False, separators=(',', ':')) for n in items]
    with open(NEWS, 'w', encoding='utf-8') as f:
        f.write('[\n' + ',\n'.join(lines) + '\n]\n')


def candidates():
    out = []
    for name, url in FEEDS:
        try:
            root = ET.fromstring(get(url))
        except Exception as e:  # noqa: BLE001
            print(f'[warn] RSS 取得失敗 {url}: {e}', file=sys.stderr)
            continue
        for it in root.iter('item'):
            link = (it.findtext('link') or '').strip()
            title = (it.findtext('title') or '').strip()
            if not link.startswith('https://') or not title:
                continue
            # 試合のライブ中継やビデオは本文が少ないので外す
            if re.search(r'/(live|videos?|av)/', link):
                continue
            link = link.split('?')[0]
            out.append({'src': name, 'title': title, 'desc': (it.findtext('description') or '').strip(), 'url': link})
    return out[:25]


def page_text(url):
    try:
        h = get(url)
    except Exception as e:  # noqa: BLE001
        print(f'[warn] 記事ページ取得失敗: {e}', file=sys.stderr)
        return ''
    ps = re.findall(r'<p[^>]*>(.*?)</p>', h, re.S)
    txt = [html.unescape(re.sub(r'<[^>]+>', '', p)).strip() for p in ps]
    txt = [t for t in txt if len(t) > 40]
    return '\n'.join(txt)[:5000]


def plain(s):
    return re.sub(r'\{(?:\w+\|)?([^}]+)\}', r'\1', s)


def find_once(text, words):
    """words が text に（単語の区切りで）ちょうど1回あれば、その位置を返す。"""
    if not words or '{' in words or '}' in words:
        return None
    ms = list(re.finditer(r'(?<![A-Za-z])' + re.escape(words) + r'(?![A-Za-z])', text))
    return ms[0] if len(ms) == 1 else None


def build(d, date):
    """Gemini の答え（印なし）から、アプリの形（{キー|表現} の印つき）を作る。
    使えない表現は外し、4つ未満なら理由を返す。"""
    errs = []
    if not isinstance(d, dict):
        return None, ['JSON が object でない']
    S = lambda v: v.strip() if isinstance(v, str) else ''
    tag, t, tj = S(d.get('tag')), S(d.get('t')), S(d.get('tj'))
    en = [S(x) for x in d.get('en') or [] if S(x)] if isinstance(d.get('en'), list) else []
    ja = [S(x) for x in d.get('ja') or []] if isinstance(d.get('ja'), list) else []
    if not (tag and t and tj):
        errs.append('tag / t / tj を全部書く')
    if not 2 <= len(en) <= 4:
        return None, errs + ['en は2〜4段落にする']
    if len(ja) != len(en):
        errs.append('ja は en と同じ段落数にする')
    en = [x.replace('{', '').replace('}', '') for x in en]
    words = len(' '.join(en).split())
    if not 75 <= words <= 170:
        errs.append(f'article must be 90-140 words (now {words})')
    used, ph, bad = set(), [], []
    for p in d.get('ph') or []:
        if not isinstance(p, dict):
            continue
        base, in_text, x, in_x = S(p.get('en')), S(p.get('in_text')), S(p.get('x')), S(p.get('in_x'))
        if not (base and S(p.get('ja')) and x and S(p.get('xj'))):
            bad.append(f'"{base}": fill en, ja, x, xj')
            continue
        if len(base.split()) < 2 or re.search(r'\d', base):
            bad.append(f'"{base}": must be an everyday phrase of 2+ words')
            continue
        hit = [(i, find_once(para, in_text)) for i, para in enumerate(en)]
        hit = [(i, m) for i, m in hit if m]
        if len(hit) != 1 or sum(len(re.findall(re.escape(in_text), para)) for para in en) != 1:
            bad.append(f'"{base}": in_text "{in_text}" must appear exactly once in the article, copied exactly')
            continue
        mx = find_once(x, in_x)
        if not mx:
            bad.append(f'"{base}": in_x "{in_x}" must appear exactly once in x, copied exactly')
            continue
        i, m = hit[0]
        if any(i == j and not (m.end() <= s0 or m.start() >= e0) for j, s0, e0 in used):
            bad.append(f'"{base}": overlaps another phrase')
            continue
        k = re.sub(r'[^a-z0-9]+', '_', base.lower()).strip('_')[:24] or 'p'
        while any(q['k'] == k for q in ph):
            k += '2'
        used.add((i, m.start(), m.end()))
        ph.append({'k': k, 'en': base, 'ja': S(p['ja']),
                   'x': x[:mx.start()] + '{' + x[mx.start():mx.end()] + '}' + x[mx.end():],
                   'xj': S(p['xj']), '_at': (i, m.start(), m.end())})
    ph = ph[:6]
    if len(ph) < 4:
        errs.append(f'need at least 4 usable phrases (now {len(ph)})')
        errs += bad
    if errs:
        return None, errs
    # 本文に印をつける（後ろから入れると位置がずれない）
    for p in sorted(ph, key=lambda p: (p['_at'][0], -p['_at'][1])):
        i, s0, e0 = p.pop('_at')
        en[i] = en[i][:s0] + '{' + p['k'] + '|' + en[i][s0:e0] + '}' + en[i][e0:]
    return {'date': date, 'tag': tag, 't': t, 'tj': tj, 'en': en, 'ja': ja, 'ph': ph}, []


RULES = """You write a short daily English lesson for a Japanese adult learner (around CEFR B1).
The learner is NOT a football player. They read football news to learn EVERYDAY English
that is useful at work, with friends and in daily life - not football jargon.

Write ONE short news article in plain, natural English about the story below.
- Use only facts from the source text. Do not invent scores, quotes, names or numbers.
- Write in your own words (do not copy sentences from the source).
- 90 to 140 words, 2 to 4 short paragraphs.
- Choose exactly 6 everyday phrases that appear in your article and that people often use at work,
  with friends and in daily life: phrasal verbs (e.g. "step down", "bounce back"), idioms
  (e.g. "turn the corner"), or useful verb collocations (e.g. "make a fresh start").
  Each must be 2+ words and worth memorising. NOT plain nouns or time words ("three months",
  "club management"), and NOT football-only terms ("clean sheet", "hat-trick").
  Use each phrase only ONCE in the article.
- Write the article so these phrases fit naturally; it should still read like real news.
- Avoid phrases listed under "Recently used phrases".
- Plain text only: no markup, no brackets.
- Write numbers and years as digits (e.g. 2028, 27-year-old).

Return JSON only, with this shape:
{
 "tag": "2-6 Japanese characters describing the topic, e.g. 移籍, 監督, ダービー, 代表, ケガ",
 "t": "English headline (short)",
 "tj": "Japanese headline",
 "en": ["paragraph 1", "paragraph 2", ...],
 "ja": ["natural Japanese translation of paragraph 1", ...],
 "ph": [
   {"en": "base form, e.g. hang on",
    "in_text": "the phrase exactly as written in the article, e.g. hung on",
    "ja": "short Japanese meaning",
    "x": "an everyday example sentence NOT about football that uses the phrase",
    "in_x": "the phrase exactly as written in x",
    "xj": "Japanese translation of x"}
   ... exactly 6 items
 ]
}"""


def main():
    dry = '--dry-run' in sys.argv
    force = '--force' in sys.argv
    today = dt.datetime.now(JST).date().isoformat()
    news = load_news()
    if any(n.get('date') == today for n in news) and not (dry or force):
        print(f'{today} の記事はもうあります')
        return 0

    recent = news[:14]
    used_urls = {((n.get('src') or {}).get('url') or '').split('?')[0] for n in news if n.get('date') != today}
    cands = [c for c in candidates() if c['url'] not in used_urls]
    if not cands:
        print('[error] 新しい話題が見つからない', file=sys.stderr)
        return 1

    # 話題を選ぶ
    listing = '\n'.join(f'{i}. {c["title"]} — {c["desc"]}' for i, c in enumerate(cands))
    past = '\n'.join(f'- {n.get("t")}' for n in recent) or '- (none)'
    pick = gemini(
        'Choose the ONE football news story below that is best for an everyday-English lesson: '
        'a clear story with some human interest (a win, a transfer, a manager, an injury comeback, etc.), '
        'not a live blog, quiz or podcast, and not about the same match or person as the recent lessons.\n\n'
        f'Recent lessons:\n{past}\n\nStories:\n{listing}\n\n'
        'Return JSON only: {"i": <number>}', temperature=0.3)
    i = pick.get('i') if isinstance(pick, dict) else None
    c = cands[i] if isinstance(i, int) and 0 <= i < len(cands) else cands[0]
    print(f'[info] 話題: {c["title"]} {c["url"]}', file=sys.stderr)

    body = page_text(c['url']) or c['desc']
    used_ph = sorted({p.get('en', '') for n in recent for p in n.get('ph', [])})
    prompt = (RULES + '\n\nRecently used phrases: ' + (', '.join(used_ph) or '(none)') +
              f'\n\nSource ({c["src"]}):\nHeadline: {c["title"]}\nSummary: {c["desc"]}\nText:\n{body}')

    art, errs = None, ['未生成']
    for attempt in range(3):
        try:
            d = gemini(prompt)
        except Exception as e:  # noqa: BLE001
            errs = [str(e)]
            continue
        art, errs = build(d, today)
        if not errs:
            break
        print(f'[warn] {attempt + 1}回目 やり直し: {errs}', file=sys.stderr)
        prompt += '\n\nYour previous answer had these problems, fix them all:\n- ' + '\n- '.join(errs)
    if errs:
        print(f'[error] 記事を作れなかった: {errs}', file=sys.stderr)
        return 1

    art['src'] = {'name': c['src'], 'url': c['url']}
    print(json.dumps(art, ensure_ascii=False, indent=1))
    if dry:
        return 0
    news = [n for n in news if n.get('date') != today]
    news.insert(0, art)
    news.sort(key=lambda n: n.get('date', ''), reverse=True)
    save_news(news[:365])
    print(f'追加しました: {today} {art["t"]}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
