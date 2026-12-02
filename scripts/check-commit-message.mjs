#!/usr/bin/env node
/**
 * Conventional Commits 校验器(零依赖)。
 *
 * 用法:
 *   node scripts/check-commit-message.mjs .git/COMMIT_EDITMSG   # commit-msg hook
 *   node scripts/check-commit-message.mjs --subject "feat(web): ..."
 *   node scripts/check-commit-message.mjs --range origin/main..HEAD
 *
 * 规则见 .github/COMMIT_CONVENTION.md。合并提交与 Revert 自动放行;
 * 其余提交必须匹配 <type>(<scope>)!: <subject>。
 */

import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';

const TYPES = [
  'feat',
  'fix',
  'docs',
  'refactor',
  'test',
  'chore',
  'build',
  'ci',
  'perf',
  'style',
  'revert',
];
const PATTERN = new RegExp(
  '^(' + TYPES.join('|') + ')(\\([a-z0-9][a-z0-9._/-]*\\))?!?: \\S.*$',
  'u',
);
const MAX_SUBJECT_CODE_POINTS = 100;

function isExempt(subject) {
  return (
    /^(Merge|Revert) /.test(subject) ||
    /^(fixup|squash)! /.test(subject) ||
    subject.startsWith('chore(release):')
  );
}

function validate(subject, source) {
  const firstLine = subject.split('\n')[0].trim();
  if (!firstLine || firstLine.startsWith('#')) return null;
  if (isExempt(firstLine)) return null;
  if ([...firstLine].length > MAX_SUBJECT_CODE_POINTS) {
    return (
      source +
      ': 标题超过 ' +
      MAX_SUBJECT_CODE_POINTS +
      ' 个字符\n  ' +
      firstLine
    );
  }
  if (!PATTERN.test(firstLine)) {
    return [
      source + ': 不符合 Conventional Commits 规范',
      '  ' + firstLine,
      '  期望: <type>(<scope>)!: <subject>',
      '  type: ' + TYPES.join(' / '),
      '  示例: feat(web): 任务执行期显示 token.delta 实时正文',
    ].join('\n');
  }
  return null;
}

function fail(messages) {
  for (const message of messages) console.error(message);
  console.error('\n提交规范见 .github/COMMIT_CONVENTION.md');
  process.exit(1);
}

const args = process.argv.slice(2);
if (args.length === 0) {
  console.error(
    '用法: check-commit-message.mjs <commit-msg-file> | --subject <title> | --range <revrange>',
  );
  process.exit(2);
}

const problems = [];
const subjectIndex = args.indexOf('--subject');
const rangeIndex = args.indexOf('--range');

if (subjectIndex !== -1) {
  problems.push(validate(args[subjectIndex + 1] ?? '', 'PR 标题'));
} else if (rangeIndex !== -1) {
  const range = args[rangeIndex + 1];
  const output = execFileSync('git', ['log', '--format=%s', range], {
    encoding: 'utf8',
  });
  for (const subject of output.split('\n').filter(Boolean)) {
    problems.push(validate(subject, range + ' 中的提交'));
  }
} else {
  const file = args[0];
  problems.push(validate(readFileSync(file, 'utf8'), file));
}

const real = problems.filter(Boolean);
if (real.length > 0) fail(real);
console.log('提交信息符合 Conventional Commits 规范。');
