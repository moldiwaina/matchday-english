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
    models = os.environ.get('GEMINI_MODEL') or 'gemini-flash-latest,gemini-2.5-flash,gemini-flash-lite-latest'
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


def check(d):
    """index.html の toNews と同じ決まり。問題があれば理由を返す。"""
    errs = []
    for f in ('tag', 't', 'tj'):
        if not isinstance(d.get(f), str) or not d[f].strip():
            errs.append(f'{f} がない')
    en, ja = d.get('en'), d.get('ja')
    if not (isinstance(en, list) and 2 <= len(en) <= 4 and all(isinstance(x, str) for x in en)):
        return errs + ['en は2〜4段落の文字列の配列にする']
    if not (isinstance(ja, list) and len(ja) == len(en)):
        errs.append('ja は en と同じ段落数にする')
    words = len(plain(' '.join(en)).split())
    if not 80 <= words <= 160:
        errs.append(f'本文は90〜140語にする（今は{words}語）')
    txt = '\n'.join(en)
    ph = d.get('ph')
    if not (isinstance(ph, list) and len(ph) == 6):
        return errs + ['ph（表現）はちょうど6つにする']
    keys = set()
    for p in ph:
        k = p.get('k', '') if isinstance(p, dict) else ''
        if not re.fullmatch(r'[a-z0-9_]{1,30}', k) or k in keys:
            errs.append(f'表現のキー "{k}" は英小文字の重ならない語にする')
            continue
        keys.add(k)
        for f in ('en', 'ja', 'x', 'xj'):
            if not isinstance(p.get(f), str) or not p[f].strip():
                errs.append(f'表現 {k} の {f} がない')
        if txt.count('{' + k + '|') != 1:
            errs.append(f'本文に {{{k}|...}} がちょうど1回ない')
        x = p.get('x', '') or ''
        if len(re.findall(r'\{[^{}]+\}', x)) != 1 or '|' in x:
            errs.append(f'表現 {k} の例文 x は表現を {{words}} の形で1回だけ囲む（キーや | は書かない）')
        pe = p.get('en', '') or ''
        if len(pe.split()) < 2 or re.search(r'\d', pe):
            errs.append(f'表現 {k} は2語以上の日常的な言い回しにする（数字や単なる名詞は不可）')
    for m in re.finditer(r'\{(\w+)\|', txt):
        if m.group(1) not in keys:
            errs.append(f'本文の {{{m.group(1)}|...}} に対応する表現がない')
    if re.search(r'[{}]', re.sub(r'\{\w+\|[^{}]+\}', '', txt)):
        errs.append('本文に余分な { } がある')
    return errs


RULES = """You write a short daily English lesson for a Japanese adult learner (around CEFR B1).
The learner is NOT a football player. They read football news to learn EVERYDAY English
that is useful at work, with friends and in daily life — not football jargon.

Write ONE short news article in plain, natural English about the story below.
- Use only facts from the source text. Do not invent scores, quotes, names or numbers.
- Write in your own words (do not copy sentences from the source).
- 90 to 140 words, 2 to 4 short paragraphs.
- Pick exactly 6 everyday phrases that appear in your article and that people often use at work,
  with friends and in daily life: phrasal verbs (e.g. "step down", "bounce back"), idioms
  (e.g. "turn the corner"), or useful verb collocations (e.g. "make a fresh start").
  Each must be 2+ words and worth memorising. NOT plain nouns or time words ("three months",
  "club management"), and NOT football-only terms ("clean sheet", "hat-trick").
- Write the article so these phrases fit naturally; it should still read like real news.
- Mark each phrase in the article exactly once as {key|words as they appear}, e.g. {hang|hung on}.
  key: short lowercase English word, unique, letters/digits/underscore only.
  Do not use { or } anywhere else.
- Avoid phrases listed under "Recently used phrases".

Return JSON only, with this shape:
{
 "tag": "2-6 Japanese characters describing the topic, e.g. 移籍, 監督, ダービー, 代表, ケガ",
 "t": "English headline (short)",
 "tj": "Japanese headline",
 "en": ["paragraph 1 with {key|phrase}", "paragraph 2", ...],
 "ja": ["natural Japanese translation of paragraph 1", ...]   (same number as en, no braces),
 "ph": [
   {"k": "key", "en": "base form, e.g. hang on", "ja": "short Japanese meaning",
    "x": "an everyday example sentence NOT about football, with the phrase marked once as {words}, e.g. \"I need to {step down} from the committee.\" (no key, no |)",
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

    d, errs = None, ['未生成']
    for attempt in range(3):
        try:
            d = gemini(prompt)
        except Exception as e:  # noqa: BLE001
            errs = [str(e)]
            continue
        errs = check(d) if isinstance(d, dict) else ['JSON が object でない']
        if not errs:
            break
        print(f'[warn] {attempt + 1}回目 やり直し: {errs}', file=sys.stderr)
        prompt += '\n\nYour previous answer had these problems, fix them all:\n- ' + '\n- '.join(errs)
    if errs:
        print(f'[error] 記事を作れなかった: {errs}', file=sys.stderr)
        return 1

    art = {'date': today, 'tag': d['tag'].strip(), 't': d['t'].strip(), 'tj': d['tj'].strip(),
           'en': [s.strip() for s in d['en']], 'ja': [s.strip() for s in d['ja']],
           'ph': [{f: p[f].strip() for f in ('k', 'en', 'ja', 'x', 'xj')} for p in d['ph']],
           'src': {'name': c['src'], 'url': c['url']}}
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
