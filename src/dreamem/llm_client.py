import json
import os
import time

import httpx


class Client:
    def __init__(self):
        try:
            self.url, self.key, self.model = (
                os.environ["USER_MEM_LLM_" + name]
                for name in ("BASE_URL", "API_KEY", "MODEL")
            )
        except KeyError as error:
            raise ValueError(f"Missing {error.args[0]}. Inbox preserved.") from None

    def complete(self, system, data, validate):
        body = {
            "model": self.model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
            ],
        }
        for attempt in range(3):
            try:
                result = httpx.post(
                    self.url.rstrip("/") + "/chat/completions",
                    json=body,
                    headers={"Authorization": "Bearer " + self.key},
                    timeout=40,
                )
                result.raise_for_status()
                value = json.loads(result.json()["choices"][0]["message"]["content"])
                return validate(value)
            except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError):
                if attempt == 2:
                    raise ValueError(
                        "LLM request or JSON validation failed. Inbox preserved."
                    ) from None
                time.sleep(0.25 * 2**attempt)
