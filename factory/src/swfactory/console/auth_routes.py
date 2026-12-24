"""Sign-in for the console: the gate every /api request passes, and the routes that make, use and end a session.

Open local mode: while no account exists and the console is served on loopback only, everything works as it always did
(one person, one laptop). The first visit offers "create the admin account". Served on a public URL, the console is
never open: until the admin exists, everything but sign-up answers 401, and creating the admin needs a one-time setup
token that is printed in the server's terminal (so a stranger who finds the URL first can't take it over).
"""

from __future__ import annotations

import secrets
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import auth, db, projects
from . import policy

COOKIE = "factory_session"


class SetupBody(BaseModel):
    email: str
    name: str = ""
    password: str
    setup_token: str | None = None


class LoginBody(BaseModel):
    email: str
    password: str


class SignupBody(BaseModel):
    code: str
    email: str
    name: str = ""
    password: str


class NewUserBody(BaseModel):
    email: str
    name: str = ""
    password: str
    role: str = "operator"


class PatchUserBody(BaseModel):
    role: str | None = None
    disabled: bool | None = None
    password: str | None = None
    name: str | None = None


class InviteBody(BaseModel):
    role: str = "operator"
    minutes: int = 15


def install(app: FastAPI, con, *, public_url: str | None, parts: dict[str, bool]) -> None:
    """`parts` says which subsystems have pages here, so that the menu leaves the others out."""
    auth.ensure(con)
    https = bool(public_url and public_url.startswith("https://"))
    login_limit, code_limit = auth.Limiter(8, 15 * 60), auth.Limiter(10, 15 * 60)
    # On a public URL the first admin needs this; it is printed once, to the operator's terminal, never sent anywhere.
    setup_token = secrets.token_urlsafe(12) if public_url and auth.user_count(con) == 0 else None
    if setup_token:
        print(
            f"\n  First-run setup token (needed to create the admin account at {public_url}): {setup_token}\n",
            flush=True,
        )
    app.state.setup_token = setup_token

    def access_of(user: dict | None, n_users: int) -> projects.Access:
        open_mode = user is None and n_users == 0 and not public_url  # no accounts yet, one person on one laptop
        return projects.access_for(con, user, open_mode=open_mode)

    def can_do_for(user: dict | None, access: projects.Access) -> dict:
        if user is not None:
            return {**auth.can_do(user["role"]), "write": access.can_write_anywhere}
        return {"write": access.everything, "admin": access.everything, "settings": access.everything}

    def me_body(user: dict | None) -> dict:
        n = auth.user_count(con)
        access = access_of(user, n)
        return {
            "auth_required": n > 0 or bool(public_url),
            "setup_needed": n == 0,
            "setup_token_needed": bool(setup_token) and n == 0,
            "user": user,
            "parts": parts,
            "can": can_do_for(user, access),
            "projects": [
                {"id": p["id"], "name": p["name"], "role": access.role(p["id"])}
                for p in con.execute("SELECT id, name FROM projects ORDER BY name COLLATE NOCASE")
                if access.allows(p["id"], "viewer")
            ],
        }

    def current(request: Request) -> dict | None:
        return auth.user_for_token(con, request.cookies.get(COOKIE))

    def signed_in(request: Request, user: dict) -> JSONResponse:
        token = auth.create_session(con, user["id"])
        con.execute("UPDATE users SET last_login = ? WHERE id = ?", (time.time(), user["id"]))  # setup and sign-up too
        res = JSONResponse(me_body(user))
        res.set_cookie(
            COOKIE, token, max_age=auth.SESSION_TTL_S, httponly=True, samesite="strict", secure=https, path="/"
        )
        return res

    def client(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    @app.middleware("http")
    async def auth_gate(request: Request, call_next):
        path = request.url.path
        if not path.startswith("/api/") or path in auth.PUBLIC_API:
            return await call_next(request)
        user = current(request)
        request.state.user = user
        n = auth.user_count(con)
        request.state.access = access_of(user, n)
        if user is None and n == 0 and not public_url:
            if path.startswith(("/api/users", "/api/invites")):  # nobody to manage yet
                return JSONResponse({"detail": "create the admin account first"}, 409)
            return await call_next(request)  # open local mode: no account exists yet
        denied = auth.authorize(user, request.method, path)
        if denied is None:
            denied = policy.check(app, con, request, user, request.state.access)
        if denied:
            return JSONResponse({"detail": denied[1]}, denied[0])
        return await call_next(request)

    # ------------------------------------------------------------------ everyone

    @app.get("/api/auth/me")
    def me(request: Request):
        return me_body(current(request))

    @app.post("/api/auth/setup")
    def setup(body: SetupBody, request: Request):
        if setup_token and not secrets.compare_digest(body.setup_token or "", setup_token):
            raise HTTPException(403, "the setup token is wrong: it was printed where the server started")
        try:
            user = auth.create_first_admin(con, body.email, body.name, body.password)
        except auth.AuthError as e:
            raise HTTPException(e.status, str(e)) from None
        db.event(con, None, "auth_admin_created", time.time(), email=user["email"])
        return signed_in(request, user)

    @app.post("/api/auth/login")
    def login(body: LoginBody, request: Request):
        keys = (f"ip:{client(request)}", f"email:{body.email.strip().lower()}")
        wait = max(login_limit.retry_after(k) for k in keys)
        if wait:
            raise HTTPException(429, f"too many failed attempts: try again in {int(wait // 60) + 1} minutes")
        try:
            user = auth.authenticate(con, body.email, body.password)
        except auth.AuthError as e:
            if e.status == 401:
                for k in keys:
                    login_limit.fail(k)
            raise HTTPException(e.status, str(e)) from None
        login_limit.reset(keys[1])
        return signed_in(request, user)

    @app.post("/api/auth/signup")
    def signup(body: SignupBody, request: Request):
        key = f"ip:{client(request)}"
        wait = code_limit.retry_after(key)
        if wait:
            raise HTTPException(429, f"too many attempts: try again in {int(wait // 60) + 1} minutes")
        try:
            user = auth.redeem_invite(con, body.code, body.email, body.name, body.password)
        except auth.AuthError as e:
            if "code" in str(e):
                code_limit.fail(key)
            raise HTTPException(e.status, str(e)) from None
        db.event(con, None, "auth_signup", time.time(), email=user["email"], role=user["role"])
        return signed_in(request, user)

    @app.post("/api/auth/logout")
    def logout(request: Request):
        auth.destroy_session(con, request.cookies.get(COOKIE))
        res = JSONResponse({"ok": True})
        res.delete_cookie(COOKIE, path="/")
        return res

    # ------------------------------------------------------------------ admin (the gate has already checked the role)

    def users_view() -> dict:
        users = [{**u, "projects": projects.memberships_of(con, u["id"])} for u in auth.list_users(con)]
        return {"users": users, "invites": auth.list_invites(con)}

    def run(work):
        try:
            return work()
        except auth.AuthError as e:
            raise HTTPException(e.status, str(e)) from None

    @app.get("/api/users")
    def users():
        return users_view()

    @app.post("/api/users")
    def users_add(body: NewUserBody):
        user = run(lambda: auth.create_user(con, body.email, body.name, body.password, body.role))
        db.event(con, None, "auth_user_created", time.time(), email=user["email"], role=user["role"])
        return {"user": user}

    @app.patch("/api/users/{uid}")
    def users_patch(uid: str, body: PatchUserBody, request: Request):
        me_ = request.state.user
        if me_ and me_["id"] == uid and (body.disabled or (body.role and body.role != me_["role"])):
            raise HTTPException(409, "you can't disable or demote yourself: ask another admin")
        user = run(
            lambda: auth.update_user(
                con, uid, role=body.role, disabled=body.disabled, password=body.password, name=body.name
            )
        )
        db.event(
            con,
            None,
            "auth_user_changed",
            time.time(),
            email=user["email"],
            role=user["role"],
            disabled=user["disabled"],
        )
        return {"user": user}

    @app.delete("/api/users/{uid}")
    def users_delete(uid: str, request: Request):
        if request.state.user and request.state.user["id"] == uid:
            raise HTTPException(409, "you can't remove your own account: ask another admin")
        run(lambda: auth.delete_user(con, uid))
        db.event(con, None, "auth_user_removed", time.time(), id=uid)
        return {"ok": True}

    @app.post("/api/invites")
    def invites_add(body: InviteBody, request: Request):
        inv = run(lambda: auth.create_invite(con, request.state.user["id"], body.role, body.minutes))
        db.event(con, None, "auth_invite_created", time.time(), role=inv["role"])
        return inv

    @app.delete("/api/invites/{iid}")
    def invites_revoke(iid: str):
        run(lambda: auth.revoke_invite(con, iid))
        return {"ok": True}
