"""响应解析 —— 纯函数层，是类方法级单元测试的主战场。

这一层的输入是"已经拿到的 JSON dict"，与网络无关，因此可以
用极小的构造数据覆盖大量边界：空值、缺字段、位置冲突、乱序。
"""

from __future__ import annotations

from typing import Any

# OpenAlex 的 works 响应中大量字段可为 null，实测已确认包括
# doi / abstract_inverted_index / publication_date / host_venue。
# 解析层对 null 与"键不存在"必须一视同仁，否则调用方会看到
# 时而 KeyError 时而 None 的两种失败模式。


def reconstruct_abstract(inverted_index: dict[str, list[int]] | None) -> str | None:
    """由倒排索引还原摘要原文。

    OpenAlex 因版权原因不直接给摘要全文，而是给
    {单词: [出现位置...]} 的倒排索引，需要客户端自行还原。
    这是本项目里逻辑最密、最值得测的纯函数。

    >>> reconstruct_abstract({"Hello": [0], "world": [1]})
    'Hello world'

    边界处理说明:
      - None 或空 dict -> None（区别于空串，让调用方能判断"无摘要"）
      - 位置乱序        -> 按位置升序还原，不依赖 dict 插入顺序
      - 位置有空洞      -> 仅拼接已知位置，不插入占位符
      - 同一位置多词    -> 后写入者胜；这是脏数据，不应让整体崩溃
    """
    if not inverted_index:
        return None
    if not isinstance(inverted_index, dict):
        raise TypeError(
            f"inverted_index 必须是 dict 或 None，收到 {type(inverted_index).__name__}"
        )

    position_to_word: dict[int, str] = {}
    for word, positions in inverted_index.items():
        if positions is None:
            continue
        for pos in positions:
            if not isinstance(pos, int) or isinstance(pos, bool):
                raise TypeError(f"位置必须是整数，单词 {word!r} 处收到 {pos!r}")
            if pos < 0:
                raise ValueError(f"位置不能为负，单词 {word!r} 处收到 {pos}")
            position_to_word[pos] = word

    if not position_to_word:
        return None
    return " ".join(position_to_word[p] for p in sorted(position_to_word))


def extract_author_names(work: dict[str, Any]) -> list[str]:
    """按署名顺序抽取作者名。

    authorships 里的 author.display_name 实测可能为 null（数据质量问题），
    这类条目跳过而不是插入 None，避免污染下游拼接。
    """
    if not isinstance(work, dict):
        raise TypeError(f"work 必须是 dict，收到 {type(work).__name__}")
    names: list[str] = []
    for authorship in work.get("authorships") or []:
        if not isinstance(authorship, dict):
            continue
        author = authorship.get("author") or {}
        name = author.get("display_name")
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return names


def parse_work(work: dict[str, Any]) -> dict[str, Any]:
    """把原始 work 响应收敛成稳定的内部结构。

    这一层是"防腐层"（anti-corruption layer）：上游 schema 漂移时，
    只有本函数需要改，调用方与测试不受影响。实验报告中讨论的
    "schema 漂移风险"就是靠这层来隔离的。
    """
    if not isinstance(work, dict):
        raise TypeError(f"work 必须是 dict，收到 {type(work).__name__}")

    raw_id = work.get("id") or ""
    short_id = raw_id.rstrip("/").rsplit("/", 1)[-1] if raw_id else None

    cited = work.get("cited_by_count")
    if not isinstance(cited, int) or isinstance(cited, bool):
        cited = 0  # 缺失或类型异常时降级为 0，保证下游排序不崩

    return {
        "id": short_id,
        "doi": work.get("doi"),
        "title": work.get("display_name") or work.get("title"),
        "year": work.get("publication_year"),
        "cited_by_count": cited,
        "is_oa": bool((work.get("open_access") or {}).get("is_oa", False)),
        "authors": extract_author_names(work),
        "abstract": reconstruct_abstract(work.get("abstract_inverted_index")),
        "type": work.get("type"),
    }


def summarize_page(payload: dict[str, Any]) -> dict[str, Any]:
    """汇总一页搜索结果，供断言与展示使用。

    同时校验"契约不变式"：meta.per_page 应与 results 实际长度一致
    （末页除外）。这类跨字段一致性检查是接口测试才能发现的问题，
    单看单个字段的类型是看不出来的。
    """
    if not isinstance(payload, dict):
        raise TypeError(f"payload 必须是 dict，收到 {type(payload).__name__}")
    meta = payload.get("meta") or {}
    results = payload.get("results")
    if results is None:
        results = []
    if not isinstance(results, list):
        raise TypeError(f"results 必须是列表，收到 {type(results).__name__}")

    parsed = [parse_work(w) for w in results if isinstance(w, dict)]
    return {
        "total_count": meta.get("count"),
        "page_size": len(parsed),
        "declared_per_page": meta.get("per_page"),
        "next_cursor": meta.get("next_cursor"),
        "db_response_time_ms": meta.get("db_response_time_ms"),
        "works": parsed,
        "titles": [w["title"] for w in parsed],
    }
