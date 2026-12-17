"""Assemble the importable n8n workflow JSON from the readable JS sources in ``n8n/code``.

    python n8n/build_workflow.py   ->  n8n/workflows/competitive_analysis.json

The generated file contains no secrets: API keys, the HMAC secret and the callback URL are read
from n8n's environment at runtime (``$env``).
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).parent
CODE = ROOT / "code"
OUT = ROOT / "workflows" / "competitive_analysis.json"

WORKFLOW_ID = "pkiCompAnalysis1"
ERROR_WORKFLOW_ID = "pkiErrorHandler1"
WEBHOOK_PATH = "competitive-analysis"


def code_node(name: str, file: str, pos: tuple[int, int], *, per_item: bool = False) -> dict:
    params: dict = {"jsCode": (CODE / file).read_text(encoding="utf-8")}
    if per_item:
        params["mode"] = "runOnceForEachItem"
    return {
        "parameters": params,
        "id": name.lower().replace(" ", "-").replace("&", "and"),
        "name": name,
        "type": "n8n-nodes-base.code",
        "typeVersion": 2,
        "position": list(pos),
    }


def if_node(name: str, expression: str, pos: tuple[int, int]) -> dict:
    return {
        "parameters": {
            "conditions": {
                "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose"},
                "conditions": [
                    {
                        "id": f"{name}-cond",
                        "leftValue": expression,
                        "rightValue": "",
                        "operator": {"type": "boolean", "operation": "true", "singleValue": True},
                    }
                ],
                "combinator": "and",
            },
            "options": {},
        },
        "id": name.lower().replace(" ", "-").replace("?", ""),
        "name": name,
        "type": "n8n-nodes-base.if",
        "typeVersion": 2,
        "position": list(pos),
    }


nodes = [
    {
        "parameters": {
            "httpMethod": "POST",
            "path": WEBHOOK_PATH,
            "responseMode": "responseNode",
            "options": {},
        },
        "id": "webhook",
        "name": "Analysis Request Webhook",
        "type": "n8n-nodes-base.webhook",
        "typeVersion": 2,
        "position": [0, 300],
        "webhookId": "5f1c2a9e-7d4b-4a51-9c11-3b8e0c2f7a10",
    },
    code_node("Verify Signature & Payload", "verify_request.js", (220, 300)),
    if_node("Request Valid?", "={{ $json.valid }}", (440, 300)),
    {
        "parameters": {
            "respondWith": "json",
            "responseBody": "={{ JSON.stringify({ accepted: true, execution_id: $execution.id }) }}",
            "options": {"responseCode": 202},
        },
        "id": "respond-accepted",
        "name": "Respond 202 Accepted",
        "type": "n8n-nodes-base.respondToWebhook",
        "typeVersion": 1.1,
        "position": [660, 200],
    },
    {
        "parameters": {
            "respondWith": "json",
            "responseBody": '={{ JSON.stringify({ accepted: false, error: "unauthorized_or_invalid" }) }}',
            "options": {"responseCode": 401},
        },
        "id": "respond-rejected",
        "name": "Respond 401 Rejected",
        "type": "n8n-nodes-base.respondToWebhook",
        "typeVersion": 1.1,
        "position": [660, 420],
    },
    code_node("Build Research Targets", "build_targets.js", (880, 200)),
    code_node("Crawl Official Website", "crawl_website.js", (1100, 200), per_item=True),
    if_node("Search API Enabled?", "={{ !!$env.TAVILY_API_KEY }}", (1320, 200)),
    {
        "parameters": {
            "method": "POST",
            "url": "https://api.tavily.com/search",
            "sendHeaders": True,
            "headerParameters": {
                "parameters": [
                    {"name": "Authorization", "value": "=Bearer {{ $env.TAVILY_API_KEY }}"}
                ]
            },
            "sendBody": True,
            "specifyBody": "json",
            "jsonBody": (
                '={{ JSON.stringify({ query: `"${$json.name}" ${$json.role === "company" ? "product" : "competitor"}'
                ' pricing features customers reviews`, max_results: 5, search_depth: "basic",'
                ' include_answer: false }) }}'
            ),
            "options": {"timeout": 20000, "batching": {"batch": {"batchSize": 1, "batchInterval": 1000}}},
        },
        "id": "tavily-search",
        "name": "Web Search (Tavily)",
        "type": "n8n-nodes-base.httpRequest",
        "typeVersion": 4.2,
        "position": [1540, 100],
        "retryOnFail": True,
        "maxTries": 2,
        "waitBetweenTries": 2000,
        "onError": "continueRegularOutput",
    },
    code_node("Attach Search Results", "attach_search_results.js", (1760, 100)),
    code_node("Collect Evidence", "collect_evidence.js", (1980, 220)),
    if_node("Evidence Collected?", "={{ $json.sufficient }}", (2200, 220)),
    code_node("Build LLM Request", "build_llm_request.js", (2420, 120)),
    {
        "parameters": {
            "method": "POST",
            "url": "={{ $env.GEMINI_API_BASE_URL }}/v1beta/models/{{ $env.GEMINI_MODEL }}:generateContent",
            "sendHeaders": True,
            "headerParameters": {
                "parameters": [{"name": "x-goog-api-key", "value": "={{ $env.GEMINI_API_KEY }}"}]
            },
            "sendBody": True,
            "specifyBody": "json",
            "jsonBody": "={{ JSON.stringify($json.gemini_body) }}",
            "options": {"timeout": 240000},
        },
        "id": "llm-gemini",
        "name": "LLM Analysis (Gemini)",
        "type": "n8n-nodes-base.httpRequest",
        "typeVersion": 4.2,
        "position": [2640, 120],
        "retryOnFail": True,
        "maxTries": 3,
        "waitBetweenTries": 5000,
        "onError": "continueErrorOutput",
    },
    code_node("Parse LLM Report", "parse_llm_output.js", (2860, 40)),
    code_node("Build LLM Failure", "build_llm_failure.js", (2860, 220)),
    code_node("Build Research Failure", "build_research_failure.js", (2420, 360)),
    code_node("Sign Callback", "sign_callback.js", (3080, 220)),
    {
        "parameters": {
            "method": "POST",
            "url": "={{ $json.url }}",
            "sendHeaders": True,
            "headerParameters": {
                "parameters": [
                    {"name": "X-PackIntel-Timestamp", "value": "={{ $json.timestamp }}"},
                    {"name": "X-PackIntel-Signature", "value": "={{ $json.signature }}"},
                ]
            },
            "sendBody": True,
            "contentType": "raw",
            "rawContentType": "application/json",
            "body": "={{ $json.body }}",
            "options": {"timeout": 30000},
        },
        "id": "send-callback",
        "name": "Send Result to Backend",
        "type": "n8n-nodes-base.httpRequest",
        "typeVersion": 4.2,
        "position": [3300, 220],
        "retryOnFail": True,
        "maxTries": 4,
        "waitBetweenTries": 3000,
    },
]


def link(*targets: str) -> list[dict]:
    return [{"node": t, "type": "main", "index": 0} for t in targets]


connections = {
    "Analysis Request Webhook": {"main": [link("Verify Signature & Payload")]},
    "Verify Signature & Payload": {"main": [link("Request Valid?")]},
    "Request Valid?": {"main": [link("Respond 202 Accepted"), link("Respond 401 Rejected")]},
    "Respond 202 Accepted": {"main": [link("Build Research Targets")]},
    "Build Research Targets": {"main": [link("Crawl Official Website")]},
    "Crawl Official Website": {"main": [link("Search API Enabled?")]},
    "Search API Enabled?": {"main": [link("Web Search (Tavily)"), link("Collect Evidence")]},
    "Web Search (Tavily)": {"main": [link("Attach Search Results")]},
    "Attach Search Results": {"main": [link("Collect Evidence")]},
    "Collect Evidence": {"main": [link("Evidence Collected?")]},
    "Evidence Collected?": {"main": [link("Build LLM Request"), link("Build Research Failure")]},
    "Build LLM Request": {"main": [link("LLM Analysis (Gemini)")]},
    "LLM Analysis (Gemini)": {"main": [link("Parse LLM Report"), link("Build LLM Failure")]},
    "Parse LLM Report": {"main": [link("Sign Callback")]},
    "Build LLM Failure": {"main": [link("Sign Callback")]},
    "Build Research Failure": {"main": [link("Sign Callback")]},
    "Sign Callback": {"main": [link("Send Result to Backend")]},
}

workflow = {
    "id": WORKFLOW_ID,
    "name": "PackIntel - Competitive Analysis (reusable)",
    "active": False,
    "nodes": nodes,
    "connections": connections,
    "settings": {
        "executionOrder": "v1",
        "executionTimeout": 900,
        "saveManualExecutions": True,
        "callerPolicy": "workflowsFromSameOwner",
        "errorWorkflow": ERROR_WORKFLOW_ID,
    },
    "pinData": {},
    "meta": {"templateCredsSetupCompleted": True},
    "tags": [],
}



def _send_node(name: str, pos: tuple[int, int]) -> dict:
    node = json.loads(json.dumps(next(n for n in nodes if n["name"] == "Send Result to Backend")))
    node.update(id=name.lower().replace(" ", "-"), name=name, position=list(pos))
    return node


error_workflow = {
    "id": ERROR_WORKFLOW_ID,
    "name": "PackIntel - Error Handler",
    "active": False,
    "nodes": [
        {
            "parameters": {},
            "id": "error-trigger",
            "name": "On Workflow Error",
            "type": "n8n-nodes-base.errorTrigger",
            "typeVersion": 1,
            "position": [0, 0],
        },
        code_node("Build Signed Error Notice", "build_error_notice.js", (220, 0)),
        _send_node("Notify Backend", (440, 0)),
    ],
    "connections": {
        "On Workflow Error": {"main": [link("Build Signed Error Notice")]},
        "Build Signed Error Notice": {"main": [link("Notify Backend")]},
    },
    "settings": {"executionOrder": "v1"},
    "pinData": {},
    "tags": [],
}

if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps([error_workflow, workflow], indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"wrote {OUT} (main: {len(nodes)} nodes, error handler: {len(error_workflow['nodes'])} nodes)")
