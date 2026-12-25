import { describe, expect, it } from "vitest";
// @ts-expect-error frontend tsconfig has DOM lib only; Vitest executes in Node
import { readFileSync } from "node:fs";

const cssFiles = ["./styles.css", "./studio.css"].map(path =>
  readFileSync(new URL(path, import.meta.url), "utf8"));

function luminance(hex: string): number {
  const channels = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255);
  const linear = channels.map(v => v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

function contrast(foreground: string, background: string): number {
  const [high, low] = [luminance(foreground), luminance(background)].sort((a, b) => b - a);
  return (high + 0.05) / (low + 0.05);
}

describe("a11y tokens", () => {
  it("keeps placeholder/help text readable on input and sunken surfaces", () => {
    const backgrounds = ["#ffffff", "#fbfaf8", "#f4f7f8", "#f8fafb", "#f1efe9", "#edf2f4"];
    for (const css of cssFiles) {
      const faint = css.match(/--faint:\s*(#[0-9a-fA-F]{6})/)?.[1];
      expect(faint).toBeTruthy();
      for (const background of backgrounds) {
        expect(contrast(faint!, background)).toBeGreaterThanOrEqual(4.5);
      }
    }
    expect(cssFiles[0]).toContain("input::placeholder, textarea::placeholder { color: var(--faint); }");
  });
});
