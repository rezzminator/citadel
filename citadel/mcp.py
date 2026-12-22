"""`citadel mcp`: the tool tell_owner over MCP on stdin and stdout, for a chat whose engine has no Citadel plugin.

One process runs beside each chat, so it stays light: every call runs `citadel tell --json`, the one door, which also
reads the chat's name from where this process runs.
"""

from __future__ import annotations

import asyncio
import json
import sys

DESCRIPTION = (
    "Speaks to the owner — when a message signed by Citadel, his voice command center, needs an answer: the result, a blocker, "
    "a question only he can settle. He listens and does not read: one or two plain spoken sentences, no paths, ids or lists. "
    'Example: {"text": "The export is split by month. Shall I ship it?"}. Returns one line: said, or kept and why it waits; a kept '
    "message is never sent again. An error means nothing was kept. Not for other chats → pfm chat call."
)


async def _tell(text: str) -> tuple[str, bool]:
    """(the answer in words, whether the message is kept)."""
    from citadel import told

    door = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "citadel.cli", "tell", "--json", "--", text,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    out, err = await door.communicate()
    try:
        found = json.loads(out)
    except ValueError:
        return f"Not kept: citadel tell failed: {err.decode(errors='replace').strip()[-300:]}", False
    return told.sentence(found), found["state"] != "refused"


def serve() -> None:
    from mcp.server.fastmcp import FastMCP
    from mcp.server.fastmcp.exceptions import ToolError

    server = FastMCP("citadel", log_level="WARNING")

    @server.tool(name="tell_owner", description=DESCRIPTION, structured_output=False)
    async def tell_owner(text: str) -> str:
        said, kept = await _tell(text)
        if not kept:
            raise ToolError(said)
        return said

    server.run("stdio")


if __name__ == "__main__":
    serve()
