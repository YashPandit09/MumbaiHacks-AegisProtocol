from dotenv import load_dotenv
load_dotenv()

import os
import sys

print("=== API Key Diagnostics ===")

print("\nLLM Settings Presence:")
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.config import get_settings
settings = get_settings()
print("  LLM_API_KEY:", "present" if settings.has_llm else "missing")
print("  LLM_BASE_URL:", settings.LLM_BASE_URL)
print("  LLM_MODEL:", settings.LLM_MODEL)

print("\nLLM Connectivity:")
if not settings.has_llm:
    print("  LLM_API_KEY: skipped (missing)")
else:
    try:
        import requests
        r = requests.post(
            f"{settings.LLM_BASE_URL.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.LLM_API_KEY.get_secret_value()}"},
            json={
                "model": settings.LLM_MODEL,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 5,
            },
            timeout=15,
        )
        print(f"  LLM_API_KEY: HTTP {r.status_code}")
    except Exception as e:
        print(f"  LLM_API_KEY: FAIL ({e.__class__.__name__}) {e}")

print("\nSupabase Presence:")
for name in ["SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"]:
    print(f"  {name}:", "present" if os.getenv(name) else "missing")

print("\nSupabase Connectivity:")
try:
    from supabase import create_client
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        print("  Supabase: skipped (missing env)")
    else:
        try:
            client = create_client(url, key)
            resp = client.table("claims").select("id").limit(1).execute()
            count = len(resp.data) if getattr(resp, "data", None) is not None else 0
            print(f"  Supabase: OK (claims rows fetched={count})")
        except Exception as e:
            print(f"  Supabase: FAIL ({e.__class__.__name__}) {e}")
except Exception as e:
    print("  Supabase SDK import failed:", e.__class__.__name__, e)

print("\n=== Diagnostics Complete ===")