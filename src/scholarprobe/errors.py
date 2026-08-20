"""异常体系。

把 HTTP 状态码翻译成语义化异常，是服务客户端可测性的关键：
测试里断言 `pytest.raises(NotFoundError)` 比断言 `status == 404`
更稳定——服务端换状态码时只需改一处映射。
"""


class ScholarProbeError(Exception):
    """所有本库异常的基类，便于调用方一网打尽。"""


class ValidationError(ScholarProbeError):
    """请求参数在本地就判定为非法，不应发出网络请求。

    本地前置校验能把一部分服务端 400 变成零成本的快速失败，
    这是实验中"用单元测试左移缺陷"的具体体现。
    """


class NotFoundError(ScholarProbeError):
    """目标实体不存在（HTTP 404）。"""

    def __init__(self, message: str, requested_id: str | None = None):
        super().__init__(message)
        self.requested_id = requested_id


class RateLimitedError(ScholarProbeError):
    """被服务端限流（HTTP 429）。

    retry_after 保留服务端建议的等待秒数，供重试策略使用。
    """

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class ServiceError(ScholarProbeError):
    """服务端返回了非预期状态码，或响应体无法解析。

    retryable 用来区分两类语义完全不同的失败：

      - 瞬时故障（5xx、网络超时）: retryable=True，重试有意义
      - 确定性故障（4xx、响应体非法）: retryable=False，重试注定
        得到同样结果，只会把一次失败放大成 N 次等待

    这个字段是被单元测试逼出来的：最初实现对所有 ServiceError
    一律重试，导致 4xx 用例被重试 4 次。详见实验报告 3.5 节。
    """

    def __init__(
        self,
        message: str,
        status: int | None = None,
        body: str | None = None,
        retryable: bool = False,
    ):
        super().__init__(message)
        self.status = status
        self.body = body
        self.retryable = retryable
