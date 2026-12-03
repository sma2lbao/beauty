#!/usr/bin/env node
/**
 * audit-allowlist.mjs —— security/audit-allowlist.json 的校验与 pip-audit 参数生成。
 *
 * 子命令:
 *   --check      校验 entries 字段/日期/ID 格式；过期即失败（强制每条例外都有期限）。
 *   --pip-flags  输出未过期的 pip 条目为 `--ignore-vuln <id>`（每行一个参数）。
 *
 * 之前是 check-audit-allowlist.cjs 与 pip-audit-ignore.cjs 两份重复的读取/日期逻辑；
 * 合并后字段要求与到期语义只有一处。
 */
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const file = join(root, 'security', 'audit-allowlist.json');
const required = ['id', 'advisory', 'ecosystem', 'reason', 'owner', 'expires'];
const idPattern = /^(GHSA|OSV|RUSTSEC|PYSEC|CVE)-[a-z0-9-]+$/i;
const datePattern = /^\d{4}-\d{2}-\d{2}$/;
const today = new Date().toISOString().slice(0, 10);

function loadEntries() {
  let document;
  try {
    document = JSON.parse(readFileSync(file, 'utf8'));
  } catch (error) {
    fail('allowlist 不可解析: ' + error.message);
  }
  if (!Array.isArray(document.entries)) {
    fail('allowlist.entries 必须是数组');
  }
  return document.entries;
}

function fail(message) {
  console.error('[FAIL] ' + message);
  process.exit(1);
}

function check() {
  const entries = loadEntries();
  const problems = [];
  for (const entry of entries) {
    const label = entry.id || '(missing id)';
    for (const key of required) {
      if (!entry[key]) problems.push(label + ': 缺字段 ' + key);
    }
    if (entry.id && !idPattern.test(entry.id)) {
      problems.push(entry.id + ': id 不是 GHSA/OSV 等标准格式');
    }
    if (entry.expires && !datePattern.test(entry.expires)) {
      problems.push(label + ': expires 不是 YYYY-MM-DD');
    }
    if (entry.expires && entry.expires < today) {
      problems.push(label + ': 已过期(' + entry.expires + '),请修复或更新清单');
    }
  }
  if (problems.length > 0) {
    for (const problem of problems) console.error('  [FAIL] ' + problem);
    fail('允许清单校验失败: ' + problems.length + ' 处');
  }
  console.log('允许清单校验通过: ' + entries.length + ' 条,全部在有效期内');
}

function pipFlags() {
  const entries = loadEntries();
  const flags = [];
  for (const entry of entries) {
    if (entry.ecosystem !== 'pip') continue;
    if (!entry.id || !entry.expires) continue;
    if (entry.expires < today) continue; // 过期项由 --check 报错，这里不放行
    flags.push('--ignore-vuln', entry.id);
  }
  process.stdout.write(flags.join(' '));
}

const command = process.argv[2];
switch (command) {
  case '--check':
    check();
    break;
  case '--pip-flags':
    pipFlags();
    break;
  default:
    console.error('usage: audit-allowlist.mjs --check|--pip-flags');
    process.exit(2);
}
