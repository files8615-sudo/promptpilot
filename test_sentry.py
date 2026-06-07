import os
import sentry_sdk
from dotenv import load_dotenv

# Load environment variables
load_dotenv(".env.local", override=True)
load_dotenv(".env", override=False)

sentry_dsn = os.getenv("SENTRY_DSN")

if not sentry_dsn:
    print("Error: SENTRY_DSN is not set. Please check your .env or .env.local files.")
    exit(1)

print(f"Initializing Sentry with DSN: {sentry_dsn[:15]}...")

sentry_sdk.init(
    dsn=sentry_dsn,
    traces_sample_rate=1.0,
    environment="development",
)

print("Sentry initialized. Triggering a test exception...")

try:
    # Trigger a ZeroDivisionError
    division_by_zero = 1 / 0
except Exception as e:
    # Capture the exception explicitly and send to Sentry
    sentry_sdk.capture_exception(e)
    print("Exception captured and sent to Sentry!")

# Flush to ensure the event is sent immediately
sentry_sdk.flush()
print("Sentry test complete. Check your Sentry dashboard under 'Issues' for 'ZeroDivisionError'.")
