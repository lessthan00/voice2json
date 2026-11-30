from voice2json.queue_order import sort_entries


def test_sort_shortest_first_and_unknown_last():
    items = [
        {"name": "long", "duration": 600},
        {"name": "unknown", "duration": 0},
        {"name": "short", "duration": 5},
        {"name": "mid", "duration": 60},
    ]
    sort_entries(items)
    assert [item["name"] for item in items] == ["short", "mid", "long", "unknown"]
