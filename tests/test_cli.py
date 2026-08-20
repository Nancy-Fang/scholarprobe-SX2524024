"""命令行入口测试。

CLI 常被认为"不值得测"，但它是打包产物唯一的对外接口：
包目录写错、依赖漏声明这类问题，单元测试全绿也照样发生，
只有真正调用入口点才会暴露。CI 里还会在装好 wheel 的干净
环境中再跑一次 --selftest，形成两道防线。
"""

from __future__ import annotations

import pytest

from scholarprobe.cli import main


def test_selftest_passes(capsys):
    assert main(["--selftest"]) == 0
    out = capsys.readouterr().out
    assert "4/4 通过" in out
    assert "SX2524024" in out, "输出应包含学号，便于截图取证"


def test_help_returns_zero(capsys):
    assert main([]) == 0
    assert "usage" in capsys.readouterr().out.lower()


def test_version_flag_exits_zero(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert "SX2524024" in capsys.readouterr().out


def test_search_reports_error_without_crashing(monkeypatch, capsys):
    """服务不可达时应返回非零退出码并打印可读信息，而不是抛栈。"""
    from scholarprobe import errors

    class Boom:
        def __init__(self, *a, **k):
            pass

        def search_works(self, **kwargs):
            raise errors.ServiceError("服务不可达")

    monkeypatch.setattr("scholarprobe.client.OpenAlexClient", Boom)
    assert main(["--search", "x"]) == 2
    assert "检索失败" in capsys.readouterr().err


def test_search_prints_json(monkeypatch, capsys):
    class Fake:
        last_latency_ms = 123

        def __init__(self, *a, **k):
            pass

        def search_works(self, **kwargs):
            return {"total_count": 42, "titles": ["A", "B"]}

    monkeypatch.setattr("scholarprobe.client.OpenAlexClient", Fake)
    assert main(["--search", "testing", "--per-page", "2"]) == 0
    out = capsys.readouterr().out
    assert '"total_count": 42' in out
    assert "latency_ms" in out
