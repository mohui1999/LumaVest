import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';
import VerdictCard from './VerdictCard.jsx';
import ConsensusGauge from './ConsensusGauge.jsx';
import TrendChart from './TrendChart.jsx';
import PositionTable from './PositionTable.jsx';
import RiskRadar from './RiskRadar.jsx';
import SentimentDial from './SentimentDial.jsx';
import DebateStage from './DebateStage.jsx';
import ActionPlan from './ActionPlan.jsx';
import EvidenceList from './EvidenceList.jsx';
import NoteBlock from './NoteBlock.jsx';
import MarketOverview from './MarketOverview.jsx';
import MetricTile from './MetricTile.jsx';
import InsightList from './InsightList.jsx';
import ComparisonTable from './ComparisonTable.jsx';
import Timeline from './Timeline.jsx';
import GenericCard from './GenericCard.jsx';
import MarkdownSummary from './MarkdownSummary.jsx';
import MarkdownDetail from './MarkdownDetail.jsx';
import PercentageChart from './PercentageChart.jsx';
import WebSearchResults from './WebSearchResults.jsx';
export {
  WIDGET_TEMPLATES,
  WIDGET_TEMPLATE_META,
  GRID_RECIPES,
  createWidgetFromTemplate,
  createGridFromRecipe,
  listWidgetTemplates,
  listGridRecipes,
} from './templates.js';
export {
  DEFAULT_VISUAL,
  GRID_RECIPE_META,
  REGISTERED_WIDGET_TYPES,
  normalizeLayout,
  normalizeVisual,
  visualClassNames,
} from './gridSpec.js';

/**
 * Widget 注册表：WidgetSpec.type → React 组件。
 *
 * 新增组件只需两步：写好组件 → 在这里登记。未登记的类型自动降级为 GenericCard，
 * 永远不会白屏。
 */
export const WIDGETS = {
  VerdictCard,
  ConsensusGauge,
  TrendChart,
  PositionTable,
  RiskRadar,
  SentimentDial,
  DebateStage,
  ActionPlan,
  EvidenceList,
  NoteBlock,
  MarketOverview,
  MetricTile,
  InsightList,
  ComparisonTable,
  Timeline,
  MarkdownSummary,
  MarkdownDetail,
  PercentageChart,
  WebSearchResults,
};

/** 尚未实现、但契约已定义、可安全降级显示的组件类型。 */
export const PLANNED_WIDGETS = [
  'ValuationBand',
  'AllocationDonut',
  'FlowHeatmap',
  'ScenarioSim',
  'AgentConsole',
  'DividendCalendar',
  'MoatScore',
  'GrowthRunway',
  'MacroDial',
  'LadderGrid',
  'RotationMatrix',
  'FreshnessBadge',
  'RoundTimeline',
  'SignalCard',
  'MilestoneTimeline',
  'CashflowSim',
  'ConcentrationBar',
  'ContrarianNote',
];

const Skeleton = ({ spec }) => (
  <WidgetFrame spec={{ ...spec, state: 'skeleton' }}>
    <div className="skel">
      <span className="skel-bar" />
      <span className="skel-bar short" />
      <span className="skel-bar" />
    </div>
  </WidgetFrame>
);

export function renderWidget(spec) {
  if (!spec || !spec.type) return null;
  if (spec.state === 'skeleton') return <Skeleton spec={spec} />;
  const Comp = WIDGETS[spec.type] || GenericCard;
  return <Comp spec={spec} />;
}

export { WidgetFrame, GenericCard };
