// Turn the Gemini response into the callback payload (or a failure payload).
const ctx = $('Build LLM Request').first().json;
const res = $json;
const base = ($env.GEMINI_API_BASE_URL || '').toLowerCase();
const llm = {
  provider: base.includes('googleapis.com') ? 'google-gemini' : 'mock-llm',
  model: String(res.modelVersion || $env.GEMINI_MODEL || 'unknown').slice(0, 128),
};
const common = {
  analysis_id: ctx.request.analysis_id,
  execution_id: ctx.request.execution_id,
  n8n_execution_id: String($execution.id),
  evidence: ctx.evidence,
  research_summary: ctx.research_summary,
  llm,
};

function fail(code, message) {
  return [{ json: { ...common, status: 'failed', report: null, error: { code, message: message.slice(0, 1000), stage: 'llm' } } }];
}

const candidate = (res.candidates || [])[0];
if (!candidate) {
  const blocked = res.promptFeedback && res.promptFeedback.blockReason;
  return fail('llm_no_output', blocked ? `The LLM blocked the request (${blocked}).` : 'The LLM returned no output.');
}
if (candidate.finishReason && !['STOP', 'FINISH_REASON_UNSPECIFIED'].includes(candidate.finishReason)) {
  return fail('llm_incomplete_output', `The LLM stopped early (finishReason=${candidate.finishReason}).`);
}

const text = ((candidate.content && candidate.content.parts) || [])
  .filter((p) => !p.thought)
  .map((p) => p.text || '')
  .join('')
  .trim()
  .replace(/^```(?:json)?\s*/i, '')
  .replace(/```\s*$/, '');

let report;
try {
  report = JSON.parse(text);
} catch (e) {
  return fail('llm_invalid_output', 'The LLM response was not valid JSON.');
}
if (!report || typeof report !== 'object' || Array.isArray(report)) {
  return fail('llm_invalid_output', 'The LLM response was not a JSON object.');
}

return [{ json: { ...common, status: 'completed', report, error: null } }];
