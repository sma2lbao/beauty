import type { Metadata } from 'next';
import Link from 'next/link';
import type { ReactNode } from 'react';

export const metadata: Metadata = {
  title: 'MCP 指引',
  description:
    '把学习笔记接到 AI 客户端:博客 MCP 的接入方式、工具面与写作流程。',
  alternates: { canonical: '/mcp' },
};

interface Tool {
  name: string;
  access: '读' | '写' | '管理' | '破坏';
  desc: string;
}

const TOOLS: Tool[] = [
  {
    name: 'guide',
    access: '读',
    desc: '完整操作指引:权限、读写流程、版本与错误处理',
  },
  {
    name: 'list_posts',
    access: '读',
    desc: '按标签 / 系列 / 专题 / 年份 / 关键词分页浏览已发布文章',
  },
  { name: 'get_post', access: '读', desc: '按 slug 取正文与元数据' },
  { name: 'list_taxonomy', access: '读', desc: '标签、系列、归档的聚合视图' },
  { name: 'list_topics', access: '读', desc: '连载中 / 已完成的专题与章节数' },
  {
    name: 'get_topic',
    access: '读',
    desc: '专题详情:导读、来源许可与按部分组的章节目录',
  },
  {
    name: 'create_topic',
    access: '写',
    desc: '新建专题(章节的容器),slug 建后不可改',
  },
  {
    name: 'update_topic',
    access: '写',
    desc: '局部更新专题,status=archived 即隐藏',
  },
  { name: 'create_post', access: '写', desc: '新建草稿,或直接发布' },
  {
    name: 'update_post',
    access: '写',
    desc: '局部更新,必须带 expected_version',
  },
  {
    name: 'publish_post',
    access: '写',
    desc: '发布草稿,或从下线 / 归档状态重新发布',
  },
  {
    name: 'unpublish_post',
    access: '写',
    desc: '下线回草稿,公开面立刻不可见',
  },
  {
    name: 'archive_post',
    access: '写',
    desc: '归档:保留内容,不再对外展示',
  },
  {
    name: 'delete_post',
    access: '破坏',
    desc: '软删,必须确认 slug;可用 restore_post 恢复',
  },
  { name: 'restore_post', access: '写', desc: '恢复一篇软删的文章' },
  {
    name: 'list_revisions',
    access: '管理',
    desc: '修订历史(含快照),最新一条即当前版本',
  },
  {
    name: 'rollback_post',
    access: '写',
    desc: '按 revision 回滚内容,保留发布状态',
  },
  {
    name: 'create_preview_link',
    access: '写',
    desc: '签发 24 小时草稿预览链接',
  },
  {
    name: 'upload_image',
    access: '写',
    desc: 'Base64 上传 PNG / JPEG / GIF / WebP,返回正文 markdown',
  },
];

const ERRORS = [
  {
    code: '401',
    meaning: 'API Key 无效或已吊销',
    action: '重新创建 Key;明文只在创建时显示一次,当场保存',
  },
  {
    code: '403',
    meaning: '缺少 scope,或账号不是管理员',
    action: '写工具与 list_revisions 需要 admin;读工具需要 mcp:tools:read',
  },
  {
    code: '409',
    meaning: '版本冲突、slug 重复、专题字段不完整或还没达到发布门槛',
    action:
      '用 list_revisions 取最新 version 再试;slug 换一个;topic 与 topicOrder 成对;补齐标题/摘要/标签',
  },
  {
    code: '413',
    meaning: '图片超过 5MB(解码后)',
    action: '压缩图片或拆成多张,再调 upload_image',
  },
  {
    code: '503',
    meaning: '预览功能未开启',
    action: '由管理员配置 BLOG__PREVIEW_SECRET 后再签发',
  },
];

const ENDPOINT = `https://api.beautymoon.cn/api/mcp/blog

# 本地开发(api-gateway)
http://127.0.0.1:8007/api/mcp/blog`;

const CLIENT_CONFIG = `{
  "mcpServers": {
    "beauty-blog": {
      "type": "http",
      "url": "https://api.beautymoon.cn/api/mcp/blog",
      "headers": {
        "Authorization": "Bearer <你的 API Key>"
      }
    }
  }
}`;

const PING = `curl -s https://api.beautymoon.cn/api/mcp/blog \\
  -H "Authorization: Bearer $BLOG_MCP_TOKEN" \\
  -H "MCP-Protocol-Version: 2026-07-28" \\
  -H "content-type: application/json" \\
  -d '{"jsonrpc":"2.0","id":1,"method":"ping"}'

# {"jsonrpc":"2.0","id":1,"result":{}}`;

