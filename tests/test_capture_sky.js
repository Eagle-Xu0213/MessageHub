const fs = require('fs'), vm = require('vm'), assert = require('assert');
const context = {window: {}, document: {addEventListener() {}}};
vm.createContext(context);
vm.runInContext(fs.readFileSync('src/messagehub/static/capture-sky.js', 'utf8'), context);
const {skyAt} = context.window.MessageHubCaptureSky;
assert.strictEqual(skyAt(12).night, 0);
assert.strictEqual(skyAt(0).night, 1);
assert.strictEqual(skyAt(0).ink, '#ffffff');
assert.strictEqual(skyAt(12).ink, '#101820');
assert.strictEqual(JSON.stringify(skyAt(0)), JSON.stringify(skyAt(24)));
for (const h of [0, 5, 7, 12, 16, 18, 20, 24]) {
 const a = skyAt(h - .001), b = skyAt(h + .001);
 assert(a.top.every((v, i) => Math.abs(v - b.top[i]) <= 1));
 assert(a.bottom.every((v, i) => Math.abs(v - b.bottom[i]) <= 1));
}
console.log('Capture sky: day/night, text color and continuous time boundaries passed');
