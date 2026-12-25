import { useEffect, useState } from "react";
import { api, type AppPage, type AppPagePreview, type Application } from "../api";
import { useAction, usePlatform } from "../store";
import {
  Btn, Empty, Field, JsonField, ObjectTable, Tag, TextInput, useLoad,
} from "../ui";

function defaults(page?: AppPage): Record<string, string> {
  const values: Record<string, string> = {};
  for (const parameter of page?.parameters || []) {
    if (parameter.default !== undefined && parameter.default !== null)
      values[parameter.name] = String(parameter.default);
  }
  return values;
}

export function ApplicationPagesPanel({app, published, onChanged}: {
  app: Application; published: boolean; onChanged: () => void;
}) {
  const {wid, toast} = usePlatform();
  const pages = app.pages ?? [];
  const [text, setText] = useState(() => JSON.stringify(pages, null, 2));
  useEffect(() => { setText(JSON.stringify(app.pages ?? [], null, 2)); },
    [app.id, app.pages]);
  const [pageId, setPageId] = useState(pages[0]?.id || "");
  useEffect(() => {
    if (!pages.some(page => page.id === pageId))
      setPageId(pages[0]?.id || "");
  }, [pages, pageId]);
  const current = pages.find(page => page.id === pageId) || pages[0];
  const [values, setValues] = useState<Record<string, string>>(
    () => defaults(pages[0]));

  const [result, setResult] = useState<AppPagePreview | null>(null);
  const [previewError, setPreviewError] = useState("");
  const [saveError, setSaveError] = useState("");
  const save = useAction(async () => {
    if (!wid) return;
    setSaveError("");
    let parsed: unknown;
    try { parsed = JSON.parse(text); }
    catch (error) { setSaveError(`页面 JSON 语法错误：${(error as Error).message}`); throw error; }
    if (!Array.isArray(parsed)) {
      setSaveError("页面定义必须是一个数组");
      throw new Error("页面定义必须是一个数组");
    }
    try {
      await api.setApplicationPages(wid, app.id, parsed as AppPage[]);
      toast(`已保存 ${parsed.length} 个页面`, "ok");
      onChanged();
    } catch (error) {
      setSaveError((error as Error).message);
      throw error;
    }
  }, [wid, app.id, text, toast, onChanged]);

  const preview = useAction(async (
    pid: string = pageId, given: Record<string, string> = values) => {
    if (!wid || !pid) return;
    setPreviewError("");
    const params: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(given)) {
      if (value !== "") params[key] = value;
    }
    try {
      setResult(await api.previewApplicationPage(wid, app.id, pid, params));
    } catch (error) {
      setPreviewError((error as Error).message);
      throw error;
    }
  }, [wid, app.id, pageId, values]);

  const follow = (link: NonNullable<AppPagePreview["links"]>[number]) => {
    const target = pages.find(page => page.id === link.page);
    const next = defaults(target);
    for (const [key, value] of Object.entries(link.params))
      next[key] = String(value);
    setPageId(link.page);
    setValues(next);
    void preview.run(link.page, next);
  };

  return <>
    <p className="muted">
      页面把已有视图编排成连续流程：页面参数可绑定到组件过滤条件，链接把参数带到下一页。
      预览和实际读取都按当前身份执行服务端的权限与字段脱敏。
    </p>
    {!pages.length && <Empty title="还没有页面"
      hint="在下面页面 JSON 中定义页面：id、title、parameters、components（view 引用已有视图）与 links。" />}
    {!!pages.length && <div className="subtabs" role="tablist" aria-label="应用页面">
      {pages.map(page => <button key={page.id} type="button" role="tab"
        aria-selected={current?.id === page.id}
        data-page-tab={page.id}
        onClick={() => {
          if (page.id !== pageId) {
            setPageId(page.id);
            setValues(defaults(page));
            setResult(null);
            setPreviewError("");
          }
        }}>{page.title || page.id}</button>)}
    </div>}
    {current && <>
      {!!current.description && <p>{current.description}</p>}
      {!!current.parameters.length && <div className="flow-grid">
        {current.parameters.map(parameter => <Field key={parameter.name}
          label={parameter.label || parameter.name}
          hint={`${parameter.name} · ${parameter.type}${parameter.required ? " · 必填" : ""}`}>
          <TextInput aria-label={`页面参数 ${parameter.name}`}
            type={["number", "integer"].includes(parameter.type) ? "number"
              : parameter.type === "date" ? "date" : "text"}
            value={values[parameter.name] || ""}
            onChange={event => setValues({...values,
              [parameter.name]: event.target.value})} />
        </Field>)}
      </div>}
      <div className="btn-row">
        <Btn size="sm" busy={preview.running}
          onClick={() => void preview.run()}>预览当前页</Btn>
        <span className="muted small">
          {current.components.length} 个视图组件 · {current.links.length} 个页面链接
          {published ? " · 已发布" : " · 草稿"}
        </span>
      </div>
      {!!previewError && <div className="banner err" role="alert" data-page-preview-error>
        预览失败：{previewError}
      </div>}
      {result && <section data-page-preview data-page-preview-id={result.page.id}>
        <p className="muted small">
          以 <b>{result.as_actor}</b> 身份 · {result.published ? "已发布预览" : "草稿预览"}
          · {result.evaluated_at}
        </p>
        {result.components.map(component => <div key={component.id}
          data-page-component={component.id}>
          <h4 className="h4">{component.title}</h4>
          <p className="muted small">
            {component.object_type} · 过滤 {JSON.stringify(component.filters)}
            · {component.total} 条{component.truncated ? " · 已截断" : ""}
          </p>
          <ObjectTable objects={component.objects} />
        </div>)}
        {!!result.links.length && <div className="btn-row">
          {result.links.map(link => <Btn key={link.page + link.label} size="sm"
            variant="subtle" data-page-link={link.page}
            onClick={() => follow(link)}>
            {link.label} · {link.page}
          </Btn>)}
        </div>}
      </section>}
    </>}
    {!published && <details className="flow-section" open={!pages.length}>
      <summary>页面编排 JSON（id / parameters / components / links）</summary>
      <JsonField label="页面定义 JSON" value={text} onChange={setText} rows={16}
        hint='placeholder: {"$param":"参数名"}；过滤器键如 "amount__lt"。保存前会校验视图、属性、参数与跨页引用。' />
      {!!saveError && <div className="banner err" role="alert" data-page-save-error>
        保存失败：{saveError}
      </div>}
      <Btn size="sm" busy={save.running} onClick={() => void save.run()}>
        保存页面
      </Btn>
    </details>}
    {published && <p className="muted small">已发布应用不可就地改页面；先克隆为草稿。</p>}
  </>;
}

