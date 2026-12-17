// Verify the backend's HMAC signature and the payload shape before doing any work.
// Signature: hex(HMAC_SHA256(secret, "trigger.v1.<ts>.<sha256(body)>")), 5-minute replay window.
const crypto = require('crypto');

const item = $input.first().json;
const headers = item.headers || {};
const body = item.body || {};
const secret = $env.PACKINTEL_WORKFLOW_SECRET || '';
const ts = headers['x-packintel-timestamp'];
const sig = String(headers['x-packintel-signature'] || '');
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

let valid = false;
let reason = '';

if (secret.length < 32) {
  reason = 'workflow secret not configured';
} else if (!ts || !sig.startsWith('v1=')) {
  reason = 'missing signature';
} else if (!Number.isFinite(Number(ts)) || Math.abs(Date.now() / 1000 - Number(ts)) > 300) {
  reason = 'timestamp outside tolerance';
} else {
  const bodyHash = crypto.createHash('sha256').update(JSON.stringify(body), 'utf8').digest('hex');
  const expected = crypto
    .createHmac('sha256', secret)
    .update(`trigger.v1.${ts}.${bodyHash}`)
    .digest('hex');
  const given = sig.slice(3).trim().toLowerCase();
  valid =
    given.length === expected.length &&
    crypto.timingSafeEqual(Buffer.from(given), Buffer.from(expected));
  if (!valid) reason = 'signature mismatch';
}

if (valid) {
  const competitors = Array.isArray(body.competitors) ? body.competitors : [];
  if (!UUID.test(body.analysis_id || '') || !UUID.test(body.execution_id || '')) {
    valid = false;
    reason = 'invalid identifiers';
  } else if (!body.company || !body.company.name) {
    valid = false;
    reason = 'missing company';
  } else if (competitors.length !== 2 || competitors.some((c) => !c || !c.name || !c.website)) {
    valid = false;
    reason = 'exactly two competitors with name and website are required';
  }
}

return [{ json: { valid, reason: valid ? null : reason, request: valid ? body : null } }];
