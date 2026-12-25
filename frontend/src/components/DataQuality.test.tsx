import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { DataQuality } from "./DataQuality";

describe("DataQuality", () => {
  it("uses delivery indicators when data_quality omits them", () => {
    const html = renderToStaticMarkup(
      <DataQuality quality={{ open_todos: 0 }}
        indicators={{ events_unrouted: 16, events_dead_lettered: 0 }} />,
    );
    expect(html).toContain("未路由 16");
    expect(html).toContain("死信 0");
    expect(html).toContain("<dt>投递异常</dt><dd>未路由 16 · 死信 0</dd>");
  });

  it("keeps delivery facts provided directly in quality", () => {
    const html = renderToStaticMarkup(
      <DataQuality quality={{ events_unrouted: 2, events_dead_lettered: 1 }}
        indicators={{ events_unrouted: 16, events_dead_lettered: 0 }} />,
    );
    expect(html).toContain("未路由 2");
    expect(html).toContain("死信 1");
  });
});
