import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.jsx'

// LumaVest 是本地单用户应用，不注入外部认证脚本，也不注册 Service Worker。
// 桌面打包后页面跑在 localhost 下，SW 缓存会让前端更新迟迟不生效。
createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
