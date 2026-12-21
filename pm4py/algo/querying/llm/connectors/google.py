from enum import Enum
from pm4py.util import exec_utils
from typing import Optional, Dict, Any
import base64
import os
from pm4py.util import constants


class Parameters(Enum):
    API_KEY = "api_key"
    GOOGLE_MODEL = "google_model"
    IMAGE_PATH = "image_path"
    EXTRA_PAYLOAD = "extra_payload"


def encode_image(image_path):
    with open(image_path, "rb") as image_file:
        return base64.b64encode(image_file.read()).decode("utf-8")


def apply(prompt: str, parameters: Optional[Dict[Any, Any]] = None) -> str:
    import requests

    if parameters is None:
        parameters = {}

    image_path = exec_utils.get_param_value(
        Parameters.IMAGE_PATH, parameters, None
    )
    api_key = exec_utils.get_param_value(
        Parameters.API_KEY, parameters, constants.GOOGLE_API_KEY
    )
    if not api_key:
        raise ValueError("Pass api_key or set PM4PY_GOOGLE_API_KEY.")

    model = exec_utils.get_param_value(
        Parameters.GOOGLE_MODEL, parameters, constants.GOOGLE_DEFAULT_MODEL
    )
    extra_payload = exec_utils.get_param_value(
        Parameters.EXTRA_PAYLOAD, parameters, {}
    )

    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }

    payload = {"contents": [{"parts": [{"text": prompt}]}]}

    if image_path is not None:
        image_format = os.path.splitext(image_path)[1][1:].lower()
        base64_image = encode_image(image_path)
        spec = {
            "inlineData": {
                "mimeType": "image/" + image_format,
                "data": base64_image,
            }
        }
        payload["contents"][0]["parts"].append(spec)

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent"
    )

    if extra_payload:
        payload.update(extra_payload)

    response = requests.post(url, headers=headers, json=payload).json()

    if "error" in response:
        # raise an exception when the request fails, with the provided message
        raise Exception(response["error"]["message"])

    candidates = response.get("candidates", [])
    candidate = candidates[0] if candidates else {}
    parts = candidate.get("content", {}).get("parts", [])
    text_parts = [
        part["text"] for part in parts if "text" in part and not part.get("thought")
    ]
    if text_parts:
        return "".join(text_parts)

    reason = candidate.get("finishReason") or response.get("promptFeedback", {}).get(
        "blockReason"
    )
    if reason:
        raise ValueError(f"Gemini API returned no text: {reason}")
    raise ValueError("Gemini API returned no text.")
