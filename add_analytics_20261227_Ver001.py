#!/usr/bin/env python3
"""生成済みの site/ 以下の全HTMLに、アクセス計測（Cloudflare Web Analytics）のタグと、その旨の一文を入れる。

サイト生成がすべて終わった後、公開の直前に実行する。TOKEN が空なら何もしない。
トークンは sirabe.jp で1つ。Cloudflare はホスト名を後方一致で判定するので、全サブドメイン共通で使える。
（トークンは公開ページにそのまま載る識別番号で、秘密情報ではない）
"""
import json, pathlib, re, sys

TOKEN = "bac00e6d760e4c9d9be937e026debfc8"  # Cloudflare Web Analytics のサイトトークン（英数字32桁）
SITE = pathlib.Path(__file__).resolve().parent / "site"
PRIVACY_URL = "https://nyusatsu.sirabe.jp/privacy/#analytics"

NOTE = ('<br>アクセス数の把握に Cloudflare Web Analytics を使っています（Cookieは使いません）。'
        f'<a href="{PRIVACY_URL}">くわしく</a>')


def beacon(token):
    # spa=false: 絞り込み操作でURLが書き換わっても、1回の訪問を何度も数えないようにする
    conf = json.dumps({"token": token, "spa": False})
    return f"<script type=\"module\" src=\"https://static.cloudflareinsights.com/beacon.min.js\" data-cf-beacon='{conf}'></script>"


def insert_before_last(html, tag, text):
    head, sep, tail = html.rpartition(tag)
    return head + text + sep + tail if sep else html


def add_analytics(html, token):
    if "data-cf-beacon" in html or "</body>" not in html:
        return html
    html = insert_before_last(html, "</footer>", NOTE)
    return insert_before_last(html, "</body>", beacon(token) + "\n")


def main():
    if not TOKEN:
        print("アクセス計測: トークン未設定のため何もしません")
        return
    if not re.fullmatch(r"[0-9a-f]{32}", TOKEN):
        sys.exit("アクセス計測: TOKEN の形式が正しくありません（英数字32桁）")
    n = 0
    for p in sorted(SITE.rglob("*.html")):
        old = p.read_text("utf-8")
        new = add_analytics(old, TOKEN)
        if new != old:
            p.write_text(new, "utf-8")
            n += 1
    print(f"アクセス計測: {n}ページにタグを入れました")


if __name__ == "__main__":
    main()
