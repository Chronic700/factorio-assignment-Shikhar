import os
import json
import subprocess
import pytest

BELTS_CMD = os.environ.get("BELTS_CMD", "python belts/main.py")

def run_solver(input_data):
    input_str = json.dumps(input_data)
    result = subprocess.run(
        BELTS_CMD,
        input=input_str,
        capture_output=True,
        text=True,
        shell=True,
        timeout=2
    )
    assert result.returncode == 0, f"Solver exited with an error: {result.stderr}"
    return json.loads(result.stdout)

def test_feasible():
    input_data = {
        "nodes": ["s1", "a", "sink"],
        "edges": [{"from": "s1", "to": "a", "hi": 100}, {"from": "a", "to": "sink", "hi": 100}],
        "sources": [{"name": "s1", "supply": 50}],
        "sink": {"name": "sink"}
    }
    
    output = run_solver(input_data)
    
    assert output["status"] == "ok"
    assert output["max_flow_per_min"] == pytest.approx(50.0)
    assert len(output["flows"]) == 2

def test_infeasible():
    input_data = {
        "nodes": ["s1", "a", "sink"],
        "edges": [
            {"from": "s1", "to": "a", "hi": 100},
            {"from": "a", "to": "sink", "hi": 20} # Bottleneck edge
        ],
        "sources": [{"name": "s1", "supply": 50}],
        "sink": {"name": "sink"}
    }
    
    output = run_solver(input_data)
    
    assert output["status"] == "infeasible"
    assert "cut_reachable" in output
    assert "s1" in output["cut_reachable"]
    assert "a" in output["cut_reachable"]
    assert "sink" not in output["cut_reachable"]
    assert output["deficit"]["demand_balance"] == pytest.approx(30.0)
