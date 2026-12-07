# GOOGLE_PHOTO

Google Photos Library API を使って、画像をアップロードしたりアルバムに追加したりする Python ライブラリです。

アルバム名・ファイルのパス・説明文を渡すだけで、アルバムの作成からアップロードまでを行います。

## 特徴

- アルバム名を指定してアップロード（アルバムが無ければ自動で作成）
- Google Photos 側でアルバムが削除されていた場合は、作り直して自動で復旧
- 一時的なエラー（429 / 500 / 503）は指数バックオフでリトライ
- 説明文が長すぎる場合は、API の上限に収まるよう自動で切り詰め
- アルバムIDの保存先を差し替え可能（`AlbumStore`）

## 必要なもの

- Python 3.10 以上
- Google アカウント
- Google Cloud プロジェクト（OAuth クライアントIDの作成に使います）

## セットアップ

### 1. ライブラリのインストール

```bash
pip install -r requirements.txt
```

アルバムIDの保存に使う `KVStore`（`KEY_VALUE`）	というライブラリも別途インストールされてきます。

```bash
# 例: 公開しているリポジトリのURLに置き換えてください
pip install git+https://github.com/<あなたのアカウント>/<KVStoreのリポジトリ>.git
```

自前の保存先を使う場合は、`KVStore` は不要です（後述の「アルバムIDの保存先を変える」を参照）。

### 2. Google Cloud で認証情報を用意する

1. [Google Cloud Console](https://console.cloud.google.com/) でプロジェクトを作成します。
2. 「API とサービス」から **Photos Library API** を有効にします。
3. 「認証情報」で **OAuth クライアント ID** を作成します（アプリケーションの種類は「デスクトップ アプリ」）。
4. ダウンロードしたJSONを `client_secret.json` という名前で保存します。

> **注意:** `client_secret.json` と、初回認証後にできる `token.json` は、**絶対に GitHub へコミットしないでください**。`.gitignore` に入れてあります。

## 使い方

```python
from GOOGLE_PHOTO import GooglePhotosUploader

uploader = GooglePhotosUploader(
    client_secret="client_secret.json",
    token_file="token.json",
)

result = uploader.upload_to_album(
    "photos/trip01.jpg",         # アップロードするファイルのパス
    album_title="旅行2026",       # アルバム名（無ければ作成される）
    description="初日の朝",       # 説明文（省略可）
)

if result is None:
    print("アップロードできませんでした")
```

- 初回だけブラウザが開き、Google アカウントでの認証が求められます。認証後は `token.json` に保存され、次回からは開きません。
- `album_title` を省略すると、アルバムに入れず、ライブラリに直接アップロードされます。
- 戻り値は、成功時は API のレスポンス（辞書）です。ファイルが無い・0バイト・送信に失敗した場合は `None` になります。

### 主なメソッド

| メソッド | 内容 |
| --- | --- |
| `upload_to_album(file_path, album_title="", description="")` | アルバムを用意して、画像をアップロードする（通常はこれだけで足ります） |
| `upload_photo(file_path, description="", album_id=None)` | アルバムIDを直接指定してアップロードする |
| `get_or_create_album_id(album_title)` | アルバム名からIDを取得する（無ければ作成して保存） |
| `create_album(title)` | アルバムを作成して ID を返す |
| `album_exists(album_id)` | アルバムが実在するか確認する |
| `add_media_to_album(album_id, media_item_ids)` | すでにある画像（メディアアイテム）をアルバムに追加する |

### アルバムIDの保存先を変える

既定では `KVStore`（`album_database.db`）に「アルバム名 → ID」を保存します。保存先を変えたい場合は、`get` / `set` を持つオブジェクトを `album_store` に渡します。

```python
class MyStore:
    def __init__(self):
        self.data = {}

    def get(self, title):
        return self.data.get(title)

    def set(self, title, album_id):
        self.data[title] = album_id


uploader = GooglePhotosUploader(album_store=MyStore())
```

## 注意点

- 使用している権限（スコープ）は `photoslibrary.appendonly` と `photoslibrary.readonly.appcreateddata` です。**このアプリが作成したアルバム・画像だけ**が対象になり、既存のアルバムや他のアプリが上げた画像には触れません。
- Google Photos Library API の仕様や利用制限は変わることがあります。詳細は [公式ドキュメント](https://developers.google.com/photos) を確認してください。

## テスト

外部通信や認証は行わず、モックで検証します。

```bash
pip install -r requirements-dev.txt
pytest
```

## フォルダ構成

```
.
├─ GOOGLE_PHOTO/
│   ├─ __init__.py
│   ├─ GoogleAPI.py            # アップローダー本体
│   └─ truncateDescription.py  # 説明文の切り詰め
├─ tests/
│   ├─ conftest.py
│   ├─ test_google_photos_uploader.py
│   └─ test_truncate_description.py
├─ pytest.ini
├─ requirements.txt
└─ requirements-dev.txt
```

## ライセンス

（ライセンスを決めたら、ここに記載してください。例: MIT License）
