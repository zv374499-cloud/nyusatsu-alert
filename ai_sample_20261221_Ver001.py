#!/usr/bin/env python3
"""AIが読んだ今日の入札公告（見本）Ver001
毎朝のサイト更新のあとに動かし、新しく取れた公告から「見本にちょうどいい1件」を選んでAIに読ませ、
 - site/ai/index.html            … 最新の見本＋過去の見本の一覧
 - site/ai/<日付>/index.html     … その日の見本（検索エンジン向けに残し続ける）
 - site/ai_today.json            … X投稿用（今日の見本の要点）
 - data/ai_samples.json          … これまでの見本（コミットして残す）
を作る。入札公告AIチェック（有料・会社ごとの◎△×判定）の「中身の見本」として、無料お試しへの入口にする。

 - Secrets の ANTHROPIC_API_KEY が無ければAIは呼ばず、これまでの見本でページだけ作り直す（＝設定するまでは無効）
 - AIを呼ぶのは1日1回だけ（引用の照合に落ちたら次の候補で最大3回）。1回あたり数円
 - AIの根拠の引用は原文と一字一句照合し、一致しないものは載せない。一致する引用が1つも無ければその日の見本は出さない
使い方:  python3 ai_sample_20261221_Ver001.py            # 本番
        python3 ai_sample_20261221_Ver001.py --dry-run  # 候補の選定だけ表示（AIを呼ばない）
環境変数: ANTHROPIC_API_KEY, AI_MODEL（既定 claude-opus-5-5）, SITE_URL
出典: 官公需情報ポータルサイト（中小企業庁）検索API https://www.kkj.go.jp/s/
"""
import datetime, html, json, os, random, re, sys, unicodedata
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA, SITE = BASE / "data", BASE / "site"
SITE_URL = os.environ.get("SITE_URL", "https://nyusatsu.sirabe.jp")
MODEL = os.environ.get("AI_MODEL", "claude-opus-5-5")
JST = datetime.timezone(datetime.timedelta(hours=9))
MAX_CHARS = 30000
INFO_WORDS = ["資格", "入札書", "開札", "締切", "期限", "参加", "提出"]

def norm(s): return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or ""))

# ---------- 候補選び ----------
def score(x, today, recent_prefs):
    t = x["text"]
    if not (1500 <= len(t) <= 40000): return None              # 短すぎ（仕様書だけ等）・長すぎは見本に向かない
    if sum(w in t for w in INFO_WORDS) < 4: return None        # 参加資格や締切が書かれていない
    if re.search(r"売払|売却|払下げ|貸付|公売", x["t"]): return None  # 国が売る側の案件は中小企業向けの見本にならない
    if x["e"] and x["e"] < (datetime.date.fromisoformat(today) + datetime.timedelta(days=5)).isoformat(): return None  # 締切が近すぎる
    s = {"工事": 3, "役務": 3, "物品": 1}.get(x["c"], 0)       # 中小企業が多く参加する工事・役務を優先
    s += 2 if x["p"] not in recent_prefs else 0                  # 同じ県ばかりにならないように
    s += 1 if x.get("n") else 0                                   # 今日の新着を優先
    s += 1 if 3000 <= len(t) <= 20000 else 0
    return s

def pick(cands, today, samples):
    done = {s["key"] for s in samples}
    recent = {s["pref"] for s in samples[-5:]}
    rnd = random.Random(today)
    scored = [(score(x, today, recent), rnd.random(), x) for x in cands if x["key"] not in done and x.get("text")]
    scored = [t for t in scored if t[0] is not None]
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [x for _, _, x in scored]

