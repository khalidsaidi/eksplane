"""Start the Eksplane MCP server bundled with this plugin (local, read-only)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))

from eksplane_mcp.server import main  # noqa: E402

if __name__ == "__main__":
    main()
