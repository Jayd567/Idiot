"""The three Discord API calls the login needs."""

import aiohttp

from idiot.dashboard.config import API_BASE, REDIRECT_URI, TOKEN_URL

TIMEOUT = aiohttp.ClientTimeout(total=10)


class OAuthError(Exception):
    pass


class DiscordOAuth:
    def __init__(self, client_id: int, client_secret: str):
        self.client_id = client_id
        self.client_secret = client_secret

    async def exchange_code(self, code: str) -> str:
        form = {
            "client_id": str(self.client_id),
            "client_secret": self.client_secret,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
        }
        data = await self._request("POST", TOKEN_URL, data=form)
        return data["access_token"]

    async def fetch_user(self, token: str) -> dict:
        return await self._request("GET", f"{API_BASE}/users/@me", token=token)

    async def fetch_guild_ids(self, token: str) -> list[int]:
        guilds = await self._request("GET", f"{API_BASE}/users/@me/guilds", token=token)
        return [int(guild["id"]) for guild in guilds]

    async def _request(self, method: str, url: str, token: str | None = None, data: dict | None = None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
                async with http.request(method, url, headers=headers, data=data) as resp:
                    if resp.status >= 300:
                        raise OAuthError(f"{method} {url} returned {resp.status}")
                    return await resp.json()
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise OAuthError(f"{method} {url} failed: {exc}") from exc
