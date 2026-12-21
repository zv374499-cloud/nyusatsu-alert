#!/usr/bin/env python3
"""入札情報 新着アラート Ver003（Ver003: AI見本用に公告本文を data/cand_full.json へ書き出し、テンプレVer004。Ver002: 実データ対応。区分を件名から・締切を公告本文から推定、件名のファイル名表記を整形、県ごと1回取得し1000件超なら区分で分割）
中小企業庁「官公需情報ポータルサイト」検索API（キー不要・XML）から、国・自治体の入札公告を毎日取得し、
 - data/notices.json        … 直近の案件（前回との差分で「新着」判定）
 - site/index.html          … 都道府県・区分（物品/工事/役務）・キーワードで絞れる一覧
 - site/<県>/index.html     … 都道府県別の静的ページ（検索エンジン向け）
 - site/rss/<都道府県>.xml   … 都道府県別の新着RSS
 - site/sitemap.xml, robots.txt, status.json
を作る。GitHub Actionsで毎朝動かす想定（補助金アラートと同じ仕組み）。
使い方:  python3 nyusatsu_alert_20261220_Ver002.py          # 本番API
        python3 nyusatsu_alert_20261220_Ver002.py --mock   # 見た目確認用のサンプル（架空データ）
環境変数: SITE_URL, NYU_DAYS（何日前の公告から取るか。初回は14、毎日は3で十分）
"""
import shutil, json, os, re, sys, time, html, datetime, random, unicodedata, urllib.request, urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

API = "https://www.kkj.go.jp/api/"
UA = "nyusatsu-alert/0.1 (+https://github.com/zv374499-cloud)"
BASE = Path(__file__).resolve().parent
DATA, SITE = BASE / "data", BASE / "site"
SITE_URL = os.environ.get("SITE_URL", "https://nyusatsu.sirabe.jp")
PREFS = ["北海道","青森県","岩手県","宮城県","秋田県","山形県","福島県","茨城県","栃木県","群馬県","埼玉県","千葉県","東京都","神奈川県",
 "新潟県","富山県","石川県","福井県","山梨県","長野県","岐阜県","静岡県","愛知県","三重県","滋賀県","京都府","大阪府","兵庫県","奈良県",
 "和歌山県","鳥取県","島根県","岡山県","広島県","山口県","徳島県","香川県","愛媛県","高知県","福岡県","佐賀県","長崎県","熊本県",
 "大分県","宮崎県","鹿児島県","沖縄県"]
SLUG = ["hokkaido","aomori","iwate","miyagi","akita","yamagata","fukushima","ibaraki","tochigi","gunma","saitama","chiba","tokyo","kanagawa",
 "niigata","toyama","ishikawa","fukui","yamanashi","nagano","gifu","shizuoka","aichi","mie","shiga","kyoto","osaka","hyogo","nara",
 "wakayama","tottori","shimane","okayama","hiroshima","yamaguchi","tokushima","kagawa","ehime","kochi","fukuoka","saga","nagasaki","kumamoto",
 "oita","miyazaki","kagoshima","okinawa"]
CATS = {"1": "物品", "2": "工事", "3": "役務"}
JST = datetime.timezone(datetime.timedelta(hours=9))
KEEP_DAYS = 45      # 公告からこの日数を過ぎ、締切も過ぎた案件はデータから消す
PAGE_MAX = 300      # 県ページに載せる件数（新着順）
INDEX_MAX = 2000    # トップの一覧に埋め込む件数
WARN = []

def stem(p): return p if p == "北海道" else p[:-1]

def call(params):
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return ET.fromstring(r.read())
        except Exception:
            if i == 2: raise
            time.sleep(5 * (i + 1))

def parse(root):
    err = root.findtext("Error")
    if err: raise RuntimeError(err)
    hits = int(root.findtext("SearchResults/SearchHits") or 0)
    out = []
    for r in root.iter("SearchResult"):
        g = lambda k: (r.findtext(k) or "").strip()
        desc = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", g("ProjectDescription")))
        t = clean_title(g("ProjectName"), desc)
        c = next((v for v in CATS.values() if g("Category").startswith(v)), "") or guess_cat(t)
        out.append({"key": g("Key"), "t": t, "u": g("ExternalDocumentURI"), "pc": g("LgCode"),
                    "city": g("CityName"), "o": g("OrganizationName"), "d": (g("CftIssueDate") or g("Date"))[:10],
                    "e": g("TenderSubmissionDeadline")[:10] or deadline(desc), "op": g("OpeningTendersEvent")[:10], "pe": g("PeriodEndTime")[:10],
                    "c": c, "pt": g("ProcedureType"), "cert": g("Certification"), "loc": g("Location"),
                    "s": desc[:120], "ft": g("FileType"), "_full": desc})
    return hits, out

