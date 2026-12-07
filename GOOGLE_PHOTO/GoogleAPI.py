"""Google Photos Library API を使った画像アップローダー。

機能:
    - 画像のアップロード（リトライ付き）
    - アルバムの作成・存在確認・タイトルからのID解決
    - 既存メディアアイテムのアルバムへの追加

使い方:
    uploader = GooglePhotosUploader(
        client_secret="client_secret.json",
        token_file="token.json",
        album_store_path="album_database.db",  # KVStore の保存先
    )
    uploader.upload_to_album("photo.jpg", album_title="My Album", description="memo")
"""
from __future__ import annotations
import time
import requests

from loguru import logger
from pathlib import Path
from typing import Any, Protocol

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

try:
    from .truncateDescription import truncate_description
except ImportError:
    from truncateDescription import truncate_description


API_BASE = "https://photoslibrary.googleapis.com/v1"
SCOPES = [
    "https://www.googleapis.com/auth/photoslibrary.appendonly",
    "https://www.googleapis.com/auth/photoslibrary.readonly.appcreateddata",
]

MAX_RETRIES = 5
RETRYABLE_STATUS = (429, 500, 503)
REQUEST_TIMEOUT = 60  # 秒


# --------------------------------------------------------------------------
# ヘルパー
# --------------------------------------------------------------------------


class AlbumStore(Protocol):
    """アルバムタイトル -> アルバムID の保存先インターフェース。

    get / set を持つ任意のオブジェクト（SQLite, Redis など）に差し替え可能。
    """

    def get(self, title: str) -> str | None: ...

    def set(self, title: str, album_id: str) -> None: ...


def _default_album_store(path: str | Path) -> AlbumStore:
    """既定のアルバム保存先（自作ライブラリ KVStore）を作る。

    テスト時に KVStore が無くても動くよう、必要になった時点で import する。
    """
    from KEY_VALUE import KVStore

    return KVStore(path)


