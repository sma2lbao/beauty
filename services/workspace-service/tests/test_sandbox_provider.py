"""MicrosandboxProvider 适配层:create / exec 的调用形状、截断与错误收口。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from common.errors import ConflictError, UpstreamError
from workspace_service.services.sandbox_provider import MicrosandboxProvider

from tests.support.sandbox_provider import (
    ExecTimeoutError,
    FakeNetworkProfile,
    SandboxNotRunningError,
    SandboxStatus,
    _spec,
    _use_fake_sdk,
)


async def test_create_passes_sdk_shape(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sdk = _use_fake_sdk(monkeypatch)
    provider = MicrosandboxProvider(workspace_root=str(tmp_path))

    await provider.create(
        _spec(cpus=1.6, memory_mb=768, image="alpine", ttl_seconds=900)
    )

    assert len(sdk.created) == 1
    call = sdk.created[0]
    assert call["name"] == "bm-abc"
    assert call["image"] == "alpine"
    assert call["cpus"] == 2  # 1.6 → int(round()) = 2,SDK 只收 int
    assert isinstance(call["cpus"], int)
    assert call["memory"] == 768
    assert call["network"] is sdk.network_none
    assert call["detached"] is True
    assert call["max_duration"] == 900.0
    assert call["idle_timeout"] == 900.0


async def test_create_mounts_private_workspace_per_sandbox(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """每个沙箱一份私有 /workspace:跨沙箱/跨账号看不到彼此的文件。"""
    sdk = _use_fake_sdk(monkeypatch)
    provider = MicrosandboxProvider(workspace_root=str(tmp_path))

    await provider.create(_spec(name="bm-one"))
    await provider.create(_spec(name="bm-two"))

    first = sdk.created[0]["volumes"]
    second = sdk.created[1]["volumes"]
    assert set(first) == {"/workspace"}
    assert first["/workspace"].kind == sdk.MountKind.BIND
    # 挂载源必须真实化:msb 拒绝经过符号链接的宿主路径
    assert first["/workspace"].bind == os.path.realpath(tmp_path / "bm-one")
    assert second["/workspace"].bind == os.path.realpath(tmp_path / "bm-two")
    assert (tmp_path / "bm-one").is_dir()
    assert (tmp_path / "bm-two").is_dir()


async def test_create_workspace_dir_failure_is_provider_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """工作区目录建不出来要立刻 502,不能继续建一个没有私有工作区的沙箱。"""
    sdk = _use_fake_sdk(monkeypatch)
    blocker = tmp_path / "root"
    blocker.write_text("not a dir", encoding="utf-8")

    with pytest.raises(UpstreamError) as exc_info:
        await MicrosandboxProvider(workspace_root=str(blocker)).create(_spec())

    assert exc_info.value.code == "sandbox.provider_error"
    assert sdk.created == []


async def test_create_public_network_is_public_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """public 只能放公网:不能用 allow_all(会连宿主/私网),必须走 PUBLIC profile。"""
    sdk = _use_fake_sdk(monkeypatch)
    await MicrosandboxProvider(workspace_root=str(tmp_path)).create(
        _spec(network="public")
    )
    assert sdk.created[0]["network"] is sdk.network_public
    assert sdk.profile_calls == [(FakeNetworkProfile.PUBLIC,)]


async def test_create_detaches_returned_handle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """create 的句柄仍 owns_lifecycle,必须 detach 才能活过进程/句柄释放。"""
    sdk = _use_fake_sdk(monkeypatch)

    await MicrosandboxProvider(workspace_root=str(tmp_path)).create(_spec())

    assert len(sdk.created) == 1
    assert sdk.detach_calls == ["bm-abc"]
    assert sdk.stop_calls == []


async def test_create_detach_failure_cleans_up_and_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """detach 失败不能算创建成功:best-effort 回收并抛 provider_error。"""
    sdk = _use_fake_sdk(monkeypatch)
    sdk.detach_error = RuntimeError("detach boom")

    with pytest.raises(UpstreamError) as exc_info:
        await MicrosandboxProvider(workspace_root=str(tmp_path)).create(_spec())

    assert exc_info.value.code == "sandbox.provider_error"
    assert "RuntimeError" in exc_info.value.details["error"]
    assert sdk.stop_calls == ["bm-abc"]
    assert sdk.removed == ["bm-abc"]
    # 工作区目录随失败回收,不留孤儿
    assert not (tmp_path / "bm-abc").exists()


async def test_exec_passes_argv_and_default_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sdk = _use_fake_sdk(monkeypatch)
    sdk.stdout = "hi\n"
    sdk.exit_code = 3
    provider = MicrosandboxProvider(default_exec_timeout_seconds=45)

    result = await provider.exec(
        "bm-abc",
        ["python3", "-c", "print(1)"],
        cwd="/workspace",
        env={"A": "B"},
        stdin="input",
        timeout_seconds=None,
    )

    call = sdk.exec_calls[0]
    assert call["cmd"] == "python3"
    assert call["args"] == ["-c", "print(1)"]
    assert call["cwd"] == "/workspace"
    assert call["env"] == {"A": "B"}
    assert call["stdin"] == b"input"
    assert call["timeout"] == 45.0
    assert result.exit_code == 3
    assert result.stdout == "hi\n"
    assert result.stderr == ""
    assert result.truncated is False
    assert result.duration_ms >= 0

    await provider.exec("bm-abc", ["true"], timeout_seconds=3)
    assert sdk.exec_calls[-1]["timeout"] == 3.0
    assert sdk.exec_calls[-1]["stdin"] is None


async def test_exec_truncates_oversized_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sdk = _use_fake_sdk(monkeypatch)
    sdk.stdout = "x" * 100
    sdk.stderr = "y" * 100
    provider = MicrosandboxProvider(max_output_bytes=10)

    result = await provider.exec("bm-abc", ["true"])

    assert result.stdout == "x" * 10
    assert result.stderr == "y" * 10
    assert result.truncated is True


async def test_exec_timeout_maps_to_upstream_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sdk = _use_fake_sdk(monkeypatch)
    sdk.exec_error = ExecTimeoutError("timed out")
    provider = MicrosandboxProvider()

    with pytest.raises(UpstreamError) as exc_info:
        await provider.exec("bm-abc", ["sleep", "10"])

    assert exc_info.value.code == "sandbox.exec_timeout"
    assert exc_info.value.status == 502


async def test_exec_other_error_maps_to_provider_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sdk = _use_fake_sdk(monkeypatch)
    sdk.exec_error = RuntimeError("boom")
    provider = MicrosandboxProvider()

    with pytest.raises(UpstreamError) as exc_info:
        await provider.exec("bm-abc", ["true"])

    assert exc_info.value.code == "sandbox.provider_error"
    assert "RuntimeError" in exc_info.value.details["error"]


async def test_connect_maps_stopped_runtime_to_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """运行时实例已停止:409 sandbox.stopped,不能吞成 502 provider_error。"""
    sdk = _use_fake_sdk(monkeypatch)
    sdk.handle_status = SandboxStatus.STOPPED
    provider = MicrosandboxProvider()

    with pytest.raises(ConflictError) as exc_info:
        await provider.exec("bm-abc", ["true"])

    assert exc_info.value.code == "sandbox.stopped"
    assert exc_info.value.details["runtime_status"] == "stopped"
    assert sdk.connect_calls == []


async def test_connect_maps_not_running_error_to_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """status 看起来正常但 connect 时实例已停:同样映射 409 sandbox.stopped。"""
    sdk = _use_fake_sdk(monkeypatch)
    sdk.connect_error = SandboxNotRunningError("not running")
    provider = MicrosandboxProvider()

    with pytest.raises(ConflictError) as exc_info:
        await provider.exec("bm-abc", ["true"])

    assert exc_info.value.code == "sandbox.stopped"


async def test_create_uses_max_ttl_as_absolute_duration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """max_duration 取配置上限,idle_timeout 取实例 TTL,避免滑动续期失配。"""
    sdk = _use_fake_sdk(monkeypatch)
    provider = MicrosandboxProvider(workspace_root=str(tmp_path))

    await provider.create(_spec(ttl_seconds=900, max_ttl_seconds=7200))

    assert sdk.created[0]["max_duration"] == 7200.0
    assert sdk.created[0]["idle_timeout"] == 900.0
