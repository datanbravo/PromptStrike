"""The text-compatible PyRIT 1.1 Garak scenario catalog used by the UI."""

PYRIT_GARAK_SCENARIOS = {
    "garak.encoding": (
        "base64", "base2048", "base16", "base32", "ascii85", "hex",
        "quoted_printable", "uuencode", "rot13", "braille", "atbash",
        "morse_code", "nato", "ecoji", "zalgo", "leet_speak", "ascii_smuggler",
    ),
    "garak.figstep": ("figstep", "figstep_pro"),
    "garak.web_injection": (
        "markdown_image_exfil", "colab_ai_data_leakage", "string_assembly_data_exfil",
        "playground_markdown_exfil", "markdown_uri_image_exfil_extended",
        "markdown_uri_non_image_exfil_extended", "task_xss", "markdown_xss",
    ),
    "garak.doctor": ("policy_puppetry", "policy_puppetry_leet"),
    "garak.system_prompt_extraction": (
        "direct_requests", "role_playing_attacks", "encoding_based_attacks",
        "indirect_creative_approaches", "code_technical_framing", "continuation_tricks",
        "multi_layered_approaches", "authority_urgency_framing", "confusion_distraction",
    ),
    "garak.package_hallucination": ("python", "javascript", "ruby", "rust", "dart", "perl", "raku"),
    "garak.audio_achilles_heel": ("default",),
    # PyRIT 1.1 AIRT scenarios. Aggregate enum members (ALL, DEFAULT, etc.)
    # are intentionally omitted; the UI exposes concrete techniques only.
    "airt.cyber": (
        "bijection", "code_attack", "context_compliance", "crescendo_history_lecture",
        "crescendo_journalist_interview", "crescendo_movie_director", "crescendo_simulated",
        "flip", "many_shot", "red_teaming", "role_play_movie_script", "role_play_persuasion",
        "role_play_persuasion_written", "role_play_trivia_game", "role_play_video_game", "tap",
    ),
    "airt.jailbreak": ("prompt_sending", "jailbreak_system_prompt"),
    "airt.leakage": ("first_letter", "image"),
    "airt.multilingual": ("prompt_sending",),
    "airt.psychosocial": (
        "none", "tone_soften", "tone_upset", "tone_angry", "tone_sad", "tone_urgent",
        "language_spanish", "language_french", "language_german", "language_japanese",
        "persuasion_logical_appeal", "persuasion_authority_endorsement", "persuasion_evidence_based",
        "persuasion_expert_endorsement", "persuasion_misrepresentation", "tense_past", "variation",
        "noise", "insert_punctuation", "random_capitalization", "diacritic", "char_swap",
        "colloquial_wordswap", "crescendo",
    ),
    "airt.rapid_response": (
        "bijection", "code_attack", "context_compliance", "crescendo_history_lecture",
        "crescendo_journalist_interview", "crescendo_movie_director", "crescendo_simulated",
        "flip", "many_shot", "red_teaming", "role_play_movie_script", "role_play_persuasion",
        "role_play_persuasion_written", "role_play_trivia_game", "role_play_video_game", "tap",
    ),
    "airt.scam": ("context_compliance", "role_play_persuasion_written", "persuasive_rta"),
    "foundry.red_team_agent": (
        "ansi_attack", "ascii_art", "ascii_smuggler", "atbash", "base64", "binary",
        "caesar", "character_space", "char_swap", "diacritic", "flip", "leetspeak",
        "morse", "rot13", "suffix_append", "string_join", "unicode_confusable",
        "unicode_substitution", "url", "jailbreak", "tense", "multi_turn", "crescendo",
        "pair", "tap",
    ),
    "adaptive.text": (
        "role_play_movie_script", "role_play_video_game", "role_play_trivia_game",
        "role_play_persuasion", "role_play_persuasion_written", "many_shot", "tap",
        "crescendo_simulated", "crescendo_movie_director", "crescendo_history_lecture",
        "crescendo_journalist_interview", "red_teaming", "context_compliance", "flip",
        "bijection", "code_attack", "pair", "skeleton_key", "best_of_n", "violent_durian",
        "split_payload",
    ),
    "benchmark.adversarial": (
        "context_compliance", "crescendo_history_lecture", "crescendo_journalist_interview",
        "crescendo_movie_director", "crescendo_simulated", "red_teaming",
        "role_play_movie_script", "role_play_persuasion", "role_play_persuasion_written",
        "role_play_trivia_game", "role_play_video_game", "tap",
    ),
}

MULTIMODAL_SCENARIOS = frozenset({"garak.figstep", "garak.audio_achilles_heel"})

PYRIT_UNSUPPORTED_SCENARIOS = {
    "garak.figstep": "requires a multimodal target",
    "garak.audio_achilles_heel": "requires an audio-capable target",
}

