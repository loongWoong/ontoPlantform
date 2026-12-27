import { ListChecks } from "@phosphor-icons/react";
import { usePlatform } from "../store";
import { Btn, Select } from "../ui";
import type { TemplateId } from "./api";

const names: Record<TemplateId,string> = {
  connect_data:"接入已有数据源", configure_mapping:"配置字段映射", query_objects:"分步查询对象",
  analyze_anomaly:"分析异常", create_rule:"设置检查规则", build_dashboard:"创建驾驶舱",
  create_ontology:"分步搭建本体", publish_ontology:"核对并发布本体",
  execute_action:"发起业务审批", diagnose_repair:"诊断并申请修复",
};

export function TaskEntry({ choices, type, objectRef }: {
  choices: TemplateId[]; type?:string; objectRef?:string;
}) {
  const { go, wid, setTaskIntent } = usePlatform();
  if (!wid || !choices.length) return null;
  function launch(template:string) {
    if (!choices.some(id=>id === template)) return;
    setTaskIntent("");
    go("tasks",{template,...(type ? {type} : {}),...(objectRef ? {ref:objectRef} : {})});
  }
  if (choices.length === 1) return <Btn variant="subtle" onClick={()=>launch(choices[0])}>
    <ListChecks size={15}/>{names[choices[0]]}
  </Btn>;
  return <Select aria-label="按任务办理" className="task-entry" value="" onChange={e=>launch(e.target.value)}>
    <option disabled value="">按任务办理</option>
    {choices.map(id=><option key={id} value={id}>{names[id]}</option>)}
  </Select>;
}
