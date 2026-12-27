import type { ReactNode } from "react";
import {
  ChartLineUp, ListChecks, Database, GearSix, Graph, Layout, Lightning, Pulse, Robot, ShieldCheck,
  Sparkle, SquaresFour, Target,
} from "@phosphor-icons/react";

export type NavItem = { id: string; label: string; icon: ReactNode };

export const NAV: { group: string; items: NavItem[] }[] = [
  {
    group: "工作台",
    items: [
      { id: "workbench", label: "工作台", icon: <SquaresFour size={16} /> },
      { id: "tasks", label: "任务中心", icon: <ListChecks size={16} /> },
      { id: "assistant", label: "AI 助手", icon: <Sparkle size={16} /> },
    ],
  },
  {
    group: "数据",
    items: [{ id: "data", label: "数据", icon: <Database size={16} /> }],
  },
  {
    group: "本体",
    items: [{ id: "ontology", label: "本体", icon: <Graph size={16} /> }],
  },
  {
    group: "探索",
    items: [
      { id: "state", label: "对象实例", icon: <Target size={16} /> },
      { id: "metrics", label: "指标", icon: <ChartLineUp size={16} /> },
      { id: "smartui", label: "智能视图", icon: <Sparkle size={16} /> },
      { id: "aiview", label: "AI视图", icon: <Robot size={16} /> },
    ],
  },
  {
    group: "应用",
    items: [
      { id: "capability", label: "能力", icon: <Lightning size={16} /> },
      { id: "application", label: "应用", icon: <Layout size={16} /> },
    ],
  },
  {
    group: "治理",
    items: [
      { id: "operations", label: "运行", icon: <Pulse size={16} /> },
      { id: "security", label: "权限", icon: <ShieldCheck size={16} /> },
      { id: "settings", label: "设置", icon: <GearSix size={16} /> },
    ],
  },
];

export const PAGE_LABEL: Record<string, string> = {
  workbench: "工作台", tasks: "任务中心", ontology: "本体", data: "数据", capability: "能力",
  application: "应用", state: "对象实例", metrics: "指标", smartui: "智能视图", aiview: "AI视图",
  operations: "运行", assistant: "AI 助手", settings: "设置", security: "权限",
};

export function navItems(): NavItem[] {
  return NAV.flatMap(g => g.items);
}