export function ApplicationVersionsPanel({app, onCloned}: {
  app: Application; onCloned: (id: string) => void;
}) {
  const {wid, toast} = usePlatform();
  const load = useLoad(() => wid
    ? api.applicationVersions(wid, app.id)
    : Promise.resolve({application_id: app.id, versions: []}),
    [wid, app.id, app.updated_at]);
  const rollback = useAction(async (versionId: string, label: string) => {
    if (!wid) return;
    const result = await api.rollbackApplicationVersion(
      wid, app.id, versionId);
    toast(`已从版本 ${label} 创建回滚草稿「${result.application.name}」`, "ok");
    onCloned(result.application.id);
  }, [wid, app.id, toast, onCloned]);
  if (load.error) return <div className="banner err" role="alert">{load.error}</div>;
  const versions = load.data?.versions ?? [];
  return <>
    <p className="muted">
      每次发布都会留下不可变快照；克隆共享同一 lineage。回滚不会覆盖旧发布，
      而是用所选快照创建一个新草稿，再发布就会追加新版本。
    </p>
    {!versions.length && <Empty title="还没有发布版本"
      hint="发布当前应用后，这里会记录页面、视图与查询快照。" />}
    {!!versions.length && <div className="tablewrap auto" tabIndex={0}>
      <table>
        <thead><tr>
          <th>版本</th><th>时间 / 发布人</th><th>内容</th><th>操作</th>
        </tr></thead>
        <tbody>{versions.map(version => <tr key={version.id}>
          <td><b>v{version.version}</b><br /><span className="muted small">{version.note}</span></td>
          <td className="small">{version.created_at}<br /><span className="muted">{version.actor}</span></td>
          <td className="small">{version.view_count} 视图 · {version.query_count} 查询 · {version.page_count} 页面
            {version.application_id !== app.id && <div className="muted">来自同 lineage 的另一分支</div>}
          </td>
          <td><Btn size="sm" variant="subtle"
            busy={rollback.running}
            aria-label={`回滚到版本 ${version.version} 为新草稿`}
            onClick={() => void rollback.run(version.id, String(version.version))}>
            回滚为新草稿
          </Btn></td>
        </tr>)}</tbody>
      </table>
    </div>}
    <div className="muted small">
      {load.loading ? "读取版本记录…" : `共 ${versions.length} 个发布版本`}
      {versions[0] && <Tag kind="plain">最新 v{versions[0].version}</Tag>}
    </div>
  </>;
}
