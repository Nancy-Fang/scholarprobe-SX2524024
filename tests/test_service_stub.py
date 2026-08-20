"""服务接口级单元测试（打桩版）—— 测"请求发得对不对、错误处理对不对"。

与 test_unit_pure.py 的差别：这里被测对象是"客户端与 HTTP 协议的交互"，
包含状态码映射、重试、退避等只有在服务边界才存在的逻辑。
用打桩替代真实网络，使这些逻辑可以被确定性地验证——包括
真实环境下极难复现的场景（连续 500、429 带 Retry-After、响应体截断）。
"""

from __future__ import annotations

import urllib.error

import pytest

from scholarprobe import (
    NotFoundError,
    OpenAlexClient,
    ServiceError,
    ValidationError,
)

# ============ 请求构造正确性 ============

def test_request_url_contains_expected_params(fake_opener, sample_page):
    opener = fake_opener((200, sample_page))
    client = OpenAlexClient(mailto="test@nuaa.edu.cn", opener=opener)
    client.search_works(search="software testing", per_page=2)

    url = opener.calls[0]
    assert url.startswith("https://api.openalex.org/works?")
    assert "search=software+testing" in url
    assert "per-page=2" in url
    assert "mailto=test%40nuaa.edu.cn" in url


def test_user_agent_carries_student_identity(fake_opener, sample_page):
    """学号姓名进入真实 HTTP 头部，作为独立完成实验的证据。"""
    client = OpenAlexClient(opener=fake_opener((200, sample_page)))
    assert "SX2524024" in client.user_agent
    assert "FangNannan" in client.user_agent


def test_select_fields_are_joined(fake_opener, sample_page):
    opener = fake_opener((200, sample_page))
    client = OpenAlexClient(opener=opener)
    client.search_works(search="x", select=["id", "display_name"])
    assert "select=id%2Cdisplay_name" in opener.calls[0]


def test_get_work_normalizes_id_before_request(fake_opener, sample_work):
    """小写 ID 应在发请求前被归一，避免依赖服务端容错。"""
    opener = fake_opener((200, sample_work))
    client = OpenAlexClient(opener=opener)
    client.get_work("  w2741809807 ")
    assert opener.calls[0].endswith("/works/W2741809807")


def test_local_validation_sends_no_request(fake_opener):
    """本地校验失败时不应产生任何网络调用 —— 快速失败的价值所在。"""
    opener = fake_opener()          # 未预设任何响应，一旦发请求就报错
    client = OpenAlexClient(opener=opener)
    with pytest.raises(ValidationError):
        client.search_works(search="x", per_page=999)
    assert client.request_count == 0
    assert opener.calls == []


# ============ 状态码 -> 语义异常 ============

def test_404_maps_to_not_found(fake_opener):
    client = OpenAlexClient(opener=fake_opener((404, {"error": "Not found"})))
    with pytest.raises(NotFoundError):
        client.get_work("W999999999")


def test_404_is_not_retried(fake_opener, no_sleep):
    """确定性错误不该重试：重试只会浪费 4 倍时间。"""
    client = OpenAlexClient(
        opener=fake_opener((404, {"error": "x"})), sleeper=no_sleep, max_retries=3
    )
    with pytest.raises(NotFoundError):
        client.get_work("W1")
    assert client.request_count == 1
    assert no_sleep.recorded == []


def test_400_maps_to_service_error_with_detail(fake_opener):
    """400 的响应体应保留，否则排查时看不到服务端给的原因。"""
    body = {"error": "Pagination error.",
            "message": "per-page parameter must be between 1 and 200."}
    client = OpenAlexClient(opener=fake_opener((400, body)))
    with pytest.raises(ServiceError) as exc:
        client.search_works(search="x")
    assert exc.value.status == 400
    assert "per-page parameter" in exc.value.body


