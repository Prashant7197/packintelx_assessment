// Fan out one research item per party (customer company + two competitors).
const req = $('Verify Signature & Payload').first().json.request;

const parties = [
  { role: 'company', ...req.company },
  { role: 'competitor_1', ...req.competitors[0] },
  { role: 'competitor_2', ...req.competitors[1] },
];

return parties.map((p) => ({
  json: {
    analysis_id: req.analysis_id,
    execution_id: req.execution_id,
    role: p.role,
    name: p.name,
    website: p.website || null,
    description: p.description || null,
  },
}));
