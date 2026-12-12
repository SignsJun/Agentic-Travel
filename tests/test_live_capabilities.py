import json
from pathlib import Path

from travel_agent.tools import QUERY_TOOLS


def test_real_world_mapping_covers_exact_worldenv_query_surface():
    root = Path(__file__).resolve().parents[1]
    matrix = json.loads((root / "config/live-capabilities.json").read_text())
    covered = {name for row in matrix for name in row["worldenv_tools"]}
    assert covered == set(QUERY_TOOLS)
    assert len(covered) == 17
    config = json.loads((root / "config/live-mcp.json").read_text())
    assert config["servers"]["hotel"]["allow_tools"] == ["get_data_hotels", "get_data_hotel", "post_hotels_rates"]
    assert all(not any(term in name for term in ("prebook", "book", "cancel", "payment"))
               for spec in config["servers"].values() for name in spec["allow_tools"])
