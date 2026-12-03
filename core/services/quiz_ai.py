import httpx
import json
import re
import time
from dataclasses import dataclass

from django.conf import settings


class AiQuizGenerationError(Exception):
    """Raised when AI quiz generation cannot complete safely."""


@dataclass
class GeneratedQuiz:
    title: str
    description: str
    questions: list


QUESTION_MIN = 3
QUESTION_MAX = 30
VALID_DIFFICULTIES = {"EASY", "MEDIUM", "HARD"}
VALID_OPTIONS = {"A", "B", "C", "D"}


QUIZ_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "title": {"type": "string"},
        "description": {"type": "string"},
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "text": {"type": "string"},
                    "option_a": {"type": "string"},
                    "option_b": {"type": "string"},
                    "option_c": {"type": "string"},
                    "option_d": {"type": "string"},
                    "correct_option": {"type": "string", "enum": ["A", "B", "C", "D"]},
                    "source_snippet": {"type": "string"},
                },
                "required": [
                    "text",
                    "option_a",
                    "option_b",
                    "option_c",
                    "option_d",
                    "correct_option",
                    "source_snippet",
                ],
            },
        },
    },
    "required": ["title", "description", "questions"],
}


def normalize_question_count(value):
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = 10
    return max(QUESTION_MIN, min(QUESTION_MAX, count))


def normalize_difficulty(value):
    difficulty = (value or "MEDIUM").strip().upper()
    return difficulty if difficulty in VALID_DIFFICULTIES else "MEDIUM"


def extract_json_from_response(text):
    """Extract JSON from AI response that might be wrapped in markdown."""
    if not text:
        return None
    
    # Try to find JSON in markdown code blocks
    json_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL)
    if json_match:
        return json_match.group(1)
    
    # Try to find JSON object directly (between curly braces)
    json_match = re.search(r'(\{.*\})', text, re.DOTALL)
    if json_match:
        return json_match.group(1)
    
    return text


def normalize_generated_quiz(payload, requested_count):
    if not isinstance(payload, dict):
        raise AiQuizGenerationError("The AI response was not a valid quiz object.")

    title = str(payload.get("title") or "AI Generated Quiz").strip()[:200]
    description = str(payload.get("description") or "").strip()[:500]
    raw_questions = payload.get("questions")
    if not isinstance(raw_questions, list):
        raise AiQuizGenerationError("The AI response did not include questions.")

    questions = []
    seen_text = set()
    for raw in raw_questions:
        if not isinstance(raw, dict):
            continue
        text = str(raw.get("text") or "").strip()
        option_a = str(raw.get("option_a") or "").strip()
        option_b = str(raw.get("option_b") or "").strip()
        option_c = str(raw.get("option_c") or "").strip()
        option_d = str(raw.get("option_d") or "").strip()
        correct_option = str(raw.get("correct_option") or "").strip().upper()
        source_snippet = str(raw.get("source_snippet") or "").strip()

        text_key = " ".join(text.lower().split())
        if (
            not text
            or not option_a
            or not option_b
            or not option_c
            or not option_d
            or correct_option not in VALID_OPTIONS
            or text_key in seen_text
        ):
            continue

        seen_text.add(text_key)
        questions.append(
            {
                "text": text[:1000],
                "option_a": option_a[:255],
                "option_b": option_b[:255],
                "option_c": option_c[:255],
                "option_d": option_d[:255],
                "correct_option": correct_option,
                "source_snippet": source_snippet[:500],
            }
        )
        if len(questions) >= requested_count:
            break

    if len(questions) < QUESTION_MIN:
        raise AiQuizGenerationError(
            "The AI returned too few valid questions. Try a longer text-based PDF module."
        )

    return GeneratedQuiz(title=title, description=description, questions=questions)


