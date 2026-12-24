"""What a team knows about its system, for people, for their agents, and for a factory. It needs no factory.

  documents    uploads and wiki pages, cut, embedded and searched
  confluence   one wiki space per project, kept up to date
  detect       which API routes a commit serves, which it calls, what it depends on (js_code, python_code, paths)
  system_map   the facts of every repo, read again when its main moves, and who calls whom inside one project
  decisions    the choices people made, with the temporary ones and what should replace them
  impact       does a change break a known caller
  brief        what one agent is told of the map
  part         all of it, as the factory asks for it (swf_records.parts.Knowledge)
  mcp, cli     all of it, for a developer's own agent and for a person, with no factory at all
  tables       its own database

Two rules hold everywhere. A repo can be in several projects, so whatever leaves this package is for one project and
never names something outside it. And what could not be read is said to be unread, never reported as "nothing there".
"""

from .part import Knowledge
from .settings import Settings

__all__ = ["Knowledge", "Settings"]
