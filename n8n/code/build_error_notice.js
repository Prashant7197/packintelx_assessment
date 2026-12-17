// Error workflow: the main workflow crashed. Tell the backend immediately (signed, purpose=error)
// so the analysis is marked FAILED instead of waiting for the watchdog timeout.
const crypto = require('crypto');
const secret = $env.PACKINTEL_WORKFLOW_SECRET;
const callbackUrl = $env.PACKINTEL_CALLBACK_URL;
if (!secret || !callbackUrl) throw new Error('PACKINTEL_WORKFLOW_SECRET / PACKINTEL_CALLBACK_URL not configured');

const exec = $json.execution || {};
if (!exec.id) {
  // Errors before an execution exists (e.g. trigger problems) cannot be correlated.
  return [];
}

const notice = {
  n8n_execution_id: String(exec.id),
  failed_node: exec.lastNodeExecuted ? String(exec.lastNodeExecuted).slice(0, 200) : null,
  message: String((exec.error && exec.error.message) || 'unknown error').slice(0, 2000),
};
const body = JSON.stringify(notice);
const ts = Math.floor(Date.now() / 1000);
const bodyHash = crypto.createHash('sha256').update(body, 'utf8').digest('hex');
const signature = crypto.createHmac('sha256', secret).update(`error.v1.${ts}.${bodyHash}`).digest('hex');

return [
  {
    json: {
      url: callbackUrl.replace(/\/callback$/, '/error'),
      body,
      timestamp: String(ts),
      signature: `v1=${signature}`,
    },
  },
];
