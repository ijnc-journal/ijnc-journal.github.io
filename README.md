# IJNC static website

OJS を廃止し、GitHub Pages で配信する静的サイト。`docs/` が公開ディレクトリ。

## 構成

| パス | 内容 |
|---|---|
| `data/articles.json` | 全号・全論文の書誌情報（**正本**。誤りはここを直接直す） |
| `data/pages/*.html` | 固定ページ（About / Submission / Indexing / Editorial Team）の本文 |
| `data/editorial.json` | 編集委員（あれば Editorial Team ページはこちらから生成） |
| `assets/` | CSS・ロゴ・表紙画像 |
| `files/` | 配布ファイル（IJNC スタイルファイル） |
| `docs/pdf/` | 論文 PDF（生成物ではなく正本。消さないこと） |
| `docs/` のその他 | `tools/build.py` の生成物 |
| `tools/extract.py` | 旧 OJS からの一回限りの移行スクリプト（再実行不要） |

## 新しい号を出すとき

これまで通り `ijnc/volVnumN/` に xlsx と `pdf/upload/*.pdf`（と `pdf/volVnumN.csv`）を用意してから:

```
cd ijnc/web
python -I tools/add_issue.py 17 1 --date 2027-01-05 --dry-run   # 内容確認
python -I tools/add_issue.py 17 1 --date 2027-01-05             # data/articles.json に追加・PDF を docs/pdf へコピー
python -I tools/build.py                                        # HTML 生成
python -m http.server -d docs 8000                              # http://localhost:8000 で確認
git add -A && git commit -m "Vol. 17 No. 1" && git push         # 公開
```

アブストラクト・キーワードは PDF から自動抽出するので、`--dry-run` の WARNING と生成ページを確認し、
おかしい箇所は `data/articles.json` を直接修正して `build.py` を再実行する。所属は xlsx に「affiliations」列（著者順に `;` 区切り、全員同じなら1つ）を足せば取り込まれる。無ければ空欄になるので、
必要なら `articles.json` に手で書く（Google Scholar 用メタデータにも反映される）。

既刊号（vol1〜vol16no2）の著者名・所属は、旧 OJS の DB（手入力の登録データ）から取得している。

## 公開先と旧ドメイン

- 本体サイト: `docs/` を GitHub Pages（`tools/build.py` の `GITHUB_URL` / `GITHUB_BASE`）で配信。正式 URL はこちら。
- 旧ドメイン `www.ijnc.org`: `build.py` が `../ijnc-redirect/` に**転送専用サイト**を生成する（別リポジトリ、Custom domain
  `www.ijnc.org`）。旧 OJS の URL（`/index.php/ijnc/article/view/{id}` など、OJS DB 由来の対応表で記事単位）と、
  本体の全ページのパスを github.io の同じページへ転送する。対応表に無い URL は `404.html` の JavaScript が処理する。
- `build.py` を実行したら、本体リポジトリと `ijnc-redirect` リポジトリの**両方**を push する（新しい号のページも
  旧ドメイン側に転送ページが作られるため）。

## DOI

DOI は J-STAGE が付与する `10.15803/ijnc.<巻>.<号>_<開始ページ>`。`add_issue.py` が自動で設定し、論文ページの
DOI リンク・`citation_doi`・BibTeX に反映される。J-STAGE 登載後に `https://doi.org/<DOI>` が開けるか確認し、
違っていれば `articles.json` の `doi` を直す（例外: Vol.16 No.1 p.2 は `10.15803/ijnc.16.1_2_19`）。

## ドメイン（ijnc.org）を手放すとき

1. 先に済ませること: DBLP・DOAJ のリンクを DOI か github.io の URL に変更してもらう、連絡先メール（`ijnc11@ijnc.org`）の変更、
   IJNC.sty の柱（`www.ijnc.org`）の変更
2. `tools/build.py` の `LEGACY_DOMAIN = None` にして `build.py` を実行（転送サイトは生成されなくなる）
3. GitHub の `ijnc-redirect` リポジトリを削除（または Pages を無効化）

本体サイトは何も変わらない。

## 公開（GitHub Pages）

本体:
1. Organization（例 `ijnc-journal`）を作り、リポジトリ `ijnc-journal.github.io`（Public）を作成。`build.py` の `GITHUB_URL` をその URL にする
2. このディレクトリを push（PDF 込みで約 460MB。1 ファイル 100MB 制限内）
3. Settings → Pages → Source: `Deploy from a branch`、Branch: `main` / `/docs`。Custom domain は**設定しない**

旧ドメインの転送サイト:
1. 同じ Organization にリポジトリ `ijnc-redirect`（Public）を作り、`../ijnc-redirect/` を push
2. Settings → Pages → Branch: `main` / `/ (root)`。Custom domain は `www.ijnc.org`（`CNAME` で設定済み）
3. DNS: `www` を `<organization>.github.io` への CNAME に。apex（`ijnc.org`）は A レコード 4 つ
   （185.199.108.153 / .109.153 / .110.153 / .111.153）。**MX（メール）は変更しない**
4. 反映後 Settings → Pages で `Enforce HTTPS` を有効化
