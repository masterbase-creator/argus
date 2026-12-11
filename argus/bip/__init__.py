"""BIP, Argus' Browser Infrastructure Platform: one host per install owns every browser and session.

- engine.py  sessions (leases, handoff, pause/take-over, suspend/resume, crash recovery), profiles, recording and
             replay, observation modes, metrics and usage metering (async Playwright)
- host.py    the local REST + WebSocket API (`argus bip serve`, started on demand)
- client.py  the Python SDK the browser tools, the web app and your scripts use
- policy.py  network, domain, download and approval rules
- scripts.py the JavaScript that runs in pages
"""
