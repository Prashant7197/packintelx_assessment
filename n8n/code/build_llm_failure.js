// LLM HTTP call failed after retries (unreachable, quota, auth, 5xx): report a clean failure.
const ctx = $('Build LLM Request').first().json;
const err = $json.error || {};
const raw = String(err.message || err.description || 'unknown error');
// Keep the message short and free of request details; API keys are sent in headers, not URLs.
const message = `The LLM provider request failed: ${raw.replace(/key=[^&\s]+/gi, 'key=***').slice(0, 300)}`;

return [
  {
    json: {
      analysis_id: ctx.request.analysis_id,
      execution_id: ctx.request.execution_id,
      n8n_execution_id: String($execution.id),
      status: 'failed',
      report: null,
      evidence: ctx.evidence,
      research_summary: ctx.research_summary,
      llm: null,
      error: { code: 'llm_unavailable', message, stage: 'llm' },
    },
  },
];
