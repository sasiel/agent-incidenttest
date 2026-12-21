"""HTTP to the local fakes only. Proxy settings from the environment are ignored on purpose:
a replay must talk to the fake on 127.0.0.1 and to nothing else."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Optional

_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def send(method: str, url: str, headers: Dict[str, str], body: Optional[dict] = None) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "http" or parts.hostname != "127.0.0.1" or parts.username is not None:
        raise ValueError("refusing to call anything but a local fake: %s" % url)
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = dict(headers)
    if data is not None:
        headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _DIRECT.open(req, timeout=10) as resp:
            resp.read()
    except urllib.error.HTTPError as err:  # a refusal by the fake is a result, not a failure
        err.read()
