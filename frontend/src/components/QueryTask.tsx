import { useState } from "react";
import { usePlatform } from "../store";
import { Btn, Collapsible, TextInput } from "../ui";

export function QueryTask() {
  const { go } = usePlatform();
  const [id, setId] = useState("");
  return <Collapsible label="按编号恢复已有查询">
    <form className="btn-row" onSubmit={e => {
      e.preventDefault();
      if (id.trim()) go("tasks",{task:id.trim()});
    }}>
      <TextInput aria-label="任务编号" placeholder="已有任务编号" value={id} onChange={e => setId(e.target.value)}/>
      <Btn type="submit" variant="subtle" disabled={!id.trim()}>读取进度</Btn>
      <Btn variant="link" onClick={()=>go("tasks",{tab:"shared"})}>查看协作任务</Btn>
    </form>
  </Collapsible>;
}
