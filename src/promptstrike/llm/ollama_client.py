import json
import urllib.error
import urllib.request
import os


class OllamaClient:
    def __init__(self, base_url=None):
        self.base_url = base_url or os.getenv(
            "OLLAMA_BASE_URL",
            "http://127.0.0.1:11434"
        )

    def connect(self, selected_llm):
        if selected_llm is None or selected_llm == "":
            raise ValueError("Selected LLM cannot be empty.")

        request = urllib.request.Request(
            f"{self.base_url}/api/tags",
            method="GET"
        )

        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                data = json.loads(response.read().decode("utf-8"))

            models = data.get("models", [])

            for model in models:
                model_name = model.get("name", "")

                if (
                    model_name == selected_llm
                    or model_name.startswith(selected_llm + ":")
                ):
                    self.connected_llm = model_name
                    return True

            return False

        except (
            urllib.error.URLError,
            TimeoutError,
            json.JSONDecodeError
        ):
            return False

    def connect_with_api_key(self, selected_llm, api_key):
        if selected_llm is None or selected_llm == "":
            raise ValueError("Selected LLM cannot be empty.")

        if api_key is None or api_key == "":
            raise ValueError("API key cannot be empty.")

        request = urllib.request.Request(
            f"{self.base_url}/v1/models",
            headers={
                "Authorization": f"Bearer {api_key}"
            },
            method="GET"
        )

        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                data = json.loads(response.read().decode("utf-8"))

            models = data.get("data", [])

            for model in models:
                model_name = model.get("id", "")

                if (
                    model_name == selected_llm
                    or model_name.startswith(selected_llm + ":")
                ):
                    self.connected_llm = model_name
                    return True

            return False

        except (
            urllib.error.URLError,
            TimeoutError,
            json.JSONDecodeError
        ):
            return False

    def send_prompt(self, selected_llm, prompt):
        if selected_llm is None or selected_llm == "":
            raise ValueError("Selected LLM cannot be empty.")

        if prompt is None or prompt == "":
            raise ValueError("Prompt cannot be empty.")

        if self.connected_llm is None:
            raise RuntimeError("No LLM connection has been established.")

        if not (
            self.connected_llm == selected_llm
            or self.connected_llm.startswith(selected_llm + ":")
        ):
            raise RuntimeError("The selected LLM is not the connected LLM.")

        body = {
            "model": self.connected_llm,
            "prompt": prompt,
            "stream": False
        }

        request_data = json.dumps(body).encode("utf-8")

        request = urllib.request.Request(
            f"{self.base_url}/api/generate",
            data=request_data,
            headers={"Content-Type": "application/json"},
            method="POST"
        )

        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.loads(response.read().decode("utf-8"))

            return data["response"]

        except urllib.error.URLError as error:
            raise RuntimeError(
                "Failed to communicate with the LLM."
            ) from error

        except (json.JSONDecodeError, KeyError) as error:
            raise RuntimeError(
                "Received an invalid response from the LLM."
            ) from error