# ---------- AIで読む ----------
SYSTEM = """あなたは日本の官公庁の入札公告を、入札に慣れていない中小企業の経営者向けに読み解く担当者です。
渡された公告本文だけを根拠に、要点を平易な日本語でまとめてください。本文に書かれていないことを補ったり推測したりしてはいけません。

出力のきまり:
- what: 何を発注しているか。専門用語を避けて1〜2文
- who: どんな会社なら参加できそうか。許可・登録・等級・地域・実績などの決め手を1〜2文で
- quals: 参加に必要な資格・条件（短く、最大6個。欠格事由に当たらない・暴力団でない等の誰にでも求める条件は書かない）
- docs: 参加申請などで出す書類（公告に書かれているものだけ。最大6個）
- dates: 締切などを日付の早い順に。label は 質問 / 参加申請 / 資格確認申請 / 入札書 / 開札 / 説明会 など公告の言葉に近いもの。when は「1月21日 正午」のように月日と時刻で
- notes: 見落としやすい注意点（参加申請の締切が入札より大幅に早い、説明会が必須、紙入札は持参のみ、予算成立が条件、など）を最大3個。なければ空
- quotes: 上の内容の根拠になった原文を2〜4個。原文から一字一句そのまま抜き出すこと（言い換え・要約・省略は禁止。30〜80字程度）
"""
SCHEMA = {"type": "object", "additionalProperties": False,
          "required": ["what", "who", "quals", "docs", "dates", "notes", "quotes"],
          "properties": {
              "what": {"type": "string"}, "who": {"type": "string"},
              "quals": {"type": "array", "items": {"type": "string"}},
              "docs": {"type": "array", "items": {"type": "string"}},
              "dates": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["label", "when"],
                                                    "properties": {"label": {"type": "string"}, "when": {"type": "string"}}}},
              "notes": {"type": "array", "items": {"type": "string"}},
              "quotes": {"type": "array", "items": {"type": "string"}}}}

def ai_read(client, x):
    body = x["text"][:MAX_CHARS]
    r = client.beta.messages.create(
        model=MODEL, max_tokens=3000,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        system=SYSTEM,
        messages=[{"role": "user", "content": f"発注機関: {x['o']}\n件名: {x['t']}\n\n{body}"}])
    if r.stop_reason in ("refusal", "max_tokens"): raise RuntimeError(f"AIの出力が不完全（{r.stop_reason}）")
    d = json.loads(next(b.text for b in r.content if b.type == "text"))
    t = norm(x["text"])
    d["quotes"] = [q for q in d["quotes"] if len(norm(q)) >= 10 and norm(q) in t]  # 原文と一致する引用だけ残す
    print(f"AI: {r.usage.input_tokens} in / {r.usage.output_tokens} out, 一致した引用 {len(d['quotes'])}件")
    return d

