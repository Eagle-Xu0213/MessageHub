const fs = require('fs'), vm = require('vm'), assert = require('assert');
const source = fs.readFileSync('src/messagehub/static/ambient.js', 'utf8');
let saved = JSON.stringify({theme: 'dark', skin: 'classic'});
function load(forced = '', systemDark = false) {
 const control = {addEventListener(type, fn) {this[type] = fn}};
 const root = {dataset: {}}, events = {}, mediaEvents = {};
 const window = {matchMedia: () => ({matches: systemDark, addEventListener(type, fn) {mediaEvents[type] = fn}})};
 vm.runInNewContext(source, {window, document: {documentElement: root, getElementById: () => control, addEventListener(type, fn) {events[type] = fn}}, localStorage: {getItem: () => saved, setItem(key, value) {saved = value}}, location: {search: forced}, URLSearchParams});
 events.DOMContentLoaded();return {root, control, api: window.MessageHubAmbient};
}
let app = load();assert.strictEqual(app.root.dataset.theme, 'dark');assert.deepStrictEqual(JSON.parse(saved), {theme:'dark'});
app.control.value = 'light';app.control.change();assert.strictEqual(load().root.dataset.theme, 'light');
app.control.value = 'auto';app.control.change();assert.strictEqual(load('', true).root.dataset.theme, 'dark');
assert.strictEqual(load('?theme=light', true).root.dataset.theme, 'light');
saved = '{broken';assert.strictEqual(load().root.dataset.theme, 'light');
console.log('Appearance: legacy preference migration, color modes and persistence passed');
