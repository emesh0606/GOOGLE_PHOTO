"""テスト共通の設定とフィクスチャ。

このファイルの役割:
    1. Google系ライブラリが未インストールでもテストが走るよう、無ければ最小限のスタブを差し込む
       （インストール済みなら本物が使われる）。
    2. 全テストで使う共通部品（ダミーのアルバム保存先、ダミーのHTTPレスポンス、
       認証・通信をモックしたアップローダー）を用意する。

テストでは外部通信も認証も一切行わない。
"""

from __future__ import annotations

import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# リポジトリのルート（tests の1つ上）を検索パスに追加し、
# `from GOOGLE_PHOTO import ...` でパッケージを読み込めるようにする。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _install_google_stubs() -> None:
    """Google系ライブラリが無い環境用に、空の代用モジュールを sys.modules に登録する。"""
    try:
        # 本物が入っていれば何もしない
        import google.auth.transport.requests  # noqa: F401
        import google.oauth2.credentials  # noqa: F401
        import google_auth_oauthlib.flow  # noqa: F401

        return
    except ImportError:
        pass

    def module(name: str, **attrs) -> types.ModuleType:
        """名前と属性を指定して、ダミーのモジュールを作って登録する。"""
        mod = types.ModuleType(name)
        mod.__dict__.update(attrs)
        sys.modules[name] = mod
        return mod

    # `import google.auth.transport.requests` のような階層付きの import が通るよう、
    # 親パッケージ（__path__ を持つモジュール）から順に作る。
    google = module("google", __path__=[])
    auth = module("google.auth", __path__=[])
    transport = module("google.auth.transport", __path__=[])
    transport_requests = module("google.auth.transport.requests", Request=MagicMock)
    oauth2 = module("google.oauth2", __path__=[])
    credentials = module("google.oauth2.credentials", Credentials=MagicMock)
    oauthlib = module("google_auth_oauthlib", __path__=[])
    flow = module("google_auth_oauthlib.flow", InstalledAppFlow=MagicMock)

    # 親モジュールの属性にも子を結び付ける（属性アクセスでも辿れるようにする）
    google.auth, google.oauth2 = auth, oauth2
    auth.transport = transport
    transport.requests = transport_requests
    oauth2.credentials = credentials
    oauthlib.flow = flow


# 本体モジュールを import する前にスタブを入れておく必要がある
_install_google_stubs()

from GOOGLE_PHOTO import GoogleAPI as gpu  # noqa: E402


class InMemoryAlbumStore:
    """テスト用のアルバム保存先（メモリ上の辞書）。

    本番の KVStore の代わりに使う。AlbumStore プロトコル（get / set）を満たす。
    """

    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self.data: dict[str, str] = dict(initial or {})

    def get(self, title: str) -> str | None:
        """タイトルに対応するアルバムIDを返す。無ければ None。"""
        return self.data.get(title)

    def set(self, title: str, album_id: str) -> None:
        """タイトルとアルバムIDの対応を保存する。"""
        self.data[title] = album_id


def make_response(status_code: int = 200, json_data=None, text: str = ""):
    """requests.Response の代役を作る。

    Args:
        status_code: HTTPステータスコード。400以上なら raise_for_status() が HTTPError を投げる。
        json_data: .json() が返す内容。
        text: .text の内容（アップロードトークンなどに使う）。
    """
    import requests

    resp = MagicMock()
    resp.status_code = status_code
    resp.ok = status_code < 400
    resp.text = text
    resp.json.return_value = json_data if json_data is not None else {}

    def raise_for_status():
        # 本物の Response と同じく、エラーのときだけ例外を投げる
        if status_code >= 400:
            raise requests.HTTPError(f"{status_code} error", response=resp)

    resp.raise_for_status.side_effect = raise_for_status
    return resp


@pytest.fixture
def creds():
    """有効期限内のダミー認証情報。"""
    c = MagicMock()
    c.token = "test-token"
    c.expired = False
    c.refresh_token = "refresh"
    c.valid = True
    c.to_json.return_value = '{"token": "test-token"}'
    return c


@pytest.fixture
def store():
    """空のダミーアルバム保存先。"""
    return InMemoryAlbumStore()


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    """リトライ待ちでテストが遅くならないよう time.sleep を潰す（全テストに自動適用）。

    待とうとした秒数はリストに記録して返すので、バックオフ間隔の確認に使える。
    """
    sleeps: list[float] = []
    monkeypatch.setattr(gpu.time, "sleep", lambda s: sleeps.append(s))
    return sleeps


@pytest.fixture
def uploader(monkeypatch, creds, store, tmp_path):
    """認証と通信をモックしたアップローダー。

    - _authenticate を差し替えて、OAuthのブラウザ認証を走らせない。
    - _session を MagicMock にして、実際のHTTP通信をせず、呼び出し内容を検証できるようにする。
    """
    monkeypatch.setattr(gpu.GooglePhotosUploader, "_authenticate", lambda self: creds)
    up = gpu.GooglePhotosUploader(
        client_secret=tmp_path / "client_secret.json",
        token_file=tmp_path / "token.json",
        album_store=store,
    )
    up._session = MagicMock()
    return up


@pytest.fixture
def image_file(tmp_path):
    """中身が空でないダミー画像ファイル（テストごとの一時フォルダに作る）。"""
    path = tmp_path / "photo.jpg"
    path.write_bytes(b"\xff\xd8\xff fake jpeg data")
    return path
