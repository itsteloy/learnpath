# AI Quiz Generation Implementation Plan

This plan describes how to add faculty-side AI quiz generation using uploaded text-based PDF lesson modules as the only source material.

## Goal

Faculty can select an uploaded PDF module, generate multiple-choice quiz questions from that PDF, review and edit the generated items, then save the result as a normal draft quiz.

Generated quizzes must reuse the existing `Quiz` and `Question` models so students continue using the current quiz-taking flow.

## Non-Negotiable Rules

1. Only uploaded PDF modules can be used as sources.
2. Only text-based PDFs are supported in the first version.
3. Scanned or image-only PDFs must be rejected with a clear message.
4. AI-generated quizzes must save as `DRAFT` by default.
5. Faculty must review/edit before publishing.
6. The AI must not generate questions from outside the uploaded module text.
7. Server-side validation must run before previewing or saving generated questions.

## Existing Code To Reuse

- `Lesson`
  - Use `lesson_type="PDF"` and `file_attachment` as the source module.
- `Quiz`
  - Store generated quiz metadata.
- `Question`
  - Store generated multiple-choice questions.
- `faculty_quizzes.html`
  - Replace the current static AI preview panel with a working generator UI.
- `faculty_quiz_create`
  - Reuse the same question JSON shape where possible.

## Proposed Files

### New Files

- `core/services/pdf_text.py`
  - Extract text from text-based PDFs.
  - Detect unreadable or image-only PDFs.

- `core/services/quiz_ai.py`
  - Build the AI prompt.
  - Call the AI provider.
  - Parse JSON.
  - Validate and normalize generated questions.

### Modified Files

- `core/views.py`
  - Add AI generation endpoint.
  - Add AI draft-save endpoint if we choose a separate save route.
  - Pass eligible PDF modules to `faculty_quizzes.html`.

- `core/urls.py`
  - Add faculty AI quiz routes.

- `core/templates/core/faculty_quizzes.html`
  - Replace static AI preview with real source/settings/preview controls.

- `ldm_learnpath/settings.py`
  - Add AI provider configuration through environment variables.

- `requirements.txt`
  - Add PDF extraction and AI SDK dependencies if no dependency file exists yet.

## Data Flow

1. Faculty opens `Faculty > Quizzes`.
2. Faculty switches to `AI-Based Mode`.
3. UI lists eligible PDF lessons for the selected subject.
4. Faculty selects:
   - source PDF module
   - number of questions
   - difficulty
   - time limit
5. Browser posts generation request to Django.
6. Django verifies faculty ownership/access to the selected lesson.
7. Django extracts text from the PDF.
8. Django rejects the file if text is too short or missing.
9. Django sends extracted text and generation settings to the AI service.
10. AI returns strict JSON.
11. Django validates and normalizes the JSON.
12. UI renders editable generated questions.
13. Faculty edits, removes, or adds questions.
14. Faculty saves as draft.
15. Django creates normal `Quiz` and `Question` records.

## Backend Design

### PDF Extraction

Use `PyMuPDF` if available:

```python
import fitz
```

Extraction behavior:

- Open the uploaded PDF from `lesson.file_attachment.path`.
- Extract text page by page.
- Join page text with page markers.
- Trim excessive whitespace.
- Limit the text sent to AI to a safe maximum size.

Validation rules:

- File must end with `.pdf`.
- Extracted text must contain at least 800 characters.
- Extracted text must contain enough alphabetic content.
- If extraction fails, return a user-friendly error.

### AI Prompt Contract

The AI must return JSON only:

```json
{
  "title": "Quiz title",
  "description": "Short quiz description",
  "questions": [
    {
      "text": "Question text",
      "option_a": "Option A",
      "option_b": "Option B",
      "option_c": "Option C",
      "option_d": "Option D",
      "correct_option": "A",
      "source_snippet": "Short supporting phrase from the module"
    }
  ]
}
```

Prompt requirements:

- Generate only from the supplied PDF text.
- Do not use outside knowledge.
- Use clear Grade 11/12 appropriate wording.
- Avoid trick questions.
- Make each question answerable from the module.
- Each item must have exactly four options.
- Only one option should be correct.
- Include a short `source_snippet` for faculty review.

