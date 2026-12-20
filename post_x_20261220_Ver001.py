#!/usr/bin/env python3
"""入札情報アラート X（旧Twitter）自動投稿 Ver001（補助金アラートの post_x_20261220_Ver001.py を流用）
毎朝のサイト更新後に site/status.json を読み、「今日の新着入札○件（物品・工事・役務の内訳、多い地域）」を1件だけ投稿する。標準ライブラリのみ。
 - 認証は OAuth 2.0。Secrets の X_CLIENT_ID / X_CLIENT_SECRET / X_REFRESH_TOKEN が無ければ何もしない（＝設定するまでは無効）。
   Client ID/Secret は補助金と同じXアプリのものでよい。X_REFRESH_TOKEN は投稿するアカウントでログインした状態で
   補助金リポジトリの x_auth_20261220_Ver001.py を実行して取得する。
 - リフレッシュトークンは使うたびに新しくなるので、最新のものを data/x_token.enc に暗号化して保存（鍵＝X_CLIENT_SECRET）。
 - 新着0件の日、取得に異常（warnings）がある日は投稿しない
 - 本文にURLを入れると1投稿 $0.20、入れなければ $0.015（2026年の従量課金）。既定はURLなし。変数 X_WITH_URL=1 でURL入り。
 - 案件名は載せない（官公需ポータルの利用規約を確認するまでは、件数の集計だけを流す）
使い方:  python3 post_x_20261220_Ver001.py            # 投稿
        python3 post_x_20261220_Ver001.py --dry-run  # 本文を表示するだけ
"""

import base64, hashlib, json, os, re, subprocess, sys, urllib.error, urllib.parse, urllib.request
from pathlib import Path

STATUS = Path(__file__).resolve().parent / "site" / "status.json"
ENDPOINT = "https://api.x.com/2/tweets"
KEYS = ("X_CLIENT_ID", "X_CLIENT_SECRET", "X_REFRESH_TOKEN")

def weight(text):
    """Xの文字数（日本語などは2、半角英数は1、URLは23）。上限280。"""
    text = re.sub(r"https?://\S+", "x" * 23, text)
    return sum(1 if (o <= 4351 or 8192 <= o <= 8205 or 8208 <= o <= 8223 or 8242 <= o <= 8247) else 2 for o in map(ord, text))

def compose(st, with_url, site_url):
    m, d = int(st["date"][5:7]), int(st["date"][8:10])
    prefs = [(p, n) for p, n in st.get("new_by_pref", {}).items() if p != "国・その他"]
    cats = "・".join(f"{c}{n}" for c, n in st.get("new_by_cat", {}).items() if n)
    tail = (f"県別・締切順の一覧はこちら {site_url}" if with_url else "県別・締切順の一覧はプロフィールのリンクから")
    for k in (3, 2, 1, 0):
        lines = [f"【{m}/{d}の新着 入札情報】", f"官公庁・自治体の入札公告を新たに{st['new']}件掲載しました。" + (f"（{cats}）" if cats else "")]
        if prefs[:k]:
            lines.append("多い地域：" + "／".join(f"{p}{n}件" for p, n in prefs[:k]))
        lines += [tail, "#入札 #入札情報 #官公需"]
        text = "\n".join(lines)
        if weight(text) <= 280: return text
    return text

TOKEN_FILE = Path(__file__).resolve().parent / "data" / "x_token.enc"
TOKEN_URL = "https://api.x.com/2/oauth2/token"

def _openssl(args, data, secret):
    r = subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-a", "-pass", "env:XTK", *args],
                       input=data, capture_output=True, env={**os.environ, "XTK": secret})
    if r.returncode: raise SystemExit("トークン保存ファイルの暗号処理に失敗: " + r.stderr.decode()[:200])
    return r.stdout

def load_refresh(seed, secret):
    """Secretsの初期トークン（seed）と、前回保存した最新トークンのどちらを使うか決める。"""
    h = hashlib.sha256(seed.encode()).hexdigest()
    if TOKEN_FILE.exists():
        st = json.loads(_openssl(["-d"], TOKEN_FILE.read_bytes(), secret))
        if st.get("seed") == h: return st["refresh_token"], h
    return seed, h  # 初回、または Secrets を入れ直した（再認証した）とき

def save_refresh(token, h, secret):
    TOKEN_FILE.write_bytes(_openssl([], json.dumps({"refresh_token": token, "seed": h}).encode(), secret))

def access_token(cid, secret, seed):
    rt, h = load_refresh(seed, secret)
    basic = base64.b64encode(f"{cid}:{secret}".encode()).decode()
    req = urllib.request.Request(TOKEN_URL, method="POST",
        data=urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": rt}).encode(),
        headers={"Authorization": "Basic " + basic, "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r: tok = json.load(r)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"Xのトークン更新に失敗（再認証が必要かも: x_auth で取り直して X_REFRESH_TOKEN を登録）: "
                         f"HTTP {e.code} {e.read().decode('utf-8', 'replace')[:300]}")
    if tok.get("refresh_token"): save_refresh(tok["refresh_token"], h, secret)  # 投稿の成否に関係なく先に保存
    return tok["access_token"]

def post(text, token):
    req = urllib.request.Request(ENDPOINT, data=json.dumps({"text": text}).encode(), method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"X投稿に失敗: HTTP {e.code} {e.read().decode('utf-8', 'replace')[:500]}")

def main():
    dry = "--dry-run" in sys.argv
    st = json.loads(STATUS.read_text("utf-8"))
    if st.get("warnings"):
        print("取得に異常があるため投稿しません:", st["warnings"]); return
    if not st.get("new"):
        print("新着0件のため投稿しません"); return
    text = compose(st, os.environ.get("X_WITH_URL") == "1", os.environ.get("SITE_URL", "https://nyusatsu.sirabe.jp"))
    print(text, f"\n（{weight(text)}/280）")
    keys = [os.environ.get(k, "").strip() for k in KEYS]  # 貼り付け時の前後の空白・改行を除く
    if dry: return
    if not all(keys):
        print("Xのキーが未設定のため投稿しません（GitHubのSecretsに", ", ".join(KEYS), "を登録すると有効になります）"); return
    res = post(text, access_token(*keys))
    print("投稿しました:", f"https://x.com/i/web/status/{res.get('data', {}).get('id', '')}")

if __name__ == "__main__":
    main()
