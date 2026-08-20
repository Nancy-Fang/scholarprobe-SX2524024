"""ScholarProbe —— OpenAlex 学术检索服务的轻量客户端。

软件测试综合实验 2026 / 南京航空航天大学
学号: SX2524024   姓名: 房楠楠

设计目标不是"功能齐全"，而是把可测性放在第一位：
纯函数与网络 I/O 严格分离，使同一份业务逻辑既能被
类方法级单元测试覆盖（离线、确定性），也能被服务
接口级测试覆盖（联网、非确定性）——这正是实验一
第 (4) 问要对比的两类测试。
"""

from .client import OpenAlexClient
from .errors import (
    NotFoundError,
    RateLimitedError,
    ScholarProbeError,
    ServiceError,
    ValidationError,
)
from .parsing import (
    extract_author_names,
    parse_work,
    reconstruct_abstract,
    summarize_page,
)
from .query import build_filter, build_query, normalize_work_id, validate_per_page

__version__ = "0.3.0"
__student_id__ = "SX2524024"
__student_name__ = "房楠楠"

__all__ = [
    "OpenAlexClient",
    "ScholarProbeError",
    "ValidationError",
    "NotFoundError",
    "RateLimitedError",
    "ServiceError",
    "build_filter",
    "build_query",
    "normalize_work_id",
    "validate_per_page",
    "parse_work",
    "reconstruct_abstract",
    "extract_author_names",
    "summarize_page",
    "__version__",
]
