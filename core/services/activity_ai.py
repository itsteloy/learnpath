import json
import re
import time
from dataclasses import dataclass

import httpx
from django.conf import settings

from core.services.quiz_ai import extract_json_from_response, normalize_difficulty


class AiActivityGenerationError(Exception):
    """Raised when AI HUMSS activity generation cannot complete safely."""


HUMSS_ACTIVITY_TYPES = (
    "MATCHING",
    "WORD_SCRAMBLE",
    "CATEGORIZATION",
    "SCENARIO_CHALLENGE",
)

# Per-type (default, minimum, maximum) item counts for AI generation.
# These mirror the limits enforced by the manual activity parsers in views.py,
# tightened where the manual flow allows very small activities.
_ACTIVITY_COUNT_SPECS = {
    "MATCHING": (8, 3, 15),
    "WORD_SCRAMBLE": (8, 3, 20),
    "CATEGORIZATION": (12, 4, 20),
    "SCENARIO_CHALLENGE": (1, 1, 1),
}

MATCHING_LEFT_MAX_LEN = 200
MATCHING_RIGHT_MAX_LEN = 300
WORD_HINT_MAX_LEN = 200
CATEGORY_ITEM_MAX_LEN = 160
CATEGORY_NAME_MAX_LEN = 60
SCENARIO_TEXT_MAX_LEN = 2000
SCENARIO_QUESTION_MAX_LEN = 500
SCENARIO_OPTION_MAX_LEN = 300
TOPIC_MAX_LEN = 200


@dataclass
class GeneratedActivity:
    title: str
    description: str
    instructions: str
    activity_type: str
    difficulty: str
    year_level: str
    item_count: int
    payload: dict


def normalize_activity_type(value):
    activity_type = (value or "").strip().upper()
    if activity_type not in HUMSS_ACTIVITY_TYPES:
        raise AiActivityGenerationError(
            "AI activity generation is available for HUMSS Matching Type, "
            "Word Scramble, Categorization, and Scenario Challenge only."
        )
    return activity_type


def normalize_item_count(activity_type, value):
    default, minimum, maximum = _ACTIVITY_COUNT_SPECS[activity_type]
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = default
    return max(minimum, min(maximum, count))


