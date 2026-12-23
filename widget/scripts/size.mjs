import { readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";

const buf = readFileSync("dist/widget.js");
const kb = (n) => (n / 1024).toFixed(1) + " KB";
console.log(`widget.js ${kb(buf.length)} (gzip ${kb(gzipSync(buf).length)})`);
if (buf.length > 50 * 1024) {
  console.error("widget.js is over the 50 KB budget (design §3)");
  process.exit(1);
}
