import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { Field, TextInput } from "../ui";

describe("Field", () => {
  it("links its label to the direct input without dropping aria-label", () => {
    const html = renderToStaticMarkup(
      <Field label="指标名称"><TextInput aria-label="指标名称" /></Field>,
    );
    const forId = html.match(/<label for="([^"]+)">/)?.[1];
    expect(forId).toBeTruthy();
    expect(html).toContain(`id="${forId}"`);
    expect(html).toContain('aria-label="指标名称"');
  });

  it("still links a non-string label via the generated input id", () => {
    const html = renderToStaticMarkup(
      <Field label={<span>自定义标签</span>}><TextInput /></Field>,
    );
    const forId = html.match(/<label for="([^"]+)">/)?.[1];
    expect(forId).toBeTruthy();
    expect(html).toContain(`id="${forId}"`);
  });

  it("connects hint and error text to the input", () => {
    const html = renderToStaticMarkup(
      <Field label="名称" hint="填写业务名称" error="名称不能为空">
        <TextInput />
      </Field>,
    );
    const describedBy = html.match(/aria-describedby="([^"]+)"/)?.[1] || "";
    const ids = describedBy.split(" ").filter(Boolean);
    expect(ids).toHaveLength(2);
    for (const id of ids) expect(html).toContain(`id="${id}"`);
    expect(html).toContain('aria-invalid="true"');
    expect(html).toContain('role="alert"');
    expect(html).toContain("填写业务名称");
    expect(html).toContain("名称不能为空");
  });
});
