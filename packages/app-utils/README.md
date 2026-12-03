# @beauty/app-utils

Web 与 desktop 共用的界面纯函数（时间、耗时、体积、错误文案），无 DOM/React 依赖。

## 用法

```ts
import { clockTime, formatBytes } from '@beauty/app-utils';
```

workspace 内走 `@beauty/source` 条件直接消费 `src/`；仓库外/发布走 `dist/`。

## 语义约定

- `clockTime`：24 小时制（`hour12: false`）。
- `formatBytes`：非有限值或 `<= 0` 显示 `0 B`。
- `formatDuration`：非法值/负数返回空串。
- 新增函数只放纯逻辑；带 React/DOM 的留在各应用。
