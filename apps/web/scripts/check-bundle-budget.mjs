import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";

const MAX_GZIPPED_JS_BYTES = 300 * 1024; // 300 KB gzipped initial shell budget (U06)
const assetsDir = path.resolve(process.cwd(), "dist", "assets");

if (!fs.existsSync(assetsDir)) {
  console.error(`Bundle budget check failed: ${assetsDir} does not exist. Run build first.`);
  process.exit(1);
}

const jsFiles = fs
  .readdirSync(assetsDir)
  .filter((file) => file.endsWith(".js"))
  .sort();

if (jsFiles.length === 0) {
  console.error("Bundle budget check failed: no emitted .js bundles found in dist/assets.");
  process.exit(1);
}

let totalRaw = 0;
let totalGzip = 0;

for (const file of jsFiles) {
  const content = fs.readFileSync(path.join(assetsDir, file));
  const gzipped = zlib.gzipSync(content, { level: 9 });
  totalRaw += content.length;
  totalGzip += gzipped.length;
  console.log(
    `  ${file}: ${(content.length / 1024).toFixed(2)} KB raw | ${(gzipped.length / 1024).toFixed(2)} KB gzip`
  );
}

console.log(
  `Total JS shell: ${(totalRaw / 1024).toFixed(2)} KB raw | ${(totalGzip / 1024).toFixed(2)} KB gzip (budget: ${(MAX_GZIPPED_JS_BYTES / 1024).toFixed(0)} KB gzip)`
);

if (totalGzip > MAX_GZIPPED_JS_BYTES) {
  console.error(
    `FAIL: gzipped JS shell (${totalGzip} bytes) exceeds 300 KB budget (${MAX_GZIPPED_JS_BYTES} bytes).`
  );
  process.exit(1);
}

console.log("PASS: gzipped JS shell is within the 300 KB budget.");
