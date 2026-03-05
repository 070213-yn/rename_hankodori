# カタログ画像から商品画像を品番リネームするツール

このリポジトリには、**カタログページ PNG をOCRで読み取り**、
カタログ内の各商品画像と手元の商品画像を照合して、
商品画像ファイル名を品番へリネームするCLIがあります。

## 1) 画像はどこに入れる？
次のように置くのが一番わかりやすいです。

```text
rename_hankodori/
  catalog_pages/      # カタログPNG 56枚
  product_images/     # 商品画像 600枚
  rename_from_catalog.py
```

- カタログ画像: `./catalog_pages`
- 商品画像: `./product_images`

## 2) セットアップ
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

> `pytesseract` は別途 `tesseract-ocr` 本体が必要です。

## 3) まずは確認（リネームせずCSVだけ作る）
```bash
python rename_from_catalog.py \
  --catalog-dir ./catalog_pages \
  --product-dir ./product_images \
  --output-map ./rename_map.csv \
  --dry-run
```

## 4) 実際にリネームする（元画像を残したまま）
「ダウンロードしやすい形」にするなら、**別フォルダへ書き出し**が安全です。

```bash
python rename_from_catalog.py \
  --product-dir ./product_images \
  --apply-map ./rename_map.csv \
  --renamed-dir ./renamed_images
```

- `renamed_images` に `品番.jpg` 形式で出力されます
- `product_images` 側の元画像は残ります

## 5) ZIP化してダウンロードしたい
```bash
python rename_from_catalog.py \
  --product-dir ./product_images \
  --apply-map ./rename_map.csv \
  --renamed-dir ./renamed_images \
  --zip-renamed ./renamed_images.zip
```

これで `./renamed_images.zip` が作られるので、その1ファイルをダウンロードすればOKです。

## 主なオプション
- `--min-score`: 照合の最低スコア（初期値 `0.45`）
- `--code-regex`: 品番抽出用正規表現（初期値 `([A-Z0-9][A-Z0-9\-]{3,})`）
- `--move`: 元画像を移動してリネーム（元画像を残したくない場合）
- `--crop-cache-dir`: カタログから抽出した商品候補切り出し画像の保存先
- `--renamed-dir`: 別フォルダにリネーム結果を出力（推奨）
- `--zip-renamed`: `--renamed-dir` をzip化する出力先

## 注意
- OCR精度は紙面レイアウトや解像度に影響されます。
- 同一品番が複数画像に存在する場合、連番サフィックスを自動付与します。
