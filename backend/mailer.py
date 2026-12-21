"""
mailer.py
Sends emails (used for the "Forgot password" link).

THE SAME TWO PATTERNS AS ai_engine.py
-------------------------------------
STRATEGY: two interchangeable ways of "sending" an email, both with a send() method
    ConsoleMailer -> does NOT use the internet. It prints the email in the
                     server window and saves it as a text file in backend/outbox/.
                     Perfect for a demo, no account or password needed. (DEFAULT)
    SmtpMailer    -> sends a REAL email through an SMTP server such as Gmail.

FACTORY: MailerFactory.create() picks one of them from the MAIL_MODE setting.

THREAD: sending a real email can take a few seconds, so send_in_background()
starts a separate thread. The page gets its answer immediately.

HOW TO SEND REAL EMAILS WITH GMAIL (optional)
    1. Google Account -> Security -> turn on 2-Step Verification.
    2. Google Account -> Security -> App passwords -> create one (16 letters).
    3. In the Anaconda Prompt (same window you start uvicorn in), BEFORE uvicorn:
         set MAIL_MODE=smtp
         set SMTP_USER=yourname@gmail.com
         set SMTP_PASSWORD=your16letterapppassword
       (in PowerShell use:  $env:MAIL_MODE="smtp"  and so on)
    The password is never written inside the code files.
"""

import datetime
import os
import re
import smtplib
import threading
from abc import ABC, abstractmethod
from email.message import EmailMessage
from pathlib import Path

import config

# Folder where ConsoleMailer saves the emails it "sends"
OUTBOX = Path(__file__).resolve().parent / "outbox"


# ===========================================================================
# STRATEGY: the common blueprint
# ===========================================================================
class Mailer(ABC):
    name = "base"

    @abstractmethod
    def send(self, to: str, subject: str, body: str):
        """Deliver one plain-text email."""


# ===========================================================================
# STRATEGY: mailer number 1 (demo mode, no internet)
# ===========================================================================
class ConsoleMailer(Mailer):
    name = "console"

    def send(self, to: str, subject: str, body: str):
        # Show the email in the terminal where uvicorn is running
        print("\n" + "=" * 70)
        print(f"  EMAIL (demo mode)   To: {to}")
        print(f"  Subject: {subject}")
        print("-" * 70)
        print(body)
        print("=" * 70 + "\n")

        # Also save it as a file, so it can be opened and shown later
        if config.ON_VERCEL:
            return          # the online version cannot save files, only the log has it
        OUTBOX.mkdir(exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        safe_name = re.sub(r"[^a-zA-Z0-9]+", "_", to)
        (OUTBOX / f"{stamp}_{safe_name}.txt").write_text(
            f"To: {to}\nSubject: {subject}\n\n{body}\n", encoding="utf-8")


# ===========================================================================
# STRATEGY: mailer number 2 (real email through SMTP, e.g. Gmail)
# ===========================================================================
class SmtpMailer(Mailer):
    name = "smtp"

    def __init__(self):
        # Settings come from environment variables (see the top of this file)
        self.host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
        self.port = int(os.environ.get("SMTP_PORT", "587"))
        self.user = os.environ.get("SMTP_USER", "")
        self.password = os.environ.get("SMTP_PASSWORD", "")
        self.sender = os.environ.get("MAIL_FROM", self.user)

    def send(self, to: str, subject: str, body: str):
        if not self.user or not self.password:
            raise RuntimeError("SMTP_USER and SMTP_PASSWORD are not set.")
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        with smtplib.SMTP(self.host, self.port, timeout=15) as server:
            server.starttls()                      # encrypt the connection
            server.login(self.user, self.password)
            server.send_message(message)


# ===========================================================================
# FACTORY: builds the right mailer from the MAIL_MODE setting
# ===========================================================================
class MailerFactory:
    _mailers = {"console": ConsoleMailer, "smtp": SmtpMailer}

    @classmethod
    def create(cls, mode: str = None) -> Mailer:
        mode = (mode or os.environ.get("MAIL_MODE", "console")).strip().lower()
        mailer_class = cls._mailers.get(mode)
        if mailer_class is None:
            print(f"[mailer] Unknown MAIL_MODE '{mode}', using 'console' instead.")
            mailer_class = ConsoleMailer
        return mailer_class()


_mailer = None


def get_mailer() -> Mailer:
    global _mailer
    if _mailer is None:
        _mailer = MailerFactory.create()
    return _mailer


# ===========================================================================
# THREAD: send without making the user wait
# ===========================================================================
def send_in_background(to: str, subject: str, body: str):
    """Send the email in its own thread. A failure is printed, never crashes the server."""
    def work():
        try:
            get_mailer().send(to, subject, body)
        except Exception as error:
            print(f"[mailer] Could not send the email to {to}: {error}")

    if config.ON_VERCEL:            # no background work there: send it now (see config.py)
        return work()
    thread = threading.Thread(target=work, name="mailer", daemon=True)
    thread.start()
    return thread
