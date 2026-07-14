"""Allow `python -m intellign.mcp` as an alternative to the intellign-mcp
console script — useful on platforms where script bin dirs aren't on PATH."""
from intellign.mcp.server import main

main()
