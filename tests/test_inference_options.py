"""Shared Ollama defaults do not carry request mutations between tools."""
from promptstrike.llm.inference_options import ollama_inference_options


def test_options_fix_threads_without_changing_assessment_parameters():
    options = ollama_inference_options()
    assert options == {'num_thread': 1}
    options.update(num_thread=4, num_predict=64)
    assert ollama_inference_options() == {'num_thread': 1}
