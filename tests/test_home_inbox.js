const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const source = fs.readFileSync('src/messagehub/static/dashboard.js', 'utf8');
const helpers = source.slice(source.indexOf('  function groupKey('), source.indexOf('  function renderInbox('));
const context = {
  active: item => ['pending', 'accepted', 'in_progress'].includes(item.status),
  deadline: item => Date.parse(item.deadline) || Infinity,
};
vm.createContext(context);
vm.runInContext(helpers, context);
const chat = (id, name = id) => ({source_platform: 'wechat', conversation_id: id, conversation_name: name});
const task = (id, group, status = 'pending') => ({...group, id, status});
const a = chat('a', '同名群'), b = chat('b', '同名群'), unrelated = chat('other');
const keys = items => Array.from(context.relatedInboxChats([unrelated, b, a], items), row => row.conversation_id);
assert.deepStrictEqual(keys([task(1, a), task(2, a)]), ['a']);
assert.deepStrictEqual(keys([task(1, a), task(2, b)]), ['b', 'a']);
assert.deepStrictEqual(keys([task(1, a, 'completed')]), []);
assert.deepStrictEqual(keys([]), []);
// Only groups represented in the five visible recent tasks are included.
assert.deepStrictEqual(keys([task(1, b), ...[2, 3, 4, 5, 6].map(id => task(id, a))]), ['a']);
console.log('Home inbox: related groups, deduplication, status and visible limit passed');
