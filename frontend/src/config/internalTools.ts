/**
 * 内部工具开关（宏观事件人工标注）。
 *
 * 客户版默认关闭：不注册导航入口、不挂载标注页面。
 * 仅内部环境在构建时显式设置 `VITE_INTERNAL_ANNOTATION_ENABLED=true` 才启用。
 *
 * 注意：前端开关只负责“不展示入口”，真正的权限与开关校验在
 * 后端 `INTERNAL_ANNOTATION_ENABLED` + analyst/admin 角色，不能用前端隐藏替代。
 */
export function isInternalAnnotationEnabled(): boolean {
  const raw = (import.meta.env.VITE_INTERNAL_ANNOTATION_ENABLED as string | undefined) ?? ''
  return raw.trim().toLowerCase() === 'true'
}
