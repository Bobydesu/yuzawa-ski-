# 湯沢スキー場ボード

1時間ごとに自動更新される、湯沢エリア7スキー場のまとめページ。

## セットアップ(10分)
1. GitHubで新しいリポジトリを作り、このフォルダの中身をすべてpushする
2. Settings → Secrets and variables → Actions → New repository secret
   名前 `ANTHROPIC_API_KEY` に、Anthropic APIキーを登録(公式サイトの内容を読み取るのに使用)
3. Settings → Pages → Source: `Deploy from a branch` / Branch: `main` / Folder: `/docs`
4. Actions → update-data → Run workflow で初回実行
5. 公開URL(https://<ユーザー名>.github.io/<リポジトリ名>/)を開く

以降は毎時自動で `docs/data.json` が更新されます。

## 調整するところ
- `config/resorts.json` : スキー場ごとの座標、標高、取得するページのURL
  (積雪速報・リフト券のページを `urls` に足すほど、読み取れる項目が増えます)
- `scripts/update.py` の `crowd()` : 混雑の推定ルール
