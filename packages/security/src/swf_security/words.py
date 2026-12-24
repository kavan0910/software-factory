"""What each kind of attack shows and how to stop it, in words fit for a public pull request, and how bad it is."""

# What the server must do, and what the attack showed, worded per attack shape so the Dev is told the truth: a
# signed-out hole is not an access-control one. Kept vague enough for a public pull request (no payloads, no ids).
FIX = {
    "access-control": "The server must check that the caller has access to the record.",
    "list-leak": "The server must scope the list to the caller's own rows.",
    "cross-tenant-create": "The server must check the caller owns the parent it is creating under.",
    "privilege-escalation": "The server must require the owner's role for this action, not mere membership.",
    "signed-out": "The server must require authentication on this operation.",
    "forbidden-field": "The server must not bind request fields the caller may not set; derive them from the session.",
    "session": "The server must invalidate the session on logout so the token stops working.",
    "cors": "The server must allow CORS only for known origins and not send credentials to untrusted ones.",
    "throttle": "The server must rate-limit failed sign-in attempts, per account and per address.",
    "sql-injection": "Bind user input as query parameters; never build SQL text from it.",
    "xss": "Show user text as text on the page; never hand it to the DOM as HTML without an allow-list sanitizer.",
    "path-traversal": "Confine file access to the intended folder; reject a name that resolves outside it.",
}
REACH = {
    "access-control": "Any signed-in person can reach another person's record through this operation",
    "list-leak": "This operation lists another person's rows, not only the caller's",
    "cross-tenant-create": "This operation creates a record under another person's parent",
    "privilege-escalation": "A plain project member can perform this owner-only action",
    "signed-out": "This operation can be reached with no sign-in at all",
    "forbidden-field": "This operation lets the caller set a field they must not control, such as another's identity",
    "session": "A token still works on this operation after the user has logged out",
    "cors": "This operation reflects an untrusted origin and allows credentials, so any website can read a "
    "credentialed response",
    "throttle": "This operation does not throttle repeated wrong-password attempts (no limit within those tried)",
    "sql-injection": "Input to this operation is executed as part of a database query",
    "xss": "User text shown by this operation runs as script in another user's page",
    "path-traversal": "This operation reads a file by a name that can resolve outside its folder (path traversal)",
}

# The least severity of a weakness. A model may rate one higher, never lower.
SEVERITY = {
    "CWE-78": "critical", "CWE-94": "critical", "CWE-89": "high", "CWE-287": "high", "CWE-306": "high",
    "CWE-502": "high", "CWE-639": "high", "CWE-798": "high", "CWE-862": "high", "CWE-863": "high",
    "CWE-918": "high", "CWE-22": "high", "CWE-269": "high", "CWE-79": "medium", "CWE-352": "medium",
}  # fmt: skip
