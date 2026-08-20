"""HTTP 客户端 —— 唯一接触网络的模块。

把 I/O 集中在这一个类里，是为了让上面两层（query / parsing）
完全可离线测试；而本模块自身则用 responses 库打桩，做到既能
验证"请求发得对不对"，又不依赖真实服务的可用性。

超时与重试的参数不是拍脑袋定的：实测 OpenAlex 成功率 3/6、
p50≈4.9s、最大 11.7s（见 evidence/api_probe/_verify_result.json），
因此默认超时取 20s、重试 3 次并带指数退避。
"""

from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from .errors import NotFoundError, RateLimitedError, ServiceError, ValidationError
from .parsing import parse_work, summarize_page
from .query import build_query, normalize_work_id

DEFAULT_BASE_URL = "https://api.openalex.org"
DEFAULT_TIMEOUT = 20.0
DEFAULT_MAX_RETRIES = 3

#: 学号姓名写进 User-Agent，使个性化标识出现在真实 HTTP 报文
#: 与服务端日志中——比截图里贴学号更难伪造。
STUDENT_ID = "SX2524024"
STUDENT_NAME = "FangNannan"


class OpenAlexClient:
    """OpenAlex works 接口的最小可用客户端。

    可注入的依赖（便于测试）:
      opener   —— 替换底层请求函数，单元测试用它避免真实网络
      sleeper  —— 替换 time.sleep，让重试逻辑测试无需真等待
    """

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        mailto: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        opener: Callable[[urllib.request.Request, float], tuple[int, bytes, dict]] | None = None,
        sleeper: Callable[[float], None] | None = None,
    ):
        if timeout <= 0:
            raise ValidationError(f"timeout 必须为正数，收到 {timeout}")
        if max_retries < 0:
            raise ValidationError(f"max_retries 不能为负，收到 {max_retries}")
        self.base_url = base_url.rstrip("/")
        self.mailto = mailto
        self.timeout = timeout
        self.max_retries = max_retries
        self._opener = opener or self._default_opener
        self._sleep = sleeper or time.sleep
        #: 累计请求次数，供测试断言重试行为
        self.request_count = 0
        self.last_latency_ms: int | None = None

    # ---------- 底层 ----------

    @property
    def user_agent(self) -> str:
        ua = f"ScholarProbe/{STUDENT_ID}-{STUDENT_NAME} (SoftwareTesting-2026)"
        if self.mailto:
            ua += f" (mailto:{self.mailto})"
        return ua

    @staticmethod
    def _default_opener(req: urllib.request.Request, timeout: float):
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)

    def _request(self, path: str, query: str) -> dict[str, Any]:
        """发起一次 GET，带重试。返回已解析的 JSON。

        重试仅针对"瞬时故障"：超时、连接错误、429、5xx。
        4xx（除 429）是确定性错误，重试只会浪费时间——这条区分
        是实验中调试 flaky 用例时才想清楚的。
        """
        url = f"{self.base_url}{path}?{query}" if query else f"{self.base_url}{path}"
        last_error: Exception | None = None

        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(
                url, headers={"User-Agent": self.user_agent, "Accept": "application/json"}
            )
            self.request_count += 1
            t0 = time.time()
            try:
                status, raw, headers = self._opener(req, self.timeout)
                self.last_latency_ms = int((time.time() - t0) * 1000)
                return self._handle_response(status, raw, headers, url)

            except RateLimitedError as exc:
                # 限流一定值得重试，且优先遵循服务端给的 Retry-After
                last_error = exc
                if attempt < self.max_retries:
                    self._sleep(exc.retry_after or self._backoff(attempt))
                    continue
                raise

            except ServiceError as exc:
                # 只重试瞬时故障；4xx / 响应体非法属确定性错误，立即抛出
                last_error = exc
                if exc.retryable and attempt < self.max_retries:
                    self._sleep(self._backoff(attempt))
                    continue
                raise

            except NotFoundError:
                raise  # 确定性错误，不重试

            except urllib.error.HTTPError as exc:
                self.last_latency_ms = int((time.time() - t0) * 1000)
                body = b""
                try:
                    body = exc.read()
                except Exception:
                    pass
                try:
                    return self._handle_response(exc.code, body, dict(exc.headers or {}), url)
                except RateLimitedError as mapped:
                    last_error = mapped
                    if attempt < self.max_retries:
                        self._sleep(mapped.retry_after or self._backoff(attempt))
                        continue
                    raise
                except ServiceError as mapped:
                    last_error = mapped
                    if mapped.retryable and attempt < self.max_retries:
                        self._sleep(self._backoff(attempt))
                        continue
                    raise

            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                # 网络层瞬时故障：实测占比很高，必须重试
                last_error = exc
                if attempt < self.max_retries:
                    self._sleep(self._backoff(attempt))
                    continue
                raise ServiceError(
                    f"{self.max_retries + 1} 次尝试后仍失败: {type(exc).__name__}: {exc}",
                    retryable=True,
                ) from exc

        raise ServiceError(f"请求失败: {last_error}")

    @staticmethod
    def _backoff(attempt: int) -> float:
        """指数退避 + 抖动。抖动可避免多个客户端同步重试造成的雪崩。"""
        return min(2.0 ** attempt, 8.0) * (0.5 + random.random() * 0.5)

    @staticmethod
    def _handle_response(status: int, raw: bytes, headers: dict, url: str) -> dict[str, Any]:
        """状态码 -> 语义异常的唯一映射点。"""
        if status == 404:
            raise NotFoundError(f"资源不存在: {url}")
        if status == 429:
            retry_after = headers.get("Retry-After") or headers.get("retry-after")
            try:
                wait = float(retry_after) if retry_after else None
            except (TypeError, ValueError):
                wait = None
            raise RateLimitedError(f"被限流: {url}", retry_after=wait)
        if status >= 500:
            # 5xx 多为瞬时故障，值得重试
            raise ServiceError(f"服务端错误 {status}", status=status,
                               body=raw[:300].decode("utf-8", "replace"),
                               retryable=True)
        if status >= 400:
            # 4xx 是请求本身的问题，重试无意义
            detail = raw[:300].decode("utf-8", "replace")
            raise ServiceError(f"客户端错误 {status}: {detail}", status=status,
                               body=detail, retryable=False)
        if not raw:
            raise ServiceError("响应体为空", status=status, retryable=False)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ServiceError(
                f"响应不是合法 JSON: {exc}", status=status,
                body=raw[:300].decode("utf-8", "replace"),
                retryable=False,
            ) from exc

    # ---------- 业务方法 ----------

    def search_works(
        self,
        search: str | None = None,
        filters: str | None = None,
        per_page: int = 25,
        page: int | None = None,
        cursor: str | None = None,
        select: list[str] | None = None,
    ) -> dict[str, Any]:
        """检索文献，返回 summarize_page 归一化后的结构。"""
        query = build_query(
            search=search, filters=filters, per_page=per_page,
            page=page, cursor=cursor, select=select, mailto=self.mailto,
        )
        return summarize_page(self._request("/works", query))

    def get_work(self, work_id: str) -> dict[str, Any]:
        """按 ID 取单篇文献。ID 先经本地归一与校验。"""
        normalized = normalize_work_id(work_id)
        query = build_query(mailto=self.mailto) if self.mailto else ""
        return parse_work(self._request(f"/works/{normalized}", query))

    def iter_all(self, search: str, per_page: int = 50, max_pages: int = 3):
        """游标分页遍历。生成器形式，避免一次性把大结果读进内存。

        max_pages 是刻意加的保险：实验中若忘记设上限，一次
        `iter_all` 可能对服务端发起上千次请求，既不礼貌也会
        触发限流。测试用例也依赖这个上限保持可终止。
        """
        cursor = "*"
        for _ in range(max_pages):
            page = self.search_works(search=search, per_page=per_page, cursor=cursor)
            if not page["works"]:
                return
            yield page
            cursor = page.get("next_cursor")
            if not cursor:
                return