def generate_quiz_from_text(module_title, module_text, question_count, difficulty, year_level):
    """Generate a quiz from module text using OpenRouter AI."""

    api_key = getattr(settings, "OPENROUTER_API_KEY", "")
    if not api_key:
        raise AiQuizGenerationError(
            "AI quiz generation is not configured yet. Please set OPENROUTER_API_KEY."
        )

    question_count = normalize_question_count(question_count)
    difficulty = normalize_difficulty(difficulty)
    model = getattr(settings, "AI_QUIZ_MODEL", "openai/gpt-4o-mini")

    prompt = f"""Create a multiple-choice quiz from the supplied module text only.

Rules:
- Use only the module text. Do not add outside facts.
- Generate exactly {question_count} questions when possible.
- Difficulty: {difficulty}.
- Target year level: Grade {year_level}.
- Each question must have exactly four options.
- Only one option must be correct.
- Include a short source_snippet copied or closely paraphrased from the module text.
- Keep wording clear for senior high school learners.

Module title: {module_title}

Module text:
{module_text}

IMPORTANT: Return your response as a valid JSON object with this exact structure:
{{
    "title": "Quiz title here",
    "description": "Quiz description here",
    "questions": [
        {{
            "text": "Question text",
            "option_a": "Option A",
            "option_b": "Option B",
            "option_c": "Option C",
            "option_d": "Option D",
            "correct_option": "A",
            "source_snippet": "Source text from module"
        }}
    ]
}}

Return ONLY the JSON, no other text."""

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
                    "You are a quiz generation assistant. Generate only valid JSON "
                    "that matches the requested schema. Do not include any additional "
                    "text outside the JSON."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.7,
        "max_tokens": 4000,
    }

    models_to_try = [
        model,
        "openai/gpt-4o-mini",
        "meta-llama/llama-3.2-3b-instruct:free",
        "microsoft/phi-3.5-mini-128k-instruct:free",
        "mistralai/mistral-7b-instruct:free",
    ]
    seen = set()
    models_to_try = [x for x in models_to_try if not (x in seen or seen.add(x))]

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
                response_payload.get("choices", [{}])[0]
                .get("message", {})
                .get("content")
            ) if isinstance(response_payload, dict) else None

            if not response_text:
                last_error = AiQuizGenerationError(
                    "AI returned no completion text."
                )
                continue

            json_text = extract_json_from_response(response_text)
            if not json_text:
                last_error = AiQuizGenerationError(
                    "AI returned a response but no valid JSON could be extracted."
                )
                continue

            payload = json.loads(json_text)
            return normalize_generated_quiz(payload, question_count)

        except httpx.HTTPStatusError as exc:
            last_error = exc
            status = exc.response.status_code
            body = exc.response.text or ""
            if status in (401, 403):
                raise AiQuizGenerationError(
                    "AI quiz generation authentication failed. Check the OPENROUTER_API_KEY."
                ) from exc
            if status == 404:
                last_error = AiQuizGenerationError(
                    f"The selected AI model '{model_attempt}' is not available on OpenRouter."
                )
                continue
            if status in (429, 500, 502, 503, 504):
                time.sleep(2)
                continue
            raise AiQuizGenerationError(
                f"AI quiz generation failed with status {status}: {body}"
            ) from exc
        except httpx.RequestError as exc:
            last_error = exc
            error_msg = str(exc).lower()
            if "winerror 10013" in error_msg or "access is denied" in error_msg:
                raise AiQuizGenerationError(
                    "AI quiz generation could not open a network socket. "
                    "On Windows, this usually means outbound access for Python is blocked by firewall or antivirus."
                ) from exc
            if "timeout" in error_msg or "connection" in error_msg or "connect" in error_msg:
                time.sleep(2)
                continue
            raise AiQuizGenerationError(
                f"AI quiz generation failed: {exc}"
            ) from exc
        except ValueError as exc:
            last_error = exc
            raise AiQuizGenerationError(
                "AI returned invalid JSON."
            ) from exc

    raise AiQuizGenerationError(
        f"All AI models failed. Last error: {last_error}"
    ) from last_error if last_error else None