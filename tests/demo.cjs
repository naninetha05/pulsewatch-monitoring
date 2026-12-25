const assert = require("node:assert/strict");
const fs = require("node:fs");
const script = fs.readFileSync("docs/demo.js","utf8");
const start = script.indexOf("function failures");
assert.ok(start > 0);
const calculate = new Function("history","count",script.slice(start,script.indexOf("const uptime"))+"return failures(0,600000);");
assert.equal(calculate([{id:0,start:0,end:360000},{id:1,start:0},{id:0,start:480000}],()=>5),3);
for (const [,link] of fs.readFileSync("README.md","utf8").matchAll(/\]\(([^)#:\s]+)(?:#[^)]*)?\)/g)) {
 assert.ok(fs.existsSync(link),link);
}
