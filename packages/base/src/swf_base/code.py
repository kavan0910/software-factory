"""How the parts that read source code (attacks, system map) recognise a route's method, a server and a file to skip."""

import re

METHODS = "get|post|put|patch|delete"
JS_SERVER = re.compile(r"""(?:from|require\()\s*['"](?:express|fastify|hono|koa-router|@koa/router)['"]""")
SKIP = re.compile(r"(^|/)(tests?|node_modules|dist|build|vendor|__tests__|\.venv)(/|$)|(^|/)test_|\.(test|spec)\.")
