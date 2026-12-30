"""Pinned public narration profiles."""
from studio98.manifest import digest
from studio98.version import ENGINE_ID as ENGINE, RELEASE_VERSION as BACKEND_VERSION


def profile(language, voice=None, *, low_memory=False, quantization="6bit"):
    from studio98.voxtral import ENGLISH_VOICES, REPO, REPO_4BIT, REVISION, REVISION_4BIT

    if language not in {"it", "en"}:
        raise ValueError("Choose Italian or English")
    if quantization not in {"6bit", "4bit"}:
        raise ValueError("Choose 6bit or 4bit quantization")
    italian = language == "it"
    chosen_voice = "it_male" if italian else (voice or "neutral_male")
    if not italian and chosen_voice not in ENGLISH_VOICES:
        raise ValueError("Choose a supported English Voxtral voice")
    is_4bit = quantization == "4bit"
    use_low_mem = bool(low_memory or is_4bit)
    cache_mib = 32 if is_4bit else (64 if use_low_mem else 384)
    repo = REPO_4BIT if is_4bit else REPO
    revision = REVISION_4BIT if is_4bit else REVISION
    model_id = "voxtral-4b-tts-2603-4bit" if is_4bit else "voxtral-4b-tts-2603-6bit"
    settings = {
        "backend": "voxtral", "model": model_id, "language": language,
        "voice": chosen_voice,
        "seed": 2026, "batch": 1, "cache_bytes": cache_mib * 1024**2,
        "segment": "linguistic",
        "target": 220 if is_4bit else 360,
        "max_input": 320 if is_4bit else 540,
        "chars": 340 if is_4bit else 540,
        "paragraph_ms": 190,
        "max_tokens": 2048 if is_4bit else 4096,
    }
    if not is_4bit:
        settings["whisper_backend"] = "whispercpp_coreml"
        settings["allow_backend_fallback"] = True
    if use_low_mem:
        settings["low_memory"] = True
    if is_4bit:
        settings["repository"] = repo
        settings["revision"] = revision
        settings["adaptive_memory"] = True
    memory_policy = (
        {"minFreePercent": 18, "maxInferenceSwapGrowthMiB": 384, "emergencySwapCeilingMiB": 2560,
         "cacheLimitMiB": cache_mib, "adaptive": True}
        if is_4bit
        else {"minFreePercent": 30, "maxSwapGrowthMiB": 512, "cacheLimitMiB": cache_mib}
    )
    value = {"id": f"voxtral-{language}", "version": "1.0.0", "backendVersion": BACKEND_VERSION,
             "name": "Voxtral Italiano" if italian else "Voxtral English", "language": language,
             "engine": ENGINE, "repository": repo, "revision": revision, "settings": settings,
             "quantization": "4-bit" if is_4bit else "6-bit", "sampling": {"temperature": .8, "top_k": 50, "top_p": .95},
             "memory": memory_policy,
             "verification": {"primary": "whisper-large-v3-turbo", "secondary": "qwen3-asr-0.6b-8bit",
                              "window": "immutable source chunk"},
             "recovery": {"maxChunks": 3, "attemptsPerChunk": 1, "batch": 1},
             "evidence": "Bilingual Voxtral candidate", "eligible": True}
    if use_low_mem:
        value["profileVariant"] = "low-memory-4bit" if is_4bit else "low-memory-6bit"
    return {**value, "fingerprint": digest(value)}


def profiles():
    return [profile(language) for language in ("it", "en")]


