import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { Markdown } from './markdown.js';

const fence = String.fromCharCode(96).repeat(3);

describe('Markdown', () => {
  it('渲染标题、列表、表格与链接', () => {
    render(
      <Markdown
        content={[
          '# 周报',
          '',
          '- 日程已汇总',
          '',
          '| 项目 | 状态 |',
          '| --- | --- |',
          '| 周报 | 完成 |',
          '',
          '[文档](https://example.com)',
        ].join('\n')}
      />,
    );

    expect(screen.getByRole('heading', { name: '周报' })).toBeInTheDocument();
    expect(screen.getByText('日程已汇总')).toBeInTheDocument();
    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(screen.getByText('完成')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: '文档' });
    expect(link).toHaveAttribute('href', 'https://example.com');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('清洗脚本与 javascript 协议(不渲染 raw HTML)', () => {
    const { container } = render(
      <Markdown
        content={'<script>alert(1)</script>\n\n[危险](javascript:alert(1))'}
      />,
    );

    expect(container.querySelector('script')).toBeNull();
    expect(container.innerHTML).not.toContain('javascript:alert');
  });

  it('根节点带 data-slot,所有元素类名以 bd- 开头', () => {
    const { container } = render(
      <Markdown content={'# 标题\n\n- 条目\n\n> 引用'} />,
    );
    const root = container.querySelector('[data-slot="markdown"]');
    expect(root).not.toBeNull();
    const classed = container.querySelectorAll('[class]');
    expect(classed.length).toBeGreaterThan(0);
    for (const node of classed) {
      for (const name of node.classList) {
        expect(name.startsWith('bd-')).toBe(true);
      }
    }
  });

  it('渲染代码块,流式空内容显示占位', () => {
    const { container, rerender } = render(
      <Markdown content={[fence + 'ts', 'const a = 1;', fence].join('\n')} />,
    );
    expect(container.querySelector('pre')).not.toBeNull();
    expect(container.textContent).toContain('const a = 1;');

    rerender(<Markdown content="" streaming />);
    expect(screen.getByText('正在回答…')).toBeInTheDocument();
  });

  it('流式输出时追加尾部光标', () => {
    const { container } = render(<Markdown content={'正在写'} streaming />);
    expect(container.querySelector('.bd-markdown__caret')).not.toBeNull();
  });

  it('围栏代码块按语言高亮关键字/字符串/注释', () => {
    const { container } = render(
      <Markdown
        content={[fence + 'ts', "const a = 'hi';", '// note', fence].join('\n')}
      />,
    );

    expect(
      container.querySelector('.bd-markdown__token--keyword')?.textContent,
    ).toBe('const');
    expect(
      container.querySelector('.bd-markdown__token--string')?.textContent,
    ).toBe("'hi'");
    expect(
      container.querySelector('.bd-markdown__token--comment')?.textContent,
    ).toContain('// note');
  });

  it('渲染二/三/四级标题、有序列表、分割线、斜体与图片', () => {
    const { container } = render(
      <Markdown
        content={[
          '## 二级',
          '### 三级',
          '#### 四级',
          '',
          '1. 第一步',
          '2. 第二步',
          '',
          '---',
          '',
          '*斜体*',
          '',
          '![架构图](https://example.com/arch.png)',
        ].join('\n')}
      />,
    );

    expect(screen.getByRole('heading', { level: 2, name: '二级' })).toHaveClass(
      'bd-markdown__h2',
    );
    expect(screen.getByRole('heading', { level: 3, name: '三级' })).toHaveClass(
      'bd-markdown__h3',
    );
    expect(screen.getByRole('heading', { level: 4, name: '四级' })).toHaveClass(
      'bd-markdown__h4',
    );
    expect(container.querySelector('ol.bd-markdown__ol')).not.toBeNull();
    expect(container.querySelector('hr.bd-markdown__hr')).not.toBeNull();
    expect(screen.getByText('斜体').tagName).toBe('EM');
    const image = screen.getByRole('img', { name: '架构图' });
    expect(image).toHaveAttribute('src', 'https://example.com/arch.png');
    expect(image).toHaveAttribute('loading', 'lazy');
    expect(image).toHaveClass('bd-markdown__img');
  });

  it('相对链接与锚点保留 href,只有 http(s) 才新开窗口', () => {
    render(
      <Markdown
        content={[
          '[相对](/docs/guide)',
          '',
          '[锚点](#part)',
          '',
          '[邮件](mailto:hi@example.com)',
        ].join('\n')}
      />,
    );

    const relative = screen.getByRole('link', { name: '相对' });
    expect(relative).toHaveAttribute('href', '/docs/guide');
    expect(relative).not.toHaveAttribute('target');

    const anchor = screen.getByRole('link', { name: '锚点' });
    expect(anchor).toHaveAttribute('href', '#part');
    expect(anchor).not.toHaveAttribute('target');

    const mail = screen.getByRole('link', { name: '邮件' });
    expect(mail).toHaveAttribute('href', 'mailto:hi@example.com');
    expect(mail).not.toHaveAttribute('target');
  });

  it('行内代码不带语言时按内联样式渲染', () => {
    const { container } = render(
      <Markdown content={'运行 `npm run dev` 启动'} />,
    );
    const code = container.querySelector('code');
    expect(code).toHaveClass('bd-markdown__code', 'bd-markdown__code--inline');
    expect(code?.textContent).toBe('npm run dev');
  });

  it('未知语言代码块原样渲染,不产生高亮片段', () => {
    const { container } = render(
      <Markdown content={[fence + 'sql', 'select 1;', fence].join('\n')} />,
    );
    expect(container.querySelector('.bd-markdown__token--keyword')).toBeNull();
    expect(container.textContent).toContain('select 1;');
  });
});
