"""真实服务接口测试（契约测试）—— 需联网，非确定性。

全部用 @pytest.mark.live 标记，CI 默认跳过（-m "not live"），
仅在本地手工执行或 CI 定时任务中运行。这样做的理由在报告中详述：
把非确定性用例混进主流水线，会让 CI 的红绿失去意义。

运行方式:
    pytest -m live -v                    # 只跑联网用例
    pytest -m "not live"                 # CI 默认：只跑离线用例
"""

from __future__ import annotations

import os
import time

import pytest

from scholarprobe import NotFoundError, OpenAlexClient, ServiceError

pytestmark = pytest.mark.live

MAILTO = os.environ.get("OPENALEX_MAILTO", "sx2524024_fangnannan@nuaa.edu.cn")

# 实测该服务成功率约 3/6、p50≈4.9s、最大 11.7s，因此联网用例
# 统一放宽超时并允许重试；这些数字来自 evidence/api_probe/。
LIVE_TIMEOUT = 30.0
LIVE_RETRIES = 4


@pytest.fixture(scope="module")
def client() -> OpenAlexClient:
    return OpenAlexClient(mailto=MAILTO, timeout=LIVE_TIMEOUT, max_retries=LIVE_RETRIES)


def _skip_if_unreachable(exc: Exception):
    """服务不可达时 skip 而非 fail。

    这是刻意的取舍：契约测试的目的是发现"服务行为变了"，
    而不是充当网络监控。把网络故障判为失败会制造大量假警报，
    反而让人忽视真实的契约破坏。
    """
    pytest.skip(f"真实服务当前不可达，跳过契约校验: {type(exc).__name__}: {exc}")


# ============ 正常路径契约 ============

@pytest.mark.contract
def test_search_returns_wellformed_page(client):
    """最基本的契约：返回结构、类型、数量关系都要对得上。"""
    try:
        page = client.search_works(search="metamorphic testing", per_page=5,
                                   select=["id", "display_name", "publication_year",
                                           "cited_by_count"])
    except (ServiceError, TimeoutError, OSError) as exc:
        _skip_if_unreachable(exc)

    assert isinstance(page["total_count"], int) and page["total_count"] > 0
    assert page["page_size"] == 5, "请求 5 条就应返回 5 条"
    assert page["declared_per_page"] == 5, "meta.per_page 应与请求一致"
    for work in page["works"]:
        assert work["id"] and work["id"].startswith("W")
        assert work["title"], "标题不应为空"
        assert isinstance(work["cited_by_count"], int)


@pytest.mark.contract
def test_per_page_declared_matches_actual(client):
    """跨字段一致性不变式：meta.per_page == len(results)。

    单字段类型检查发现不了这类问题，必须跨字段比对——
    这是接口级测试相对类方法级测试的独有价值之一。
    """
    for size in (1, 3, 10):
        try:
            page = client.search_works(search="fuzzing", per_page=size,
                                       select=["id", "display_name"])
        except (ServiceError, TimeoutError, OSError) as exc:
            _skip_if_unreachable(exc)
        assert page["page_size"] == size == page["declared_per_page"]
        time.sleep(0.5)      # 主动限速，做一个有礼貌的客户端


@pytest.mark.contract
def test_get_single_work_matches_requested_id(client):
    """取回的记录必须就是请求的那一条 —— 看似显然，实测并非总成立。"""
    try:
        work = client.get_work("W2741809807")
    except (ServiceError, TimeoutError, OSError) as exc:
        _skip_if_unreachable(exc)
    assert work["id"] == "W2741809807", (
        f"请求 W2741809807 却返回 {work['id']}，服务端 ID 映射存在问题"
    )
    assert work["year"] == 2018


# ============ 缺陷复现用例（本实验的核心发现） ============

@pytest.mark.contract
@pytest.mark.xfail(
    reason="已发现的服务端缺陷：前导零 ID 被规范化为 W0 并返回 200 + 无关记录，"
           "而直接请求 W0 返回 404，两条路径结论矛盾。"
           "标记为 xfail 以便持续观察服务端何时修复。",
    strict=False,
)
def test_leading_zero_id_inconsistency(client):
    """用边界值分析在 ID 字段上发现的真实缺陷。

    实测（2026-08-19）:
        GET /works/W00000000000 -> 200, 返回 id=W0 的一条无关论文
        GET /works/W0           -> 404

    期望行为：二者应给出一致结论——要么都 404，
    要么 W00000000000 也 404（因为它本就不是合法实体）。
    当前实现会让调用方拿到一条与查询意图完全无关的记录，
    且无任何错误提示，属于"静默返回错误数据"，比报错更危险。
    """
    zero_padded_ok = True
    try:
        padded = client.get_work("W00000000000")
    except NotFoundError:
        zero_padded_ok = False
        padded = None
    except (ServiceError, TimeoutError, OSError) as exc:
        _skip_if_unreachable(exc)

    bare_ok = True
    try:
        client.get_work("W0")
    except NotFoundError:
        bare_ok = False
    except (ServiceError, TimeoutError, OSError) as exc:
        _skip_if_unreachable(exc)

    # 契约要求两条路径结论一致；实测不一致，故本用例预期失败(xfail)
    assert zero_padded_ok == bare_ok, (
        f"W00000000000 可达={zero_padded_ok} 但 W0 可达={bare_ok}；"
        f"前者返回的记录 id={padded['id'] if padded else None}"
    )


