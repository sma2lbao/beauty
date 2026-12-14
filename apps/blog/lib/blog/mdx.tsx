import { compileMDX } from 'next-mdx-remote/rsc';
import rehypeAutolinkHeadings from 'rehype-autolink-headings';
import rehypeKatex from 'rehype-katex';
import rehypePrettyCode from 'rehype-pretty-code';
import rehypeSlug from 'rehype-slug';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';

import { mdxComponents } from '@/components/mdx-components';

/**
 * 在服务端把 MDX 编译成 RSC 内容。
 * 语法高亮与 KaTeX 公式都在构建/请求期完成,shiki、katex 的运行时都不进浏览器。
 */
export async function renderMdx(source: string) {
  const { content } = await compileMDX({
    source,
    components: mdxComponents,
    options: {
      parseFrontmatter: false,
      mdxOptions: {
        remarkPlugins: [remarkGfm, remarkMath],
        rehypePlugins: [
          rehypeSlug,
          [rehypeKatex, { throwOnError: false, strict: false }],
          [
            rehypeAutolinkHeadings,
            {
              behavior: 'wrap',
              properties: {
                className: ['heading-anchor'],
                ariaLabel: '本节永久链接',
              },
            },
          ],
          [
            rehypePrettyCode,
            {
              // 双主题:shiki 为每个 token 同时输出 --shiki-light / --shiki-dark,
              // 由 globals.css 按 html.dark 选择,SSR 内容无需感知客户端主题。
              theme: {
                light: 'github-light-default',
                dark: 'github-dark-default',
              },
              keepBackground: false,
              defaultLang: { block: 'text', inline: 'text' },
            },
          ],
        ],
      },
    },
  });

  return content;
}
