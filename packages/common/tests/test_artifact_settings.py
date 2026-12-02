"""ArtifactStoreSettings:默认值、后端选择与 COS 配置映射。"""

from __future__ import annotations

import pytest
from common.artifact_settings import ArtifactStoreSettings
from common.artifacts import FilesystemArtifactStore
from common.errors import StorageError
from pydantic import SecretStr


def test_filesystem_is_default_and_builds_store(tmp_path) -> None:
    settings = ArtifactStoreSettings(artifact_root=str(tmp_path))
    store = settings.build_store()
    assert isinstance(store, FilesystemArtifactStore)
    assert store.backend == "filesystem"


def test_database_backend_returns_none() -> None:
    assert ArtifactStoreSettings(artifact_store="database").build_store() is None


def test_unknown_backend_fails_fast() -> None:
    with pytest.raises(StorageError) as exc_info:
        ArtifactStoreSettings(artifact_store="s3").build_store()
    assert exc_info.value.code == "artifact.unknown_store"


def test_cos_config_maps_secrets() -> None:
    settings = ArtifactStoreSettings(
        artifact_cos_bucket="demo-1250000000",
        artifact_cos_region="ap-seoul",
        artifact_cos_secret_id=SecretStr("id-1"),
        artifact_cos_secret_key=SecretStr("key-1"),
    )
    config = settings.cos_config()
    assert config.bucket == "demo-1250000000"
    assert config.region == "ap-seoul"
    assert config.secret_id == "id-1"
    assert config.secret_key == "key-1"


def test_cos_backend_requires_credentials() -> None:
    with pytest.raises(StorageError) as exc_info:
        ArtifactStoreSettings(artifact_store="cos").build_store()
    assert exc_info.value.code == "artifact.cos_config_invalid"
