"""类型守卫与剩余分支测试。

这些分支单独成文，是因为它们回答同一个问题：
调用方传错类型时，报错信息是否足以定位问题？

实践中这类"不可能发生"的输入恰恰最常发生（JSON 里某字段
突然从 dict 变成 list、上游把 None 当空 dict 传下来），
而模糊的 AttributeError 会让排查成本成倍上升。
"""

from __future__ import annotations

import pytest

from scholarprobe import (
    ValidationError,
    extract_author_names,
    normalize_work_id,
    parse_work,
    summarize_page,
)
from scholarprobe.parsing import reconstruct_abstract
from scholarprobe.query import build_query

# ---------- 类型守卫 ----------

@pytest.mark.parametrize("bad", [None, 123, 4.5, ["W1"], {"id": "W1"}, True])
def test_normalize_work_id_rejects_non_string(bad):
    with pytest.raises(ValidationError, match="必须是字符串"):
        normalize_work_id(bad)


@pytest.mark.parametrize("bad", [None, "string", 123, ["a"]])
def test_parse_work_rejects_non_dict(bad):
    with pytest.raises(TypeError, match="必须是 dict"):
        parse_work(bad)


@pytest.mark.parametrize("bad", [None, "string", 123])
def test_extract_author_names_rejects_non_dict(bad):
    with pytest.raises(TypeError, match="必须是 dict"):
        extract_author_names(bad)


@pytest.mark.parametrize("bad", [None, "string", 123, []])
def test_summarize_page_rejects_non_dict(bad):
    with pytest.raises(TypeError, match="必须是 dict"):
        summarize_page(bad)


def test_summarize_page_rejects_non_list_results():
    """results 若变成 dict（上游 schema 漂移的典型形态），须明确报错。"""
    with pytest.raises(TypeError, match="results 必须是列表"):
        summarize_page({"meta": {}, "results": {"id": "W1"}})


# ---------- 边缘分支 ----------

def test_reconstruct_abstract_skips_none_positions():
    """某单词的位置列表为 null 时跳过该词，其余仍应还原。"""
    assert reconstruct_abstract({"a": [0], "b": None, "c": [1]}) == "a c"


def test_reconstruct_abstract_all_none_positions_returns_none():
    assert reconstruct_abstract({"a": None, "b": None}) is None


def test_summarize_page_skips_non_dict_results():
    """results 里混入非 dict 元素时跳过，不让一条脏数据毁掉整页。"""
    page = summarize_page({"meta": {"count": 3}, "results": [
        {"id": "https://openalex.org/W1", "display_name": "A"},
        "garbage",
        None,
        {"id": "https://openalex.org/W2", "display_name": "B"},
    ]})
    assert page["page_size"] == 2
    assert page["titles"] == ["A", "B"]


def test_build_query_with_all_params():
    """把所有可选参数一次性走通，覆盖各 if 分支。"""
    q = build_query(
        search="testing", filters="is_oa:true", per_page=10,
        page=2, select=["id", "display_name"], mailto="a@b.com",
    )
    for fragment in ("search=testing", "filter=is_oa%3Atrue", "per-page=10",
                     "page=2", "select=id%2Cdisplay_name", "mailto=a%40b.com"):
        assert fragment in q


def test_build_query_minimal():
    """只给必需参数时不应出现空的可选字段。"""
    q = build_query(per_page=5)
    assert q == "per-page=5"
    assert "search" not in q and "cursor" not in q


def test_build_query_cursor_only():
    """游标分页时不应带 page 参数。

    注意断言写法：不能用 `"page=" not in q` —— "per-page=5" 里
    含有 "page=" 子串，那样写会误报。这是实验中踩到的真实假阳性，
    修正为按 & 切分后精确比对键名。教训：字符串包含式断言在
    参数名互为子串时不可靠。
    """
    q = build_query(search="x", per_page=5, cursor="*")
    keys = {kv.split("=")[0] for kv in q.split("&")}
    assert "cursor" in keys
    assert "page" not in keys
    assert "per-page" in keys