const VERSION_FLOW = `create_post(...)       →  version: 1
create_preview_link()  →  url(不升版)
publish_post(v1)       →  version: 2
update_post(v2)        →  version: 3

# v1 / v2 = 上一步响应里的 version`;

function SectionTitle({
  index,
  children,
}: {
  index: string;
  children: ReactNode;
}) {
  return (
    <div className="flex items-baseline gap-4">
      <span className="font-mono text-[10px] tracking-[0.18em] text-ha-faint">
        {index}
      </span>
      <h2 className="font-serif text-[24px] tracking-[-0.01em] text-ha-text">
        {children}
      </h2>
      <span aria-hidden className="h-px flex-1 bg-ha-border" />
    </div>
  );
}

function CodeBlock({ title, text }: { title: string; text: string }) {
  return (
    <figure className="mt-5 overflow-hidden rounded-lg border border-ha-border bg-ha-code">
      <figcaption className="border-b border-ha-border bg-ha-panel-2 px-4 py-2 font-mono text-[10px] uppercase tracking-[0.16em] text-ha-dim">
        {title}
      </figcaption>
      <pre className="overflow-x-auto px-3 py-3.5 font-mono text-[11px] leading-6 text-ha-text-2 sm:px-4 sm:text-[12px]">
        <code>{text}</code>
      </pre>
    </figure>
  );
}

