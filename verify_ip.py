import json
import urllib.request


def verify_ip() -> str | None:
    """
    Fetch and print the current public IP using api.ipify.org.
    Returns the IP string on success, or None on failure.
    """
    url = "https://api.ipify.org?format=json"
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            payload = resp.read().decode("utf-8")
    except Exception as exc:
        print(f"ERROR: Unable to reach ipify: {exc}")
        return None

    try:
        data = json.loads(payload)
        ip = data.get("ip")
    except Exception as exc:
        print(f"ERROR: Failed to parse ipify response: {exc}")
        return None

    if not ip:
        print("ERROR: ipify response missing 'ip' field.")
        return None

    print(f"Current IP: {ip}")
    return ip


if __name__ == "__main__":
    verify_ip()
