import React from 'react';
import ModeSwitch from './agent/ModeSwitch.jsx';
import { Icon } from './llm/icons';

/**
 * 全局顶部栏：左侧品牌，右侧依次是「设置」齿轮与模式切换。
 * 用 fixed 定位悬浮，pointer-events 仅作用于子元素，不遮挡画布。
 * 视觉材质与 ModeSwitch 一致（玻璃拟态），由 index.css 的 --glass* 令牌驱动。
 */
export default function AppHeader({ mode, onChange, onOpenSettings }) {
  return (
    <div className="app-topbar">
      <div className="app-brand"><Icon name="paw" size={18} className="brand-paw" /><span>LumaVest</span></div>
      <div className="app-topbar-spacer" />
      <button
        type="button"
        className="app-gear"
        onClick={onOpenSettings}
        aria-label="打开设置中心"
        title="设置"
      >
        <Icon name="gear" size={18} className="gear-ico" />
        <span className="gear-label">设置</span>
      </button>
      <ModeSwitch mode={mode} onChange={onChange} />
    </div>
  );
}
