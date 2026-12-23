# Matchday English

サッカーのニュースを読みながら、日常で使える英語表現を覚える自分用アプリ。

- `index.html` … アプリ本体（GitHub Pages で公開）
- `news.json` … 毎朝追加されるニュース記事（GitHub Actions `daily-news` が 6:30 に Gemini で作って追記）
- `tools/daily_news.py` … BBC Sport のプレミアリーグ専用RSSから男子プレミアリーグの話題だけを選び（合う話題がない日は追加なし）、Gemini で記事と表現6つを作る（要 `GEMINI_API_KEY` シークレット）
- `tools/make_audio.py` … 記事と表現の音声（`audio/`）を作る（Mac の say、または GitHub Actions では無料の Piper）
- `gas/Code.gs` … 記録をパソコンとスマホで共有するための Google Apps Script

## news.json の1件の形

```json
{
  "date": "YYYY-MM-DD",
  "tag": "日本語の短いラベル",
  "t": "英語の見出し", "tj": "見出しの和訳",
  "en": ["段落（{キー|本文での形} で表現を囲む）"],
  "ja": ["段落の和訳"],
  "ph": [{"k": "キー", "en": "基本形", "ja": "意味", "x": "日常の例文（{…}を1か所）", "xj": "例文の和訳"}],
  "src": {"name": "元記事のサイト名（日付）", "url": "https://..."}
}
```

日付のない8本の記事はアプリ本体に入っている学習用の架空ニュースです。
