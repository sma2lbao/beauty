#!/usr/bin/env node
/**
 * 生成一组本地演示数据(账号、会话、产物、run)。
 * 需要 account-service(:8001)、agent-orchestrator(:8002)、workspace-service(:8005) 已启动。
 * 用法: node scripts/seed-local.mjs(npm run dev:seed)
 */
import { findService } from './lib/services.mjs';

const portOf = (name) => {
  const service = findService(name);
  if (!service) throw new Error(`services.json 未找到服务 ${name}`);
  return service.port;
};

const ACCOUNT_URL =
  process.env.ACCOUNT_URL || `http://127.0.0.1:${portOf('account-service')}`;
const ORCHESTRATOR_URL =
  process.env.ORCHESTRATOR_URL ||
  `http://127.0.0.1:${portOf('agent-orchestrator')}`;
const WORKSPACE_URL =
  process.env.WORKSPACE_URL ||
  `http://127.0.0.1:${portOf('workspace-service')}`;
const EMAIL = process.env.SEED_EMAIL || 'demo@example.com';
const PASSWORD = process.env.SEED_PASSWORD || 'DemoPass123!';

async function request(method, url, { body, token } = {}) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(url, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  return { status: response.status, text, data };
}

function fail(message, response) {
  console.error(message);
  if (response?.text) console.error(response.text);
  process.exit(1);
}

async function main() {
  // 1) 注册或登录演示账号
  let response = await request('POST', `${ACCOUNT_URL}/v1/auth/register`, {
    body: { email: EMAIL, password: PASSWORD, display_name: '本地演示' },
  });
  if (response.status === 201) {
    console.log(`已创建演示账号:${EMAIL}`);
  } else if (response.status === 409) {
    response = await request('POST', `${ACCOUNT_URL}/v1/auth/login`, {
      body: { email: EMAIL, password: PASSWORD },
    });
    if (response.status !== 200) {
      fail(
        '演示账号已存在但登录失败(密码可能不同)。可删除 account-service/account.db 后重试。',
        response,
      );
    }
    console.log(`复用已有演示账号:${EMAIL}`);
  } else {
    fail(`注册失败(${response.status}):`, response);
  }
  const token = response.data?.access_token ?? '';
  if (!token) {
    console.error('未拿到 access token');
    process.exit(1);
  }

  // 2) 会话(幂等:同标题已存在则跳过)
  const conversations = await request(
    'GET',
    `${ORCHESTRATOR_URL}/api/v1/conversations?limit=100`,
    { token },
  );
  const conversationItems = conversations.data?.items ?? [];
  for (const title of ['【本地演示】周报整理', '【本地演示】待办梳理']) {
    if (conversationItems.some((item) => item.title === title)) {
      console.log(`会话已存在,跳过:${title}`);
      continue;
    }
    const created = await request(
      'POST',
      `${ORCHESTRATOR_URL}/api/v1/conversations`,
      { token, body: { title } },
    );
    if (created.status === 201 || created.status === 200) {
      console.log(`已创建会话:${title}`);
    } else {
      console.error(`创建会话失败(${created.status}):${title}`);
    }
  }

  // 3) 工作区产物(变更/产物页有内容):列表在 /v1/workspaces/{id}/artifacts
  const workspace = await request(
    'GET',
    `${WORKSPACE_URL}/v1/workspaces/default`,
    { token },
  );
  const workspaceId = workspace.data?.id ?? '';
  let artifacts = [];
  try {
    const listed = await request(
      'GET',
      `${WORKSPACE_URL}/v1/workspaces/${workspaceId}/artifacts`,
      { token },
    );
    const raw = listed.data;
    if (Array.isArray(raw)) artifacts = raw;
    else if (Array.isArray(raw?.items)) artifacts = raw.items;
  } catch {
    artifacts = [];
  }

  async function seedArtifacts(title, content, kind) {
    if (artifacts.some((item) => item.title === title)) {
      console.log(`产物已存在,跳过:${title}`);
      return;
    }
    const created = await request('POST', `${WORKSPACE_URL}/v1/artifacts`, {
      token,
      body: { title, content, kind },
    });
    if (created.status === 201 || created.status === 200) {
      console.log(`已创建产物:${title}`);
    } else {
      console.error(`创建产物失败(${created.status}):${title}`);
    }
  }

  await seedArtifacts(
    '【本地演示】本周周报',
    `# 本周周报

- 文档已汇总
- 待办已排优先级
- 下周计划已生成`,
    'markdown',
  );
  await seedArtifacts(
    '【本地演示】周报改动',
    `--- a/weekly.md
+++ b/weekly.md
@@ -1,3 +1,3 @@
 # 周报
-- 旧内容
+- 本周更新
`,
    'diff',
  );
  await seedArtifacts(
    '【本地演示】预览图',
    'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Z6ZkAAAAASUVORK5CYII=',
    'image',
  );

  // 4) 一个演示 run(幂等;失败不阻塞 seed)
  const runs = await request(
    'GET',
    `${ORCHESTRATOR_URL}/api/v1/runs?limit=100`,
    { token },
  );
  const runItems = runs.data?.items ?? [];
  if (runItems.some((item) => item.title === '【本地演示】整理本周文档')) {
    console.log('演示 run 已存在,跳过');
  } else {
    const created = await request('POST', `${ORCHESTRATOR_URL}/api/v1/runs`, {
      token,
      body: {
        title: '【本地演示】整理本周文档',
        goal: '把本周文档整理成周报草稿',
        acceptance_criteria: ['有周报草稿正文'],
      },
    });
    if (created.status === 201 || created.status === 200) {
      const runId = created.data?.id ?? '';
      console.log(`已创建 run:${runId}`);
      try {
        await request('POST', `${ORCHESTRATOR_URL}/api/v1/runs/${runId}/plan`, {
          token,
        });
      } catch {
        // 生成计划失败不影响演示数据
      }
      console.log('已请求生成计划(LLM 关闭时走确定性桩)');
    } else {
      console.error(`创建 run 失败(${created.status}),不影响其他演示数据`);
    }
  }

  console.log('');
  console.log('本地演示数据已就绪:');
  console.log(`  账号:${EMAIL} / ${PASSWORD}`);
  console.log('  打开 http://localhost:5173 登录查看');
}

try {
  await main();
} catch (error) {
  console.error(`seed 失败:${error.message}`);
  process.exit(1);
}
