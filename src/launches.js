// U.S. on-sale dates (not announcement, pre-order or carrier dates), one row per
// launch in launches.json. launches.check.mjs validates the table on every build.
import LAUNCHES from "./launches.json" with { type: "json" };
export { LAUNCHES };
// Carriers and stores spell one phone many ways: "Motorola razr - 2026", "Galaxy A17 5G 128GB".
const key = (m = "") => m.toLowerCase().replace(/[®™]/g, "").replace(/\b(samsung|galaxy|apple|google|motorola)\b/g, " ")
  .replace(/\b(5g|\d+ ?[gt]b)\b.*/, " ").replace(/ & accessories.*/, " ").replace(/ - /g, " ").replace(/\s+/g, " ").trim();
const BY_MODEL = new Map(LAUNCHES.flatMap((l) => l.models.map((m) => [key(m), l])));
export const launchOf = (model) => BY_MODEL.get(key(model)) ?? null;
