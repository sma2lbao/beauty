/**
 * 主题偏好的无 React 依赖部分:server layout 的内联初始化脚本与浏览器端共享。
 * 与 theme.ts 拆开是为了让 Next 的 Server Component 不必引入 useSyncExternalStore。
 */
export type Theme = 'light' | 'dark';

export const THEME_STORAGE_KEY = 'beauty-theme';

/**
 * 首帧前执行的内联脚本(与 theme.ts 的读取/应用逻辑保持同一份 key 与语义):
 * 已保存偏好优先,否则跟随系统 prefers-color-scheme;未保存时监听系统切换。
 */
export const THEME_INIT_SCRIPT = `(function(){try{var k='beauty-theme',q=window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)'),r=document.documentElement;function a(t){r.classList.toggle('dark',t==='dark');var m=document.querySelector('meta[name="theme-color"]');if(m)m.setAttribute('content',t==='dark'?'#08090A':'#FFFFFF');}function s(){try{var v=localStorage.getItem(k);return v==='light'||v==='dark'?v:null;}catch(e){return null;}}function c(){var v=s();return v||(q?q.matches?'dark':'light':'dark');}a(c());if(q&&q.addEventListener)q.addEventListener('change',function(){if(!s())a(c());});}catch(e){}})();`;
