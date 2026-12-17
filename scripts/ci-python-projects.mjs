#!/usr/bin/env node
/**
 * 输出根 pyproject.toml 的 uv workspace members（JSON 数组,取目录末段 = Nx 项目名）。
 *
 * CI 的 python-test 动态矩阵、python-lint run-many 清单与 affected-js 的排除清单
 * 共用这一个真源：新 Python 项目只要按仓库约定登记到 [tool.uv.workspace].members,
 * CI 自动覆盖,不在 workflow 里维护第二份硬编码名单。
 */
import { readFileSync } from 'node:fs';
import { basename, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const toml = readFileSync(resolve(root, 'pyproject.toml'), 'utf8');
const sectionStart = toml.indexOf('[tool.uv.workspace]');
if (sectionStart < 0) {
  console.error('pyproject.toml 缺少 [tool.uv.workspace]');
  process.exit(1);
}
const nextSection = toml.indexOf('\n[', sectionStart + 1);
const section = toml.slice(
  sectionStart,
  nextSection < 0 ? undefined : nextSection,
);
const membersBlock = /members\s*=\s*\[([\s\S]*?)\]/.exec(section);
if (!membersBlock) {
  console.error('pyproject.toml 的 [tool.uv.workspace] 缺少 members 列表');
  process.exit(1);
}
const projects = [...membersBlock[1].matchAll(/"([^"]+)"/g)].map((match) =>
  basename(match[1]),
);
if (projects.length === 0) {
  console.error('pyproject.toml 的 [tool.uv.workspace].members 为空');
  process.exit(1);
}
console.log(JSON.stringify(projects));
