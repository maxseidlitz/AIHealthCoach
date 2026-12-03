"""Local Radicale CalDAV server for the M2 CalDAV tests (no external network).

Radicale (https://radicale.org/v3.html) is started as a subprocess on 127.0.0.1 with
a random free port, a temporary storage folder and ``auth.type = none`` (any user/
password is accepted; rights stay ``owner_only``, so requests use basic auth for the
synthetic user ``test``). Calendars and events are created with plain WebDAV/CalDAV
requests (RFC 4791 §5.3.1 MKCALENDAR, https://www.rfc-editor.org/rfc/rfc4791#section-5.3.1;
RFC 4791 §5.3.2 PUT of calendar object resources), so the fixture does not depend on
the client library the production code uses.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

DAV_USER = "test"
DAV_PASSWORD = "synthetic-password"  # noqa: S105 - local throwaway server, auth.type=none

# VTIMEZONE for Europe/Berlin (RFC 5545 §3.6.5,
# https://www.rfc-editor.org/rfc/rfc5545#section-3.6.5), rules as in the tz database.
VTIMEZONE_BERLIN = """BEGIN:VTIMEZONE
TZID:Europe/Berlin
BEGIN:DAYLIGHT
TZOFFSETFROM:+0100
TZOFFSETTO:+0200
TZNAME:CEST
DTSTART:19700329T020000
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU
END:DAYLIGHT
BEGIN:STANDARD
TZOFFSETFROM:+0200
TZOFFSETTO:+0100
TZNAME:CET
DTSTART:19701025T030000
RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU
END:STANDARD
END:VTIMEZONE
"""


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


def vcalendar(*vevents: str, with_tz: bool = True) -> str:
    """Wrap VEVENT blocks into a VCALENDAR (CRLF line endings, RFC 5545 §3.1)."""
    body = "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//baseline-tests//synthetic//EN\n"
    if with_tz:
        body += VTIMEZONE_BERLIN
    body += "".join(vevents)
    body += "END:VCALENDAR\n"
    return body.replace("\n", "\r\n")


def vevent(uid: str, summary: str, *lines: str) -> str:
    """A VEVENT with ``uid``/``summary`` and the given property lines."""
    props = "\n".join(lines)
    return (
        f"BEGIN:VEVENT\nUID:{uid}\nDTSTAMP:20250101T000000Z\nSUMMARY:{summary}\n"
        f"{props}\nEND:VEVENT\n"
    )


@dataclass
class RadicaleServer:
    base_url: str

    @property
    def user_url(self) -> str:
        return f"{self.base_url}/{DAV_USER}/"

    def _client(self) -> httpx.Client:
        return httpx.Client(auth=(DAV_USER, DAV_PASSWORD), timeout=10.0)

    def make_calendar(self, slug: str, display_name: str) -> None:
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<C:mkcalendar xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
            f"<D:set><D:prop><D:displayname>{display_name}</D:displayname></D:prop></D:set>"
            "</C:mkcalendar>"
        )
        with self._client() as c:
            # Touch the principal collection first so Radicale creates it.
            c.request("PROPFIND", self.user_url, headers={"Depth": "0"})
            r = c.request(
                "MKCALENDAR",
                f"{self.user_url}{slug}/",
                content=body.encode(),
                headers={"Content-Type": "application/xml; charset=utf-8"},
            )
            assert r.status_code == 201, r.text

    def put_event(self, slug: str, uid: str, ics: str) -> None:
        with self._client() as c:
            r = c.put(
                f"{self.user_url}{slug}/{uid}.ics",
                content=ics.encode(),
                headers={"Content-Type": "text/calendar; charset=utf-8"},
            )
            assert r.status_code in (201, 204), r.text

    def delete_event(self, slug: str, uid: str) -> None:
        with self._client() as c:
            r = c.delete(f"{self.user_url}{slug}/{uid}.ics")
            assert r.status_code in (200, 204), r.text


def start_radicale(storage: Path) -> tuple[subprocess.Popen[bytes], RadicaleServer]:
    port = _free_port()
    cmd = [
        sys.executable,
        "-m",
        "radicale",
        "--config",
        "",
        "--server-hosts",
        f"127.0.0.1:{port}",
        "--storage-filesystem-folder",
        str(storage),
        "--auth-type",
        "none",
        "--logging-level",
        "warning",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("radicale exited during startup")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                break
        except OSError:
            time.sleep(0.05)
    else:
        proc.kill()
        raise RuntimeError("radicale did not start")
    return proc, RadicaleServer(base_url=f"http://127.0.0.1:{port}")