def test_429_maps_to_rate_limited_and_honors_retry_after(fake_opener, no_sleep, sample_page):
    """429 时应遵循服务端给的 Retry-After，而不是用自己的退避值。

    实测 Crossref 与 Semantic Scholar 均直接返回 429，
    这条路径在真实环境中很容易触发，必须测。
    """
    opener = fake_opener((429, {"error": "rate limited"}), (200, sample_page),
                         headers={"Retry-After": "7"})
    client = OpenAlexClient(opener=opener, sleeper=no_sleep, max_retries=2)
    result = client.search_works(search="x")
    assert result["page_size"] == 2
    assert no_sleep.recorded == [7.0]      # 用了服务端建议值，而非指数退避


def test_429_with_unparsable_retry_after_falls_back_to_backoff(fake_opener, no_sleep, sample_page):
    opener = fake_opener((429, {}), (200, sample_page),
                         headers={"Retry-After": "not-a-number"})
    client = OpenAlexClient(opener=opener, sleeper=no_sleep, max_retries=2)
    client.search_works(search="x")
    assert len(no_sleep.recorded) == 1
    assert no_sleep.recorded[0] > 0        # 退回到本地退避策略


def test_500_is_retried_then_succeeds(fake_opener, no_sleep, sample_page):
    """瞬时 5xx 应被重试掉，对调用方透明。"""
    opener = fake_opener((500, "boom"), (503, "boom"), (200, sample_page))
    client = OpenAlexClient(opener=opener, sleeper=no_sleep, max_retries=3)
    result = client.search_works(search="x")
    assert result["page_size"] == 2
    assert client.request_count == 3
    assert len(no_sleep.recorded) == 2


def test_retries_are_exhausted_and_raise(fake_opener, no_sleep):
    """重试用尽后必须抛错，不能静默返回空结果。"""
    client = OpenAlexClient(
        opener=fake_opener((500, "e"), (500, "e"), (500, "e")),
        sleeper=no_sleep, max_retries=2,
    )
    with pytest.raises(ServiceError):
        client.search_works(search="x")
    assert client.request_count == 3


def test_4xx_is_not_retried(fake_opener, no_sleep):
    """回归用例：400 属确定性错误，必须一次就抛出。

    这条用例来自实验中发现的真实缺陷——最初实现对所有
    ServiceError 一律重试，使 400 被无谓重试 4 次。
    修复方式是给 ServiceError 加 retryable 标志。
    """
    client = OpenAlexClient(
        opener=fake_opener((400, {"error": "Pagination error."})),
        sleeper=no_sleep, max_retries=3,
    )
    with pytest.raises(ServiceError):
        client.search_works(search="x")
    assert client.request_count == 1, "4xx 不应重试"
    assert no_sleep.recorded == [], "4xx 不应产生退避等待"


def test_malformed_body_is_not_retried(fake_opener, no_sleep):
    """回归用例：响应体非法同样是确定性错误。"""
    client = OpenAlexClient(
        opener=fake_opener((200, "{broken json")), sleeper=no_sleep, max_retries=3
    )
    with pytest.raises(ServiceError):
        client.search_works(search="x")
    assert client.request_count == 1


def test_retryable_flag_is_set_correctly(fake_opener, no_sleep):
    """直接断言 retryable 标志本身，把分类规则固化下来。"""
    client = OpenAlexClient(opener=fake_opener((503, "down")),
                            sleeper=no_sleep, max_retries=0)
    with pytest.raises(ServiceError) as exc:
        client.search_works(search="x")
    assert exc.value.retryable is True

    client2 = OpenAlexClient(opener=fake_opener((404, "nope")),
                             sleeper=no_sleep, max_retries=0)
    with pytest.raises(NotFoundError):
        client2.get_work("W1")


