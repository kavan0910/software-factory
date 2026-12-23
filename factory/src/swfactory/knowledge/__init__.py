"""What the factory knows about the whole system, beside the one application a ticket changes.

  source       reads a commit through git objects: nothing in a repo is ever executed or followed
  detect       which API routes a commit serves, which it calls, what it depends on
  system_map   the facts of every repo, refreshed when its main moves, and who calls whom inside one project
  decisions    the choices people made, with the temporary ones and what should replace them
  impact       does a change break a known caller, and does a caller's own contract check still pass
  line         how the above reach the ticket line, through extras.py (the only module the orchestrator imports)
  mcp          the same knowledge for a developer's own agent, with no ticket line at all

Two rules hold everywhere. A repo can be in several projects, so whatever leaves this package is for one project and
never names something outside it. And what could not be read is said to be unread, never reported as "nothing there".
"""
