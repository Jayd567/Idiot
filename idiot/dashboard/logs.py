"""The Logs page: the end of the bot's log or idiot-voice's."""

import asyncio
from dataclasses import asdict

from aiohttp import web

from idiot.dashboard import api
from idiot.dashboard.logtail import read_log

routes = web.RouteTableDef()


@routes.get("/api/logs")
async def get_logs(request: web.Request) -> web.Response:
    source = request.query.get("source")
    paths = {"bot": api.LOG_PATH_KEY, "voice": api.VOICE_LOG_PATH_KEY}
    if source not in paths:
        return web.json_response({"error": "source must be bot or voice"}, status=400)
    path = request.app[paths[source]]
    lines = await asyncio.to_thread(read_log, path, source)
    found = await asyncio.to_thread(path.is_file)
    return web.json_response({"lines": [asdict(line) for line in lines], "found": found})
