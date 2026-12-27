/// <reference types="vite/client" />

/**
 * Vite 环境变量类型。
 *
 * **只声明 `VITE_` 前缀的**——只有这类变量会被打进前端产物，
 * 其余的只在构建期存在，不暴露给浏览器。
 */
interface ImportMetaEnv {
  /** 演示账号直登开关。生产构建不设这个变量，登录页就不显示演示账号。 */
  readonly VITE_DEMO_ACCOUNTS?: string
  readonly VITE_BACKEND_ORIGIN?: string
  readonly VITE_BASE_PATH?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
