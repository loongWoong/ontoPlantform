import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ErrorNote } from "../ui";

describe("ErrorNote", () => {
  it("keeps real failures assertive with a retry action", () => {
    const html = renderToStaticMarkup(<ErrorNote text="请求失败" onRetry={() => {}} />);
    expect(html).toContain('class="banner err"');
    expect(html).toContain('role="alert"');
    expect(html).toContain(">重试</button>");
  });

  it("renders expected setup guidance as a warn status with a next-step label", () => {
    const html = renderToStaticMarkup(
      <ErrorNote text="这个工作空间还没有本体" tone="warn" retryLabel="去创建本体"
                 onRetry={() => {}} />,
    );
    expect(html).toContain('class="banner warn"');
    expect(html).toContain('role="status"');
    expect(html).toContain(">去创建本体</button>");
    expect(html).not.toContain(">重试</button>");
  });
});
