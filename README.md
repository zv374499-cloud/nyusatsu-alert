# 入札情報 新着アラート

中小企業庁「官公需情報ポータルサイト」検索API（キー不要）から、国・自治体の入札公告を毎朝自動で取得し、
都道府県・区分（物品/工事/役務）・キーワードで絞れる一覧ページ、47都道府県別ページ、都道府県別の新着RSSを生成します。
公開先: https://nyusatsu.sirabe.jp

- `nyusatsu_alert_20261221_Ver003.py` … 取得・差分判定・サイト生成（標準ライブラリのみ）。APIで空のことが多い区分は件名から、締切は公告本文から推定
- `template_20261221_Ver004.html` / `template_pref_20261221_Ver004.html` … 一覧ページ／都道府県ページのひな形
- `data/notices.json` … 取得済みデータ（前日との差分で「新着」を判定。公告から45日超かつ締切切れは削除）
- `post_x_20261221_Ver002.py` … 今日の新着件数（区分・地域の内訳）をXに投稿。Secretsに `X_CLIENT_ID` `X_CLIENT_SECRET` `X_REFRESH_TOKEN` を登録すると有効（Client ID/Secretは補助金アラートと同じXアプリ。リフレッシュトークンは投稿するアカウントで hojokin-alert の `x_auth_20261220_Ver001.py` を実行して取得）。本文にURLを入れるなら変数 `X_WITH_URL=1`
- `ai_sample_20261221_Ver001.py` … 「AIが読んだ今日の入札公告」。新しく取れた公告から見本向きの1件を選んでAIに読ませ、`site/ai/`（最新＋日付ごとのページ）と `site/ai_today.json`（X投稿用）を作る。これまでの見本は `data/ai_samples.json`。Secretsに `ANTHROPIC_API_KEY` を登録すると有効（1日1回・数円。モデルは変数 `AI_MODEL`、既定 claude-opus-5-5）。根拠の引用は原文と照合し、一致しないものは載せない
- `data/x_token.enc` … 使うたびに新しくなるXのリフレッシュトークンの最新版（暗号化）
- `.github/workflows/daily_20261227_Ver004.yml` … 毎朝6時(JST)に実行し GitHub Pages へ公開

ローカル実行: `python3 nyusatsu_alert_20261221_Ver003.py`（`--mock` で架空のサンプルデータ、環境変数 `NYU_DAYS` で取得日数）

## 失敗通知
取得エラー・タイムアウト・取得0件・1000件上限超え・X投稿失敗があると、ラベル `update-failure` の Issue を立てて持ち主にメンションします。
次に正常に終わった実行で自動的に閉じます。実行結果の集計は `site/status.json`（公開）にも出力しています。

## アクセス計測
公開の直前に `add_analytics_20261227_Ver001.py` が全ページへ Cloudflare Web Analytics のタグとフッターの説明文を入れます（Cookie不使用）。
トークンはファイル先頭の `TOKEN`。sirabe.jp の全サブドメインで共通です。空にすると計測を止められます。