DATE = r"((?:令和|R)\s*(?:\d+|元)\s*年|20\d\d\s*年)\s*(\d+)\s*月\s*(\d+)\s*日"
DL_WORDS = [r"入札書[^。]{0,12}?(?:受領|提出|受付)(?:期限|期間|締切|日時)", r"入札(?:書)?(?:の)?(?:締切|締め切り)", r"(?:提出|受付)(?:期限|締切)", r"開札(?:の)?日時"]
def clean_title(t, desc):
    """件名がファイル名だけ・PDF表記つきなどの場合に整える"""
    t = unicodedata.normalize("NFKC", t)
    t = re.sub(r"\s*\((?:PDF|pdf)[:：][^)]*\)\s*$", "", t)
    t = re.sub(r"^PDF\s*/\s*(?:\d{4}\.\d+\.\d+\s*)?", "", t).strip()
    if not t or re.fullmatch(r"[\w\-.()]+\.(?:pdf|zip|docx?|xlsx?|html?)", t, re.I) or re.fullmatch(r"[\d_\-]+", t):
        t = (desc[:50] + "…") if desc else (t or "（件名なし）")
    return t

def guess_cat(t):
    """区分が空の案件は件名から推定（工事＞役務＞物品の順に判定）"""
    if re.search(r"工事|改修|修繕|補修|舗装|建設|解体|設置工", t): return "工事"
    if re.search(r"委託|業務|役務|保守|点検|清掃|警備|運営|運転|調査|設計|測量|管理|賃貸借|リース|印刷|派遣|作業|運搬|処分|整理", t): return "役務"
    if re.search(r"購入|買入|調達|納入|物品|供給|一式|単価|電気|需給|外\d+点|他\d+品目", t): return "物品"
    return ""

def deadline(desc):
    """公告本文から入札の締切日を推定（APIの締切項目が空のことが多いため）。見つからなければ空。"""
    for w in DL_WORDS:
        m = re.search(w + r"[^。]{0,40}?" + DATE, desc)
        if m:
            era, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
            y = int(re.sub(r"\D", "", era) or 1) + (2018 if ("令和" in era or "R" in era) else 0)
            try: return datetime.date(y, mo, d).isoformat()
            except ValueError: continue
    return ""

def fetch(since):
    """都道府県ごとに、公告日が since 以降の案件を取る（1回最大1000件の制限があるため細かく分ける）"""
    found, errors, calls = {}, 0, 0
    targets = [{"LG_Code": f"{i:02d}"} for i in range(1, 48)] + [{"Query": "入札"}]  # 最後は県コードの無い国の機関などの取りこぼし対策
    def run(p):
        nonlocal errors, calls
        try:
            hits, rows = parse(call(p)); calls += 1
        except Exception as e:
            errors += 1; print("取得失敗", p, e); return
        finally:
            time.sleep(1)
        if hits > 1000 and "Category" not in p:  # 1000件を超えたら区分ごとに分けて取り直す
            for c in CATS: run({**p, "Category": c})
            return
        if hits > 1000: WARN.append(f"{p} が{hits}件で上限1000件を超えています（取りこぼしあり）")
        for x in rows:
            if x["key"]: found[x["key"]] = x
    for t in targets:
        run({**t, "CFT_Issue_Date": f"{since}/", "Count": "1000"})
    if errors: WARN.append(f"官公需ポータルAPIの取得失敗 {errors}/{calls + errors}回")
    return found

def mock(today):
    """見た目確認用の架空データ（実在の案件ではない）"""
    rnd = random.Random(1); d0 = datetime.date.fromisoformat(today)
    names = [("物品", "事務用パソコン一式の購入"), ("物品", "公用車（軽自動車）2台の購入"), ("役務", "庁舎清掃業務委託"),
             ("役務", "ホームページ改修業務委託"), ("工事", "市道〇〇線舗装補修工事"), ("工事", "小学校体育館空調設置工事"),
             ("役務", "健康診断業務委託"), ("物品", "防災備蓄品（保存水）の購入"), ("役務", "AI議事録システム導入・保守業務")]
    out = {}
    for i in range(400):
        pi = rnd.randrange(47); c, n = rnd.choice(names); d = d0 - datetime.timedelta(days=rnd.randrange(0, 10))
        out[f"m{i}"] = {"key": f"m{i}", "t": f"【サンプル】{n}", "u": "https://www.kkj.go.jp/", "pc": f"{pi+1:02d}", "city": "",
            "o": f"サンプル{stem(PREFS[pi])}市", "d": d.isoformat(), "e": (d + datetime.timedelta(days=rnd.randrange(7, 30))).isoformat(),
            "op": "", "pe": "", "c": c, "pt": "一般競争入札", "cert": rnd.choice(["", "C D", "A B"]), "loc": "", "s": "", "ft": "html"}
    return out

