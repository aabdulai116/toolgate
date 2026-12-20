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

**Open question for Step 2** (answered in Step 2 below): Inspector connected with the older MCP version, 2025-11-25 (it labels this "legacy"), not 2026-07-28. Our servers accept both, so the check passed. But the gateway has to handle whichever version agents use, so we need to know which one Inspector and Claude Code use by default.

## Step 2: gateway core (December 2026)

**What I asked:** Build the gateway: read the tool servers from a config file, list every server's tools with the server name in front, and forward each call to the right server. Handle slow and down servers, and answer the MCP version question.

**What it got wrong, or what we caught:**
- It wrote one-line tuple unpacking again (splitting a tool name with `partition`) after I'd asked for step by step code. Rewritten.
- Its first version asked every tool server for its tools again on every `tools/list`, and on every call to a tool name it didn't know. The bug hunt caught this: 20 calls to made-up names caused 20 rounds of requests to every server. Now it refreshes at most every 5 seconds.
- A tool server that sends an empty string as its "next page" marker would have made the gateway ask for the same page 20 times before giving up. It now treats an empty marker as the last page.
- A bad `toolgate.yaml` made the gateway crash with a long Python traceback. It now exits with one line, for example `config error: config file not found: /nonexistent.yaml`.

**How we checked:**
- 86 pytest tests, all passing (49 of them new in Step 2: 25 gateway tests and 24 config tests). The tests use fake servers that can be slow, down or broken, plus the real notes and sql servers run in memory.
- Two tests were broken on purpose to prove they can fail: making the tool listing ask servers one at a time failed exactly the concurrency test, and removing the list time limit failed exactly the slow server test.
- Each of the three bug hunt problems got a test that failed first, then passed after the fix.
- Called all four tools through the running gateway over real HTTP with the SDK client. Also checked that a `DROP TABLE` is still refused and a made-up tool gets "unknown tool".
- Done check: MCP Inspector 2.18.0, connected to the gateway at `http://127.0.0.1:8000/mcp`, saw `notes_read`, `notes_search`, `sql_list_tables` and `sql_query`, and called each one. Passed.

**Answer to the Step 1 question:** The gateway now logs the MCP version of every request. Inspector 2.18.0 used 2025-11-25; the SDK client used 2026-07-28. The gateway handled both. We didn't check Claude Code, because its login didn't work in this setup.
