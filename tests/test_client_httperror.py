"""针对 urllib.error.HTTPError 分支的补充测试。

单独成文的原因：覆盖率报告显示 client.py 的 121-140 行
（HTTPError 处理分支）未被覆盖——因为前面的假 opener 直接
返回状态码，绕过了 urllib 真实抛异常的路径。而真实运行时，
4xx/5xx 恰恰是以 HTTPError 异常形式到达的。

这正是"覆盖率不是目的、但能暴露测试盲区"的一个实例：
若只看 62 个用例全绿，不会意识到最常见的错误路径根本没走到。
"""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from scholarprobe import (
    NotFoundError,
    OpenAlexClient,
    RateLimitedError,
    ServiceError,
)


def _http_error(code: str | int, body: dict | str = "", headers: dict | None = None):
    """构造一个逼真的 HTTPError（urllib 在 4xx/5xx 时抛的就是它）。"""
    payload = json.dumps(body).encode() if isinstance(body, dict) else str(body).encode()
    return urllib.error.HTTPError(
        url="https://api.openalex.org/works",
        code=int(code),
        msg="err",
        hdrs=headers or {},          # type: ignore[arg-type]
        fp=io.BytesIO(payload),
    )


def _raising_opener(*errors):
    """依次抛出给定异常；若给的是 (status, body) 元组则正常返回。"""
    seq = list(errors)

    def opener(req, timeout):
        if not seq:
            raise AssertionError("opener 调用次数超出预设")
        item = seq.pop(0)
        if isinstance(item, BaseException):
            raise item
        status, body = item
        raw = json.dumps(body).encode() if isinstance(body, (dict, list)) else str(body).encode()
        return status, raw, {}

    return opener


def test_httperror_404_maps_to_not_found():
    client = OpenAlexClient(opener=_raising_opener(_http_error(404, {"error": "nf"})),
                            max_retries=2)
    with pytest.raises(NotFoundError):
        client.get_work("W123")
    assert client.request_count == 1, "404 经 HTTPError 路径也不应重试"


def test_httperror_400_not_retried_and_keeps_body():
    body = {"error": "Invalid query parameters error.",
            "message": "not_a_real_field is not a valid field."}
    client = OpenAlexClient(opener=_raising_opener(_http_error(400, body)), max_retries=3)
    with pytest.raises(ServiceError) as exc:
        client.search_works(search="x")
    assert exc.value.status == 400
    assert "not a valid field" in (exc.value.body or "")
    assert client.request_count == 1


def test_httperror_500_is_retried_then_succeeds(no_sleep, sample_page):
    client = OpenAlexClient(
        opener=_raising_opener(_http_error(500, "boom"), (200, sample_page)),
        sleeper=no_sleep, max_retries=2,
    )
    assert client.search_works(search="x")["page_size"] == 2
    assert client.request_count == 2


def test_httperror_429_honors_retry_after(no_sleep, sample_page):
    client = OpenAlexClient(
        opener=_raising_opener(
            _http_error(429, {"error": "slow down"}, headers={"Retry-After": "3"}),
            (200, sample_page),
        ),
        sleeper=no_sleep, max_retries=2,
    )
    client.search_works(search="x")
    assert no_sleep.recorded == [3.0]


def test_httperror_429_exhausted_raises_rate_limited(no_sleep):
    client = OpenAlexClient(
        opener=_raising_opener(*[_http_error(429, {}) for _ in range(3)]),
        sleeper=no_sleep, max_retries=2,
    )
    with pytest.raises(RateLimitedError):
        client.search_works(search="x")
    assert client.request_count == 3


def test_httperror_500_exhausted_raises(no_sleep):
    client = OpenAlexClient(
        opener=_raising_opener(*[_http_error(503, "down") for _ in range(3)]),
        sleeper=no_sleep, max_retries=2,
    )
    with pytest.raises(ServiceError) as exc:
        client.search_works(search="x")
    assert exc.value.retryable is True


def test_httperror_with_unreadable_body_still_maps(no_sleep):
    """响应体读取失败时不应掩盖原始状态码。"""
    class Broken(urllib.error.HTTPError):
        def read(self, *a, **k):
            raise OSError("socket closed")

    err = Broken("u", 500, "e", {}, io.BytesIO(b""))   # type: ignore[arg-type]
    client = OpenAlexClient(opener=_raising_opener(err), sleeper=no_sleep, max_retries=0)
    with pytest.raises(ServiceError) as exc:
        client.search_works(search="x")
    assert exc.value.status == 500


def test_latency_recorded_on_httperror(no_sleep):
    """失败请求也要记录耗时，否则性能分析会漏掉最慢的那些请求。"""
    client = OpenAlexClient(opener=_raising_opener(_http_error(400, "bad")),
                            sleeper=no_sleep, max_retries=0)
    with pytest.raises(ServiceError):
        client.search_works(search="x")
    assert client.last_latency_ms is not None
