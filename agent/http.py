import logging
import time

import requests

log = logging.getLogger("http")

UA = "Mozilla/5.0 (compatible; personal-job-agent/1.0; +https://github.com/Robertino2809)"
_session = requests.Session()
_session.headers.update({"User-Agent": UA, "Accept": "application/json, text/html, */*"})


def get(url: str, *, params=None, headers=None, timeout=30, retries=2, as_json=True):
    for attempt in range(retries + 1):
        try:
            r = _session.get(url, params=params, headers=headers, timeout=timeout)
            if r.status_code == 429 and attempt < retries:
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json() if as_json else r.text
        except Exception as e:  # noqa: BLE001
            if attempt == retries:
                log.warning("GET %s nije uspio: %s", url, e)
                return None
            time.sleep(2 * (attempt + 1))
