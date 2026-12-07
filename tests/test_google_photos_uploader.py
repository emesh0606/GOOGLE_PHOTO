"""GooglePhotosUploader（GoogleAPI.py）のテスト。

外部通信・認証は行わず、requests.Session と認証情報をモックに差し替えて検証する
（共通の部品は conftest.py を参照）。

構成:
    TestAuthenticate     … 認証（トークンの再利用・更新・初回認証）
    TestCreateAlbum ほか … アルバムの作成・存在確認・追加・ID解決
    TestUploadBinary ほか … 画像データの送信とメディアアイテムの作成（リトライ含む）
    TestUploadToAlbum    … アルバム作成からアップロードまでの一連の流れ
    TestConstructor      … 初期化（アルバム保存先の既定値）
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import requests

from GOOGLE_PHOTO import GoogleAPI as gpu
from conftest import InMemoryAlbumStore, make_response

# 説明文の切り詰め（truncate_description）自体のテストは test_truncate_description.py で行う。
# ここでは「Google Photos API の上限を超えない」ことだけ確認する。
GOOGLE_PHOTOS_DESCRIPTION_LIMIT = 1000


# ------------------------------------------------------------------- auth
class TestAuthenticate:
    """認証まわり。OAuthのブラウザ認証やトークンの保存・更新を確認する。"""

    @pytest.fixture
    def bare(self, tmp_path):
        """__init__ を通さずに作ったアップローダー（_authenticate 単体をテストするため）。"""
        up = gpu.GooglePhotosUploader.__new__(gpu.GooglePhotosUploader)
        up.client_secret = tmp_path / "client_secret.json"
        up.token_file = tmp_path / "token.json"
        return up

    def test_valid_saved_token_is_reused(self, bare, monkeypatch, creds):
        """保存済みトークンが有効なら、そのまま使い、ブラウザ認証は始めない。"""
        bare.token_file.write_text("{}")
        monkeypatch.setattr(
            gpu.Credentials,
            "from_authorized_user_file",
            MagicMock(return_value=creds),
            raising=False,
        )
        flow = MagicMock()
        monkeypatch.setattr(gpu, "InstalledAppFlow", flow)

        assert bare._authenticate() is creds
        flow.from_client_secrets_file.assert_not_called()

    def test_expired_token_is_refreshed_and_saved(self, bare, monkeypatch, creds):
        """期限切れトークンは更新（refresh）し、新しい内容をファイルに保存する。"""
        creds.valid = False
        creds.expired = True
        bare.token_file.write_text("{}")
        monkeypatch.setattr(
            gpu.Credentials,
            "from_authorized_user_file",
            MagicMock(return_value=creds),
            raising=False,
        )
        monkeypatch.setattr(gpu, "Request", MagicMock())

        assert bare._authenticate() is creds
        creds.refresh.assert_called_once()
        assert bare.token_file.read_text() == '{"token": "test-token"}'

    def test_no_token_starts_oauth_flow(self, bare, monkeypatch, creds):
        """トークンファイルが無ければ、OAuth認証フローを開始して結果を保存する。"""
        flow = MagicMock()
        flow.from_client_secrets_file.return_value.run_local_server.return_value = creds
        monkeypatch.setattr(gpu, "InstalledAppFlow", flow)

        assert bare._authenticate() is creds
        flow.from_client_secrets_file.assert_called_once_with(
            str(bare.client_secret), gpu.SCOPES
        )
        assert bare.token_file.exists()

    def test_headers_refresh_expired_token(self, uploader, creds, monkeypatch):
        """ヘッダー作成時に期限切れなら更新し、追加ヘッダーも含めて返す。"""
        creds.expired = True
        monkeypatch.setattr(gpu, "Request", MagicMock())

        headers = uploader._headers(**{"X-Test": "1"})

        creds.refresh.assert_called_once()
        assert headers == {"Authorization": "Bearer test-token", "X-Test": "1"}

    def test_headers_without_refresh(self, uploader, creds):
        """期限内なら更新しない。"""
        uploader._headers()
        creds.refresh.assert_not_called()


# ----------------------------------------------------------------- albums
class TestCreateAlbum:
    def test_returns_album_id(self, uploader):
        """アルバムを作成し、レスポンスのIDを返す。送信内容（タイトル・認証ヘッダー）も確認する。"""
        uploader._session.post.return_value = make_response(
            200, {"id": "ALB1"})

        assert uploader.create_album("Trip") == "ALB1"

        _, kwargs = uploader._session.post.call_args
        assert kwargs["json"] == {"album": {"title": "Trip"}}
        assert kwargs["headers"]["Authorization"] == "Bearer test-token"

    def test_http_error_propagates(self, uploader):
        """APIがエラーを返したら、例外をそのまま呼び出し元に伝える。"""
        uploader._session.post.return_value = make_response(403)
        with pytest.raises(requests.HTTPError):
            uploader.create_album("Trip")


class TestAlbumExists:
    def test_empty_id_is_false_without_request(self, uploader):
        """IDが空なら、通信せずに False を返す。"""
        assert uploader.album_exists("") is False
        uploader._session.get.assert_not_called()

    def test_200_is_true(self, uploader):
        """200が返れば、アルバムは存在する。"""
        uploader._session.get.return_value = make_response(200)
        assert uploader.album_exists("ALB1") is True

    def test_404_is_false(self, uploader):
        """404なら、アルバムは削除されている（存在しない）とみなす。"""
        uploader._session.get.return_value = make_response(404)
        assert uploader.album_exists("ALB1") is False

    def test_other_errors_raise_instead_of_being_treated_as_missing(self, uploader):
        """404以外のエラー（500など）は「存在しない」と誤判定せず、例外にする。

        一時的な障害でアルバムが重複して作られるのを防ぐため。
        """
        uploader._session.get.return_value = make_response(500)
        with pytest.raises(requests.HTTPError):
            uploader.album_exists("ALB1")


class TestAddMediaToAlbum:
    @pytest.mark.parametrize("ids", ["", None, [], [""]])
    def test_empty_ids_return_false(self, uploader, ids):
        """追加するIDが空（空文字・None・空リスト・空文字だけのリスト）なら、通信せず False を返す。"""
        assert uploader.add_media_to_album("ALB1", ids) is False
        uploader._session.post.assert_not_called()

    def test_single_id_string_is_wrapped(self, uploader):
        """IDを文字列1つで渡した場合は、リストに包んで送る。送信先URLも確認する。"""
        uploader._session.post.return_value = make_response(200)

        assert uploader.add_media_to_album("ALB1", "M1") is True

        args, kwargs = uploader._session.post.call_args
        assert args[0].endswith("/albums/ALB1:batchAddMediaItems")
        assert kwargs["json"] == {"mediaItemIds": ["M1"]}

    def test_multiple_ids(self, uploader):
        """複数のIDをまとめて追加できる。"""
        uploader._session.post.return_value = make_response(200)
        assert uploader.add_media_to_album("ALB1", ["M1", "M2"]) is True
        assert uploader._session.post.call_args.kwargs["json"] == {
            "mediaItemIds": ["M1", "M2"]
        }

    def test_failure_raises(self, uploader):
        """追加に失敗（400など）したら例外にする。"""
        uploader._session.post.return_value = make_response(400, text="bad")
        with pytest.raises(requests.HTTPError):
            uploader.add_media_to_album("ALB1", "M1")


class TestGetOrCreateAlbumId:
    def test_empty_title_returns_none(self, uploader):
        """タイトルが空なら、アルバムを使わない（None を返す）。"""
        assert uploader.get_or_create_album_id("") is None

    def test_creates_and_stores_when_unknown(self, uploader, store):
        """保存先に記録が無ければ、アルバムを新規作成してIDを保存する。"""
        uploader._session.post.return_value = make_response(200, {"id": "NEW"})

        assert uploader.get_or_create_album_id("Trip") == "NEW"
        assert store.data == {"Trip": "NEW"}

    def test_reuses_existing_album_when_it_exists(self, uploader, store):
        """記録済みで、実際にも存在するなら、作り直さずにそのIDを使う。"""
        store.set("Trip", "OLD")
        uploader._session.get.return_value = make_response(200)

        assert uploader.get_or_create_album_id("Trip") == "OLD"
        uploader._session.post.assert_not_called()

    def test_recreates_when_album_was_deleted(self, uploader, store):
        """記録はあるが Google Photos 側で削除されていたら、作り直して保存し直す。"""
        store.set("Trip", "OLD")
        uploader._session.get.return_value = make_response(404)
        uploader._session.post.return_value = make_response(200, {"id": "NEW"})

        assert uploader.get_or_create_album_id("Trip") == "NEW"
        assert store.data["Trip"] == "NEW"

    def test_existence_checked_once_per_album(self, uploader, store):
        """同じアルバムの存在確認は、同一セッション中に1回だけ行う（通信量の節約）。"""
        store.set("Trip", "OLD")
        uploader._session.get.return_value = make_response(200)

        uploader.get_or_create_album_id("Trip")
        uploader.get_or_create_album_id("Trip")

        assert uploader._session.get.call_count == 1

    def test_transient_error_does_not_create_duplicate_album(self, uploader, store):
        """存在確認で一時的なエラー（500）が出ても、アルバムを重複作成せず None を返す。

        保存済みのIDも、そのまま残る。
        """
        store.set("Trip", "OLD")
        uploader._session.get.return_value = make_response(500)

        assert uploader.get_or_create_album_id("Trip") is None
        uploader._session.post.assert_not_called()
        assert store.data == {"Trip": "OLD"}


# ----------------------------------------------------------------- upload
class TestUploadBinary:
    """画像データそのものの送信（uploadToken の取得）。"""

    def test_success_returns_token_and_sends_headers(self, uploader, image_file):
        """成功すると uploadToken を返す。ファイル名などの必須ヘッダーも付いている。"""
        uploader._session.post.return_value = make_response(
            200, text="UPLOAD_TOKEN")

        assert uploader._upload_binary(image_file) == "UPLOAD_TOKEN"

        headers = uploader._session.post.call_args.kwargs["headers"]
        assert headers["X-Goog-Upload-File-Name"] == "photo.jpg"
        assert headers["X-Goog-Upload-Protocol"] == "raw"
        assert headers["Content-Type"] == "application/octet-stream"

    def test_retries_then_succeeds(self, uploader, image_file, no_sleep):
        """途中でエラー（HTTPエラー・接続エラー）が出ても、リトライして成功すれば token を返す。"""
        uploader._session.post.side_effect = [
            make_response(500),
            requests.ConnectionError("boom"),
            make_response(200, text="TOKEN"),
        ]

        assert uploader._upload_binary(image_file) == "TOKEN"
        assert uploader._session.post.call_count == 3
        assert len(no_sleep) == 2  # 失敗した2回の後で待機している

    def test_gives_up_after_max_retries(self, uploader, image_file, no_sleep):
        """リトライ上限まで失敗し続けたら、None を返して諦める。"""
        uploader._session.post.return_value = make_response(500)

        assert uploader._upload_binary(image_file) is None
        assert uploader._session.post.call_count == gpu.MAX_RETRIES
        assert len(no_sleep) == gpu.MAX_RETRIES - 1  # 最後の失敗の後は待たない


class TestCreateMediaItem:
    """uploadToken から、実際の写真（メディアアイテム）を作る処理。"""

    def test_success_with_album(self, uploader):
        """アルバム指定ありの送信内容（albumId、先頭への挿入、説明文、uploadToken）を確認する。"""
        uploader._session.post.return_value = make_response(200, {"ok": True})

        assert uploader._create_media_item(
            "TOKEN", "desc", "ALB1") == {"ok": True}

        body = uploader._session.post.call_args.kwargs["json"]
        assert body["albumId"] == "ALB1"
        assert body["albumPosition"] == {"position": "FIRST_IN_ALBUM"}
        item = body["newMediaItems"][0]
        assert item["description"] == "desc"
        assert item["simpleMediaItem"] == {"uploadToken": "TOKEN"}

    def test_success_without_album(self, uploader):
        """アルバム指定なしなら、albumId も albumPosition も送らない。"""
        uploader._session.post.return_value = make_response(200, {"ok": True})
        uploader._create_media_item("TOKEN", "", None)

        body = uploader._session.post.call_args.kwargs["json"]
        assert "albumId" not in body
        assert "albumPosition" not in body

    @pytest.mark.parametrize("status", [429, 500, 503])
    def test_retries_retryable_status_with_backoff(self, uploader, no_sleep, status):
        """429/500/503 はリトライ対象。待ち時間は 1秒、2秒… と倍々に増える（指数バックオフ）。"""
        uploader._session.post.side_effect = [
            make_response(status),
            make_response(status),
            make_response(200, {"ok": True}),
        ]

        assert uploader._create_media_item("T", "d", "ALB1") == {"ok": True}
        assert no_sleep == [1, 2]  # 2**(試行回数-1)

    def test_album_position_dropped_on_retry(self, uploader):
        """リトライ時は albumPosition を外して送り直す（albumId は残す）。"""
        bodies: list[dict] = []

        def fake_post(url, **kwargs):
            # 呼び出しごとの送信内容を記録する（中身が後から書き換わっても比較できるようコピー）
            bodies.append(dict(kwargs["json"]))
            return make_response(500) if len(bodies) == 1 else make_response(200, {})

        uploader._session.post.side_effect = fake_post
        uploader._create_media_item("T", "d", "ALB1")

        assert "albumPosition" in bodies[0]
        assert "albumPosition" not in bodies[1]
        assert bodies[1]["albumId"] == "ALB1"

    def test_non_retryable_error_raises_immediately(self, uploader, no_sleep):
        """リトライ対象外のエラー（400など）は、待たずにすぐ例外にする。"""
        uploader._session.post.return_value = make_response(400, text="bad")

        with pytest.raises(requests.HTTPError):
            uploader._create_media_item("T", "d", None)
        assert uploader._session.post.call_count == 1
        assert no_sleep == []

    def test_retry_limit_raises(self, uploader):
        """リトライ上限まで失敗し続けたら、最後に例外にする。"""
        uploader._session.post.return_value = make_response(503)

        with pytest.raises(requests.HTTPError):
            uploader._create_media_item("T", "d", None)
        assert uploader._session.post.call_count == gpu.MAX_RETRIES

    def test_backoff_is_capped_at_60(self, uploader, no_sleep, monkeypatch):
        """待ち時間は最大60秒で頭打ちになる（リトライ回数を増やして確認する）。"""
        monkeypatch.setattr(gpu, "MAX_RETRIES", 10)
        uploader._session.post.return_value = make_response(503)

        with pytest.raises(requests.HTTPError):
            uploader._create_media_item("T", "d", None)
        assert max(no_sleep) == 60


class TestUploadPhoto:
    """upload_photo の入口チェックと、送信から作成までの流れ。"""

    def test_missing_file_returns_none(self, uploader, tmp_path):
        """ファイルが存在しなければ、通信せずに None を返す。"""
        assert uploader.upload_photo(tmp_path / "nope.jpg") is None
        uploader._session.post.assert_not_called()

    def test_empty_file_returns_none(self, uploader, tmp_path):
        """0バイトのファイルは、通信せずにスキップする（None）。"""
        empty = tmp_path / "empty.jpg"
        empty.write_bytes(b"")
        assert uploader.upload_photo(empty) is None
        uploader._session.post.assert_not_called()

    def test_directory_returns_none(self, uploader, tmp_path):
        """フォルダを指定した場合も、ファイルではないので None を返す。"""
        assert uploader.upload_photo(tmp_path) is None

    def test_full_flow(self, uploader, image_file):
        """①画像データを送信 → ②取得した token でメディアアイテムを作成、の順に呼ばれる。"""
        uploader._session.post.side_effect = [
            make_response(200, text="TOKEN"),
            make_response(200, {"newMediaItemResults": []}),
        ]

        result = uploader.upload_photo(
            image_file, description="memo", album_id="ALB1")

        assert result == {"newMediaItemResults": []}
        upload_call, create_call = uploader._session.post.call_args_list
        assert upload_call.args[0].endswith("/uploads")
        assert create_call.args[0].endswith("/mediaItems:batchCreate")
        body = create_call.kwargs["json"]
        assert body["albumId"] == "ALB1"
        assert body["newMediaItems"][0]["simpleMediaItem"]["uploadToken"] == "TOKEN"

    def test_long_description_is_truncated(self, uploader, image_file):
        """長すぎる説明文は、API上限（1000文字）以内に切り詰めてから送る。"""
        uploader._session.post.side_effect = [
            make_response(200, text="TOKEN"),
            make_response(200, {}),
        ]
        uploader.upload_photo(image_file, description="x" * 5000)

        desc = uploader._session.post.call_args_list[1].kwargs["json"][
            "newMediaItems"
        ][0]["description"]
        assert 0 < len(desc) <= GOOGLE_PHOTOS_DESCRIPTION_LIMIT

    def test_accepts_str_path(self, uploader, image_file):
        """パスは Path でなく文字列で渡しても動く。"""
        uploader._session.post.side_effect = [
            make_response(200, text="TOKEN"),
            make_response(200, {"ok": 1}),
        ]
        assert uploader.upload_photo(str(image_file)) == {"ok": 1}

    def test_binary_failure_skips_media_item_creation(self, uploader, image_file):
        """画像データの送信に失敗したら None を返し、メディアアイテムの作成は行わない。"""
        uploader._session.post.return_value = make_response(500)

        assert uploader.upload_photo(image_file) is None
        # 作成API（batchCreate）は一度も呼ばれず、uploads へのリトライだけが行われる
        urls = [c.args[0] for c in uploader._session.post.call_args_list]
        assert all(u.endswith("/uploads") for u in urls)


class TestUploadToAlbum:
    """アルバムの用意からアップロードまでをまとめて行う入口。"""

    def test_creates_album_then_uploads(self, uploader, image_file, store):
        """アルバムを新規作成 → 画像を送信 → そのアルバムに追加、の順に進む。"""
        uploader._session.post.side_effect = [
            make_response(200, {"id": "ALB1"}),  # アルバム作成
            make_response(200, text="TOKEN"),  # 画像データの送信
            make_response(200, {"done": True}),  # メディアアイテム作成
        ]

        assert uploader.upload_to_album(
            image_file, "Trip", "memo") == {"done": True}
        assert store.data == {"Trip": "ALB1"}
        body = uploader._session.post.call_args_list[2].kwargs["json"]
        assert body["albumId"] == "ALB1"

    def test_without_album_title_uploads_without_album(self, uploader, image_file):
        """アルバム名を指定しなければ、アルバムなしでアップロードする。"""
        uploader._session.post.side_effect = [
            make_response(200, text="TOKEN"),
            make_response(200, {"done": True}),
        ]
        uploader.upload_to_album(image_file)

        body = uploader._session.post.call_args_list[1].kwargs["json"]
        assert "albumId" not in body


# ------------------------------------------------------------ constructor
class TestConstructor:
    def test_uses_injected_store(self, uploader, store):
        """album_store を渡した場合は、それをそのまま使う。"""
        assert uploader.album_store is store

    def test_default_store_is_kvstore(self, monkeypatch, creds, tmp_path):
        """album_store 未指定なら KVStore(album_store_path) が使われる。

        本物の KVStore は入れずに、KEY_VALUE モジュールをダミーに差し替えて確認する。
        """
        import sys
        import types

        created: list = []

        class FakeKVStore(InMemoryAlbumStore):
            def __init__(self, path):
                super().__init__()
                created.append(path)  # どのパスで作られたかを記録する

        monkeypatch.setitem(
            sys.modules, "KEY_VALUE", types.SimpleNamespace(
                KVStore=FakeKVStore)
        )
        monkeypatch.setattr(gpu.GooglePhotosUploader,
                            "_authenticate", lambda s: creds)

        up = gpu.GooglePhotosUploader(album_store_path=tmp_path / "db.sqlite")

        assert created == [tmp_path / "db.sqlite"]
        assert isinstance(up.album_store, FakeKVStore)
