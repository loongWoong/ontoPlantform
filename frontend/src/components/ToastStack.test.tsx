import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ToastStack } from "../store";

describe("ToastStack", () => {
  it("announces errors as alerts and ordinary toasts as status", () => {
    const html = renderToStaticMarkup(
      <ToastStack
        toasts={[
          { id: 1, text: "保存失败", kind: "err" },
          { id: 2, text: "已保存", kind: "ok" },
        ]}
        dismiss={() => {}}
      />,
    );
    expect(html).toContain('<div class="toast err" role="alert" aria-atomic="true">');
    expect(html).toContain('<div class="toast ok" role="status" aria-atomic="true">');
    expect(html).toMatch(/^<div class="toasts">/);
    expect(html).not.toContain('<div class="toasts" role="status"');
  });
});