### AI Output Validation

Before returning to the browser:

- Parse JSON safely.
- Require `questions` as a list.
- Require text plus A-D options.
- Require `correct_option` in `A`, `B`, `C`, or `D`.
- Drop incomplete questions.
- Remove duplicate question text.
- Cap output to requested count.
- Escape/render safely in the template.

## Frontend Design

Replace the current static AI panel with:

1. Source selector
   - PDF modules from the selected subject only.
   - Show title, subject, upload filename.

2. Generation settings
   - Question count, default `10`, min `3`, max `30`.
   - Difficulty: Easy, Medium, Hard.
   - Time limit.

3. Generate button
   - Disabled while generating.
   - Shows loading state.
   - Displays readable errors.

4. Editable preview
   - Same fields as the manual quiz builder.
   - Show source snippet under each generated item.
   - Allow remove/edit before saving.

5. Save as Draft button
   - Posts reviewed questions to the backend.
   - Creates `Quiz(status="DRAFT")`.

## Routes

Add:

```python
path(
    "faculty/quizzes/ai/generate/",
    views.faculty_ai_quiz_generate,
    name="faculty_ai_quiz_generate",
)
path(
    "faculty/quizzes/ai/save/",
    views.faculty_ai_quiz_save,
    name="faculty_ai_quiz_save",
)
```

Alternative: skip `faculty_ai_quiz_save` and populate the existing create quiz modal with generated questions. This is less backend work but slightly more frontend work.

## Environment Configuration

Use environment variables:

```text
OPENAI_API_KEY=...
AI_QUIZ_MODEL=...
```

Do not hardcode API keys in the repo.

If no API key is configured, the UI should show:

```text
AI quiz generation is not configured yet. Please set the API key.
```

## Dependency Plan

Add a dependency file if the project does not have one:

```text
Django
PyMuPDF
openai
```

Before adding versions, check currently installed versions in the local environment.

## Security And Access Control

- Require faculty login.
- Verify the selected lesson belongs to the logged-in faculty.
- Verify the selected lesson belongs to the currently selected subject.
- Never expose raw API keys to templates or JavaScript.
- Do not allow students to call generation endpoints.
- Limit extracted text size before AI submission.
- Rate-limit later if needed.

## Error Cases

Handle these clearly:

- No PDF modules found.
- Selected lesson is not a PDF.
- PDF file is missing.
- PDF text cannot be extracted.
- PDF appears scanned/image-only.
- AI provider is not configured.
- AI provider request fails.
- AI response is invalid JSON.
- AI returns too few valid questions.

## Implementation Phases

### Phase 1: Local Foundations

1. Add PDF extraction service.
2. Add AI quiz generation service.
3. Add unit-style checks for validation helpers where practical.
4. Confirm `python manage.py check` still passes.

### Phase 2: Backend Endpoints

1. Add eligible PDF module lookup in `faculty_quizzes`.
2. Add `faculty_ai_quiz_generate`.
3. Add `faculty_ai_quiz_save` or reuse existing quiz create route.
4. Add URL routes.
5. Validate permissions and source ownership.

### Phase 3: Faculty UI

1. Replace static AI module cards with real PDF module selector.
2. Wire generation settings.
3. Render generated editable questions.
4. Add loading/error states.
5. Save generated quiz as draft.

### Phase 4: Verification

1. Run `python manage.py check`.
2. Test with a valid text-based PDF.
3. Test with a scanned/image PDF.
4. Test with missing API key.
5. Test faculty cannot use another faculty member's module.
6. Confirm saved draft appears in existing quiz bank.
7. Confirm published draft can be taken by a student using the current quiz interface.

## Acceptance Criteria

- Faculty can generate a quiz from an uploaded text-based PDF module.
- The feature rejects non-PDF and image-only PDF sources.
- Generated questions are editable before saving.
- Saved generated quizzes are normal draft quizzes.
- No generated quiz is published automatically.
- Existing manual quiz creation still works.
- Student quiz-taking flow requires no changes.

## Recommended First Implementation Choice

Use a separate `faculty_ai_quiz_generate` endpoint for generation, then populate the existing create quiz form with generated questions. This keeps the database path simple because final saving can reuse the current `faculty_quiz_create` logic.
