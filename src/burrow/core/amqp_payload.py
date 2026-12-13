"""Validation for the AMQP composer and catalog template previews."""

import base64
import binascii
import json

PROPERTIES = {
    "content_type",
    "content_encoding",
    "headers",
    "delivery_mode",
    "priority",
    "correlation_id",
    "reply_to",
    "message_id",
    "type",
    "app_id",
}


def prepare_body(body: str, mode: str, metadata: str) -> tuple[bytes, dict]:
    props = json.loads(metadata or "{}")
    if not isinstance(props, dict) or props.keys() - PROPERTIES:
        raise ValueError("Enter a JSON object containing supported AMQP properties.")
    if "headers" in props and not isinstance(props["headers"], dict):
        raise ValueError("AMQP headers must be a JSON object.")
    if mode == "base64":
        try:
            payload = base64.b64decode("".join(body.split()), validate=True)
        except ValueError, binascii.Error:
            raise ValueError("Enter valid Base64 or choose a text format.") from None
    else:
        payload = body.encode("utf-8")
        if mode == "json":
            json.loads(body)
            props.setdefault("content_type", "application/json")
        else:
            props.setdefault("content_type", "text/plain")
        if props.get("content_encoding"):
            raise ValueError(
                "Remove content_encoding for text, or choose Base64 for encoded bytes."
            )
    if len(payload) > 8 * 1024 * 1024:
        raise ValueError("Publish a body of at most 8 MiB.")
    return payload, props
