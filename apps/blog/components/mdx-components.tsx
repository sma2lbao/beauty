import type { ComponentPropsWithoutRef, ReactNode } from 'react';

type HeadingProps = ComponentPropsWithoutRef<'h2'> & { children?: ReactNode };

/**
 * 正文图片:markdown 的 `![alt](url "说明")` 会走到这里。
 * 原生 img 足够(图片来自 blog-service 的公开媒体地址,已是最终尺寸);
 * 有 title 时渲染成 figure + figcaption,不再用浏览器原生 tooltip。
 */
function ContentImage({
  alt = '',
  title,
  className,
  ...props
}: ComponentPropsWithoutRef<'img'>) {
  const image = (
    <img
      loading="lazy"
      decoding="async"
      alt={alt}
      className={className ? `post-image ${className}` : 'post-image'}
      {...props}
    />
  );

  if (!title) {
    return image;
  }

  return (
    <figure className="post-figure">
      {image}
      <figcaption>{title}</figcaption>
    </figure>
  );
}

function ExternalAwareLink({
  href = '',
  children,
  ...props
}: ComponentPropsWithoutRef<'a'>) {
  const external = /^https?:\/\//.test(href);

  return (
    <a
      href={href}
      {...(external ? { target: '_blank', rel: 'noreferrer noopener' } : null)}
      {...props}
    >
      {children}
      {external ? <span aria-hidden> ↗</span> : null}
    </a>
  );
}

export const mdxComponents = {
  h2: ({ children, ...props }: HeadingProps) => <h2 {...props}>{children}</h2>,
  h3: ({ children, ...props }: HeadingProps) => <h3 {...props}>{children}</h3>,
  a: ExternalAwareLink,
  img: ContentImage,
  pre: (props: ComponentPropsWithoutRef<'pre'>) => <pre {...props} />,
  code: (props: ComponentPropsWithoutRef<'code'>) => <code {...props} />,
};
