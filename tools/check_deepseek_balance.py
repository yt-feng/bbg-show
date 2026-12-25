"""Stop expensive media jobs when the configured DeepSeek account has no credit."""

import json
import os
import sys
from urllib.error import HTTPError
from urllib.request import Request

from deepseek_window import gated_urlopen as urlopen


def check_balance(api_key: str) -> int:
    if not api_key:
        print("DEEPSEEK_API_KEY is required for editorial processing.", file=sys.stderr)
        return 1

    request = Request(
        "https://api.deepseek.com/user/balance",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            result = json.load(response)
        available = result.get("is_available") if isinstance(result, dict) else None
    except HTTPError as error:
        available = False if error.code == 402 else None
    except (OSError, ValueError):
        available = None

    if available is False:
        print("DeepSeek reported insufficient balance. Restore the account balance to resume editorial processing.", file=sys.stderr)
        return 1
    if available is not True:
        print("Balance lookup inconclusive. The editorial API call will determine availability.")
    else:
        print("DeepSeek account balance is available.")
    return 0


if __name__ == "__main__":
    sys.exit(check_balance(os.environ.get("DEEPSEEK_API_KEY", "").strip()))
