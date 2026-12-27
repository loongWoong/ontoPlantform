import { useState } from "react";
import { ArrowRight, ListChecks } from "@phosphor-icons/react";
import { usePlatform } from "../store";
import { Btn, TextInput } from "../ui";

export function Launcher() {
  const { setTaskIntent, go } = usePlatform();
  const [text, setText] = useState("");
  return <form className="btn-row" data-task-launcher onSubmit={e => {
    e.preventDefault(); setTaskIntent(text.trim()); go("tasks");
  }}>
    <TextInput aria-label="要办理的任务" value={text} maxLength={2000}
      placeholder="描述要办的事，例如查询对象、检查映射或分析异常"
      onChange={e => setText(e.target.value)}/>
    <Btn type="submit"><ListChecks size={16}/>{text.trim() ? "生成任务计划" : "进入任务中心"}<ArrowRight size={14}/></Btn>
    <Btn variant="subtle" onClick={() => go("tasks",{tab:"mine"})}>继续已有任务</Btn>
  </form>;
}

