import os
import time
import json
from http.client import HTTPException

from urllib import request

from urllib import error
from .inference_limits import transport_timeout, note_transport_failure

DEFAULT_COMPLETION_URL = "http://127.0.0.1:8080/v1/chat/completions"


def completion_url():
    # interaction_nuc.launch.py points this at the Qwen server on Pandora.
    return os.environ.get("ROSIE_QWEN_SERVER_URL", "").strip() or DEFAULT_COMPLETION_URL


def request_completion(messages, max_tokens=128, response_format=None, chat_template_kwargs=None):

    payload = {
        "messages": messages,
        "max_tokens": max_tokens
    }

    if response_format is not None:
        payload["response_format"] = response_format

    if chat_template_kwargs is not None:
        payload["chat_template_kwargs"] = chat_template_kwargs

    json_payload = json.dumps(payload)

    encoded_payload = json_payload.encode("utf-8")

    url = completion_url()

    headers = {
    "Content-Type": "application/json"
    }

    http_request = request.Request(
        url,
        encoded_payload,
        headers
    )

    started = time.monotonic()
    try:
        with request.urlopen(http_request, timeout=transport_timeout(20)) as response:
            response_bytes = response.read()

    except error.HTTPError as exc:
        if exc.code >= 500 or exc.code == 429:
            note_transport_failure(exc)
        try:
            error_body = exc.read().decode("utf-8", errors="replace")
        except (OSError, HTTPException):
            error_body = "Unable to read the error response."
        finally:
            exc.close()
        print("LLM HTTP error:", exc.code, error_body, flush=True)
        return None

    except error.URLError as exc:
        note_transport_failure(exc)
        print("LLM request failed:", type(exc).__name__, exc, flush=True)
        return None

    except (OSError, HTTPException) as exc:
        note_transport_failure(exc)
        # urlopen/read can raise socket TimeoutError directly, without wrapping
        # it in URLError. Treat this as unavailable inference, not a ROS crash.
        print("LLM request failed:", type(exc).__name__, exc, flush=True)
        return None

    finally:
        if os.environ.get("ROSIE_VOICE_LATENCY_LOG", "0") == "1":
            print(f"[LATENCY] Qwen HTTP: {time.monotonic()-started:.2f}s", flush=True)

    # A malformed response must not crash the NLU pipeline. The callers
    # already treat None as a temporarily unavailable completion.
    try:
        response_data = json.loads(response_bytes.decode("utf-8"))
        content = response_data["choices"][0]["message"]["content"]
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError,
            TypeError, AttributeError):
        return None

    return content if isinstance(content, str) else None
