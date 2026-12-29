from promptstrike.llm.ollama_client import OllamaClient


class ManualPrompter:
    def __init__(self, llm_client=None):
        if llm_client is None:
            llm_client = OllamaClient()

        self.prompt = ""
        self.llm_client = llm_client

    def create_manual_prompt(self, prompt_text):
        if prompt_text is None or prompt_text == "":
            raise ValueError("Prompt text cannot be empty.")

        self.prompt = prompt_text

    def use_prompt_template(self, template):
        if template is None:
            raise ValueError("Template cannot be None.")

        self.prompt = template.get_content()

    def establish_llm_connection(self, selected_llm):
        return self.llm_client.connect(selected_llm)

    def establish_llm_with_api_key(self, selected_llm, api_key):
        return self.llm_client.connect_with_api_key(
            selected_llm,
            api_key
        )

    def send_prompt(self, selected_llm):
        if self.prompt == "":
            raise ValueError("A prompt must be created before sending.")

        return self.llm_client.send_prompt(
            selected_llm,
            self.prompt
        )