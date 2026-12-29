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

const simulator = fs.readFileSync("docs/alerts.html", "utf8");
const logic = simulator.slice(simulator.indexOf("const scenarios"), simulator.indexOf("const get ="));
const {simulate, scenarios} = new Function(logic + "return {simulate, scenarios};")();
const rule = {confirmations:2, recovery:2, retry_seconds:15, episodes:3, window_seconds:3600};
const outage = simulate(scenarios.outage, rule);
assert.deepEqual(outage.map(row => row.at), [0,15,75,135,195]);
assert.deepEqual(outage.map(row => row.open), [false,true,true,true,false]);
assert.equal(simulate(scenarios.brief, rule).some(row => row.opened), false);
assert.equal(simulate(scenarios.flapping, rule).some(row => row.opened), false);
assert.equal(simulate(scenarios.flapping, {...rule, confirmations:1}).some(row => row.opened), true);
assert.equal(simulate(scenarios.repeat, rule).find(row => row.opened).at, 270);
assert.equal(simulate(scenarios.repeat, {...rule, window_seconds:269}).some(row => row.opened), false);
assert.equal(simulate(scenarios.repeat, {...rule, window_seconds:270})[6].opened, true);
assert.equal(simulate(scenarios.outage, {...rule, confirmations:4}).some(row => row.opened), false);
assert.equal(simulate(scenarios.outage, {confirmations:2,recovery:1})[1].at, 60);

if(process.argv.includes("--vectors")){
 const matrix=[];
 for(const confirmations of [1,2,3]) for(const recovery of [1,2])
 for(const retry of [10,15,20,60]) for(const recurrence of [true,false])
 for(const codes of Object.values(scenarios)){
   const r={confirmations,recovery};
   if(retry<60)r.retry_seconds=retry;
   if(recurrence)Object.assign(r,{episodes:3,window_seconds:3600});
   matrix.push([r,simulate(codes,r)]);
 }
 for(const window_seconds of [269,270]){
   const r={...rule,window_seconds};
   matrix.push([r,simulate(scenarios.repeat,r)]);
 }
 process.stdout.write(JSON.stringify(matrix));
}
