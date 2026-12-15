#!/usr/bin/env python3
"""Shared failure-notification helper.

Used by both the portal (app.py, imported) and the cron-driven backup.sh
(invoked as a CLI). Sends email and/or webhook alerts. Never raises.
"""

import json
import smtplib
import sys
import urllib.request
from datetime import datetime
from email.mime.text import MIMEText


def send_notification(notif: dict, subject: str, body: str) -> None:
    """Send a failure notification via email and/or webhook. Never raises.

    `notif` is the "notifications" sub-dict of the portal config:
        {"email": {...}, "webhook": {...}}
    """
    notif = notif or {}
    email = notif.get("email", {})
    if email.get("enabled") and email.get("smtp_host") and email.get("to_addr"):
        try:
            msg = MIMEText(body)
            msg["Subject"] = subject
            msg["From"] = email.get("from_addr") or email.get("smtp_user", "backup@localhost")
            msg["To"] = email["to_addr"]
            if email.get("use_tls", True):
                server = smtplib.SMTP(email["smtp_host"], email.get("smtp_port", 587), timeout=15)
                server.starttls()
            else:
                server = smtplib.SMTP(email["smtp_host"], email.get("smtp_port", 25), timeout=15)
            if email.get("smtp_user"):
                server.login(email["smtp_user"], email.get("smtp_pass", ""))
            server.send_message(msg)
            server.quit()
        except Exception:
            pass

    webhook = notif.get("webhook", {})
    if webhook.get("enabled") and webhook.get("url"):
        try:
            data = json.dumps({
                "subject": subject, "body": body,
                "timestamp": datetime.now().isoformat(),
                "text": f"*{subject}*\n{body}",      # what Slack incoming webhooks display
                "content": f"**{subject}**\n{body}",  # what Discord webhooks display
            }).encode()
            req = urllib.request.Request(
                webhook["url"], data=data,
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=10)
        except Exception:
            pass


def send_from_config_file(cfg_path: str, subject: str, body: str) -> None:
    """Load portal config from `cfg_path` and send a notification."""
    try:
        cfg = json.load(open(cfg_path))
    except Exception:
        cfg = {}
    send_notification(cfg.get("notifications", {}), subject, body)


if __name__ == "__main__":
    # Usage: notify.py <config.json> <subject> <body>
    if len(sys.argv) >= 4:
        send_from_config_file(sys.argv[1], sys.argv[2], sys.argv[3])
