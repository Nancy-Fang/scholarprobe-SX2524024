"""类方法级单元测试 —— 离线、确定、微秒级。

对应实验一第 (4) 问的对照组：这些用例只测纯函数，
不发一个字节的网络请求，因此可以做到"每次运行结果完全一致"。
与 test_service_stub.py / test_service_live.py 对比阅读，
可以直观看出两类测试在成本与稳定性上的差别。
"""

from __future__ import annotations

import pytest

from scholarprobe import (
    ValidationError,
    build_filter,
    extract_author_names,
    normalize_work_id,
    parse_work,
    reconstruct_abstract,
    summarize_page,
    validate_per_page,
)
from scholarprobe.query import build_query, validate_offset_paging

# ============ per-page 边界值（数据驱动） ============

def _per_page_ids(case):
    return f"{case['value']}-{'valid' if case['valid'] else 'invalid'}"


def test_per_page_boundaries(params_data):
    """用 YAML 里的边界表驱动校验，新增边界只改数据不改代码。"""
    for case in params_data["per_page_cases"]:
        value, valid = case["value"], case["valid"]
        if valid:
            assert validate_per_page(value) == value, case["note"]
        else:
            with pytest.raises(ValidationError):
                validate_per_page(value)


@pytest.mark.parametrize("bad", ["25", 25.0, None, True, [25]])
def test_per_page_rejects_wrong_types(bad):
    """类型错误必须在本地拦下。

    True 也要拒绝：Python 里 bool 是 int 的子类，
    isinstance(True, int) 为真，若不特判就会让 per_page=True
    静默变成 per_page=1。这是写测试时才意识到的坑。
    """
    with pytest.raises(ValidationError):
        validate_per_page(bad)


def test_offset_paging_limit():
    """10000 条硬上限：临界点两侧行为必须不同。"""
    validate_offset_paging(page=100, per_page=100)        # 恰好 10000，允许
    with pytest.raises(ValidationError, match="游标分页"):
        validate_offset_paging(page=101, per_page=100)    # 10100，越界
    with pytest.raises(ValidationError):
        validate_offset_paging(page=0, per_page=25)       # page 下界


# ============ ID 归一化（数据驱动） ============

def test_work_id_normalization(params_data):
    for case in params_data["work_id_cases"]:
        assert normalize_work_id(case["raw"]) == case["expected"], case["note"]


def test_work_id_rejects_invalid(params_data):
    for case in params_data["work_id_invalid"]:
        with pytest.raises(ValidationError):
            normalize_work_id(case["raw"])


def test_work_id_preserves_leading_zeros():
    """前导零必须保留 —— 这是为暴露服务端缺陷而刻意设计的行为。

    若客户端把 W00000000000 折叠成 W0，就再也观察不到
    "服务端对二者返回 200/404 矛盾结论"这个缺陷了。
    """
    assert normalize_work_id("W00000000000") == "W00000000000"
    assert normalize_work_id("W0") == "W0"


# ============ filter 构造（数据驱动） ============

def test_build_filter_cases(params_data):
    for case in params_data["filter_cases"]:
        assert build_filter(**case["args"]) == case["expected"], case["note"]


def test_build_filter_key_order_is_deterministic():
    """输出必须与传参顺序无关，否则断言无法稳定书写。"""
    a = build_filter(publication_year=2021, is_oa=True)
    b = build_filter(is_oa=True, publication_year=2021)
    assert a == b == "is_oa:true,publication_year:2021"


def test_build_filter_nested_key():
    """双下划线映射为点号，用于 authorships.institutions.country_code 这类嵌套字段。"""
    assert build_filter(institutions__country_code="CN") == "institutions.country_code:CN"


@pytest.mark.parametrize("kwargs", [{}, {"year": None}, {"year": []}])
def test_build_filter_rejects_empty(kwargs):
    with pytest.raises(ValidationError):
        build_filter(**kwargs)


# ============ 查询串构造 ============

def test_build_query_encodes_multibyte():
    """中文检索词必须被正确 percent-encode。"""
    q = build_query(search="软件测试", per_page=2)
    assert "%E8%BD%AF%E4%BB%B6" in q
    assert "per-page=2" in q


def test_cursor_and_page_are_mutually_exclusive():
    """游标分页与偏移分页混用会导致结果重复，必须提前拦住。"""
    with pytest.raises(ValidationError, match="互斥"):
        build_query(search="x", cursor="*", page=2)


