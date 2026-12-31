import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const page = readFileSync("dist/index.html", "utf8");
const script = page.split("<script>")[1].split("</script>")[0];
const context = vm.createContext({
  document: { getElementById: () => ({ querySelectorAll: () => [] }) },
  window: { addEventListener() {} },
  fetch: () => new Promise(() => {}),
});
vm.runInContext(script, context);
for (const [timestamp, target, expected] of [
  ["2026-03-29T22:59:00Z", "2026-03-30", true],
  ["2026-03-29T23:00:00Z", "2026-03-30", false],
  ["2026-10-25T00:30:00Z", "2026-10-26", true],
  ["2026-12-31T23:50:00Z", "2027-01-01", true],
])
  assert.equal(context.isNextDay(target, new Date(timestamp)), expected);
const report = JSON.parse(readFileSync("dist/report.json"));
assert.equal("fresh" in report, false);
assert.equal(report.history.length, 90);
assert.match(page, /id="report-link" href="\.\/report.json"/);
