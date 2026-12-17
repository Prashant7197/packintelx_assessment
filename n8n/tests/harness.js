// Runs an n8n Code-node source file outside n8n, the way n8n does: as the body of an async
// function with $input/$json/$env/$execution/$() and this.helpers available.
//
//   node harness.js <code-file> <context.json>     -> prints the node's return value as JSON
//   node harness.js --compile <code-file>...        -> syntax check only
//
// context.json: { input: [{json}], nodes: {"Node Name": [{json}]}, env: {}, site: {url: {status, headers, body}} }
const fs = require('fs');

const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
const PARAMS = ['$', '$input', '$json', '$env', '$execution', 'require'];

if (process.argv[2] === '--compile') {
  for (const file of process.argv.slice(3)) new AsyncFunction(...PARAMS, fs.readFileSync(file, 'utf8'));
  console.log(JSON.stringify({ ok: true }));
  process.exit(0);
}

const [file, ctxFile] = process.argv.slice(2);
const ctx = JSON.parse(fs.readFileSync(ctxFile, 'utf8'));
const input = ctx.input || [];
const nodes = ctx.nodes || {};
const site = ctx.site || {};
const requested = [];

const helpers = {
  async httpRequest(opts) {
    requested.push(opts.url);
    const page = site[opts.url];
    if (!page) throw new Error(`getaddrinfo ENOTFOUND ${opts.url}`);
    return { statusCode: page.status || 200, headers: page.headers || { 'content-type': 'text/html' }, body: page.body || '' };
  },
};

const $ = (name) => {
  if (!nodes[name]) throw new Error(`unknown node ${name}`);
  return { first: () => nodes[name][0], all: () => nodes[name] };
};
const $input = { first: () => input[0], all: () => input };

const fn = new AsyncFunction(...PARAMS, fs.readFileSync(file, 'utf8'));
fn.call({ helpers }, $, $input, input[0] && input[0].json, ctx.env || {}, { id: ctx.execution_id || '101' }, require)
  .then((result) => console.log(JSON.stringify({ result, requested })))
  .catch((e) => {
    console.log(JSON.stringify({ error: String(e && e.stack ? e.stack : e) }));
    process.exit(1);
  });
