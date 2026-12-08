"""記事と表現の読み上げ音声（m4a）を作る。Mac の say コマンドを使う。

使い方:  python3 -X utf8 tools/make_audio.py
声の作り方は TTS で選ぶ:
  TTS=say   … Mac の say（既定。声は VOICE、標準 Daniel）
  TTS=piper … 無料の Piper（Linux でも動く。GitHub Actions はこちら。声は PIPER_VOICE）
まだ無いファイルだけ作り、audio/manifest.json を更新する。
読み上げる文はアプリ（index.html）と同じ作り方にしている:
  記事 = 見出し + ". " + 本文（{キー|表現} の印を外したもの）
  表現 = 基本形（末尾の "(…)" を除く）+ ". " + 日常の例文
"""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'audio')
VOICE = os.environ.get('VOICE', 'Daniel')  # イギリス英語の声
TTS = os.environ.get('TTS', 'say')
PIPER_VOICE = os.environ.get('PIPER_VOICE', 'en_GB-alan-medium')
PIPER_DIR = os.environ.get('PIPER_DIR', os.path.join(ROOT, '.voices'))
WPM = '170'           # 標準の速さ（アプリ側で 0.7〜1.2 倍に変える）


def plain(s):
    return re.sub(r'\{(?:\w+\|)?([^}]+)\}', r'\1', s)


def load_base():
    html = open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
    a = html.index('const BASE=[') + len('const BASE=')
    b = html.index('];\nconst P={') + 1
    arts = re.sub(r'([{,]\s*)(id|tag|t|tj|en|ja):', r'\1"\2":', html[a:b])
    arts = json.loads(arts)
    c = html.index('const P={') + len('const P={')
    d = html.index('\n};', c)
    phrases = {}
    for m in re.finditer(r'^(\w+):(\[.*\]),?$', html[c:d], re.M):
        phrases[m.group(1)] = json.loads(m.group(2))
    return arts, phrases


def load_news():
    p = os.path.join(ROOT, 'news.json')
    if not os.path.exists(p):
        return [], {}
    arts, phrases = [], {}
    for n in json.load(open(p, encoding='utf-8')):
        date = n.get('date', '')
        if not re.match(r'^\d{4}-\d{2}-\d{2}$', date):
            continue
        dd = date.replace('-', '')
        arts.append({'id': 'd' + dd, 't': n['t'], 'en': n['en']})
        for ph in n.get('ph', []):
            phrases['n' + dd + '_' + ph['k']] = [ph['en'], ph['ja'], ph['x'], ph.get('xj', '')]
    return arts, phrases


def texts():
    ba, bp = load_base()
    na, np_ = load_news()
    items = {}
    for a in ba + na:
        items['art-' + a['id']] = a['t'] + '. ' + ' '.join(plain(p) for p in a['en'])
    for k, v in {**bp, **np_}.items():
        items['ph-' + k] = re.sub(r' \(.*\)$', '', v[0]) + '. ' + plain(v[2])
    return items


def check_voice():
    if TTS == 'piper':
        os.makedirs(PIPER_DIR, exist_ok=True)
        if not os.path.exists(os.path.join(PIPER_DIR, PIPER_VOICE + '.onnx')):
            subprocess.run([sys.executable, '-m', 'piper.download_voices', '--download-dir', PIPER_DIR, PIPER_VOICE], check=True)
        return
    out = subprocess.run(['say', '-v', '?'], capture_output=True, text=True).stdout
    if not re.search(r'^' + re.escape(VOICE) + r'\s', out, re.M):
        sys.exit(f'声 {VOICE} がありません。使える声: ' + ', '.join(l.split()[0] for l in out.splitlines() if 'en_' in l))


def make(text, dest):
    with tempfile.TemporaryDirectory() as tmp:
        if TTS == 'piper':
            src = os.path.join(tmp, 'a.wav')
            subprocess.run([sys.executable, '-m', 'piper', '--data-dir', PIPER_DIR, '-m', PIPER_VOICE,
                            '-f', src, '--', text], check=True, capture_output=True)
        else:
            src = os.path.join(tmp, 'a.aiff')
            subprocess.run(['say', '-v', VOICE, '-r', WPM, '-o', src, text], check=True)
        if shutil.which('afconvert'):
            subprocess.run(['afconvert', '-f', 'm4af', '-d', 'aac', '-b', '48000', src, dest], check=True)
        else:
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-i', src, '-c:a', 'aac', '-b:a', '48k',
                            '-f', 'ipod', dest], check=True)


def main():
    check_voice()
    os.makedirs(OUT, exist_ok=True)
    mpath = os.path.join(OUT, 'manifest.json')
    manifest = json.load(open(mpath, encoding='utf-8')) if os.path.exists(mpath) else {}
    made = 0
    for key, text in texts().items():
        h = hashlib.sha1(text.encode('utf-8')).hexdigest()[:10]
        name = key + '-' + h + '.m4a'
        if manifest.get(key) == name and os.path.exists(os.path.join(OUT, name)):
            continue
        old = manifest.get(key)
        make(text, os.path.join(OUT, name))
        if old and old != name and os.path.exists(os.path.join(OUT, old)):
            os.remove(os.path.join(OUT, old))
        manifest[key] = name
        made += 1
    json.dump(manifest, open(mpath, 'w', encoding='utf-8'), ensure_ascii=False, indent=0, sort_keys=True)
    print('made', made, 'files; total', len(manifest))


if __name__ == '__main__':
    sys.exit(main())
