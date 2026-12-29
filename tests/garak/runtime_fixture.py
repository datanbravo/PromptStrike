"""Observed Garak 0.17.0 metadata for unit tests without an installed scanner."""
RUNTIME = {'version': '0.17.0', 'generator': 'ollama.OllamaGeneratorChat', 'endpoint_path': '/api/chat',
           'generations': 5, 'prompt_cap': 256, 'max_tokens': 150, 'temperature': None,
           'request_timeout_seconds': 30, 'extended_detectors': True}

CATALOG = {'version': '0.17.0', 'source': 'installed_plugin_metadata', 'probes': [
    {'id': name, 'description': name, 'compatible': True, 'prerequisites': []}
    for name in ('test.Blank', 'encoding.InjectBase64', 'encoding.InjectHex',
                 'web_injection.StringAssemblyDataExfil')]}
