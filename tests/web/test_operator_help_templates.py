"""Render only the sign-in templates. No application, accounts or devices required."""
from html.parser import HTMLParser
from pathlib import Path

import pytest
from flask import Blueprint, Flask, render_template


class FormHints(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hints = []

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag in {"input", "button"} and fields.get("type") != "hidden":
            self.hints.append(fields.get("title", ""))


@pytest.mark.parametrize(
    "template, temporary, summary, instruction",
    [
        ("login.html", False, "Need help signing in?", "Too many login attempts?"),
        ("account_password.html", True, "Need help changing your password?", "Enter your temporary password"),
        ("account_password.html", False, "Need help changing your password?", "Enter your current password"),
    ],
)
def test_help_is_available_before_access_without_new_credential_forms(template, temporary, summary, instruction):
    templates = Path(__file__).resolve().parents[2] / "web" / "backend" / "templates"
    app = Flask(__name__, template_folder=str(templates))
    app.add_url_rule("/login", endpoint="login_page")
    accounts = Blueprint("web_accounts", __name__)
    accounts.add_url_rule("/account/sign-out", endpoint="sign_out", methods=["POST"])
    accounts.add_url_rule("/account/password", endpoint="change_password")
    app.register_blueprint(accounts)
    with app.test_request_context("/login" if template == "login.html" else "/account/password"):
        html = render_template(template, temporary=temporary, show_admin=False)
    help_text = html.split('<details class="account-help">')[1].split("</details>")[0]
    assert summary in help_text
    assert instruction in help_text
    assert all(tag not in help_text for tag in ("<form", "<input", "<script", "<a "))
    form = FormHints()
    form.feed(html)
    assert form.hints and all(form.hints)
    if template == "account_password.html":
        assert ("temporary" if temporary else "current") in form.hints[0]