def pref_of(x):
    try: return PREFS[int(x["pc"]) - 1]
    except Exception: return "国・その他"

def main():
    use_mock = "--mock" in sys.argv
    DATA.mkdir(exist_ok=True); (SITE / "rss").mkdir(parents=True, exist_ok=True)
    today = datetime.datetime.now(JST).date().isoformat()
    db_path = DATA / "notices.json"
    db = json.loads(db_path.read_text("utf-8")) if db_path.exists() and not use_mock else {}
    since = (datetime.date.fromisoformat(today) - datetime.timedelta(days=int(os.environ.get("NYU_DAYS", "3")))).isoformat()
    cur = mock(today) if use_mock else fetch(since)
    first = not db
    # AI見本（ai_sample_*.py）用に、今回取得した公告の本文を書き出す（公開もコミットもしない。本文はサイズが大きいので notices.json には入れない）
    full = [{**{k: v for k, v in x.items() if k != "_full"}, "text": x.get("_full", "")} for x in cur.values()]
    (DATA / "cand_full.json").write_text(json.dumps(full, ensure_ascii=False), "utf-8")
    for x in cur.values(): x.pop("_full", None)
    for k, x in cur.items():
        x["f"] = db.get(k, {}).get("f") or (x["d"] if first else today)  # 初回は公告日を掲載日にする（全部が「新着」にならないように）
        db[k] = x
    cutoff = (datetime.date.fromisoformat(today) - datetime.timedelta(days=KEEP_DAYS)).isoformat()
    db = {k: x for k, x in db.items() if x["d"] >= cutoff or (x["e"] and x["e"] >= today)}
    if not use_mock: db_path.write_text(json.dumps(db, ensure_ascii=False, separators=(",", ":")), "utf-8")
    rows = sorted(db.values(), key=lambda x: (x["f"], x["d"]), reverse=True)
    for x in rows: x["p"] = pref_of(x); x["n"] = x["f"] == today
    build_index(rows, today); build_pref_pages(rows, today); build_rss(rows)
    if (BASE / "static").is_dir(): shutil.copytree(BASE / "static", SITE, dirs_exist_ok=True)  # 申込みページなど手書きのページ
    new = [x for x in rows if x["n"]]
    if not use_mock and not cur: WARN.append("官公需ポータルから1件も取得できません")
    by = {}
    for x in new: by[x["p"]] = by.get(x["p"], 0) + 1
    st = {"date": today, "updated_at": datetime.datetime.now(JST).isoformat(timespec="seconds"), "total": len(rows), "new": len(new),
          "new_by_cat": {c: sum(1 for x in new if x["c"] == c) for c in CATS.values()},
          "new_by_pref": dict(sorted(by.items(), key=lambda kv: -kv[1])), "fetched": len(cur), "warnings": WARN}
    (SITE / "status.json").write_text(json.dumps(st, ensure_ascii=False, indent=1), "utf-8")
    print(f"掲載 {len(rows)}件 / 本日の新着 {len(new)}件"); [print("警告:", w) for w in WARN]

def row_json(x): return {k: x[k] for k in ("t", "u", "p", "o", "d", "e", "c", "pt", "cert", "n", "s")}

def build_index(rows, today):
    tpl = (BASE / "template_20261221_Ver004.html").read_text("utf-8")
    links = "".join(f'<a href="{g}/">{stem(q)}<small>{sum(1 for x in rows if x["p"] == q)}</small></a>' for q, g in zip(PREFS, SLUG))
    out = (tpl.replace("/*DATA*/[]", json.dumps([row_json(x) for x in rows[:INDEX_MAX]], ensure_ascii=False, separators=(",", ":")))
           .replace("{{UPDATED}}", today).replace("{{SITE}}", SITE_URL).replace("{{TOTAL}}", f"{len(rows):,}")
           .replace("{{NNEW}}", str(sum(1 for x in rows if x["n"]))).replace("<!--PREFLINKS-->", links))
    (SITE / "index.html").write_text(out, "utf-8")