# ---------- ページ ----------
CSS = """:root{--bg:#fcfcfc;--card:#fff;--tx:#1f1f1f;--tx2:#6b6b6b;--ln:#e3e3e3;--ac:#257de0}
@media (prefers-color-scheme:dark){:root{--bg:#191919;--card:#222;--tx:#efefef;--tx2:#9c9c9c;--ln:#3a3a3a;--ac:#338ced}}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,"Hiragino Sans","Yu Gothic UI",sans-serif;background:var(--bg);color:var(--tx);line-height:1.7}
main{max-width:760px;margin:0 auto;padding:20px 14px 60px}h1{font-size:21px;margin:6px 0 4px;line-height:1.45}h2{font-size:16px;margin:26px 0 8px}
.crumb,.sub{font-size:12px;color:var(--tx2)}.crumb a{color:var(--tx2)}a{color:var(--ac)}
.tag{display:inline-block;font-size:12px;font-weight:700;background:#257de0;color:#fff;border-radius:99px;padding:2px 10px}
.card{background:var(--card);border:1px solid var(--ln);border-radius:12px;padding:16px;margin:14px 0}
.ttl{font-weight:700;font-size:17px;line-height:1.5}.meta{font-size:13px;color:var(--tx2);margin-top:4px}
table{border-collapse:collapse;width:100%;margin-top:12px;font-size:14px}th{width:118px;text-align:left;color:var(--tx2);font-weight:600;padding:8px 8px 8px 0;vertical-align:top;border-top:1px solid var(--ln)}
td{padding:8px 0;border-top:1px solid var(--ln)}td ul{margin:0;padding-left:1.2em}
.quote{font-size:13px;color:var(--tx2);border-left:3px solid #93c5fd;padding:4px 10px;margin-top:8px}
.ask{background:var(--card);border:2px solid #d97706;border-radius:12px;padding:14px 16px;margin:18px 0;font-size:14px}.ask b{color:#d97706}
.judge{display:flex;gap:8px;margin:10px 0}.judge span{flex:1;text-align:center;border-radius:10px;padding:8px 4px;font-size:12px;color:#fff}.judge b{display:block;font-size:24px;color:#fff}
.hero{display:block;text-decoration:none;color:#fff;background:linear-gradient(135deg,#1f6fd1,#0e9f86);border-radius:14px;padding:18px;margin:18px 0;box-shadow:0 4px 14px rgba(0,0,0,.15)}.hero strong{display:block;font-size:19px;line-height:1.45;margin-bottom:6px}.hero .hs{display:block;font-size:14px;opacity:.92}.hero .btn{display:block;text-align:center;margin-top:14px;background:#ffd84d;color:#1f1f1f;font-weight:800;font-size:17px;border-radius:10px;padding:12px}.hero:hover .btn{background:#ffe680}
.list{list-style:none;padding:0;margin:0;font-size:14px}.list li{padding:8px 0;border-bottom:1px solid var(--ln)}.list small{color:var(--tx2)}
footer{font-size:12px;color:var(--tx2);margin-top:30px}footer a{color:var(--tx2)}"""

def esc(s): return html.escape(s or "")

def card_html(s, up):
    a = s["ai"]
    li = lambda xs: "<ul>" + "".join(f"<li>{esc(v)}</li>" for v in xs) + "</ul>"
    rows = f'<tr><th>何の入札？</th><td>{esc(a["what"])}</td></tr><tr><th>出られる会社</th><td>{esc(a["who"])}</td></tr>'
    if a["quals"]: rows += f'<tr><th>必要な資格・条件</th><td>{li(a["quals"])}</td></tr>'
    if a["docs"]: rows += f'<tr><th>出す書類</th><td>{"、".join(map(esc, a["docs"]))}</td></tr>'
    if a["dates"]: rows += f'<tr><th>締切など</th><td>{"<br>".join(esc(d["label"] + "：" + d["when"]) for d in a["dates"])}</td></tr>'
    if a["notes"]: rows += f'<tr><th>見落としやすい点</th><td>{li(a["notes"])}</td></tr>'
    qs = "".join(f'<div class="quote">根拠（公告の原文より）：「{esc(q)}」</div>' for q in a["quotes"][:3])
    meta = " ／ ".join(v for v in [esc(s["pref"]), esc(s["org"]), esc(s["cat"]), f'公告 {esc(s["date"])}'] if v)
    return (f'<div class="card"><div class="ttl">{esc(s["title"])}</div><div class="meta">{meta}</div><table>{rows}</table>{qs}'
            f'<p style="font-size:14px;margin:12px 0 0"><a href="{esc(s["url"])}" target="_blank" rel="noopener nofollow">公告の原文を見る</a>'
            f'（参加の判断は必ず原文で確認してください）</p></div>')

def ask_html(up):
    return (f'<div class="ask"><b>ここまでは誰にでも同じ内容です。</b>有料版（入札公告AIチェック）では、御社の許可・等級・実績を登録しておくと、'
            f'AIがこの条件と突き合わせて<b>「御社は出られるか」</b>まで判定し、対象地域・業種の新着だけを毎朝メールでお届けします。'
            f'<div class="judge"><span style="background:#16a34a"><b>◎</b>出られる</span><span style="background:#d97706"><b>△</b>要確認</span>'
            f'<span style="background:#9ca3af"><b>×</b>出られない</span></div></div>'
            f'<a class="hero" href="{up}trial/"><strong>御社が出られる入札だけを、毎朝メールで</strong>'
            f'<span class="hs">14日間無料・自動で課金されることはありません。申込みは1分、会社の資格を選ぶだけです。</span>'
            f'<span class="btn">無料で試してみる →</span></a>')

