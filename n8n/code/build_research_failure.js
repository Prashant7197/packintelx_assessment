// No usable evidence for any party: fail fast instead of letting the LLM guess.
const ctx = $json;
return [
  {
    json: {
      analysis_id: ctx.request.analysis_id,
      execution_id: ctx.request.execution_id,
      n8n_execution_id: String($execution.id),
      status: 'failed',
      report: null,
      evidence: [],
      research_summary: ctx.research_summary,
      llm: null,
      error: { code: 'research_failed', message: ctx.failure_reason, stage: 'research' },
    },
  },
];
