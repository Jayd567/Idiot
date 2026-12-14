# Dashboard: Servers page and "Add to server"

An addition to `2026-12-13-dashboard-design.md`, asked for after stage 5.

## Why

Jay wants to add Idiot to his other servers with a click, like other bots' sites, and to see every server Idiot is in, each one's settings at a glance, and totals across all of them.

## What it does

- **Add to a server.** A list of the servers Jay can manage (Administrator or Manage Server, or owner) that Idiot isn't in yet. Each has an "Add" button that opens Discord's own invite page with that server already picked. Discord always shows its confirmation screen; the dashboard can't skip it. When Idiot joins, the server moves into the list below on the next refresh, with no new login.
- **Servers list.** Every server Idiot is in, including ones Jay isn't a member of (marked so). Each shows its icon, name, member count, what's turned off, whether moderation is on, the call he's in if any, and flags today. "Open" makes it the picked server and goes to its Features page.
- **Overall.** A strip at the top: servers, total members, flags today across all servers, calls in progress.
- The server picker in the top bar lists every server Idiot is in, and a "Add to server" button sits beside it.

## Decisions

- **Every server Idiot is in can be managed from the dashboard**, not just ones Jay is also in. The settings are Idiot's, and the dashboard is Jay's alone. (Before, only shared servers were allowed.)
- **Jay's server list is kept from login** (id, name, icon, can manage) in memory and in Redis for 7 days (the session length), so it survives a restart. It updates on the next login; servers Jay joins later show up in "Add" after logging in again.
- **The invite asks for only what Idiot uses:** view channels, send messages (and in threads), embed links, attach files, read message history, add reactions, manage messages, manage roles, manage channels, timeout members, ban members, connect, speak, use voice activity. Scopes `bot applications.commands`.
- Login scope stays `identify guilds`.

## Approaches considered

- **Kept list from login (chosen):** no new permissions, nothing sensitive stored.
- **Keep Discord's login token to refresh the list on demand:** always current, but stores a token that can read Jay's account. Not worth it for a list that rarely changes.
- **Redirect back to the dashboard after adding:** needs another registered redirect and a second login-style flow; the next 5-second refresh already shows the new server.
