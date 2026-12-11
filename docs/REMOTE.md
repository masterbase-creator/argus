# Using Argus remotely

Argus listens only on `127.0.0.1` by design. To reach it from your phone or another computer, put a secure front
door in front of it and tell Argus the address with `--public-url`. Argus then accepts exactly that HTTPS origin,
marks its cookies `Secure`, sends HSTS, and keeps sign-in links out of the logs. It refuses to listen on a public
interface without a public URL.

Pick one of three setups:

| | A. Your Mac + Tailscale (recommended) | B. Linux server (VPS) | C. Cloudflare Tunnel |
|---|---|---|---|
| Runs on | The Mac you already use | A rented server, on 24/7 | Either |
| Who can reach it | Only your own devices | Your devices (Tailscale) or the internet (Caddy) | Whoever you allow in Cloudflare Access |
| Open ports | None | None with Tailscale; 80/443 with Caddy | None |
| Claude/ChatGPT subscription | Works as today | Works (sign in once on the server) | Works |
| Cost | Free | About the price of a small VPS | Free tier |

---

## A. Keep it on your Mac and use Tailscale

Tailscale builds a private, encrypted network between your own devices. Nothing is exposed to the internet.

1. Install Tailscale on the Mac and your phone (`brew install --cask tailscale`, plus the iOS or Android app). Sign
   in to the same account on both.
2. Share Argus on your tailnet only, over HTTPS:
   ```bash
   tailscale serve --bg 7860
   ```
   It prints your address, for example `https://macbook.tail1234.ts.net`.
3. Start Argus with that address:
   ```bash
   argus-web --public-url https://macbook.tail1234.ts.net
   ```
4. Open the address on your phone and sign in with your password (`argus-web --show-password` shows it). Add it to
   your home screen for an app-like icon.
5. Keep the Mac reachable. Turn on **Team → Team settings → 24/7 mode**, which keeps the Mac awake on power. In System
   Settings → Battery/Energy, turn on "Prevent automatic sleeping when the display is off" and "Wake for network access".

Don't use `tailscale funnel`. It would publish Argus to the whole internet.

## B. Run it on a Linux server

### Server size

| Brain | Server |
|---|---|
| Cloud model (Claude, ChatGPT, API key) | **2 vCPU, 4 GB RAM, 40 GB SSD.** Agents run one at a time, so this is plenty. The Docker sandbox uses up to 1 GB per run. |
| Small local model (Ollama, 4-8B) on CPU | 8 vCPU, 16 GB RAM. It works, but it's slow. |
| Serious local model (30B+) | A GPU server with 24 GB+ VRAM. |

Use Ubuntu 24.04 LTS or Debian 12 from any provider (Hetzner, DigitalOcean, Linode, AWS Lightsail and others).
Choose a provider and region you're comfortable keeping your company data in, and turn on disk encryption or
encrypted volumes if offered.

### Setup

```bash
# 1. A user for Argus, with SSH keys only (disable password login in /etc/ssh/sshd_config)
sudo adduser --disabled-password argus && sudo usermod -aG sudo argus

# 2. System packages, plus rootless Docker for the code sandbox (the "docker" group would be root-equivalent)
sudo apt update && sudo apt install -y python3 python3-venv git uidmap dbus-user-session curl
curl -fsSL https://get.docker.com/rootless | sh          # as the argus user

# 3. Argus (copy this folder to ~/argus first, e.g. with git or scp)
cd ~/argus && ./install.sh                                # builds the sandbox image too
echo 'ARGUS_KEY_BACKEND=file' >> ~/.profile               # no keychain on a headless server

# 4. A brain: an API key in ~/.argus/config.yaml, or your Claude subscription:
#    npm i -g @anthropic-ai/claude-code && claude      then /login: it shows a link to open on any device

# 5. The 24/7 team (systemd user unit with lingering, so it runs while you're logged out)
.venv/bin/argus team install

# 6. The web app as a service
mkdir -p ~/.config/systemd/user && cp deploy/argus-web.service ~/.config/systemd/user/
nano ~/.config/systemd/user/argus-web.service              # set ARGUS_PUBLIC_URL
systemctl --user daemon-reload && systemctl --user enable --now argus-web
```

### The front door

Pick one:

- **Tailscale (private):** `curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up`, then
  `sudo tailscale serve --bg 7860`. Set `ARGUS_PUBLIC_URL` to the `https://<server>.<tailnet>.ts.net` address it prints.
  Close every port except SSH: `sudo ufw allow OpenSSH && sudo ufw enable`. You can also keep SSH on the tailnet only.
- **Caddy (public HTTPS):** install Caddy, copy `deploy/Caddyfile`, and set your domain and a `basic_auth` hash. Caddy
  gets the certificate automatically. Open only ports 80 and 443. You get two locks: Caddy's basic auth, then Argus'
  own password.

### On a server, keep in mind

- The data key is in `~/.argus/.key` (0600). Anyone with root on the server can read your data, so use a provider
  you trust and an encrypted disk. Back up `~/.argus` and the key **separately**.
- Logs (`journalctl --user -u argus-web`) contain no tokens or sign-in links.
- `argus doctor` checks the setup. Run it after every change.
- Sandbox: rootless Docker gives the same isolation as on the Mac (no network, read-only, no capabilities).
  `argus doctor` shows `sandbox: docker`.

## C. Cloudflare Tunnel

`cloudflared tunnel` publishes a hostname without opening ports, and **Cloudflare Access** puts an email one-time
code or SSO in front of it. Point the tunnel at `http://127.0.0.1:7860`, protect the hostname with an Access
policy that allows only your email, and start Argus with `--public-url https://argus.yourdomain.com`. Cloudflare
terminates TLS, so it can see the traffic. Choose A or B if that matters to you.

## Security checklist for remote use

1. Never listen on `0.0.0.0` without HTTPS in front. Argus refuses unless `--public-url` is set.
2. Use a long password. Changing it in the web app also signs out every other session.
3. Keep two locks. Tailscale device auth, Cloudflare Access or Caddy basic auth goes in front of Argus' own sign-in.
4. Approvals are the safety net. Turn on Slack alerts (Connections → Slack → Alerts channel) or Mac notifications so
   you see drafts waiting without opening Argus.
5. If a device is lost: change the Argus password, which revokes all sessions. Remove the device from Tailscale.
   Run `argus rotate-key`, and rotate any connector token that device could have seen. Argus never shows tokens, so
   that's only the case if you pasted one on it.