def page(title, desc, canon, up, body):
    return (f'<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{esc(title)}</title><meta name="description" content="{esc(desc)}"><link rel="canonical" href="{canon}">'
            f'<meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(desc)}"><meta property="og:url" content="{canon}">'
            f'<style>{CSS}</style></head><body><main>{body}'
            f'<footer>AIの読み取りは参考情報です。内容は必ず公告の原文で確認してください。'
            f'出典：中小企業庁「<a href="https://www.kkj.go.jp/s/" rel="nofollow">官公需情報ポータルサイト</a>」の検索APIを利用して作成。本サイトは非公式です。'
            f'<br><a href="{up}">入札情報 新着アラート（sirabe.jp）</a></footer></main></body></html>')

def archive_html(samples, up):
    return "".join(f'<li><a href="{up}ai/{s["day"]}/">{esc(s["title"])}</a><br><small>{s["day"]} ／ {esc(s["pref"])} ／ {esc(s["org"])}</small></li>'
                   for s in reversed(samples[-60:]))

def build(samples):
    d = SITE / "ai"; d.mkdir(parents=True, exist_ok=True)
    urls = []
    for i, s in enumerate(samples):
        up = "../../"
        title = f"【AIが読んだ入札公告】{s['title'][:40]}（{s['org'][:20]}）参加資格・締切・必要書類"
        desc = f"{s['pref']}・{s['org']}の入札公告「{s['title'][:40]}」をAIが読み、参加に必要な資格・書類・締切・注意点を原文の引用つきでまとめました。"
        nav = []
        if i > 0: nav.append(f'<a href="{up}ai/{samples[i-1]["day"]}/">← 前の日の見本</a>')
        if i < len(samples) - 1: nav.append(f'<a href="{up}ai/{samples[i+1]["day"]}/">次の日の見本 →</a>')
        body = (f'<div class="crumb"><a href="{up}">入札情報 新着アラート</a> ＞ <a href="{up}ai/">AIが読んだ今日の入札公告</a> ＞ {s["day"]}</div>'
                f'<span class="tag">AIが読んだ入札公告 {s["day"]}</span><h1>{esc(s["title"])}</h1>'
                f'<p class="sub">{esc(s["pref"])}・{esc(s["org"])}の入札公告を、AIが読んで要点をまとめました。</p>'
                + card_html(s, up) + ask_html(up) + f'<p style="font-size:14px">{"　".join(nav)}</p>')
        p = d / s["day"]; p.mkdir(exist_ok=True)
        (p / "index.html").write_text(page(title, desc, f"{SITE_URL}/ai/{s['day']}/", up, body), "utf-8")
        urls.append(f"{SITE_URL}/ai/{s['day']}/")
    up = "../"
    if samples:
        s = samples[-1]
        body = (f'<div class="crumb"><a href="{up}">入札情報 新着アラート</a> ＞ AIが読んだ今日の入札公告</div>'
                f'<h1>AIが読んだ今日の入札公告</h1><p class="sub">毎朝、新しく出た入札公告から1件を選び、AIが「何の入札か・どんな会社が出られるか・資格・書類・締切・見落としやすい点」を'
                f'まとめています（{s["day"]} 更新）。有料版で毎朝届くメールの中身の見本です。</p>'
                + card_html(s, up) + ask_html(up) + f'<h2>これまでの見本</h2><ul class="list">{archive_html(samples, up)}</ul>')
    else:
        body = (f'<div class="crumb"><a href="{up}">入札情報 新着アラート</a> ＞ AIが読んだ今日の入札公告</div>'
                f'<h1>AIが読んだ今日の入札公告</h1><p class="sub">準備中です。毎朝、新しい入札公告から1件をAIが読んだ見本をここに載せます。</p>' + ask_html(up))
    (d / "index.html").write_text(page("AIが読んだ今日の入札公告｜参加資格・締切・必要書類を毎朝1件まとめ",
        "毎朝、新しく出た官公庁・自治体の入札公告から1件をAIが読み、参加資格・必要書類・締切・見落としやすい点を原文の引用つきでまとめています。",
        f"{SITE_URL}/ai/", up, body), "utf-8")
    urls.insert(0, f"{SITE_URL}/ai/")
    sm = SITE / "sitemap.xml"  # 本体が作ったサイトマップに見本のページを足す
    if sm.exists():
        today = datetime.datetime.now(JST).date().isoformat()
        add = "".join(f"<url><loc>{u}</loc><lastmod>{today}</lastmod></url>" for u in urls)
        sm.write_text(sm.read_text("utf-8").replace("</urlset>", add + "</urlset>"), "utf-8")