# --------------------------------------------------------------------------
# 本体
# --------------------------------------------------------------------------
class GooglePhotosUploader:
    """Google Photos APIとの通信（アップロード・アルバム操作）を行うクラス。"""

    def __init__(
        self,
        client_secret: str | Path = "client_secret.json",
        token_file: str | Path = "token.json",
        album_store: AlbumStore | None = None,
        album_store_path: str | Path = "album_database.db",
    ) -> None:
        self.client_secret = Path(client_secret)
        self.token_file = Path(token_file)
        self.album_store: AlbumStore = album_store or _default_album_store(
            album_store_path
        )

        self._session = requests.Session()
        self._creds = self._authenticate()
        self._verified_albums: set[str] = set()  # 存在確認済みのアルバムID

    # ---- 認証 -------------------------------------------------------------
    def _authenticate(self) -> Credentials:
        """保存済みトークンを読み込み、必要なら更新・新規認証する。"""
        creds: Credentials | None = None
        if self.token_file.exists():
            creds = Credentials.from_authorized_user_file(
                str(self.token_file), SCOPES)

        if creds and creds.valid:
            return creds

        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                str(self.client_secret), SCOPES
            )
            creds = flow.run_local_server(port=0)

        self.token_file.write_text(creds.to_json(), encoding="utf-8")
        return creds

    def _headers(self, **extra: str) -> dict[str, str]:
        """期限切れならトークンを更新したうえで、認証ヘッダーを返す。"""
        if self._creds.expired and self._creds.refresh_token:
            self._creds.refresh(Request())
            self.token_file.write_text(self._creds.to_json(), encoding="utf-8")
        return {"Authorization": f"Bearer {self._creds.token}", **extra}

    # ---- アルバム ---------------------------------------------------------
    def create_album(self, title: str) -> str:
        """アルバムを作成して albumId を返す。"""
        response = self._session.post(
            f"{API_BASE}/albums",
            headers=self._headers(**{"Content-Type": "application/json"}),
            json={"album": {"title": title}},
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        return response.json()["id"]

    def album_exists(self, album_id: str) -> bool:
        """Google Photos 側にアルバムが実在するか確認する。

        404 のみ「存在しない」とみなし、それ以外のエラーは例外にする
        （一時的な障害でアルバムが重複作成されるのを防ぐため）。
        """
        if not album_id:
            return False
        response = self._session.get(
            f"{API_BASE}/albums/{album_id}",
            headers=self._headers(),
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code == 404:
            logger.warning("アルバムが削除されています: %s", album_id)
            return False
        response.raise_for_status()
        return True

    def add_media_to_album(
        self, album_id: str, media_item_ids: str | list[str] | None
    ) -> bool:
        """既存のメディアアイテムをアルバムに追加する（最大50件）。"""
        if not media_item_ids:
            return False
        ids = [media_item_ids] if isinstance(
            media_item_ids, str) else list(media_item_ids)
        ids = [i for i in ids if i]
        if not ids:
            return False

        response = self._session.post(
            f"{API_BASE}/albums/{album_id}:batchAddMediaItems",
            headers=self._headers(**{"Content-Type": "application/json"}),
            json={"mediaItemIds": ids},
            timeout=REQUEST_TIMEOUT,
        )
        if response.ok:
            logger.info("アルバム(ID: %s)に %d 件追加しました", album_id, len(ids))
            return True

        logger.error(
            "アルバムへの追加に失敗 (Status %s): %s", response.status_code, response.text
        )
        response.raise_for_status()
        return False

    def get_or_create_album_id(self, album_title: str) -> str | None:
        """タイトルからアルバムIDを返す。実体が無ければ作り直す。"""
        if not album_title:
            return None

        try:
            album_id = self.album_store.get(album_title)

            if album_id:
                # 同一セッション内では1アルバムにつき1回だけ存在確認する
                if album_id in self._verified_albums:
                    return album_id
                if self.album_exists(album_id):
                    self._verified_albums.add(album_id)
                    return album_id

            logger.info("アルバム '%s' を新規作成します", album_title)
            album_id = self.create_album(album_title)
            self.album_store.set(album_title, album_id)
            self._verified_albums.add(album_id)
            return album_id
        except Exception:
            logger.exception("アルバム処理でエラーが発生しました")
            return None

    # ---- アップロード -----------------------------------------------------
    def _upload_binary(self, file_path: Path) -> str | None:
        """バイナリを送信し、uploadToken を返す。失敗時は None。"""
        headers = self._headers(
            **{
                "Content-Type": "application/octet-stream",
                "X-Goog-Upload-File-Name": file_path.name,
                "X-Goog-Upload-Protocol": "raw",
            }
        )

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                with file_path.open("rb") as f:
                    response = self._session.post(
                        f"{API_BASE}/uploads",
                        data=f,
                        headers=headers,
                        timeout=REQUEST_TIMEOUT,
                    )
                response.raise_for_status()
                return response.text
            except (requests.RequestException, OSError) as e:
                if attempt == MAX_RETRIES:
                    logger.error("ファイルの送信に失敗しました（リトライ上限）: %s", e)
                    return None
                logger.warning(
                    "送信エラー。3秒後にリトライします (%d/%d): %s",
                    attempt, MAX_RETRIES, e,
                )
                time.sleep(3)
        return None

    def _create_media_item(
        self, upload_token: str, description: str, album_id: str | None
    ) -> dict[str, Any] | None:
        """uploadToken からメディアアイテムを作成する。"""
        body: dict[str, Any] = {
            "newMediaItems": [
                {
                    "description": description,
                    "simpleMediaItem": {"uploadToken": upload_token},
                }
            ]
        }
        if album_id:
            body["albumId"] = album_id
            body["albumPosition"] = {"position": "FIRST_IN_ALBUM"}

        response = None
        for attempt in range(1, MAX_RETRIES + 1):
            response = self._session.post(
                f"{API_BASE}/mediaItems:batchCreate",
                headers=self._headers(),
                json=body,
                timeout=REQUEST_TIMEOUT,
            )

            if response.status_code == 200:
                if attempt > 1:
                    logger.info("リトライ後に投稿に成功しました")
                return response.json()

            if response.status_code in RETRYABLE_STATUS:
                wait = min(2 ** (attempt - 1), 60)  # 指数バックオフ（最大60秒）
                logger.warning(
                    "%s エラー。%d秒後にリトライします (%d/%d): %s",
                    response.status_code, wait, attempt, MAX_RETRIES, response.text,
                )
                body.pop("albumPosition", None)  # 位置指定は2回目以降外す
                time.sleep(wait)
                continue

            logger.error(
                "batchCreate 失敗: status=%s body=%s", response.status_code, response.text
            )
            response.raise_for_status()

        logger.error("リトライ上限に達しました")
        if response is not None:
            response.raise_for_status()
        return None

    def upload_photo(
        self,
        file_path: str | Path,
        description: str = "",
        album_id: str | None = None,
    ) -> dict[str, Any] | None:
        """画像をアップロードする。

        Args:
            file_path: アップロードするファイルのパス
            description: 説明文（長すぎる場合は切り詰められる）
            album_id: 追加先アルバムのID（省略可）

        Returns:
            APIのレスポンス(dict)。失敗・スキップ時は None。
        """
        path = Path(file_path)

        if not path.is_file():
            logger.warning("ファイルが存在しません: %s", path)
            return None
        if path.stat().st_size == 0:
            logger.warning("ファイルが空（0バイト）です: %s", path)
            return None

        description = truncate_description(description)

        upload_token = self._upload_binary(path)
        if upload_token is None:
            return None

        logger.debug("album_id=%s", album_id)
        result = self._create_media_item(upload_token, description, album_id)
        logger.debug("処理結果: %s", result)
        return result

    def upload_to_album(
        self,
        file_path: str | Path,
        album_title: str = "",
        description: str = "",
    ) -> dict[str, Any] | None:
        """アルバムを（必要なら作成して）画像をアップロードする。"""
        album_id = self.get_or_create_album_id(album_title)
        return self.upload_photo(file_path, description=description, album_id=album_id)
