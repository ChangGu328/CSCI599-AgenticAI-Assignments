const fs = require("fs");
function sources(path) {
  const s = fs.readFileSync(path, "utf8");
  const a = s.indexOf("  const MARKER_KINDS") >= 0 ? s.indexOf("  const MARKER_KINDS") : s.indexOf("  const URL_CHARS");
  const b = s.indexOf("  const URL_TRAILING_CHARS");
  const f = new Function(s.slice(a, b) + "; return [INLINE.source, URL_TAIL.source, LINK_URL_TAIL.source, LINK_URL_OVER.source];");
  return f();
}
const [x, y] = [sources(process.argv[2]), sources(process.argv[3])];
console.log(x.map((v, i) => v === y[i]).join(" "));
