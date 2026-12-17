// Serialise the callback once and sign those exact bytes:
// hex(HMAC_SHA256(secret, "callback.v1.<ts>.<sha256(body)>")).
// The callback URL comes from n8n's environment, never from the request payload.
const crypto = require('crypto');
const secret = $env.PACKINTEL_WORKFLOW_SECRET;
const url = $env.PACKINTEL_CALLBACK_URL;
if (!secret || !url) throw new Error('PACKINTEL_WORKFLOW_SECRET / PACKINTEL_CALLBACK_URL not configured');

const body = JSON.stringify($json);
const ts = Math.floor(Date.now() / 1000);
const bodyHash = crypto.createHash('sha256').update(body, 'utf8').digest('hex');
const signature = crypto.createHmac('sha256', secret).update(`callback.v1.${ts}.${bodyHash}`).digest('hex');

return [{ json: { url, body, timestamp: String(ts), signature: `v1=${signature}`, status: $json.status } }];
