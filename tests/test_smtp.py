"""Opt in only on an isolated runner with a temporary loopback certificate."""

import os
import ssl

import pytest

from app.notify import Destination, send


@pytest.mark.skipif(os.getenv("PW_TEST_SMTP") != "1", reason="requires disposable SMTP TLS fixture")
def test_local_smtp():
    from aiosmtpd.controller import Controller

    messages = []

    class Sink:
        async def handle_DATA(self, server, session, envelope):
            messages.append(envelope.content)
            return "250 OK"

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(os.environ["SSL_CERT_FILE"], os.environ["PW_SMTP_KEY"])
    server = Controller(Sink(), hostname="127.0.0.1", port=18025, tls_context=ctx, require_starttls=True)
    server.start()
    try:
        send(
            Destination(
                kind="email",
                host="127.0.0.1",
                port=18025,
                starttls=True,
                sender="ci@example.org",
                recipient="test@example.org",
            ),
            "sample outage",
        )
        assert len(messages) == 1 and b"sample outage" in messages[0]
    finally:
        server.stop()
