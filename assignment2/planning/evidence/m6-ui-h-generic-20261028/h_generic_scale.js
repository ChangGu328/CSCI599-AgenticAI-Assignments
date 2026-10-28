// Time the H (G70) generic helpers of static/app.js on inputs of growing size: each
// should grow linearly (doubling the input about doubles the time). Inputs are built
// outside the timed call.
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const cut = (a, b) => src.slice(src.indexOf(a), src.indexOf(b));
const code = [
  cut("  function plural(count, one, many) {", "  function showNotice(text, kind) {"),
  cut("  const TOOL_STEPS = {", "  // One plain-language progress line"),
].join("\n");
const api = new Function(`${code}; return { plainWords, mcpArgsText, mcpKnown, argValue };`)();
function median(f) {
  const times = [];
  for (let i = 0; i < 7; i += 1) {
    const t = process.hrtime.bigint();
    f();
    times.push(Number(process.hrtime.bigint() - t) / 1e6);
  }
  return times.sort((a, b) => a - b)[3];
}
const cases = {
  plainWords_kind: (n) => () => api.plainWords("a_<b>".repeat(n), 40),
  args_many_names: (n) => { const event = { arguments: Object.fromEntries(Array.from({ length: n }, (_, i) => [`name_${"k".repeat(i % 50)}${i}`, i])) }; return () => api.mcpArgsText(event); },
  args_long_name: (n) => () => api.mcpArgsText({ arguments: { ["a".repeat(n)]: "b".repeat(n) } }),
  args_big_array: (n) => { const list = Array.from({ length: n }, (_, i) => `u${i}`); return () => api.argValue(list); },
  args_nested: (n) => () => api.argValue({ deep: "x".repeat(n), list: Array(n).fill(1) }),
  extract_urls: (n) => { const event = { tool: "tavily_extract", arguments: { urls: Array.from({ length: n }, (_, i) => `https://e.org/${i}`) } }; return () => api.mcpKnown(event, "trace"); },
};
for (const [name, make] of Object.entries(cases)) {
  const sizes = [25000, 50000, 100000, 200000];
  const ms = sizes.map((n) => median(make(n)).toFixed(2));
  console.log(`${name}: n=${sizes.join("/")} ms=${ms.join("/")}`);
}
console.log(`sample: ${api.mcpArgsText({ arguments: { url: "https://docs.python.org/3/", api_key: "SENTINEL", max_depth: 2 } })}`);