def test_build_query_rejects_blank_search():
    with pytest.raises(ValidationError):
        build_query(search="   ")


def test_build_query_includes_mailto_for_polite_pool():
    q = build_query(search="x", mailto="a@b.com")
    assert "mailto=a%40b.com" in q


# ============ 摘要还原（逻辑最密，重点覆盖） ============

def test_reconstruct_abstract_cases(params_data):
    for case in params_data["abstract_cases"]:
        assert reconstruct_abstract(case["index"]) == case["expected"], case["note"]


def test_reconstruct_abstract_ignores_dict_order():
    """还原结果只由位置决定，与 dict 插入顺序无关。"""
    assert reconstruct_abstract({"world": [1], "Hello": [0]}) == "Hello world"


def test_reconstruct_abstract_same_position_conflict():
    """同一位置出现两个词属脏数据，取后者但不得崩溃。"""
    result = reconstruct_abstract({"first": [0], "second": [0]})
    assert result in ("first", "second")


@pytest.mark.parametrize("bad_index,exc", [
    ({"w": [-1]}, ValueError),
    ({"w": ["0"]}, TypeError),
    ({"w": [1.5]}, TypeError),
    ("not a dict", TypeError),
])
def test_reconstruct_abstract_rejects_bad_input(bad_index, exc):
    with pytest.raises(exc):
        reconstruct_abstract(bad_index)


# ============ 解析防腐层 ============

def test_parse_work_full(sample_work):
    parsed = parse_work(sample_work)
    assert parsed["id"] == "W2741809807"          # 从完整 URL 中截取短 ID
    assert parsed["year"] == 2018
    assert parsed["cited_by_count"] == 1041
    assert parsed["is_oa"] is True
    assert parsed["authors"] == ["Heather Piwowar", "Jason Priem"]
    assert parsed["abstract"].startswith("Despite growing interest")


def test_parse_work_tolerates_missing_fields():
    """字段全缺时应降级而不是抛异常 —— schema 漂移的第一道防线。"""
    parsed = parse_work({})
    assert parsed["id"] is None
    assert parsed["title"] is None
    assert parsed["cited_by_count"] == 0          # 缺失降级为 0，保证下游排序可用
    assert parsed["is_oa"] is False
    assert parsed["authors"] == []
    assert parsed["abstract"] is None


def test_parse_work_tolerates_null_values():
    """实测真实响应中 doi / abstract / author.display_name 均可为 null。"""
    parsed = parse_work({
        "id": "https://openalex.org/W1",
        "doi": None,
        "display_name": "T",
        "abstract_inverted_index": None,
        "authorships": [{"author": {"display_name": None}}],
        "open_access": None,
    })
    assert parsed["doi"] is None
    assert parsed["abstract"] is None
    assert parsed["authors"] == []                # null 作者名被跳过，不产生 None 元素
    assert parsed["is_oa"] is False


def test_parse_work_coerces_bad_cited_count():
    """引用数为字符串时降级为 0，避免下游 sort 抛 TypeError。"""
    assert parse_work({"cited_by_count": "many"})["cited_by_count"] == 0


def test_extract_author_names_skips_malformed():
    work = {"authorships": [
        {"author": {"display_name": "Alice"}},
        {"author": {}},                     # 无 display_name
        {"author": {"display_name": "  "}},  # 纯空白
        "not a dict",                        # 类型错误的条目
        {"author": {"display_name": "Bob"}},
    ]}
    assert extract_author_names(work) == ["Alice", "Bob"]


def test_summarize_page(sample_page):
    s = summarize_page(sample_page)
    assert s["total_count"] == 8043386
    assert s["page_size"] == 2
    assert s["declared_per_page"] == 2
    assert s["next_cursor"] == "IlsxMDQxLCA1MTBd"
    assert len(s["works"]) == 2
    assert s["works"][1]["abstract"] is None


def test_summarize_page_handles_null_results():
    """results 为 null 时视作空页，不应抛异常。"""
    s = summarize_page({"meta": {"count": 0}, "results": None})
    assert s["page_size"] == 0
    assert s["works"] == []


def test_summarize_page_declared_vs_actual_consistency(sample_page):
    """跨字段一致性：meta.per_page 应与 results 长度相符。

    这是一条"契约不变式"。放在离线测试里是为了先验证断言本身
    写得对；真正对服务端生效的同名检查在 test_service_live.py 中。
    """
    s = summarize_page(sample_page)
    assert s["declared_per_page"] == s["page_size"]
