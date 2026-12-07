"""テスト共通の設定とフィクスチャ。

Google系ライブラリが未インストールでもテストが走るよう、無ければ最小限のスタブを差し込む。
（インストール済みなら本物が使われる。テストでは外部通信も認証も一切行わない。）
"""

from __future__ import annotations
from .GOOGLE_PHOTO import GoogleAPI as gpu

import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _install_google_stubs() -> None:
    try:
        import google.auth.transport.requests  # noqa: F401
        import google.oauth2.credentials  # noqa: F401
        import google_auth_oauthlib.flow  # noqa: F401

        return
    except ImportError:
        pass

    def module(name: str, **attrs) -> types.ModuleType:
        mod = types.ModuleType(name)
        mod.__dict__.update(attrs)
        sys.modules[name] = mod
        return mod

    google = module("google", __path__=[])
    auth = module("google.auth", __path__=[])
    transport = module("google.auth.transport", __path__=[])
    transport_requests = module(
        "google.auth.transport.requests", Request=MagicMock)
    oauth2 = module("google.oauth2", __path__=[])
    credentials = module("google.oauth2.credentials", Credentials=MagicMock)
    oauthlib = module("google_auth_oauthlib", __path__=[])
    flow = module("google_auth_oauthlib.flow", InstalledAppFlow=MagicMock)

    google.auth, google.oauth2 = auth, oauth2
    auth.transport = transport
    transport.requests = transport_requests
    oauth2.credentials = credentials
    oauthlib.flow = flow


_install_google_stubs()


class InMemoryAlbumStore:
    """テスト用のアルバムストア（AlbumStore プロトコル準拠）。"""

    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self.data: dict[str, str] = dict(initial or {})

    def get(self, title: str) -> str | None:
        return self.data.get(title)

    def set(self, title: str, album_id: str) -> None:
        self.data[title] = album_id


def make_response(status_code: int = 200, json_data=None, text: str = ""):
    """requests.Response の代役を作る。"""
    import requests

    resp = MagicMock()
    resp.status_code = status_code
    resp.ok = status_code < 400
    resp.text = text
    resp.json.return_value = json_data if json_data is not None else {}

    def raise_for_status():
        if status_code >= 400:
            raise requests.HTTPError(f"{status_code} error", response=resp)

    resp.raise_for_status.side_effect = raise_for_status
    return resp


@pytest.fixture
def creds():
    c = MagicMock()
    c.token = "test-token"
    c.expired = False
    c.refresh_token = "refresh"
    c.valid = True
    c.to_json.return_value = '{"token": "test-token"}'
    return c


@pytest.fixture
def store():
    return InMemoryAlbumStore()


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    """リトライ待ちでテストが遅くならないよう sleep を潰し、呼び出しを記録する。"""
    sleeps: list[float] = []
    monkeypatch.setattr(gpu.time, "sleep", lambda s: sleeps.append(s))
    return sleeps


@pytest.fixture
def uploader(monkeypatch, creds, store, tmp_path):
    """認証・通信をモックしたアップローダー。_session を差し替えて呼び出しを検証できる。"""
    monkeypatch.setattr(gpu.GooglePhotosUploader,
                        "_authenticate", lambda self: creds)
    up = gpu.GooglePhotosUploader(
        client_secret=tmp_path / "client_secret.json",
        token_file=tmp_path / "token.json",
        album_store=store,
    )
    up._session = MagicMock()
    return up


@pytest.fixture
def image_file(tmp_path):
    path = tmp_path / "photo.jpg"
    path.write_bytes(b"\xff\xd8\xff fake jpeg data")
    return path
