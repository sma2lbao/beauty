"""测试装配:无 DB;模型调用一律 monkeypatch litellm,不发真实请求。

配置构造(setting=dev、_env_file 置空、外部开关钉死)来自
common.service_testkit(见 AGENTS.md「测试编排」)。

BYOK/内部鉴权也在这里钉死:默认不启用 BYOK(测试零网络,不向
account-service 换密钥),INTERNAL_SECRET 留空(本地 dev 放行语义)。
需要打开它们的用例自己 build_settings/注入 ByokResolver。

模型白名单与 fallback 链也必须钉死:Nx 会把项目 `.env` 注入任务环境
(环境变量优先于 `_env_file=None`),本地 dev 的 `AVAILABLE_MODELS` 会让
"任意模型"用例意外收到 400,`FALLBACK_MODELS` 会让失败用例真的去试备用模型。
视觉能力声明同理:它决定"带图请求是否 400",必须与生产默认值一致地钉住。
"""

from __future__ import annotations

from common.service_testkit import client_fixture, settings_factory
from llm_gateway.core.config import Settings
from llm_gateway.main import create_app

_settings = settings_factory(
    Settings,
    defaults={
        "byok_enabled": False,
        "internal_secret": "",
        # Nx 会注入项目 .env;钉住平台凭据与默认模型,否则本地 nx test 会读到
        # 真实 key/百炼模型而与断言不符(CI 无 .env 时才是默认值)。
        "api_key": "sk-platform",
        "embedding_api_key": "sk-platform",
        "rerank_api_key": "",
        "embedding_api_base": "",
        "rerank_api_base": "",
        "default_embedding_model": "bge-m3",
        "available_models": [],
        "fallback_models": [],
        "max_images_per_request": 8,
        "max_image_data_chars": 8_000_000,
        "vision_models": ["deepseek/deepseek-chat"],
    },
)
client = client_fixture(create_app, _settings)
