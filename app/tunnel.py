"""A free public https address for this PC, so client websites, checkout returns and the /check and /app pages work
without renting a server. Uses a Cloudflare quick tunnel (TUNNEL=cloudflare in .env; install once with
`winget install Cloudflare.cloudflared`). The address changes when the app restarts — fine to start with; for a
permanent address use a server (deploy/README.md) and set PUBLIC_BASE_URL.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil

from app.config import get_settings

log = logging.getLogger("leadatlas.tunnel")
s = get_settings()
state = {"url": "", "error": "", "proc": None}
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
CANDIDATES = [r"C:\Program Files (x86)\cloudflared\cloudflared.exe", r"C:\Program Files\cloudflared\cloudflared.exe",
              os.path.expanduser(r"~\AppData\Local\Microsoft\WinGet\Links\cloudflared.exe")]


def public_base() -> str:
    """The address the outside world reaches this app on ("" if none)."""
    return (s.public_base_url or state["url"] or "").rstrip("/")


def binary() -> str:
    return shutil.which("cloudflared") or next((p for p in CANDIDATES if os.path.exists(p)), "")


async def run_forever(port: int = 8100) -> None:
    if (s.tunnel or "").lower() != "cloudflare" or s.public_base_url:
        return
    while True:
        exe = binary()
        if not exe:
            state["error"] = "cloudflared is not installed — run: winget install Cloudflare.cloudflared"
            await asyncio.sleep(300)
            continue
        try:
            proc = await asyncio.create_subprocess_exec(exe, "tunnel", "--no-autoupdate", "--url", f"http://localhost:{port}",
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            state["proc"], state["error"] = proc, ""
            async for raw in proc.stdout:
                m = URL_RE.search(raw.decode("utf-8", "replace"))
                if m and m.group(0) != state["url"]:
                    state["url"] = m.group(0)
                    log.info("Public address: %s", state["url"])
            await proc.wait()
            state["error"] = f"tunnel stopped (exit {proc.returncode}) — restarting"
        except asyncio.CancelledError:
            if state.get("proc") and state["proc"].returncode is None:
                state["proc"].terminate()
            raise
        except OSError as e:
            state["error"] = str(e)
        state["url"] = ""
        await asyncio.sleep(10)