export default function McpGuidePage() {
  return (
    <div className="mx-auto w-full max-w-5xl px-5 py-14 sm:px-8 sm:py-20">
      <section className="border-b border-ha-border pb-12">
        <p className="font-mono text-[9.5px] uppercase tracking-[0.22em] text-ha-accent-soft">
          guide / mcp
        </p>
        <h1 className="mt-5 max-w-[720px] font-serif text-[36px] leading-[1.15] tracking-[-0.02em] text-ha-text sm:text-[48px]">
          把学习笔记,
          <br />
          <span className="text-ha-muted">接到你的 AI 里。</span>
        </h1>
        <p className="mt-6 max-w-[620px] text-[14.5px] leading-7 text-ha-muted">
          正文存在 blog-service 里,公开面只有已发布文章。博客 MCP Server
          让支持远程 MCP 的客户端用一把 API Key
          读取这些笔记,也能写草稿、发预览、
          发布与回滚——但写权限只属于管理员账号。
        </p>

        <dl className="mt-9 grid gap-px overflow-hidden rounded-lg border border-ha-border bg-ha-border sm:grid-cols-3">
          {[
            ['endpoint', 'POST /api/mcp/blog'],
            ['transport', 'Streamable HTTP'],
            ['tools', '19 个 · 读 / 写 / 管理'],
          ].map(([label, value]) => (
            <div key={label} className="bg-ha-bg px-4 py-3">
              <dt className="font-mono text-[9px] uppercase tracking-[0.18em] text-ha-faint">
                {label}
              </dt>
              <dd className="mt-1 font-mono text-[11.5px] text-ha-text-2">
                {value}
              </dd>
            </div>
          ))}
        </dl>
      </section>

      <section className="py-12">
        <SectionTitle index="01">接入</SectionTitle>
        <ol className="mt-8 grid gap-6 sm:grid-cols-3">
          {[
            {
              title: '创建 API Key',
              body: 'beauty-moon 控制台 /settings 的 API Keys 面板创建,默认带齐读工具、调工具与资源三个 scope。明文只显示一次。',
            },
            {
              title: '添加 MCP Server',
              body: '在客户端里添加远程 HTTP Server,填上面的端点,请求头带 Authorization: Bearer <Key>。',
            },
            {
              title: '先只读验证',
              body: '先用 list_taxonomy / list_posts 读几篇笔记,确认 Key 与 scope 正常,再碰写工具。',
            },
          ].map((step, i) => (
            <li key={step.title}>
              <span className="font-mono text-[10px] text-ha-accent-soft">
                {String(i + 1).padStart(2, '0')}
              </span>
              <h3 className="mt-2 font-serif text-[18px] text-ha-text">
                {step.title}
              </h3>
              <p className="mt-2 text-[12.5px] leading-6 text-ha-muted">
                {step.body}
              </p>
            </li>
          ))}
        </ol>

        <CodeBlock title="端点" text={ENDPOINT} />
        <CodeBlock
          title="客户端配置示例(字段名随客户端而异)"
          text={CLIENT_CONFIG}
        />
        <CodeBlock title="连通性自检" text={PING} />
      </section>

      <section className="border-t border-ha-border py-12">
        <SectionTitle index="02">工具面</SectionTitle>
        <p className="mt-5 max-w-[660px] text-[13.5px] leading-7 text-ha-muted">
          读工具对任何有效 Key 开放;写、管理与破坏类工具要求账号角色为 admin。
          所有写操作都用 expected_version 做乐观锁。
        </p>

        <ul className="mt-6 divide-y divide-ha-border/60 rounded-lg border border-ha-border sm:hidden">
          {TOOLS.map((tool) => (
            <li key={tool.name} className="px-4 py-3">
              <div className="flex items-baseline justify-between gap-3">
                <code className="font-mono text-[12px] text-ha-text-2">
                  {tool.name}
                </code>
                <span className="shrink-0 rounded border border-ha-border px-1.5 py-0.5 font-mono text-[9.5px] text-ha-dim">
                  {tool.access}
                </span>
              </div>
              <p className="mt-1 text-[12px] leading-5 text-ha-muted">
                {tool.desc}
              </p>
            </li>
          ))}
        </ul>

        <div className="mt-6 hidden overflow-x-auto rounded-lg border border-ha-border sm:block">
          <table className="w-full border-collapse text-left">
            <thead>
              <tr className="border-b border-ha-border bg-ha-panel/60 font-mono text-[10px] uppercase tracking-[0.14em] text-ha-dim">
                <th scope="col" className="px-4 py-2.5 font-normal">
                  工具
                </th>
                <th scope="col" className="px-4 py-2.5 font-normal">
                  权限
                </th>
                <th scope="col" className="px-4 py-2.5 font-normal">
                  作用
                </th>
              </tr>
            </thead>
            <tbody>
              {TOOLS.map((tool) => (
                <tr
                  key={tool.name}
                  className="border-b border-ha-border/60 align-top last:border-0"
                >
                  <td className="whitespace-nowrap px-4 py-2.5 font-mono text-[11.5px] text-ha-text-2">
                    {tool.name}
                  </td>
                  <td className="whitespace-nowrap px-4 py-2.5 text-[12px] text-ha-muted">
                    {tool.access}
                  </td>
                  <td className="px-4 py-2.5 text-[12.5px] leading-6 text-ha-muted">
                    {tool.desc}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="border-t border-ha-border py-12">
        <SectionTitle index="03">写作流程</SectionTitle>
        <div className="mt-8 grid gap-8 sm:grid-cols-2">
          <div>
            <h3 className="font-mono text-[10px] uppercase tracking-[0.18em] text-ha-dim">
              只读
            </h3>
            <ol className="mt-3 space-y-2 text-[13px] leading-6 text-ha-muted">
              <li>1. list_taxonomy:先看标签、系列与年份</li>
              <li>2. list_posts:按条件过滤与翻页</li>
              <li>3. get_post:按 slug 读正文</li>
            </ol>
          </div>
          <div>
            <h3 className="font-mono text-[10px] uppercase tracking-[0.18em] text-ha-dim">
              新建并发布
            </h3>
            <ol className="mt-3 space-y-2 text-[13px] leading-6 text-ha-muted">
              <li>1. upload_image(可选):把返回的 markdown 贴进正文</li>
              <li>2. create_post:先存草稿,响应里带 version</li>
              <li>3. create_preview_link(可选):把预览链接发给别人</li>
              <li>4. publish_post:传上一步的 version</li>
            </ol>
          </div>
          <div>
            <h3 className="font-mono text-[10px] uppercase tracking-[0.18em] text-ha-dim">
              修改已发布文章
            </h3>
            <ol className="mt-3 space-y-2 text-[13px] leading-6 text-ha-muted">
              <li>1. list_revisions:取最新一条的 version</li>
              <li>2. update_post:只传要改的字段 + expected_version</li>
              <li>3. 版本冲突时重新取版本,不要盲目重试</li>
            </ol>
          </div>
          <div>
            <h3 className="font-mono text-[10px] uppercase tracking-[0.18em] text-ha-dim">
              状态与恢复
            </h3>
            <ol className="mt-3 space-y-2 text-[13px] leading-6 text-ha-muted">
              <li>草稿 ⇄ 发布:create_post / publish_post / unpublish_post</li>
              <li>归档:archive_post;重新发布用 publish_post</li>
              <li>软删:delete_post;恢复用 restore_post</li>
            </ol>
          </div>
          <div>
            <h3 className="font-mono text-[10px] uppercase tracking-[0.18em] text-ha-dim">
              专题与章节
            </h3>
            <ol className="mt-3 space-y-2 text-[13px] leading-6 text-ha-muted">
              <li>1. create_topic:先建容器,记下 version</li>
              <li>2. create_post:带 topic 与 topicOrder(可选 topicPart)</li>
              <li>3. 批量转载用 import-topic CLI,不要逐篇搬运</li>
            </ol>
          </div>
        </div>

        <CodeBlock title="版本如何在步骤之间传递" text={VERSION_FLOW} />

        <p className="mt-5 max-w-[680px] text-[13px] leading-7 text-ha-muted">
          每次真实写入都会让 version 加一并落一条修订快照。字段没变化的
          update_post 不升版;重复 publish / unpublish / archive 也是
          no-op。冲突返回 409,详情里带 current_version。
        </p>
      </section>

      <section className="border-t border-ha-border py-12">
        <SectionTitle index="04">权限与排错</SectionTitle>
        <div className="mt-6 flex flex-wrap gap-2">
          {['mcp:tools:read', 'mcp:tools:call', 'artifacts:read'].map(
            (scope) => (
              <code
                key={scope}
                className="rounded-full border border-ha-border px-3 py-1 font-mono text-[10.5px] text-ha-muted"
              >
                {scope}
              </code>
            ),
          )}
        </div>
        <p className="mt-4 max-w-[680px] text-[13px] leading-7 text-ha-muted">
          三个 scope 分别对应列工具、调工具与读 blog://posts/&lt;slug&gt;
          资源,创建 Key 时默认全部带上。写工具与 list_revisions 另需账号角色为
          admin。
        </p>

        <ul className="mt-8 divide-y divide-ha-border/60 rounded-lg border border-ha-border sm:hidden">
          {ERRORS.map((error) => (
            <li key={error.code} className="px-4 py-3">
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="rounded border border-ha-border px-1.5 py-0.5 font-mono text-[9.5px] text-ha-dim">
                  {error.code}
                </span>
                <span className="text-[12.5px] leading-5 text-ha-text-2">
                  {error.meaning}
                </span>
              </div>
              <p className="mt-1 text-[12px] leading-5 text-ha-muted">
                {error.action}
              </p>
            </li>
          ))}
        </ul>

        <div className="mt-8 hidden overflow-x-auto rounded-lg border border-ha-border sm:block">
          <table className="w-full border-collapse text-left">
            <thead>
              <tr className="border-b border-ha-border bg-ha-panel/60 font-mono text-[10px] uppercase tracking-[0.14em] text-ha-dim">
                <th scope="col" className="px-4 py-2.5 font-normal">
                  状态
                </th>
                <th scope="col" className="px-4 py-2.5 font-normal">
                  含义
                </th>
                <th scope="col" className="px-4 py-2.5 font-normal">
                  下一步
                </th>
              </tr>
            </thead>
            <tbody>
              {ERRORS.map((error) => (
                <tr
                  key={error.code}
                  className="border-b border-ha-border/60 align-top last:border-0"
                >
                  <td className="whitespace-nowrap px-4 py-2.5 font-mono text-[11.5px] text-ha-text-2">
                    {error.code}
                  </td>
                  <td className="px-4 py-2.5 text-[12.5px] leading-6 text-ha-muted">
                    {error.meaning}
                  </td>
                  <td className="px-4 py-2.5 text-[12.5px] leading-6 text-ha-muted">
                    {error.action}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <p className="mt-4 text-[12.5px] leading-6 text-ha-dim">
          写工具在超时或 5xx 后可能已经生效:重试前先读一次确认;create_post
          不幂等,重复创建会撞 slug。
        </p>
      </section>

      <div className="flex flex-wrap items-center gap-x-6 gap-y-3 border-t border-ha-border pt-8 font-mono text-[10.5px] uppercase tracking-[0.14em]">
        <Link
          href="/"
          className="text-ha-accent-soft transition-colors hover:text-ha-text"
        >
          ← 笔记
        </Link>
        <Link
          href="/archive"
          className="text-ha-dim transition-colors hover:text-ha-text-2"
        >
          归档
        </Link>
        <Link
          href="/topics"
          className="text-ha-dim transition-colors hover:text-ha-text-2"
        >
          专题
        </Link>
        <Link
          href="/series"
          className="text-ha-dim transition-colors hover:text-ha-text-2"
        >
          系列
        </Link>
      </div>
    </div>
  );
}
