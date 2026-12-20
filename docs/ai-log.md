# AI log

Notes on how I used an AI coding assistant (Claude Code) on this project: what I asked, what it got wrong, and how we checked its work.

## Step 1: two tool servers (December 2026)

**What I asked:** Read the PRD, plan Step 1, then build notes-server and sql-server with tests, one piece at a time, explaining each new idea.

**What it got wrong, or what we caught:**
- The PRD (also written with AI help) said SQLite's read only mode means "even a bad query cannot change anything." We tested that claim before building on it. It was false: `ATTACH` could still create and write a different file. We fixed the PRD and added a SQLite authorizer that allows only reading.
- It wrote a one-line tuple unpacking loop (`for (table_name,) in rows`) after I'd asked for plain, step by step code. It caught this itself before committing and rewrote it.
- It wrote an `except sqlite3.ProgrammingError` branch that could never run, because `ProgrammingError` is a subclass of `DatabaseError`, which the branch above already caught. Removed.
- In a first draft of design.md it called the Python MCP SDK "the most complete one," which nothing backed up. Replaced with the fact from the MCP docs: Python is Tier 1, Java is Tier 2.
- It used "rollback" as a search test word, but the note says "Roll back," so the search correctly found nothing. The test word was wrong, not the code.

**How we checked:**
- Read the installed `mcp` 2.3.0 package source to confirm class names (`MCPServer`, `ToolError`) and the default HTTP path, instead of trusting tutorials.
- 33 pytest tests, all passing.
- For the ATTACH test, turned the authorizer off for one run and confirmed the attack then succeeded. That proves the test can actually fail.
- Started each server and called it over real HTTP with the SDK's client. Both used MCP version 2026-07-28.
- Done check: MCP Inspector 2.18.0 connected to both servers and called all four tools (`search`, `read`, `list_tables`, `query`). Passed.

**Bug hunt before Step 2:** I asked for a review of everything so far. It found three problems in its own code, and wrote a failing test for each before fixing it:
- sql-server crashed with a generic error on any query that returns raw bytes (for example `randomblob(4)`), because bytes can't be put into JSON. Bytes now come back as hex text.
- `VACUUM INTO` was blocked (good), but SQLite worded the refusal differently, so the agent saw a confusing message. It now says "only SELECT queries are allowed".
- notes `search` gave an empty snippet when the match was only in a note's name. It now shows the note's title.

**Open question for Step 2:** Inspector connected with the older MCP version, 2025-11-25 (it labels this "legacy"), not 2026-07-28. Our servers accept both, so the check passed. But the gateway has to handle whichever version agents use, so we need to know which one Inspector and Claude Code use by default.
