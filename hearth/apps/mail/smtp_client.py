"""Sending email through Gmail, with the same app password used for reading. No GUI here.

Gmail keeps a copy of everything sent this way in Sent Mail by itself."""
from __future__ import annotations

import smtplib
import socket
import ssl
from email.message import EmailMessage
from typing import List, Optional

from .imap_client import MailError

HOST = "smtp.gmail.com"
SSL_PORT = 465          # the usual way in
STARTTLS_PORT = 587     # tried when a network blocks 465
TIMEOUT_S = 90          # big attachments take a while on a slow connection


def _open(host: str, port: int) -> smtplib.SMTP:
    context = ssl.create_default_context()
    if port == SSL_PORT:
        return smtplib.SMTP_SSL(host, port, timeout=TIMEOUT_S, context=context)
    server = smtplib.SMTP(host, port, timeout=TIMEOUT_S)
    server.starttls(context=context)
    return server


def _connect(host: str, ports: List[int]) -> smtplib.SMTP:
    last: Optional[Exception] = None
    for port in ports:
        try:
            return _open(host, port)
        except (OSError, smtplib.SMTPException) as e:
            last = e
    raise MailError("Couldn't reach Gmail to send the email. Check the internet connection "
                    f"and try again. ({last})")


def send_message(address: str, app_password: str, message: EmailMessage,
                 bcc: Optional[List[str]] = None, host: str = HOST,
                 ports: Optional[List[int]] = None) -> None:
    """Send one email (to everyone in To and Cc, plus `bcc`). Raises MailError in the user's
    words if it couldn't be sent - then nothing was sent."""
    server = _connect(host, ports or [SSL_PORT, STARTTLS_PORT])
    try:
        server.login(address.strip(), app_password.replace(" ", ""))
        server.send_message(message, to_addrs=_recipients(message, bcc or []))
    except smtplib.SMTPAuthenticationError as e:
        raise MailError("Gmail wouldn't let Hearth send: the app password wasn't accepted. "
                        "Use Account… to enter it again.") from e
    except smtplib.SMTPRecipientsRefused as e:
        refused = ", ".join(e.recipients)
        raise MailError(f"Gmail wouldn't send to {refused}. Check the address.") from e
    except smtplib.SMTPDataError as e:
        raise MailError(f"Gmail refused the email: {_text(e.smtp_error)}") from e
    except (smtplib.SMTPException, socket.timeout, OSError) as e:
        raise MailError(f"The email couldn't be sent ({e}). It's kept in Drafts - try again "
                        "in a moment.") from e
    finally:
        try:
            server.quit()
        except Exception:
            pass


def _recipients(message: EmailMessage, bcc: List[str]) -> List[str]:
    from email.utils import getaddresses
    values = [str(v) for header in ("To", "Cc") for v in message.get_all(header, [])]
    found = [addr for _name, addr in getaddresses(values) if addr] + list(bcc)
    return list(dict.fromkeys(found))


def _text(value) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
