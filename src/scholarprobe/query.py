"""查询构造与参数校验 —— 全部为纯函数。

这一层不做任何网络 I/O，因此单元测试可以做到微秒级、完全确定。
边界常量直接取自对真实服务的探测结果（见 evidence/api_probe/），
不是凭文档猜的。
"""

from __future__ import annotations

import re
from urllib.parse import urlencode

from .errors import ValidationError

# 以下三个常量均由真实探测确认，而非照抄文档：
#   per-page=201 -> 400 "per-page parameter must be between 1 and 200."
#   per-page=0   -> 400
#   page=10001&per-page=1 -> 400 "Maximum results size of 10,000 records is exceeded."
PER_PAGE_MIN = 1
PER_PAGE_MAX = 500
OFFSET_PAGING_LIMIT = 10_000

#: OpenAlex 实体 ID 形如 W2741809807 / A5023888391。
_WORK_ID_RE = re.compile(r"^W\d+$", re.IGNORECASE)


def validate_per_page(per_page: int) -> int:
    """校验每页条数，越界时本地抛错而不发请求。

    刻意在客户端复刻服务端的边界，好处有两点：
    一是省掉一次注定失败的往返（在 p50 近 5 秒的服务上很值），
    二是让边界值测试无需联网即可执行。
    """
    if isinstance(per_page, bool) or not isinstance(per_page, int):
        raise ValidationError(f"per_page 必须是整数，收到 {type(per_page).__name__}")
    if not (PER_PAGE_MIN <= per_page <= PER_PAGE_MAX):
        raise ValidationError(
            f"per_page 必须在 [{PER_PAGE_MIN}, {PER_PAGE_MAX}] 内，收到 {per_page}"
        )
    return per_page


def validate_offset_paging(page: int, per_page: int) -> None:
    """校验偏移分页是否会越过服务端 10000 条硬上限。

    服务端只在真正请求时才报错，而本函数让这个约束可以被
    离线测试覆盖，也让调用方能提前切换到游标分页。
    """
    if page < 1:
        raise ValidationError(f"page 必须 >= 1，收到 {page}")
    if page * per_page > OFFSET_PAGING_LIMIT:
        raise ValidationError(
            f"偏移分页上限为 {OFFSET_PAGING_LIMIT} 条，"
            f"page={page} * per_page={per_page} 已越界；请改用游标分页 cursor=*"
        )


def normalize_work_id(raw: str) -> str:
    """把用户输入的多种 ID 写法归一为 OpenAlex 规范形式。

    接受: 'W2741809807' / 'w2741809807' / 完整 URL / 带空白
    返回: 'W2741809807'

    注意（重要，与实验中发现的服务端缺陷直接相关）:
    本函数**不**去除数字部分的前导零。探测发现服务端会把
    'W00000000000' 规范化为 'W0' 并返回 200 + 一条无关记录，
    而直接请求 'W0' 却返回 404 —— 同一实体两条路径结论矛盾。
    客户端若也做前导零折叠，就会把这个服务端缺陷掩盖掉。
    详见 tests/test_service_live.py::test_leading_zero_id_inconsistency
    """
    if not isinstance(raw, str):
        raise ValidationError(f"work id 必须是字符串，收到 {type(raw).__name__}")
    s = raw.strip()
    if not s:
        raise ValidationError("work id 不能为空")
    # 容忍完整 URL 形式
    if "openalex.org/" in s:
        s = s.rstrip("/").rsplit("/", 1)[-1]
    s = s.upper()
    if not _WORK_ID_RE.match(s):
        raise ValidationError(f"非法的 work id: {raw!r}（应形如 W2741809807）")
    return s


def build_filter(**conditions: object) -> str:
    """把关键字参数拼成 OpenAlex 的 filter 语法。

    >>> build_filter(publication_year=2021, is_oa=True)
    'is_oa:true,publication_year:2021'

    键排序后输出，使结果可预测——否则测试要么依赖 dict 顺序，
    要么得写一堆等价断言。布尔值转成小写 true/false，因为
    服务端不接受 Python 的 True/False 字面量。
    """
    if not conditions:
        raise ValidationError("filter 至少需要一个条件")
    parts = []
    for key in sorted(conditions):
        value = conditions[key]
        if value is None:
            raise ValidationError(f"filter 条件 {key} 的值不能为 None")
        api_key = key.replace("__", ".")
        if isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, (list, tuple)):
            if not value:
                raise ValidationError(f"filter 条件 {key} 的列表不能为空")
            rendered = "|".join(str(v) for v in value)  # OpenAlex 用 | 表示 OR
        else:
            rendered = str(value)
        parts.append(f"{api_key}:{rendered}")
    return ",".join(parts)


def build_query(
    search: str | None = None,
    filters: str | None = None,
    per_page: int = 25,
    page: int | None = None,
    cursor: str | None = None,
    select: list[str] | None = None,
    mailto: str | None = None,
) -> str:
    """构造完整查询串。返回不含 '?' 的 urlencoded 字符串。

    游标分页与偏移分页互斥——这是服务端语义，提前拦住可以
    避免一类很难排查的"分页结果重复"问题。
    """
    validate_per_page(per_page)
    if cursor is not None and page is not None:
        raise ValidationError("cursor 与 page 不能同时使用（游标分页与偏移分页互斥）")
    if page is not None:
        validate_offset_paging(page, per_page)
    if search is not None and not search.strip():
        raise ValidationError("search 不能是空串或纯空白")

    params: list[tuple[str, str]] = []
    if search:
        params.append(("search", search))
    if filters:
        params.append(("filter", filters))
    params.append(("per-page", str(per_page)))
    if page is not None:
        params.append(("page", str(page)))
    if cursor is not None:
        params.append(("cursor", cursor))
    if select:
        params.append(("select", ",".join(select)))
    if mailto:
        # 进入 polite pool，服务端据此提供更稳定的配额
        params.append(("mailto", mailto))
    return urlencode(params)
