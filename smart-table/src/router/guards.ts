/**
 * 路由守卫
 * 处理认证和权限控制
 */

import type { NavigationGuardNext, RouteLocationNormalized } from 'vue-router'
import { useAuthStore } from '@/stores/authStore'
import { useBaseStore } from '@/stores/baseStore'
import { useMemberStore } from '@/stores/memberStore'
import { isRegistrationEnabled } from '@/utils/securityConfig'
import { t } from '@/i18n'

const whiteList = ['/login', '/register', '/forgot-password']

export const authGuard = async (
  to: RouteLocationNormalized,
  _from: RouteLocationNormalized,
  next: NavigationGuardNext
): Promise<void> => {
  console.log('[authGuard] 路由守卫触发,目标路径:', to.path)
  
  const authStore = useAuthStore()
  
  // 如果是注册页，先检查是否启用了注册
  if (to.path === '/register') {
    try {
      const enabled = await isRegistrationEnabled()
      if (!enabled) {
        // 注册未启用，跳转到登录页
        next('/login')
        return
      }
    } catch (error) {
      console.warn('[authGuard] 检查注册配置失败:', error)
      // 检查失败时，默认允许访问，由后端进行最终验证
    }
  }

  if (whiteList.includes(to.path) || to.meta.public) {
    console.log('[authGuard] 白名单路径,允许访问')
    // 登录/注册等 auth 页面：已登录用户重定向到首页
    // 分享页面等 public 路由允许任何人访问（无论是否已登录）
    const isAuthPage = whiteList.includes(to.path)
    if (isAuthPage) {
      // 先检查一下认证状态是否真实有效（刷新页面后 ref 可能是默认值 false）
      const authenticated = await authStore.checkAuth()
      if (authenticated) {
        console.log('[authGuard] 已登录,重定向到首页')
        next('/')
        return
      }
    }
    next()
    return
  }

  console.log('[authGuard] 检查认证状态,当前状态:', authStore.isAuthenticated)
  const isAuthenticated = await authStore.checkAuth()
  console.log('[authGuard] 认证检查结果:', isAuthenticated)
  
  if (isAuthenticated) {
    // 进入 Base 前刷新成员与所有者信息，避免会话期间角色变更后仍使用旧权限缓存
    if (to.path.startsWith('/base/') && to.params.id) {
      const baseId = String(to.params.id)
      const baseStore = useBaseStore()
      const memberStore = useMemberStore()
      try {
        await baseStore.fetchBase(baseId)
      } catch (error) {
        console.warn('[authGuard] 刷新 Base 信息失败:', error)
      }
      try {
        await memberStore.fetchMembers(baseId)
      } catch (error) {
        console.warn('[authGuard] 刷新成员权限失败:', error)
      }
    }
    console.log('[authGuard] 认证成功,允许访问')
    next()
  } else {
    console.log('[authGuard] 认证失败,重定向到登录页')
    next({
      path: '/login',
      query: { redirect: to.fullPath }
    })
  }
}

export const permissionGuard = (requiredRole: string) => {
  return async (
    to: RouteLocationNormalized,
    _from: RouteLocationNormalized,
    next: NavigationGuardNext
  ): Promise<void> => {
    const authStore = useAuthStore()
    
    if (!authStore.isAuthenticated) {
      next({
        path: '/login',
        query: { redirect: to.fullPath }
      })
      return
    }
    
    if (authStore.hasPermission(requiredRole)) {
      next()
    } else {
      next({
        path: '/403',
        query: { message: t('common.forbiddenAccess') }
      })
    }
  }
}

export const adminGuard = async (
  to: RouteLocationNormalized,
  _from: RouteLocationNormalized,
  next: NavigationGuardNext
): Promise<void> => {
  const authStore = useAuthStore()
  
  if (!authStore.isAuthenticated) {
    next({
      path: '/login',
      query: { redirect: to.fullPath }
    })
    return
  }
  
  if (authStore.isAdmin) {
    next()
  } else {
    next({
      path: '/403',
      query: { message: t('common.adminRequired') }
    })
  }
}

export const titleGuard = (
  to: RouteLocationNormalized,
  _from: RouteLocationNormalized,
  next: NavigationGuardNext
): void => {
  const titleKey = to.meta.title as string
  if (titleKey) {
    // meta.title 存储的是 i18n key（如 'route.login'），通过 i18n 翻译为对应语言
    const translatedTitle = t(titleKey)
    document.title = `${translatedTitle} - SmartTable`
  } else {
    document.title = 'SmartTable'
  }
  next()
}

export const scrollBehavior = (
  _to: RouteLocationNormalized,
  _from: RouteLocationNormalized,
  savedPosition: { left: number; top: number } | null
): { left: number; top: number } | void => {
  if (savedPosition) {
    return savedPosition
  } else {
    return { left: 0, top: 0 }
  }
}
