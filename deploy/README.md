# Running LeadAtlas 24/7

The agents only work while this app is running. On a laptop that sleeps they stop, and links in emails don't open
for anyone else. So run it on a small server.

## Option A: a small cloud server (recommended, about $5–10 a month)

1. **Rent a server.** Any provider works (Hetzner, DigitalOcean, Vultr, Lightsail). Choose Ubuntu 24.04 with 1 vCPU and 1–2 GB RAM.
2. **Point a domain at it.** At your domain registrar, add an `A` record for `sites.yourdomain.com` with the server's IP address.
3. **Install Docker on the server.**
   ```sh
   curl -fsSL https://get.docker.com | sh
   ```
4. **Copy this folder to the server**, without `leadatlas.db` (that is your local data; see step 6). Then create `.env` there with your keys and these lines:
   ```
   DOMAIN=sites.yourdomain.com
   PUBLIC_BASE_URL=https://sites.yourdomain.com
   ADMIN_PASSWORD=a-long-password-only-you-know
   ```
   The dashboard asks for `ADMIN_PASSWORD`. Client websites (`/s/…`), `/check` and `/app` stay public.
5. **Start it:**
   ```sh
   docker compose up -d
   ```
   Open `https://sites.yourdomain.com`. The HTTPS certificate is issued automatically.
6. **Optional: bring your existing leads.** Stop the local app, then copy `leadatlas.db` to `./data/leadatlas.db` on the server before step 5.
7. **Connect Stripe's webhook.**
   - In the Stripe dashboard, go to Developers → Webhooks → Add endpoint and enter `https://sites.yourdomain.com/api/hooks/stripe`.
   - Choose these events: `checkout.session.completed`, `invoice.paid`, `invoice.payment_failed` and `customer.subscription.updated`/`deleted`.
   - Copy the signing secret into `STRIPE_WEBHOOK_SECRET`.
   - Payments are also checked every 5 minutes, so nothing is missed if a webhook fails.

**What runs on its own:**
- A database backup every day, kept for 14 days, in `./data/backups`.
- Automatic restarts after a crash or a server reboot.
- A health check every minute.

**To update the app:** copy the new code, then run `docker compose up -d --build`.

## Option B: this Windows PC (until you have a server)

```powershell
powershell -ExecutionPolicy Bypass -File deploy\windows\install-autostart.ps1
```

LeadAtlas then starts when you log in and restarts itself if it stops. Also set Windows never to sleep while plugged in.

**To get a free public address from this PC:**
1. Run `winget install Cloudflare.cloudflared` once.
2. Add these lines to `.env`, then restart the app:
   ```
   TUNNEL=cloudflare
   ADMIN_PASSWORD=a-long-password-only-you-know
   ```
3. The app starts the tunnel itself, and the address appears on the Money machine page.

The tunnel's address changes each time the app restarts. That is fine for getting started; for a permanent address, use Option A. When the PC is off, everything stops.

## Client wants their own domain

The client points their domain's `A` record at your server. You then add a block to `deploy/Caddyfile` (an example is at the bottom of that file) and run `docker compose restart caddy`. This is the only client request the agents send to you.
