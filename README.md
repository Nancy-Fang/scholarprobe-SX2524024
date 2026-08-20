# ScholarProbe

> 软件测试综合实验 2026 · 南京航空航天大学
> 学号 **SX2524024** · 姓名 **房楠楠**

OpenAlex 学术检索服务（`api.openalex.org`）的轻量 Python 客户端。
本项目同时是实验一（服务单元测试）与实验二（持续集成测试）的载体。

## 为什么要有这个项目

实验一要求"为公开 REST 微服务构造单元测试"，并"比较服务接口单元测试与
类方法级单元测试的共性与差别"。要做这个比较，必须同时存在两类被测对象：

- **服务接口** —— OpenAlex 的 REST 端点（外部、非确定性、慢）
- **类方法** —— 本项目自身的纯函数（内部、确定性、快）

因此本客户端的设计以**可测性**而非功能完备为首要目标：所有解析与
查询构造逻辑都是不做 I/O 的纯函数，网络访问集中在 `client.py` 一处。

## 模块结构

| 模块 | 职责 | I/O | 测试文件 |
|---|---|---|---|
| `query.py` | 查询构造、参数校验 | 无 | `test_unit_pure.py` |
| `parsing.py` | 响应解析、防腐层 | 无 | `test_unit_pure.py` |
| `errors.py` | 异常体系与可重试分类 | 无 | `test_service_stub.py` |
| `client.py` | HTTP 交互、重试退避 | 有 | `test_service_stub.py`, `test_client_httperror.py` |
| `cli.py` | 命令行入口 | 有 | `test_cli.py` |

## 测试分层

| 层次 | 文件 | 用例数 | 是否联网 | 耗时 |
|---|---|---|---|---|
| 类方法级（纯函数） | `test_unit_pure.py`, `test_type_guards.py` | 约 60 | 否 | < 0.2 s |
| 服务接口级（打桩） | `test_service_stub.py`, `test_client_httperror.py` | 约 35 | 否 | < 0.2 s |
| 命令行入口 | `test_cli.py` | 5 | 否 | < 0.1 s |
| 真实服务契约 | `test_service_live.py` | 14 | **是** | 约 405 s |

前三层共 99 个用例、0.45 秒跑完、语句+分支覆盖率 98%；
第四层单独用 `@pytest.mark.live` 标记，CI 主流水线默认跳过。
成本相差约 6000 倍，这个数字是实验一第 (4) 问的量化依据。

## 快速开始

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate      Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
```

## 运行测试

```bash
# CI 默认：只跑离线用例，快且确定
pytest -m "not live" -v

# 带覆盖率
pytest -m "not live" --cov=scholarprobe --cov-report=term-missing

# 联网契约测试（慢，约 7 分钟，可能因网络故障 skip）
pytest -m live -v --durations=20

# 全部
pytest -v
```

## 命令行用法

```bash
scholarprobe --version
scholarprobe --selftest                          # 离线自检，CI 用它验证打包产物
scholarprobe --search "metamorphic testing" --per-page 5 --mailto you@example.com
```

## 持续集成

| 流水线 | 文件 | 触发 | 内容 |
|---|---|---|---|
| CI | `.github/workflows/ci.yml` | push / PR / 手工 | ruff → 3 版本矩阵测试 → 构建打包 → 冒烟测试 |
| Nightly | `.github/workflows/nightly.yml` | 每日定时 / 手工 | 联网契约测试 |
| Jenkins | `Jenkinsfile` | SCM 轮询 | 同 CI 的对照实现 |

`ci.yml` 满足实验二两条硬要求：自动编译打包（`build` job 产出 wheel/sdist
并在干净 venv 中安装后运行 `--selftest`），以及后台测试任务与测试报告
（JUnit XML + 覆盖率 HTML，均作为 artifact 上传）。

## 已发现的缺陷

1. **服务端**：`GET /works/W00000000000` 返回 200 与一条 `id=W0` 的无关记录，
   而 `GET /works/W0` 返回 404 —— 同一实体两条路径结论矛盾，属"静默返回错误数据"。
   用例：`test_service_live.py::test_leading_zero_id_inconsistency`（标记 xfail 持续观察）。

2. **本项目**：初版对所有 `ServiceError` 一律重试，导致确定性的 4xx 被无谓重试 4 次。
   由 4 个失败用例暴露，修复方式是为异常增加 `retryable` 分类。
   回归用例：`test_service_stub.py::test_4xx_is_not_retried`。

## 许可

仅用于课程实验。被测服务 OpenAlex 数据遵循 CC0 协议。
访问时通过 `mailto` 参数进入 polite pool，并在用例中主动限速。
