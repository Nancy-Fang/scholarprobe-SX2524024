"""pytest 全局配置与共享 fixture。

标记（marker）设计是本实验的一个关键决策：
把"必须联网"的测试与"纯本地"的测试用 marker 分开，
CI 里默认只跑本地测试（快、确定），联网测试改为定时任务。
这样既保住了 CI 的可信度，又没有丢掉真实接口的验证。
"""

from __future__ import annotations

import json
import pathlib

import pytest

STUDENT_ID = "SX2524024"
STUDENT_NAME = "房楠楠"

DATA_DIR = pathlib.Path(__file__).parent / "data"


def pytest_configure(config):
    config.addinivalue_line("markers", "live: 需要访问真实公网服务，非确定性，CI 默认跳过")
    config.addinivalue_line("markers", "contract: 契约测试，校验响应结构是否符合约定")
    config.addinivalue_line("markers", "slow: 单个用例预期耗时超过 5 秒")


def pytest_report_header(config):
    """在 pytest 输出头部打印学号姓名——截图时天然带上身份信息。"""
    return [
        f"软件测试综合实验 2026 | 学号 {STUDENT_ID} | 姓名 {STUDENT_NAME}",
        "被测对象: OpenAlex REST 微服务 (api.openalex.org) + 自研客户端 ScholarProbe",
    ]


# ---------- 离线用的响应样本 ----------

@pytest.fixture(scope="session")
def sample_work() -> dict:
    """一条结构完整的 work 记录，字段取自真实响应。"""
    return {
        "id": "https://openalex.org/W2741809807",
        "doi": "https://doi.org/10.7717/peerj.4375",
        "display_name": "The state of OA: a large-scale analysis",
        "publication_year": 2018,
        "cited_by_count": 1041,
        "type": "article",
        "open_access": {"is_oa": True, "oa_status": "gold"},
        "authorships": [
            {"author": {"display_name": "Heather Piwowar"}},
            {"author": {"display_name": "Jason Priem"}},
        ],
        "abstract_inverted_index": {
            "Despite": [0], "growing": [1], "interest": [2],
            "in": [3], "open": [4], "access": [5],
        },
    }


@pytest.fixture(scope="session")
def sample_page(sample_work) -> dict:
    """一页搜索结果。"""
    return {
        "meta": {
            "count": 8043386,
            "db_response_time_ms": 510,
            "page": 1,
            "per_page": 2,
            "next_cursor": "IlsxMDQxLCA1MTBd",
        },
        "results": [
            sample_work,
            {
                "id": "https://openalex.org/W2324595780",
                "doi": None,                       # 实测确认 doi 可为 null
                "display_name": "A Survey on Metamorphic Testing",
                "publication_year": 2016,
                "cited_by_count": 552,
                "type": "article",
                "open_access": {"is_oa": False},
                "authorships": [{"author": {"display_name": None}}],  # 实测确认可为 null
                "abstract_inverted_index": None,   # 实测确认可为 null
            },
        ],
    }


@pytest.fixture
def fake_opener():
    """构造可编程的假 opener，用于替换真实网络。

    返回一个工厂：给定若干 (status, body) 响应，依次返回。
    这样重试逻辑可以被精确测试——第一次 500、第二次 200 之类。
    """
    def make(*responses, headers=None):
        seq = list(responses)
        calls: list[str] = []

        def opener(req, timeout):
            calls.append(req.full_url)
            if not seq:
                raise AssertionError("假 opener 被调用次数超过预设响应数")
            status, body = seq.pop(0)
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            elif isinstance(body, str):
                body = body.encode()
            return status, body, headers or {}

        opener.calls = calls          # type: ignore[attr-defined]
        return opener
    return make


@pytest.fixture
def no_sleep():
    """吞掉退避等待，使重试测试瞬间完成。"""
    recorded: list[float] = []
    def sleeper(seconds: float):
        recorded.append(seconds)
    sleeper.recorded = recorded       # type: ignore[attr-defined]
    return sleeper


@pytest.fixture(scope="session")
def params_data() -> dict:
    """加载 YAML 参数化数据（实验一第 (3) 问：输入输出参数化）。"""
    import yaml
    with open(DATA_DIR / "params.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)
