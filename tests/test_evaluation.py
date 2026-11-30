import json
from pathlib import Path

import pytest

from app.evaluate import evaluate

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "evaluations/cases.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_regression(case):
    assert evaluate([case])["passed"] == 1


@pytest.mark.parametrize("filename", ["WF-01-intake.json", "WF-02-investigate.json"])
def test_workflow_graph(filename):
    workflow = json.loads((ROOT / "n8n/workflows" / filename).read_text())
    nodes = {n["name"]: n for n in workflow["nodes"]}
    assert len(nodes) == len(workflow["nodes"])
    assert workflow["active"] is False
    for name, edges in workflow["connections"].items():
        assert name in nodes
        for branch in edges["main"]:
            for edge in branch:
                assert edge["node"] in nodes
    for node in nodes.values():
        assert "credentials" not in node
        if node["type"] == "n8n-nodes-base.webhook":
            assert node["parameters"]["authentication"] == "headerAuth"


@pytest.mark.parametrize("filename", ["WF-01-intake.json", "WF-02-investigate.json"])
def test_workflow_security_contract(filename):
    workflow = json.loads((ROOT / "n8n/workflows" / filename).read_text())
    settings = workflow["settings"]
    assert settings["saveDataSuccessExecution"] == settings["saveDataErrorExecution"] == "none"
    assert settings["saveManualExecutions"] is settings["saveExecutionProgress"] is False
    request = next(n for n in workflow["nodes"] if n["type"] == "n8n-nodes-base.httpRequest")
    options = request["parameters"]["options"]
    assert options["redirect"]["redirect"]["followRedirects"] is False
    assert options["sendCredentialsOnCrossOriginRedirect"] is False
    assert "stripe-reliability-" in request["parameters"]["url"]


def test_manual_response_paths():
    workflow = json.loads((ROOT / "n8n/workflows/WF-02-investigate.json").read_text())
    nodes = {n["name"]: n for n in workflow["nodes"]}
    assert nodes["Investigation request"]["parameters"]["responseMode"] == "responseNode"
    assert nodes["Read-only investigation"]["parameters"]["options"]["response"]["response"] == {
        "fullResponse": True,
        "neverError": True,
        "responseFormat": "json",
    }
    assert nodes["Read-only investigation"]["onError"] == "continueErrorOutput"
    routes = workflow["connections"]
    assert routes["Valid event ID?"]["main"][1][0]["node"] == "Return response"
    assert routes["Read-only investigation"]["main"][1][0]["node"] == "Upstream unavailable"
    response = nodes["Return response"]["parameters"]["options"]
    assert response["responseCode"] == "={{ $json.status }}"