def item_html(x, today):
    b = ('<span class="badge b-new">新着</span>' if x["n"] else "") + (f'<span class="badge b-cat">{html.escape(x["c"])}</span>' if x["c"] else "")
    if x["e"]:
        dl = (datetime.date.fromisoformat(x["e"]) - datetime.date.fromisoformat(today)).days
        if 0 <= dl <= 7: b += f'<span class="badge b-due">締切まで{dl}日</span>'
    meta = [html.escape(x["o"])] if x["o"] else []
    meta += [f"公告 {x['d']}"] + ([f"締切 {x['e']}"] if x["e"] else []) + ([html.escape(x["pt"])] if x["pt"] else []) + \
            ([f"等級 {html.escape(x['cert'])}"] if x["cert"] else [])
    return (f'<li class="item">{b}<a href="{html.escape(x["u"])}" target="_blank" rel="noopener nofollow">{html.escape(x["t"])}</a>'
            f'<div class="meta">{"".join(f"<span>{m}</span>" for m in meta)}</div></li>')

def build_pref_pages(rows, today):
    tpl = (BASE / "template_pref_20261221_Ver004.html").read_text("utf-8")
    ym = f"{today[:4]}年{int(today[5:7])}月"
    nav = "".join(f'<a href="../{g}/">{stem(q)}</a>' for q, g in zip(PREFS, SLUG))
    urls = [f"{SITE_URL}/"]
    for p, slug in zip(PREFS, SLUG):
        r = [x for x in rows if x["p"] == p]
        cnt = {c: sum(1 for x in r if x["c"] == c) for c in CATS.values()}
        orgs = sorted({x["o"] for x in r if x["o"]}, key=lambda o: -sum(1 for x in r if x["o"] == o))[:5]
        desc = (f"{p}の官公庁・自治体の入札公告{len(r)}件（物品{cnt['物品']}・工事{cnt['工事']}・役務{cnt['役務']}）を毎朝自動で更新。"
                + (f"発注機関：{'、'.join(orgs)}など。" if orgs else ""))
        rep = {"{{PREF}}": p, "{{STEM}}": stem(p), "{{SLUG}}": slug, "{{YM}}": ym, "{{UPDATED}}": today, "{{SITE}}": SITE_URL,
               "{{N}}": str(len(r)), "{{NNEW}}": str(sum(1 for x in r if x["n"])), "{{N1}}": str(cnt["物品"]), "{{N2}}": str(cnt["工事"]),
               "{{N3}}": str(cnt["役務"]), "{{DESC}}": html.escape(desc[:160]), "{{PREF_Q}}": urllib.parse.quote(p), "{{NAV}}": nav,
               "{{MORE}}": (f'<p class="more">ほか{len(r) - PAGE_MAX}件は <a href="../?pref={urllib.parse.quote(p)}">一覧ページ</a> で絞り込めます。</p>' if len(r) > PAGE_MAX else ""),
               "{{LIST}}": "".join(item_html(x, today) for x in r[:PAGE_MAX]) or "<li>現在、掲載中の入札公告はありません。</li>"}
        out = tpl
        for k, v in rep.items(): out = out.replace(k, v)
        d = SITE / slug; d.mkdir(parents=True, exist_ok=True); (d / "index.html").write_text(out, "utf-8")
        urls.append(f"{SITE_URL}/{slug}/")
    (SITE / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<url><loc>{u}</loc><lastmod>{today}</lastmod><changefreq>daily</changefreq></url>" for u in urls) + "</urlset>", "utf-8")
    (SITE / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n", "utf-8")

def build_rss(rows):
    for p in PREFS:
        items = [x for x in rows if x["p"] == p][:50]
        body = "".join(f"<item><title>{html.escape(('[' + x['c'] + '] ' if x['c'] else '') + x['t'])}</title><link>{html.escape(x['u'])}</link>"
                       f"<guid isPermaLink=\"false\">{html.escape(x['key'])}</guid><description>{html.escape(x['o'] + ' / 公告 ' + x['d'] + (' / 締切 ' + x['e'] if x['e'] else ''))}</description></item>" for x in items)
        (SITE / "rss" / f"{p}.xml").write_text(f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{p}の入札情報 新着</title>'
            f"<link>{SITE_URL}/</link><description>官公需情報ポータルサイト掲載の入札公告</description>{body}</channel></rss>", "utf-8")

if __name__ == "__main__":
    main()