def main():
    dry = "--dry-run" in sys.argv
    today = datetime.datetime.now(JST).date().isoformat()
    sp = DATA / "ai_samples.json"
    samples = json.loads(sp.read_text("utf-8")) if sp.exists() else []
    (SITE / "ai_today.json").unlink(missing_ok=True)
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    cp = DATA / "cand_full.json"
    if samples and samples[-1]["day"] == today:
        print("今日の見本は作成済み")
    elif not cp.exists():
        print("候補ファイルがないため見本は作りません（先に nyusatsu_alert を実行）")
    else:
        PREFS = json.loads('["北海道","青森県","岩手県","宮城県","秋田県","山形県","福島県","茨城県","栃木県","群馬県","埼玉県","千葉県","東京都","神奈川県","新潟県","富山県","石川県","福井県","山梨県","長野県","岐阜県","静岡県","愛知県","三重県","滋賀県","京都府","大阪府","兵庫県","奈良県","和歌山県","鳥取県","島根県","岡山県","広島県","山口県","徳島県","香川県","愛媛県","高知県","福岡県","佐賀県","長崎県","熊本県","大分県","宮崎県","鹿児島県","沖縄県"]')
        cands = json.loads(cp.read_text("utf-8"))
        for x in cands:
            try: x["p"] = PREFS[int(x["pc"]) - 1]
            except Exception: x["p"] = "国・その他"
            x["n"] = x.get("f") == today
        order = pick(cands, today, samples)
        print(f"候補 {len(cands)}件 → 見本に向く {len(order)}件")
        for x in order[:5]: print(f"  {x['p']} {x['c']} {x['t'][:40]}（本文{len(x['text'])}字）")
        if dry or not order: pass
        elif not key:
            print("ANTHROPIC_API_KEY が未設定のためAIは呼びません（GitHubのSecretsに登録すると有効になります）")
        else:
            try:
                import anthropic
                client = anthropic.Anthropic(api_key=key)
            except Exception as e:
                print("AIの準備に失敗:", e); order = []
            for x in order[:3]:
                try:
                    a = ai_read(client, x)
                except Exception as e:
                    print("AI失敗:", e); continue
                if not a["quotes"]: print("原文と一致する引用がないため、次の候補へ"); continue
                samples.append({"day": today, "key": x["key"], "title": x["t"], "org": x["o"], "pref": x["p"], "cat": x["c"],
                                "date": x["d"], "url": x["u"], "model": MODEL, "ai": a})
                sp.write_text(json.dumps(samples, ensure_ascii=False, indent=1), "utf-8")
                s = samples[-1]
                (SITE / "ai_today.json").write_text(json.dumps({"day": today, "title": s["title"], "org": s["org"], "pref": s["pref"],
                    "who": a["who"], "dates": a["dates"], "url": f"{SITE_URL}/ai/{today}/"}, ensure_ascii=False), "utf-8")
                print("見本を作成:", s["title"]); break
    if not dry: build(samples)  # AIを呼ばなかった日・失敗した日も、これまでの見本でページを作り直す（トップからのリンク切れを防ぐ）

if __name__ == "__main__":
    main()
