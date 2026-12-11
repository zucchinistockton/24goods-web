import { createApp } from 'vue'
import { createPinia } from 'pinia'
import 'element-plus/theme-chalk/base.css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import './styles/admin.css'
import App from './App.vue'
import { i18n } from './i18n'
import { router, handleUnauthorized } from './router'
import { setUnauthorizedHandler } from './api'
import { SMART_TEXT_KEY } from '@24goods/shared/chat'
import { confirmBox, toastOk } from './ui'
import { followSystemTheme, printCopyrightNotice } from '@24goods/shared'

printCopyrightNotice({ owner: 'Kesiv' })
// dark mode follows the device: `html.dark` switches Element Plus's palette and our tokens
followSystemTheme(['dark'])
const app = createApp(App)
app.use(createPinia())
app.use(i18n)
app.use(router)
setUnauthorizedHandler(() => handleUnauthorized())
// v4 §7: smart chat chips (links confirm before opening, copy toasts)
app.provide(SMART_TEXT_KEY, {
  confirmOpenUrl: (url: string) =>
    confirmBox(`${url}\n\n${i18n.global.t('chat.smart.openLinkWarn')}`, i18n.global.t('chat.smart.openLinkTitle')),
  toast: (m: string) => toastOk(m),
  // a tapped email / order no. / number in a chat: the Orders list filtered by it, in a new tab
  search: (q: string) => {
    window.open(router.resolve({ name: 'orders', query: { q } }).href, '_blank', 'noopener')
  },
})
app.mount('#app')
