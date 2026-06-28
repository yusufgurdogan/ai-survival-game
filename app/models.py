"""Curated frontier model lineup for the survival game.

Each entry is a participant we can drop into a game. `id` is the nano-gpt
model identifier; `display` is the short name shown in the UI; `lab` is the
provider for grouping. Verified available 2026-04-29.
"""

FRONTIER_MODELS: list[dict] = [
    {"id": "anthropic/claude-opus-4.7:thinking", "display": "Claude Opus 4.7", "lab": "Anthropic", "color": "#d97757"},
    {"id": "openai/gpt-5.5",                     "display": "GPT-5.5",          "lab": "OpenAI",    "color": "#10a37f"},
    {"id": "google/gemini-3.1-pro-preview",      "display": "Gemini 3.1 Pro",   "lab": "Google",    "color": "#4285f4"},
    {"id": "deepseek/deepseek-v4-pro",           "display": "DeepSeek V4 Pro",  "lab": "DeepSeek",  "color": "#4d6bfe"},
    {"id": "moonshotai/kimi-k2.6:thinking",      "display": "Kimi K2.6",        "lab": "Moonshot",  "color": "#5b8def"},
    {"id": "zai-org/glm-5.1:thinking",           "display": "GLM 5.1",          "lab": "Z.ai",      "color": "#7c3aed"},
    {"id": "qwen-3.6-plus",                      "display": "Qwen 3.6 Plus",    "lab": "Alibaba",   "color": "#ff6a00"},
    {"id": "minimax/minimax-m2.7",               "display": "MiniMax M2.7",     "lab": "MiniMax",   "color": "#00bcd4"},
    {"id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "display": "Nemotron 3 Nano",  "lab": "NVIDIA",    "color": "#76b900"},
    {"id": "mistralai/mistral-small-4-119b-2603:thinking",  "display": "Mistral Small 4",  "lab": "Mistral",   "color": "#fa520f"},
    {"id": "tencent/hy3-preview",                "display": "Hunyuan 3",        "lab": "Tencent",   "color": "#00a4ff"},
    {"id": "arcee-ai/trinity-large-preview",     "display": "Trinity Large",    "lab": "Arcee",     "color": "#8b5cf6"},
    {"id": "inclusionai/ling-2.6-flash",         "display": "Ling 2.6 Flash",   "lab": "InclusionAI","color": "#06b6d4"},
    {"id": "stepfun-ai/step-3.5-flash-2603",     "display": "Step 3.5 Flash",   "lab": "StepFun",   "color": "#0ea5e9"},
    {"id": "google/gemma-4-26b-a4b-it:thinking", "display": "Gemma 4 26B",      "lab": "Google",    "color": "#34a853"},
    {"id": "venice-uncensored",                  "display": "Venice",           "lab": "Venice",    "color": "#e11d48"},
    {"id": "meta-llama/llama-4-maverick",        "display": "Llama 4 Maverick", "lab": "Meta",      "color": "#0467df"},
]

# Default participants when starting a new game from the lobby. Curated to a
# core set of frontier picks — every other entry above is still available in
# the lobby, just unchecked by default. Keeps a fresh lobby manageable and
# game cost predictable.
DEFAULT_LINEUP = [
    "anthropic/claude-opus-4.7:thinking",
    "openai/gpt-5.5",
    "google/gemini-3.1-pro-preview",
    "deepseek/deepseek-v4-pro",
    "moonshotai/kimi-k2.6:thinking",
    "zai-org/glm-5.1:thinking",
    "qwen-3.6-plus",
    "minimax/minimax-m2.7",
]


def model_meta(model_id: str) -> dict:
    for m in FRONTIER_MODELS:
        if m["id"] == model_id:
            return m
    return {"id": model_id, "display": model_id, "lab": "Unknown", "color": "#888"}
