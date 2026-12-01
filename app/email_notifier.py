import smtplib
from email.mime.text import MIMEText


def send_email(subject: str, body: str, cfg) -> None:
    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = cfg.EMAIL_FROM
    msg["To"] = cfg.EMAIL_TO

    # Port 587 (iCloud, Gmail, most providers) uses STARTTLS, not implicit SSL.
    with smtplib.SMTP(cfg.SMTP_HOST, cfg.SMTP_PORT) as server:
        server.starttls()
        server.login(cfg.SMTP_USERNAME, cfg.SMTP_PASSWORD)
        server.send_message(msg)