def normalize_category_count(value, item_count=None):
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = 3
    count = max(2, min(6, count))
    if item_count:
        # Keep at least two items available per category.
        count = min(count, max(2, int(item_count) // 2))
    return count


def normalize_topic(value):
    topic = re.sub(r"\s+", " ", str(value or "")).strip()
    return topic[:TOPIC_MAX_LEN]


def _key(value):
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _text(value, max_len=None):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:max_len] if max_len else text


def _source_snippet(value):
    return _text(value, 500)


def _envelope(payload, activity_type):
    if not isinstance(payload, dict):
        raise AiActivityGenerationError("The AI response was not a valid activity object.")
    title = _text(payload.get("title"), 200) or "AI Generated Activity"
    description = _text(payload.get("description"), 500)
    instructions = _text(payload.get("instructions"), 1000)
    return title, description, instructions


def _too_few(activity_type, valid, minimum, noun):
    raise AiActivityGenerationError(
        f"The AI returned only {valid} valid {noun} for this {activity_type.replace('_', ' ').title()} "
        f"activity (needs at least {minimum}). Try a longer or more focused PDF module."
    )


def normalize_matching_payload(payload, requested_count):
    pairs = []
    seen_left, seen_right = set(), set()
    raw_pairs = payload.get("pairs") if isinstance(payload, dict) else None
    if not isinstance(raw_pairs, list):
        raise AiActivityGenerationError("The AI response did not include matching pairs.")
    for raw in raw_pairs:
        if not isinstance(raw, dict):
            continue
        left = _text(raw.get("left"))
        right = _text(raw.get("right"))
        if not left or not right:
            continue
        if len(left) > MATCHING_LEFT_MAX_LEN or len(right) > MATCHING_RIGHT_MAX_LEN:
            continue
        if _key(left) in seen_left or _key(right) in seen_right:
            continue
        seen_left.add(_key(left))
        seen_right.add(_key(right))
        pairs.append(
            {
                "left": left,
                "right": right,
                "source_snippet": _source_snippet(raw.get("source_snippet")),
            }
        )
        if len(pairs) >= requested_count:
            break
    if len(pairs) < 3:
        _too_few("MATCHING", len(pairs), 3, "matching pairs")
    return {"pairs": pairs}, len(pairs)


def normalize_word_scramble_payload(payload, requested_count):
    words = []
    seen = set()
    raw_words = payload.get("words") if isinstance(payload, dict) else None
    if not isinstance(raw_words, list):
        raise AiActivityGenerationError("The AI response did not include words.")
    for raw in raw_words:
        if not isinstance(raw, dict):
            continue
        answer = _text(raw.get("answer"))
        if not answer.isalpha() or not 2 <= len(answer) <= 30:
            continue
        if _key(answer) in seen:
            continue
        seen.add(_key(answer))
        words.append(
            {
                "answer": answer,
                "hint": _text(raw.get("hint"), WORD_HINT_MAX_LEN),
                "source_snippet": _source_snippet(raw.get("source_snippet")),
            }
        )
        if len(words) >= requested_count:
            break
    if len(words) < 3:
        _too_few("WORD_SCRAMBLE", len(words), 3, "scramble words")
    return {"words": words}, len(words)


def normalize_categorization_payload(payload, requested_count, requested_categories):
    if not isinstance(payload, dict):
        raise AiActivityGenerationError("The AI response was not a valid categorization object.")

    raw_categories = payload.get("categories")
    categories = []
    category_lookup = {}
    if isinstance(raw_categories, list):
        for raw in raw_categories:
            category = _text(raw)
            if not category or len(category) > CATEGORY_NAME_MAX_LEN:
                continue
            if _key(category) in category_lookup:
                continue
            category_lookup[_key(category)] = category
            categories.append(category)
    categories = categories[:requested_categories] if requested_categories else categories[:6]
    category_lookup = {_key(c): c for c in categories}

    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        raise AiActivityGenerationError("The AI response did not include categorization items.")

    items = []
    seen_items = set()
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        text = _text(raw.get("text"))
        category = category_lookup.get(_key(raw.get("category")))
        if not text or not category:
            continue
        if len(text) > CATEGORY_ITEM_MAX_LEN:
            continue
        if _key(text) in seen_items:
            continue
        seen_items.add(_key(text))
        items.append(
            {
                "text": text,
                "category": category,
                "source_snippet": _source_snippet(raw.get("source_snippet")),
            }
        )
        if len(items) >= requested_count:
            break

    # Require at least two items per category; drop singleton categories.
    counts = {}
    for item in items:
        counts[item["category"]] = counts.get(item["category"], 0) + 1
    kept_categories = [c for c in categories if counts.get(c, 0) >= 2]
    items = [item for item in items if item["category"] in kept_categories]

    if len(kept_categories) < 2 or len(items) < 4:
        _too_few("CATEGORIZATION", len(items), 4, "categorization items")
    return {"categories": kept_categories, "items": items}, len(items)


def _normalize_scenario_options(raw_options):
    options = []
    seen = set()
    if isinstance(raw_options, list):
        for index, raw in enumerate(raw_options):
            if isinstance(raw, dict):
                option_id = _text(raw.get("id")).upper() or "ABCD"[index]
                text = _text(raw.get("text"))
            else:
                option_id = "ABCD"[index] if index < 4 else ""
                text = _text(raw)
            if not option_id or option_id not in "ABCD" or not text:
                continue
            if len(text) > SCENARIO_OPTION_MAX_LEN or _key(text) in seen:
                continue
            if any(option["id"] == option_id for option in options):
                continue
            seen.add(_key(text))
            options.append({"id": option_id, "text": text})
    elif isinstance(raw_options, dict):
        for key in ("A", "B", "C", "D"):
            text = _text(raw_options.get(key) or raw_options.get(key.lower()))
            if text and len(text) <= SCENARIO_OPTION_MAX_LEN and _key(text) not in seen:
                seen.add(_key(text))
                options.append({"id": key, "text": text})
    options.sort(key=lambda option: option["id"])
    return options


def normalize_scenario_payload(payload, requested_count=None):
    if not isinstance(payload, dict):
        raise AiActivityGenerationError("The AI response was not a valid scenario object.")
    scenario = _text(payload.get("scenario"))
    question = _text(payload.get("question"))
    if not scenario or len(scenario) > SCENARIO_TEXT_MAX_LEN:
        raise AiActivityGenerationError("The AI returned an invalid scenario. Try again or choose another module.")
    if not question or len(question) > SCENARIO_QUESTION_MAX_LEN:
        raise AiActivityGenerationError("The AI returned an invalid scenario question. Try again or choose another module.")
    options = _normalize_scenario_options(payload.get("options"))
    if len(options) != 4:
        raise AiActivityGenerationError(
            "The AI returned a scenario without exactly four valid options. Try generating again."
        )
    correct_option = _text(payload.get("correct_option")).upper()
    if correct_option not in {option["id"] for option in options}:
        raise AiActivityGenerationError("The AI returned a scenario with an invalid correct answer.")
    result = {
        "scenario": scenario,
        "question": question,
        "options": options,
        "correct_option": correct_option,
        "source_snippet": _source_snippet(payload.get("source_snippet")),
    }
    return result, 1


_NORMALIZERS = {
    "MATCHING": normalize_matching_payload,
    "WORD_SCRAMBLE": normalize_word_scramble_payload,
}


def normalize_generated_activity(payload, activity_type, requested_count, requested_categories=3):
    activity_type = normalize_activity_type(activity_type)
    title, description, instructions = _envelope(
        payload if isinstance(payload, dict) else {}, activity_type
    )
    if activity_type == "CATEGORIZATION":
        body, item_count = normalize_categorization_payload(
            payload, requested_count, requested_categories
        )
    elif activity_type == "SCENARIO_CHALLENGE":
        body, item_count = normalize_scenario_payload(payload, requested_count)
    else:
        body, item_count = _NORMALIZERS[activity_type](payload, requested_count)
    if not instructions:
        instructions = _default_instructions(activity_type)
    return {
        "title": title,
        "description": description,
        "instructions": instructions,
        "activity_type": activity_type,
        "item_count": item_count,
        "payload": body,
    }


def _default_instructions(activity_type):
    return {
        "MATCHING": "Match each item on the left with its correct match on the right.",
        "WORD_SCRAMBLE": "Unscramble each word using the letters and hint provided.",
        "CATEGORIZATION": "Sort each item into its correct category.",
        "SCENARIO_CHALLENGE": "Read the scenario and choose the best answer.",
    }.get(activity_type, "")


_TYPE_GUIDANCE = {
    "MATCHING": """Generate matching pairs:
- "pairs": list of {"left", "right", "source_snippet"}.
- Terms/definitions, people/events, or concepts/examples taken directly from the module.
- Left max 200 characters, right max 300 characters. Every left and every right must be unique.""",
    "WORD_SCRAMBLE": """Generate word scramble terms:
- "words": list of {"answer", "hint", "source_snippet"}.
- Each answer must be ONE alphabetic word of 2-30 letters (no spaces, hyphens, apostrophes, or numbers) taken from the module.
- Each hint is a short definition/clue (max 200 characters) that does NOT contain the answer word.""",
    "CATEGORIZATION": """Generate categorization items:
- "categories": list of 2-6 category names (max 60 characters each), mutually exclusive.
- "items": list of {"text", "category", "source_snippet"}; each item's category must exactly match one entry in "categories".
- Provide at least two items per category. Item max 160 characters.""",
    "SCENARIO_CHALLENGE": """Generate exactly ONE scenario challenge:
- "scenario" (max 2000 characters): a realistic HUMSS situation grounded in the module.
- "question" (max 500 characters): what the student should do/decide.
- "options": exactly FOUR plausible options [{"id": "A", "text": ...}, ...] (max 300 characters each).
- "correct_option": the single best option letter (A-D). Others must be clearly inferior but plausible.
- Include one top-level "source_snippet" supporting the correct answer.""",
}

_TYPE_EXAMPLES = {
    "MATCHING": '{"pairs": [{"left": "Term", "right": "Definition", "source_snippet": "..."}]}',
    "WORD_SCRAMBLE": '{"words": [{"answer": "democracy", "hint": "Rule by the people", "source_snippet": "..."}]}',
    "CATEGORIZATION": '{"categories": ["Category 1", "Category 2"], "items": [{"text": "Item", "category": "Category 1", "source_snippet": "..."}]}',
    "SCENARIO_CHALLENGE": '{"scenario": "...", "question": "...", "options": [{"id": "A", "text": "..."}], "correct_option": "A", "source_snippet": "..."}',
}


def _build_prompt(
    module_title,
    module_text,
    activity_type,
    item_count,
    category_count,
    difficulty,
    year_level,
    topic,
):
    if activity_type == "SCENARIO_CHALLENGE":
        count_instruction = "Generate exactly 1 scenario with exactly 4 options."
    elif activity_type == "CATEGORIZATION":
        count_instruction = (
            f"Generate about {item_count} items across exactly {category_count} categories, "
            "with at least two items per category."
        )
    elif activity_type == "MATCHING":
        count_instruction = f"Generate exactly {item_count} matching pairs when possible (minimum 3, maximum 15)."
    else:
        count_instruction = f"Generate exactly {item_count} scramble words when possible (minimum 3, maximum 20)."

    grade_guidance = (
        "Use foundational definitions and direct applications appropriate for Grade 11 learners."
        if str(year_level) == "11"
        else "Use analysis, cause-and-effect, and evaluation appropriate for Grade 12 learners."
    )
    topic_section = ""
    if topic:
        topic_section = (
            f"\nFocus topic: \"{topic}\"\n"
            "Use the focus topic ONLY to select which part of the module text to draw from. "
            "It is not a source of facts. If the module does not cover the focus topic, use the "
            "closest related material actually present in the module text.\n"
        )

    return f"""Create a HUMSS {activity_type.replace('_', ' ')} activity from the supplied module text only.

Rules:
- Use only the module text. Do not add outside facts.
- {count_instruction}
- Difficulty: {difficulty}. Target year level: Grade {year_level}. {grade_guidance}
- Include a short source_snippet for each item, copied or closely paraphrased from the module text.
- Keep wording clear for senior high school learners. Avoid trick items.
{topic_section}
{_TYPE_GUIDANCE[activity_type]}

Module title: {module_title}

Module text:
{module_text}

IMPORTANT: Return your response as a valid JSON object with this exact structure:
{{
    "title": "Activity title here",
    "description": "Short activity description here",
    "instructions": "What students should do",
    ... type-specific fields ... e.g. {_TYPE_EXAMPLES[activity_type]}
}}

Return ONLY the JSON, no other text."""


def _max_tokens_for(activity_type, item_count):
    if activity_type == "SCENARIO_CHALLENGE":
        return 2500
    return max(2500, min(6000, 2000 + item_count * 250))


def generate_activity_from_text(
    module_title,
    module_text,
    activity_type,
    item_count,
    difficulty,
    year_level,
    category_count=3,
    topic="",
):
    """Generate a validated HUMSS activity payload from module text using OpenRouter AI."""

    activity_type = normalize_activity_type(activity_type)
    difficulty = normalize_difficulty(difficulty)
    item_count = normalize_item_count(activity_type, item_count)
    if activity_type == "CATEGORIZATION":
        category_count = normalize_category_count(category_count, item_count)
    topic = normalize_topic(topic)

    api_key = getattr(settings, "OPENROUTER_API_KEY", "")
    if not api_key:
        raise AiActivityGenerationError(
            "AI activity generation is not configured yet. Please set OPENROUTER_API_KEY."
        )

    configured_model = (
        getattr(settings, "AI_ACTIVITY_MODEL", "") or getattr(settings, "AI_QUIZ_MODEL", "")
    ) or "openai/gpt-4o-mini"

    prompt = _build_prompt(
        module_title,
        module_text,
        activity_type,
        item_count,
        category_count,
        difficulty,
        year_level,
        topic,
    )

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": getattr(settings, "OPENROUTER_REFERRER", "http://localhost:8000"),
        "X-Title": getattr(settings, "OPENROUTER_APP_NAME", "Django Quiz App"),
    }
    request_body = {
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are an activity generation assistant for senior high school. "
                    "Generate only valid JSON that matches the requested structure. "
                    "Do not include any additional text outside the JSON."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.5,
        "max_tokens": _max_tokens_for(activity_type, item_count),
    }

    models_to_try = [
        configured_model,
        "openai/gpt-4o-mini",
        "meta-llama/llama-3.2-3b-instruct:free",
        "microsoft/phi-3.5-mini-128k-instruct:free",
        "mistralai/mistral-7b-instruct:free",
    ]
    seen = set()
    models_to_try = [m for m in models_to_try if not (m in seen or seen.add(m))]

    last_error = None
    for model_attempt in models_to_try:
        try:
            response = httpx.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers=headers,
                json={**request_body, "model": model_attempt},
                timeout=60.0,
                follow_redirects=True,
                trust_env=False,
            )
            response.raise_for_status()
            response_payload = response.json()
            response_text = (
                response_payload.get("choices", [{}])[0].get("message", {}).get("content")
                if isinstance(response_payload, dict)
                else None
            )
            if not response_text:
                last_error = AiActivityGenerationError("AI returned no completion text.")
                continue
            json_text = extract_json_from_response(response_text)
            if not json_text:
                last_error = AiActivityGenerationError(
                    "AI returned a response but no valid JSON could be extracted."
                )
                continue
            payload = json.loads(json_text)
            normalized = normalize_generated_activity(
                payload, activity_type, item_count, category_count
            )
            return GeneratedActivity(
                title=normalized["title"],
                description=normalized["description"],
                instructions=normalized["instructions"],
                activity_type=activity_type,
                difficulty=difficulty,
                year_level=str(year_level),
                item_count=normalized["item_count"],
                payload=normalized["payload"],
            )
        except AiActivityGenerationError as exc:
            # A well-formed response that fails type validation should fall
            # through to the next model rather than failing immediately.
            last_error = exc
            continue
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            body = exc.response.text or ""
            if status in (401, 403):
                raise AiActivityGenerationError(
                    "AI activity generation authentication failed. Check the OPENROUTER_API_KEY."
                ) from exc
            if status == 404:
                last_error = AiActivityGenerationError(
                    f"The selected AI model '{model_attempt}' is not available on OpenRouter."
                )
                continue
            if status in (429, 500, 502, 503, 504):
                last_error = exc
                time.sleep(2)
                continue
            raise AiActivityGenerationError(
                f"AI activity generation failed with status {status}: {body}"
            ) from exc
        except httpx.RequestError as exc:
            last_error = exc
            error_msg = str(exc).lower()
            if "winerror 10013" in error_msg or "access is denied" in error_msg:
                raise AiActivityGenerationError(
                    "AI activity generation could not open a network socket. "
                    "On Windows, this usually means outbound access for Python is blocked by firewall or antivirus."
                ) from exc
            if "timeout" in error_msg or "connection" in error_msg or "connect" in error_msg:
                time.sleep(2)
                continue
            raise AiActivityGenerationError(f"AI activity generation failed: {exc}") from exc
        except ValueError as exc:
            raise AiActivityGenerationError("AI returned invalid JSON.") from exc

    raise AiActivityGenerationError(
        f"All AI models failed. Last error: {last_error}"
    ) from last_error if last_error else None
