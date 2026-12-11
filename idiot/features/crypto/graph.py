"""Builds the QuickChart image URL behind /crypto graph. No discord.py
or Redis here -- pure string building. QuickChart (https://quickchart.io)
is free and keyless: the whole chart config travels in the URL, and
Discord fetches the rendered image itself when it's set as an embed image.
"""
import json
from urllib.parse import quote

QUICKCHART_URL = "https://quickchart.io/chart"

UP_COLOR = "#3ba55d"
DOWN_COLOR = "#ed4245"


def build_chart_url(history: list[float], tick_seconds: int) -> str:
    """Line chart of `history` (oldest first). Prices are rounded to 5
    significant digits and the config kept minimal because Discord rejects
    embed image URLs over 2048 characters."""
    color = UP_COLOR if history[-1] >= history[0] else DOWN_COLOR
    last = len(history) - 1
    config = {
        "type": "line",
        "data": {
            # How many updates ago each point is: 44, 43, ... 0.
            "labels": [last - i for i in range(len(history))],
            "datasets": [{
                "data": [float(f"{price:.5g}") for price in history],
                "borderColor": color,
                "backgroundColor": color + "22",
                "borderWidth": 2,
                "pointRadius": 0,
                "fill": True,
                "tension": 0.2,
            }],
        },
        "options": {
            "plugins": {"legend": {"display": False}},
            "scales": {
                "x": {
                    "title": {"display": True, "text": f"Updates ago (1 = {tick_seconds // 60} min)", "color": "#ccc"},
                    "ticks": {"color": "#ccc", "maxTicksLimit": 10, "maxRotation": 0},
                    "grid": {"display": False},
                },
                # Not starting at zero (the default for a line) so small
                # moves are still visible; the axis labels give the scale.
                "y": {"ticks": {"color": "#ccc"}, "grid": {"color": "#444"}},
            },
        },
    }
    chart = quote(json.dumps(config, separators=(",", ":")), safe=",:")
    return f"{QUICKCHART_URL}?v=4&w=600&h=320&bkg=%232b2d31&c={chart}"
