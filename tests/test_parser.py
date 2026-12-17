from datetime import date

import pytest

from dreamem.parser import (
    PinnedIntegrityError,
    annotate,
    parse,
    pin_hashes,
    render,
    verify_pins,
)

DOC = """---
name: feedback_test
description: 我的习惯
tags: [one]
type: feedback
pinned: false
hits: 0
updated: 2026-10-01
last_used: 2026-10-01
extra: keep
---
手写\x20\x20
<!-- pin:p01 -->
禁止
<!-- /pin:p01 -->
中间
<!-- entry:e01 created:2026-10-01 updated:2026-10-01 -->
测试
<!-- /entry:e01 -->
尾部"""


def test_roundtrip():
    raw = DOC.replace("\n", "\r\n")
    topic = parse(raw)
    assert render(topic) == raw
    assert topic.manual_blocks == ["手写  \r\n", "\r\n中间\r\n", "\r\n尾部"]
    assert topic.entries["e01"].content == "测试"
    topic.meta.hits += 1
    assert parse(render(topic)).manual_blocks == topic.manual_blocks
    assert "extra: keep" in render(topic)
    with pytest.raises(PinnedIntegrityError):
        verify_pins(pin_hashes(topic), raw.replace("禁止", "允许"))


@pytest.mark.parametrize(
    "text",
    [
        "oops",
        "---\n[\n---\n",
        "---\n{}\n---\n",
        DOC.replace("false", "2"),
        DOC.replace("/entry:e01", "/entry:e99"),
    ],
)
def test_invalid(text):
    with pytest.raises(ValueError):
        parse(text)


def test_annotation():
    day = date(2026, 1, 2)
    for phrase in ["昨天", "last week", "Yesterday"]:
        value = annotate(phrase, day)
        assert value == phrase + "（记录于 2026-01-02）"
        assert annotate(value, day) == value
    with pytest.raises(ValueError):
        annotate("<!-- pin:p01 -->", day)


def test_quoted_date_roundtrip():
    raw = DOC.replace("updated: 2026-10-01", 'updated: "2026-10-01"')
    assert render(parse(raw)) == raw
