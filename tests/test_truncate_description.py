"""truncate_description（説明文の切り詰め）のテスト。

Google Photos API の説明文は長さに上限があるため、全角を幅2・半角を幅1として数え、
上限を超えたら末尾を「...」に置き換えて切り詰める。その挙動を確認する。
"""

from __future__ import annotations

import pytest

from GOOGLE_PHOTO.truncateDescription import truncate_description


def width(text: str) -> int:
    """全角（ASCII外）=2、半角=1 として幅を数える（実装と同じ基準）。"""
    return sum(2 if ord(c) > 0x7F else 1 for c in text)


class TestTruncateDescription:
    @pytest.mark.parametrize("text", ["", None])
    def test_empty_is_returned_as_is(self, text):
        """空文字や None は何も加工せずそのまま返す。"""
        assert truncate_description(text) == text

    def test_short_text_unchanged(self):
        """上限に収まる短い文は変更されない。"""
        assert truncate_description("hello") == "hello"

    def test_long_ascii_within_limit_unchanged(self):
        """半角600文字（幅600）は上限999以内なので変更されない。"""
        text = "a" * 600
        assert truncate_description(text) == text

    def test_exactly_at_limit_unchanged(self):
        """幅がちょうど上限（999）の文は切られない。"""
        text = "a" * 999
        assert truncate_description(text) == text

    def test_long_ascii_is_cut_with_ellipsis(self):
        """上限を超える半角文字列は切り詰められ、末尾が「...」になる。"""
        result = truncate_description("a" * 2000)
        assert result.endswith("...")
        assert width(result) <= 999

    def test_fullwidth_counts_as_two(self):
        """全角は幅2として数える。全角600文字（幅1200）は上限を超えるので切られる。"""
        result = truncate_description("あ" * 600)
        assert result.endswith("...")
        assert width(result) <= 999

    def test_mixed_text_stays_within_limit(self):
        """全角と半角が混ざっていても、結果の幅が上限を超えない。"""
        result = truncate_description("写真 photo " * 300)
        assert width(result) <= 999

    def test_custom_max_units(self):
        """max_units を指定すると、その幅で切り詰められる（6なら「abc...」）。"""
        assert truncate_description("abcdefghij", max_units=6) == "abc..."

    def test_no_space_before_ellipsis(self):
        """切り口が空白のとき、「...」の直前に空白が残らない。"""
        result = truncate_description("word " * 400, max_units=20)
        assert result.endswith("...")
        assert not result.endswith(" ...")
