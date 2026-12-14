from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = f"sqlite:///{(ROOT / 'leadatlas.db').as_posix()}"

    # Optional providers. Everything works without them (OpenStreetMap + web search are free).
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    serpapi_key: str = ""            # adds Google Maps results via SerpAPI
    google_places_api_key: str = ""  # adds Google Places results

    # Any OpenAI-compatible endpoint (e.g. Ollama: http://localhost:11434/v1) — free local models
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: str = ""

    # Optional WhatsApp number check via a self-hosted WAHA gateway
    wa_gateway_url: str = ""
    wa_gateway_key: str = ""
    wa_gateway_session: str = "default"

    # AI company: max LLM calls per day (cost guard) + real cost per 1M tokens (USD) for the ledger
    company_daily_llm_calls: int = 400
    llm_input_cost: float = 0.15
    llm_output_cost: float = 0.60

    # ── Sales floor channels (real sending; nothing is simulated) ──
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""            # e.g. hello@yourdomain.com
    smtp_from_name: str = ""
    imap_host: str = ""            # replies are read from here (defaults to SMTP login)
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""
    business_address: str = ""     # legally required in commercial email (CAN-SPAM)

    whatsapp_provider: str = ""    # "cloud" (official Meta API) | "waha" (self-hosted gateway, uses WA_GATEWAY_*)
    wa_cloud_token: str = ""
    wa_cloud_phone_id: str = ""
    wa_cloud_template: str = ""    # approved template for first contact (Meta requires one)
    wa_cloud_template_lang: str = "en"
    wa_verify_token: str = "leadatlas"

    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    booking_url: str = ""          # e.g. your Calendly link

    # Who you are, used in the pitch openers.
    agency_name: str = "our agency"

    # Politeness / throughput
    http_timeout: float = 15.0
    enrich_concurrency: int = 8
    user_agent: str = "LeadAtlas/1.0 (business directory research)"

    # Autopilot
    autopilot_autostart: bool = True  # resume after a restart if it was running

    # ── Money machine ──
    public_base_url: str = ""      # where this app is reachable on the internet, e.g. https://sites.yourdomain.com
    owner_email: str = ""          # founder alerts + daily digest go here
    telegram_bot_token: str = ""   # optional: push alerts to your phone (create a bot with @BotFather)
    telegram_chat_id: str = ""
    digest_hour_utc: int = 3       # daily digest time (03:00 UTC = 08:30 India)
    backup_keep_days: int = 14

    # ── Payments (any of them; India → Razorpay, everywhere else → PayPal, Stripe if you have it) ──
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""
    paypal_client_id: str = ""
    paypal_client_secret: str = ""
    paypal_mode: str = "live"      # live | sandbox (for testing with fake money)

    # ── Free public link from this PC (no server needed): "cloudflare" runs a Cloudflare quick tunnel ──
    tunnel: str = ""

    # ── LeadAtlas as a product: other freelancers/agencies subscribe at /app ──
    saas_enabled: bool = True

    # Password for the owner dashboard when it's opened from the internet (tunnel/server). Local use needs none.
    admin_password: str = ""

    # ── KaamHub: the any-service marketplace (/hub) ──
    market_name: str = "KaamHub"
    market_city: str = "Mumbai"          # the city being filled first (the platform accepts any city)
    market_country: str = "India"
    market_currency: str = "INR"
    market_commission: float = 0.15      # platform share of each job
    market_wallet_floor: float = -500    # cash jobs: workers may owe up to this much commission before topping up
    market_upi: str = ""  # your UPI ID: workers pay cash-job commission here when online top-up is not connected
    market_launch_discount: float = 100  # off a customer's first booking (paid by you to the pro); 0 = off
    market_launch_budget: float = 5000   # total you're willing to spend on launch discounts


@lru_cache
def get_settings() -> Settings:
    return Settings()
