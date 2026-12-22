"""Account management for the file-backed Pyconlyse Web installation."""

import json
import os
import secrets
import tempfile
from datetime import date
from pathlib import Path

from flask import Blueprint, current_app, make_response, redirect, render_template, request, url_for
from flask_jwt_extended import get_jwt_identity, unset_jwt_cookies
from werkzeug.security import check_password_hash, generate_password_hash

from auth import (
    _MAX_AUTH_USERS_BYTES,
    account_file_lock,
    browser_session,
    configured_accounts,
    is_local_web_request,
)

web_accounts = Blueprint("web_accounts", __name__)


def _store_accounts(accounts):
    path = Path(os.environ["PYCONLYSE_AUTH_USERS_FILE"])
    contents = json.dumps(accounts, ensure_ascii=False, indent=2) + "\n"
    if len(contents.encode("utf-8")) > _MAX_AUTH_USERS_BYTES:
        raise ValueError("Account file is full.")
    handle = tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".web-accounts-", mode="w", encoding="utf-8",
        newline="\n", delete=False,
    )
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(contents)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _page(template, status=200, **context):
    response = make_response(render_template(template, **context), status)
    response.cache_control.no_store = True
    response.headers["Content-Security-Policy"] = "frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
    return response


def _csrf_valid(claims):
    supplied = request.form.get("csrf_token", "").encode("utf-8")
    return secrets.compare_digest(supplied, claims["jti"].encode("utf-8"))


@web_accounts.route("/admin", methods=["GET", "POST"])
def manage():
    if not is_local_web_request():
        return _page("account_message.html", 403, message="Open account administration on the Web server at 127.0.0.1.")

    with account_file_lock:
        claims = browser_session()
        if not claims:
            return redirect(url_for("login_page", next=request.path))
        if claims.get("password_change_required"):
            return redirect(url_for(".change_password"))
        username = get_jwt_identity()
        accounts = configured_accounts(required=True)
        if not accounts[username]["web_admin"]:
            return _page(
                "account_message.html", 403,
                message="Sign in with a Web administrator account.",
                csrf_token=claims["jti"],
            )

        context = {"csrf_token": claims["jti"], "username": username}
        status = 200
        if request.method == "POST":
            if not _csrf_valid(claims):
                return _page("account_message.html", 403, message="Reopen the account page and try again.")
            try:
                target = request.form.get("username", "").strip()
                temporary_password = _set_temporary_password(
                    accounts, target, request.form.get("action"), request.form.get("password", ""),
                )
                _store_accounts(accounts)
                context.update(target=target, temporary_password=temporary_password)
            except ValueError as exc:
                status = 400
                context["error"] = str(exc)
            except OSError:
                status = 503
                context["error"] = "Could not save the account file."
        return _page("account_admin.html", status, accounts=sorted(accounts.items()), **context)


def _set_temporary_password(accounts, username, action, password=""):
    account = accounts.get(username)
    if action == "create":
        if password:
            raise ValueError("Create the account before setting a custom temporary password.")
        if not (1 <= len(username) <= 64 and all(char.isalnum() or char in "._-" for char in username)):
            raise ValueError("Use 1–64 letters, digits, dots, hyphens or underscores for the username.")
        if any(name.casefold() == username.casefold() for name in accounts):
            raise ValueError("This username already exists.")
        account = {"roles": [], "web_admin": False}
    elif action == "reset":
        if account is None or account["web_admin"]:
            raise ValueError("Select a regular account to reset.")
        if password and not 12 <= len(password) <= 128:
            raise ValueError("Use 12–128 characters for the temporary password.")
    else:
        raise ValueError("Unknown account action.")

    temporary_password = password or secrets.token_urlsafe(24)
    accounts[username] = {
        **account,
        "password_hash": generate_password_hash(temporary_password),
        "must_change_password": True,
    }
    return None if password else temporary_password


@web_accounts.get("/admin/activity")
def activity():
    if not is_local_web_request():
        return _page("account_message.html", 403, message="Open the activity journal on the Web server at 127.0.0.1.")
    claims = browser_session()
    if not claims:
        return redirect(url_for("login_page", next=request.full_path.rstrip("?")))
    if claims.get("password_change_required"):
        return redirect(url_for(".change_password"))
    if not configured_accounts(required=True).get(get_jwt_identity(), {}).get("web_admin"):
        return _page("account_message.html", 403, message="Sign in with a Web administrator account.", csrf_token=claims["jti"])
    journal = current_app.extensions.get("pyconlyse_audit_journal")
    if journal is None:
        return _page("account_message.html", 503, message="The activity journal is not configured.")
    user = request.args.get("user", "").strip()
    day = request.args.get("day", "")
    before = request.args.get("before", type=int)
    if before is not None and not 0 < before <= 2**63 - 1:
        return _page("account_message.html", 400, message="The activity cursor is invalid.")
    if day:
        try:
            day = date.fromisoformat(day).isoformat()
        except ValueError:
            return _page("account_message.html", 400, message="Enter a date in YYYY-MM-DD format.")
    rows = journal.recent(subject=user, day=day, before=before)
    return _page(
        "account_activity.html", rows=rows[:50], user=user, day=day,
        older=rows[49]["sequence"] if len(rows) > 50 else None, before=before,
    )


@web_accounts.route("/account/password", methods=["GET", "POST"])
def change_password():
    with account_file_lock:
        claims = browser_session()
        if not claims:
            return redirect(url_for("login_page", next=request.path))
        username = get_jwt_identity()
        context = {
            "username": username,
            "csrf_token": claims["jti"],
            "temporary": claims.get("password_change_required", False),
        }
        if request.method != "POST":
            return _page("account_password.html", **context)
        if not _csrf_valid(claims):
            return _page("account_message.html", 403, message="Reopen the password page and try again.")

        accounts = configured_accounts(required=True)
        account = accounts[username]
        password = request.form.get("password", "")
        current = request.form.get("current_password", "")
        if (
            not 12 <= len(password) <= 128
            or password != request.form.get("confirm_password")
        ):
            return _page("account_password.html", 400, error="Use 12–128 characters and enter the same new password twice.", **context)
        if not (current and len(current) <= 128 and check_password_hash(account["password_hash"], current)):
            return _page("account_password.html", 400, error="The current password is incorrect.", **context)
        if secrets.compare_digest(current.encode("utf-8"), password.encode("utf-8")):
            return _page("account_password.html", 400, error="Choose a different password.", **context)

        account.update(password_hash=generate_password_hash(password), must_change_password=False)
        try:
            _store_accounts(accounts)
        except (OSError, ValueError):
            return _page("account_password.html", 503, error="Could not save the new password.", **context)
        destination = url_for(".manage") if account["web_admin"] else "/"
        response = redirect(url_for("login_page", next=destination, password_changed="1"), code=303)
        response.cache_control.no_store = True
        unset_jwt_cookies(response)
        return response


@web_accounts.post("/account/sign-out")
def sign_out():
    claims = browser_session()
    if not claims or not _csrf_valid(claims):
        return _page("account_message.html", 403, message="Reopen the account page and try again.")
    response = redirect(url_for("login_page"), code=303)
    response.cache_control.no_store = True
    unset_jwt_cookies(response)
    return response