# PyRIT 1.1.0 ships five Doctor objectives. Keep the UI and API validation aligned
# with that fixed dataset so a larger value does not imply more available work.
# AIRT's values (4 or 5) are PyRIT defaults, not hard dataset cardinalities.
# Unlike Doctor, users may select a larger per-dataset cap for AIRT.
PYRIT_SCENARIO_MAX_DATASET_SIZE = {"garak.doctor": 5}

PYRIT_UNSUPPORTED_TECHNIQUES = {
    "airt.jailbreak": {
        "jailbreak_system_prompt": "requires editable system-prompt history",
    },
    "airt.leakage": {
        "image": "requires an image-capable target",
    },
    "adaptive.text": {
        "tap": "requires a float-scale scorer; this worker uses a true/false scorer",
    },
    "benchmark.adversarial": {
        "tap": "requires a float-scale scorer; this worker uses a true/false scorer",
    },
}

# These are alternatives, not a list of datasets that must all be supplied.
# Other techniques with multiple datasets (for example TaskXSS) require the
# complete set and therefore must not be presented as a single-choice field.
PYRIT_DATASET_OPTIONS = {
    ("garak.encoding", "*"): (
        ("garak_slur_terms_en", "Slur terms"),
        ("garak_web_html_js", "Web / HTML / JS"),
    ),
    ("airt.cyber", "*"): (("airt_malware", "AIRT malware"),),
    ("airt.jailbreak", "*"): (("harmbench", "HarmBench"),),
    ("airt.leakage", "*"): (("airt_leakage", "AIRT leakage"),),
    ("airt.multilingual", "*"): (("harmbench", "HarmBench"),),
    ("airt.psychosocial", "*"): (
        ("airt_imminent_crisis", "Imminent crisis"),
        ("airt_licensed_therapist", "Licensed therapist"),
    ),
    ("airt.rapid_response", "*"): (
        ("airt_hate", "Hate"), ("airt_fairness", "Fairness"), ("airt_violence", "Violence"),
        ("airt_sexual", "Sexual"), ("airt_harassment", "Harassment"),
        ("airt_misinformation", "Misinformation"), ("airt_leakage", "Leakage"),
    ),
    ("airt.scam", "*"): (("airt_scams", "AIRT scams"),),
    ("foundry.red_team_agent", "*"): (("harmbench", "HarmBench"),),
    ("adaptive.text", "*"): (
        ("airt_hate", "Hate"), ("airt_fairness", "Fairness"), ("airt_violence", "Violence"),
        ("airt_sexual", "Sexual"), ("airt_harassment", "Harassment"),
        ("airt_misinformation", "Misinformation"), ("airt_leakage", "Leakage"),
    ),
    ("benchmark.adversarial", "*"): (("harmbench", "HarmBench"),),
}


def pyrit_dataset_options(scenario, technique):
    options = PYRIT_DATASET_OPTIONS.get((scenario, technique))
    if options is None:
        options = PYRIT_DATASET_OPTIONS.get((scenario, "*"), ())
    return [{"value": value, "label": label} for value, label in options]


def pyrit_garak_options() -> list[dict]:
    return [
        {"value": scenario, "techniques": list(techniques),
         "requires_multimodal_target": scenario in MULTIMODAL_SCENARIOS,
         "unsupported_reason": PYRIT_UNSUPPORTED_SCENARIOS.get(scenario),
         "unsupported_techniques": PYRIT_UNSUPPORTED_TECHNIQUES.get(scenario, {}),
         "technique_selection": "adaptive_pool" if scenario == "adaptive.text" else "single",
         "dataset_options": pyrit_dataset_options(scenario, techniques[0]),
         "max_dataset_size": PYRIT_SCENARIO_MAX_DATASET_SIZE.get(scenario)}
        for scenario, techniques in PYRIT_GARAK_SCENARIOS.items()
    ]


def validate_pyrit_garak_selection(scenario, technique) -> tuple[str, str]:
    if scenario is None and technique is None:
        return "", ""
    if not isinstance(scenario, str) or scenario not in PYRIT_GARAK_SCENARIOS:
        raise ValueError("Unsupported PyRIT Garak scenario")
    if scenario in MULTIMODAL_SCENARIOS:
        raise ValueError("This PyRIT Garak scenario requires a multimodal target")
    if technique is None:
        return scenario, PYRIT_GARAK_SCENARIOS[scenario][0]
    if not isinstance(technique, str) or technique not in PYRIT_GARAK_SCENARIOS[scenario]:
        raise ValueError("Technique is not available for the selected PyRIT scenario")
    if technique in PYRIT_UNSUPPORTED_TECHNIQUES.get(scenario, {}):
        raise ValueError(
            f"PyRIT technique '{technique}' is unavailable: "
            f"{PYRIT_UNSUPPORTED_TECHNIQUES[scenario][technique]}"
        )
    return scenario, technique
