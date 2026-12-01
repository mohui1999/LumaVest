import React from 'react';
import { Icon } from '../llm/icons';

/**
 * 右上角模式切换：数据模式（原 US-Stock 界面）↔ 投研模式（多 Agent 画布）。
 * 用 fixed 定位悬在右上角，两个模式共用，切换时不卸载另一个模式的 DOM 之外的状态。
 */
export default function ModeSwitch({ mode, onChange }) {
  return (
    <div className="modesw" role="tablist" aria-label="界面模式切换">
      <button
        type="button"
        role="tab"
        aria-selected={mode === 'data'}
        className={`modesw-btn ${mode === 'data' ? 'is-on' : ''}`}
        onClick={() => onChange('data')}
      >
        <Icon name="chart" size={15} className="modesw-ico" />
        数据
      </button>
      <button
        type="button"
        role="tab"
        aria-selected={mode === 'agent'}
        className={`modesw-btn ${mode === 'agent' ? 'is-on' : ''}`}
        onClick={() => onChange('agent')}
      >
        <Icon name="paw" size={15} className="modesw-ico" />
        投研
      </button>
      <span className={`modesw-pill ${mode === 'agent' ? 'is-right' : ''}`} aria-hidden="true" />
    </div>
  );
}
