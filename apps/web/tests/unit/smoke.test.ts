import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

interface PackageManifest {
  name: string;
  private: boolean;
  type: string;
  scripts: Record<string, string>;
}

describe("@dispatchiq/web workspace manifest", () => {
  it("declares private ESM configuration and required verification scripts", () => {
    const manifestPath = resolve(import.meta.dirname, "../../package.json");
    const manifest = JSON.parse(readFileSync(manifestPath, "utf-8")) as PackageManifest;

    expect(manifest.name).toBe("@dispatchiq/web");
    expect(manifest.private).toBe(true);
    expect(manifest.type).toBe("module");
    expect(manifest.scripts).toMatchObject({
      lint: expect.any(String),
      typecheck: expect.any(String),
      test: expect.any(String),
    });
  });
});