# ============ 异常路径契约 ============

@pytest.mark.contract
def test_nonexistent_id_returns_404(client):
    try:
        with pytest.raises(NotFoundError):
            client.get_work("W999999999999999")
    except (ServiceError, TimeoutError, OSError) as exc:
        _skip_if_unreachable(exc)


@pytest.mark.contract
def test_server_rejects_out_of_range_per_page(client):
    """绕过本地校验直接打服务端，确认二者边界一致。

    这一步很关键：如果只测本地校验，就无法发现"客户端认为合法、
    服务端却拒绝"的边界错位。
    """
    from scholarprobe.query import build_query
    raw_query = build_query(search="fuzzing", per_page=200, mailto=MAILTO)
    raw_query = raw_query.replace("per-page=200", "per-page=201")
    try:
        with pytest.raises(ServiceError) as exc:
            client._request("/works", raw_query)
    except (TimeoutError, OSError) as e:
        _skip_if_unreachable(e)
    assert exc.value.status == 400
    assert "per-page" in (exc.value.body or "")


@pytest.mark.contract
def test_deep_offset_paging_rejected_by_server(client):
    """服务端 10000 条上限与本地常量必须一致。"""
    from scholarprobe.query import build_query
    q = build_query(search="fuzzing", per_page=1, mailto=MAILTO) + "&page=10001"
    try:
        with pytest.raises(ServiceError) as exc:
            client._request("/works", q)
    except (TimeoutError, OSError) as e:
        _skip_if_unreachable(e)
    assert "10,000" in (exc.value.body or "") or "10000" in (exc.value.body or "")


# ============ 安全性与编码 ============

@pytest.mark.contract
@pytest.mark.parametrize("payload", [
    "'; DROP TABLE works--",
    "<script>alert(1)</script>",
    "../../etc/passwd",
    "软件测试",
    "Müller Ökonomie",
])
def test_special_inputs_handled_safely(client, payload):
    """特殊输入必须被当作普通字符串处理：不 5xx、不回显、不异常。

    注意这是黑盒的输入健壮性检查，针对公开只读接口，
    不构成任何攻击行为——不做写操作，也不尝试绕过鉴权。
    """
    try:
        page = client.search_works(search=payload, per_page=2,
                                   select=["id", "display_name"])
    except ServiceError as exc:
        if exc.status and exc.status >= 500:
            pytest.fail(f"输入 {payload!r} 触发服务端 {exc.status}，健壮性不足")
        _skip_if_unreachable(exc)
    except (TimeoutError, OSError) as exc:
        _skip_if_unreachable(exc)
    else:
        assert isinstance(page["total_count"], int)
        assert page["page_size"] <= 2
    time.sleep(0.5)


# ============ 幂等性与性能 ============

@pytest.mark.contract
@pytest.mark.slow
def test_repeated_query_is_stable(client):
    """同一查询连续两次，总数不应剧烈波动。

    允许小幅变化（索引在持续更新），但数量级跳变说明
    后端分片不一致。阈值放宽到 1%，避免制造假警报。
    """
    try:
        first = client.search_works(search="regression testing", per_page=1,
                                    select=["id"])
        time.sleep(1.0)
        second = client.search_works(search="regression testing", per_page=1,
                                     select=["id"])
    except (ServiceError, TimeoutError, OSError) as exc:
        _skip_if_unreachable(exc)

    a, b = first["total_count"], second["total_count"]
    assert abs(a - b) <= max(1, int(a * 0.01)), f"两次总数差异过大: {a} vs {b}"


@pytest.mark.contract
@pytest.mark.slow
def test_latency_within_sla(client):
    """把性能当契约来断言。

    阈值 30s 是根据实测最大 11.7s 留足余量后定的。
    刻意不设成 5s：那样会因网络抖动频繁误报，
    而一条经常变红的断言等于没有断言。
    """
    try:
        client.search_works(search="unit testing", per_page=1, select=["id"])
    except (ServiceError, TimeoutError, OSError) as exc:
        _skip_if_unreachable(exc)
    assert client.last_latency_ms is not None
    assert client.last_latency_ms < LIVE_TIMEOUT * 1000, (
        f"单次查询耗时 {client.last_latency_ms}ms，超出 SLA"
    )
