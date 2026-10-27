// Paired, interleaved re-timing of the INLINE regex of two app.js files (base and
// final) on the units the fuzz flagged under load, at 25k and 100k characters.
// Median of 9 runs each, so a scheduling pause on a loaded machine does not count
// as superlinear growth. Probe only. Usage: node retime.mjs <base app.js> <final app.js>
import fs from "node:fs";

function inline(path) {
  const src = fs.readFileSync(path, "utf8");
  const block = src.slice(src.indexOf("  const URL_CHARS ="), src.indexOf("  function trailingPunctuation"));
  return new Function(block + "; return INLINE;")();
}
const pats = { base: inline(process.argv[2]), final: inline(process.argv[3]) };
const fill = (unit, n) => unit.repeat(Math.ceil(n / unit.length)).slice(0, n);
const units = [
  ["***S1", "a".repeat(20)],
  ["https://W**[***", ""],
  ["<S1[S1][S1]", "a"],
  ['"_', ""],
  ["_", ")"],
  ['"\\**', ""],
  ["**", ""],
  ["[a](https://x[S1", ""],
  ["[a](https://x[S1])", ""],
  ["[W1]", "[a](https://"],
  ["[S1", "[a](https://"],
  ["[a](https://x[", ""],
  ["[a](https://x[b](https://c)", ""],
  ["**a **", ""],
  ["***a ***", ""],
  ["[a](https://a", ""],
  ["**`**`", ""],
  ["[S1]", ""],
];
function scan(re, text) {
  const r = new RegExp(re.source, "g");
  const t0 = performance.now();
  let m;
  while ((m = r.exec(text)) !== null) if (m[0].length === 0) r.lastIndex++;
  return performance.now() - t0;
}
const median = (xs) => xs.sort((a, b) => a - b)[Math.floor(xs.length / 2)];
console.log("unit".padEnd(32), "base25k".padStart(8), "base100k".padStart(9), "fin25k".padStart(8), "fin100k".padStart(9), "ratio(fin)".padStart(10));
let worstRatio = 0;
for (const [unit, prefix] of units) {
  const t = { base: { 25: [], 100: [] }, final: { 25: [], 100: [] } };
  const texts = { 25: prefix + fill(unit, 25000), 100: prefix + fill(unit, 100000) };
  for (let i = 0; i < 9; i++) {
    for (const k of ["base", "final"]) for (const n of [25, 100]) t[k][n].push(scan(pats[k], texts[n]));
  }
  const b25 = median(t.base[25]), b100 = median(t.base[100]), f25 = median(t.final[25]), f100 = median(t.final[100]);
  const ratio = f100 / Math.max(f25, 0.05);
  worstRatio = Math.max(worstRatio, f100 > 5 ? ratio : 0);
  console.log(JSON.stringify(unit).slice(0, 31).padEnd(32), b25.toFixed(2).padStart(8), b100.toFixed(2).padStart(9), f25.toFixed(2).padStart(8), f100.toFixed(2).padStart(9), ratio.toFixed(1).padStart(10));
}
console.log(`worst final 100k/25k ratio among units over 5 ms at 100k: ${worstRatio.toFixed(1)} (linear is about 4)`);
