// Run by `npm run build`: a bad row stops the deploy, not the page.
import assert from "node:assert";
import { LAUNCHES, launchOf } from "./launches.js";
const seen = new Set();
for (const l of LAUNCHES) {
  assert(new Date(l.date).toISOString().startsWith(l.date), `date: ${l.label}`);
  assert(/^https:\/\//.test(l.url) && ["Samsung", "Apple", "Google", "Motorola"].includes(l.brand), `row: ${l.label}`);
  for (const m of l.models) {
    assert(!seen.has(m), `listed twice: ${m}`);
    seen.add(m);
    assert.equal(launchOf(m), l, `two models share a key: ${m}`);
  }
}
for (const [name, date] of [["Apple iPhone 16", "2024-09-20"], ["Samsung Galaxy S25 FE", "2025-09-04"], ["Galaxy A17 5G 128GB", "2026-01-07"],
  ["Motorola razr - 2026", "2026-05-21"], ["Motorola razr 2026 - with Crystals by Swarovski®", "2026-09-10"], ["Galaxy S26+", "2026-03-11"]])
  assert.equal(launchOf(name)?.date, date, name);
assert.equal(launchOf("Galaxy S99"), null);
console.log(`launches: ${LAUNCHES.length} rows, ${seen.size} models`);