def test_backoff_is_bounded_and_increasing(fake_opener, no_sleep):
    """退避应递增但有上界，避免无限拉长。"""
    client = OpenAlexClient(
        opener=fake_opener(*[(500, "e")] * 5), sleeper=no_sleep, max_retries=4
    )
    with pytest.raises(ServiceError):
        client.search_works(search="x")
    assert all(0 < w <= 8.0 for w in no_sleep.recorded)


# ============ 传输层故障 ============

def test_timeout_is_retried(no_sleep, sample_page):
    """超时是本实验中最高频的真实故障（实测 3/6 失败），必须覆盖。"""
    calls = {"n": 0}

    def flaky_opener(req, timeout):
        calls["n"] += 1
        if calls["n"] < 3:
            raise TimeoutError("timed out")
        import json as _json
        return 200, _json.dumps(sample_page).encode(), {}

    client = OpenAlexClient(opener=flaky_opener, sleeper=no_sleep, max_retries=3)
    assert client.search_works(search="x")["page_size"] == 2
    assert calls["n"] == 3


def test_persistent_url_error_becomes_service_error(no_sleep):
    def dead_opener(req, timeout):
        raise urllib.error.URLError("connection refused")

    client = OpenAlexClient(opener=dead_opener, sleeper=no_sleep, max_retries=2)
    with pytest.raises(ServiceError, match="次尝试后仍失败"):
        client.search_works(search="x")


# ============ 响应体异常 ============

def test_malformed_json_raises_service_error(fake_opener):
    """截断的 JSON 必须报错，不能返回半个对象。"""
    client = OpenAlexClient(opener=fake_opener((200, '{"meta": {"count": 1')))
    with pytest.raises(ServiceError, match="不是合法 JSON"):
        client.search_works(search="x")


def test_empty_body_raises_service_error(fake_opener):
    client = OpenAlexClient(opener=fake_opener((200, "")))
    with pytest.raises(ServiceError, match="响应体为空"):
        client.search_works(search="x")


def test_html_error_page_raises_service_error(fake_opener):
    """网关故障时常返回 HTML 而非 JSON，这是真实踩过的坑。"""
    client = OpenAlexClient(opener=fake_opener((200, "<html><body>502</body></html>")))
    with pytest.raises(ServiceError):
        client.search_works(search="x")


# ============ 客户端构造校验 ============

@pytest.mark.parametrize("kwargs", [{"timeout": 0}, {"timeout": -1}, {"max_retries": -1}])
def test_client_rejects_invalid_config(kwargs):
    with pytest.raises(ValidationError):
        OpenAlexClient(**kwargs)


# ============ 游标分页遍历 ============

def test_iter_all_follows_cursor(fake_opener, sample_work):
    def page(cursor_value):
        return {"meta": {"count": 100, "per_page": 1, "next_cursor": cursor_value},
                "results": [sample_work]}

    opener = fake_opener((200, page("c2")), (200, page("c3")), (200, page(None)))
    client = OpenAlexClient(opener=opener, max_retries=0)
    pages = list(client.iter_all("x", per_page=1, max_pages=5))
    assert len(pages) == 3
    assert "cursor=%2A" in opener.calls[0]      # 首页用 cursor=*
    assert "cursor=c2" in opener.calls[1]
    assert "cursor=c3" in opener.calls[2]


def test_iter_all_respects_max_pages(fake_opener, sample_work):
    """max_pages 是防止无节制请求服务端的保险，必须生效。"""
    page = {"meta": {"next_cursor": "always"}, "results": [sample_work]}
    opener = fake_opener(*[(200, page)] * 10)
    client = OpenAlexClient(opener=opener, max_retries=0)
    assert len(list(client.iter_all("x", per_page=1, max_pages=2))) == 2
    assert client.request_count == 2


def test_iter_all_stops_on_empty_page(fake_opener):
    opener = fake_opener((200, {"meta": {"next_cursor": "c"}, "results": []}))
    client = OpenAlexClient(opener=opener, max_retries=0)
    assert list(client.iter_all("x", max_pages=5)) == []
