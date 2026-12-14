# Spend caps

An addition to `2026-12-13-dashboard-design.md`, asked for after the Servers page.

## Why

Jay keeps about $10 on the Anthropic account and it lasts a few months. Nothing stops Idiot spending it: the hourly budget is per person and the daily spend alert only notifies. He wants hard caps.

## What it does

- **Daily cap per server.** One amount, set once, applied to each server separately. When a server's Claude spend today reaches it, Idiot stops using Claude there until local midnight. Other servers carry on.
- **Weekly cap, all servers.** One bigger amount covering everything he spends that week, every server and DMs. When reached, he stops everywhere until Monday, local midnight.
- **Defaults:** $1 a day per server, $4 a week. Daily goes up to $10; weekly up to $70 and can't be set below the daily cap. 0 turns either off.
- **When a cap is hit:** the first @mention in that server (or DM) gets one reply: "i'm out of juice for today. back tomorrow" or "...for the week. back monday". Later mentions are ignored. Reactions and voice replies just stop. Jay gets a "Spend cap reached" notification, DM on by default.
- **Everyone counts**, Jay and the hourly-budget exempt list included.
- **Spending page:** this week's total against the weekly cap, each server's spend today against the daily cap, and both caps in the Limits form.

## Decisions

- Every Claude call goes through `idiot/claude.create_message`, which now takes the server id and refuses the call (raises `spend.CapReached`) once a cap is reached. Callers check first so they can reply or stay quiet without logging an error.
- Spend per server per day is a new Redis hash, `spend:server-day:{YYYY-MM-DD}` (server id → dollars), kept 35 days like the rest. DMs count toward the week only.
- The check must not wait on Redis (calls run on worker threads), so the totals are read from Redis into memory every flush (10 s) and the unflushed spend is added on top. A cap can be passed by a cent or two: a call that starts under it finishes.
- If Redis is down when the bot starts, only spend since the start is counted until it's back.
- Notifications are sent once per server per day and once per week, remembered in memory; a restart can send one again.

## Approaches considered

- **Check in `create_message`, totals cached in memory (chosen):** one place that can't be missed by a new feature; no Redis wait on worker threads.
- **Check Redis before each call:** always exact, but every reply and reaction roll would wait on Redis, and calls would fail when Redis is down.
- **Per-server spend tracked through a context variable:** fewer signature changes, but hides which server a call is charged to. Passing the id is plainer.
