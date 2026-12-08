// Matchday English の記録を保存するプログラム（Google Apps Script）
// スプレッドシートの「拡張機能 → Apps Script」に、このファイルの中身をまるごと貼り付けて使います。

const SHEET_NAME = 'progress';
const MAX_ROWS = 50;      // 合言葉の数の上限（いたずら対策）
const MAX_SIZE = 50000;   // 1件の記録の上限（文字数）

function sheet_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  return ss.getSheetByName(SHEET_NAME) || ss.insertSheet(SHEET_NAME);
}

function out_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function key_(code) {
  code = String(code || '').toLowerCase();
  return /^[a-z0-9-]{12,40}$/.test(code) ? 'c:' + code : '';
}

function findRow_(sh, key) {
  const last = sh.getLastRow();
  if (last < 1) return 0;
  const keys = sh.getRange(1, 1, last, 1).getValues();
  for (let i = 0; i < keys.length; i++) {
    if (keys[i][0] === key) return i + 1;
  }
  return 0;
}

// 記録を読む： ?code=合言葉
function doGet(e) {
  const key = key_(e && e.parameter && e.parameter.code);
  if (!key) return out_({ ok: false, error: 'bad_code' });
  const sh = sheet_();
  const row = findRow_(sh, key);
  if (!row) return out_({ ok: true, data: null });
  let data = null;
  try { data = JSON.parse(sh.getRange(row, 2).getValue() || 'null'); } catch (err) {}
  return out_({ ok: true, data: data });
}

// 記録を書く： {"code":"合言葉","data":{...}}
function doPost(e) {
  let body;
  try { body = JSON.parse(e.postData.contents); } catch (err) { return out_({ ok: false, error: 'bad_json' }); }
  const key = key_(body && body.code);
  if (!key) return out_({ ok: false, error: 'bad_code' });
  const text = JSON.stringify(body.data || {});
  if (text.length > MAX_SIZE) return out_({ ok: false, error: 'too_large' });

  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const sh = sheet_();
    const row = findRow_(sh, key);
    if (row) {
      sh.getRange(row, 2, 1, 2).setValues([[text, new Date()]]);
    } else {
      if (sh.getLastRow() >= MAX_ROWS) return out_({ ok: false, error: 'full' });
      sh.appendRow([key, text, new Date()]);
    }
  } finally {
    lock.releaseLock();
  }
  return out_({ ok: true });
}
