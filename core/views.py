"""
core/views.py
=============
Full dynamic views for the LDM Learn Path platform.
"""

import json
import logging
import math
import random
import re
import secrets
import smtplib
import uuid
from collections import defaultdict
from io import BytesIO
from datetime import datetime, time as dt_time, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from xml.sax.saxutils import escape
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import FileResponse, HttpResponse, HttpResponseRedirect, JsonResponse
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.cache import never_cache
from django.db import models, transaction
from django.db.models import Count, Q, Sum
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import BadHeaderError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.utils import timezone
from core.realtime import get_realtime_version
from core.career_recommendations import build_career_recommendations, build_academic_vibe
from core.services.pdf_text import PdfTextExtractionError, extract_text_from_pdf
from core.services.quiz_ai import (
    AiQuizGenerationError,
    generate_quiz_from_text,
    normalize_difficulty,
    normalize_question_count,
)
from core.services.activity_ai import (
    HUMSS_ACTIVITY_TYPES as AI_HUMSS_ACTIVITY_TYPES,
    AiActivityGenerationError,
    generate_activity_from_text,
    normalize_activity_type as normalize_ai_activity_type,
)
from core.models import User, PasswordResetToken, StudentProfile
from core.models import (
    User,
    StudentProfile,
    FacultyProfile,
    AcademicYear,
    Section,
    SubjectContainer,
    Lesson,
    LessonDocumentView,
    LessonProgress,
    LessonQuickCheckAttempt,
    LessonQuickCheckQuestion,
    Quiz,
    Question,
    QuizAttempt,
    QuizAttemptAnswer,
    QuizSession,
    InteractiveActivity,
    ActivitySubmission,
    MatchingSession,
    PhaserGameSession,
    Notification,
    STRAND_CHOICES,
    STRAND_HUMSS,
    STRAND_STEM,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
logger = logging.getLogger(__name__)
MAX_VIDEO_SIZE_MB = 100
ALLOWED_VIDEO_TYPES = ["video/mp4", "video/webm", "video/ogg"]
MAX_DIAGRAM_FILE_MB = 100
MAX_ACTIVITY_FILE_MB = 12
MATCHING_MIN_PAIRS = 3
MATCHING_MAX_PAIRS = 15
MATCHING_LEFT_MAX_LEN = 200
MATCHING_RIGHT_MAX_LEN = 300
MATCHING_DEFAULT_TIME_LIMIT_SECONDS = 600
MATCHING_DEFAULT_LIVES = 5
WORD_SCRAMBLE_MAX_WORDS = 20
PHASER_ACTIVITY_TYPES = (
    "WORD_SCRAMBLE",
    "CATEGORIZATION",
    "SCENARIO_CHALLENGE",
    "EQUATION_PUZZLE",
    "NUMBER_PATTERN",
    "LABEL_DIAGRAM",
    "SCIENTIFIC_CLASSIFICATION",
    "GRAPH_INTERPRETATION",
)
STEM_ACTIVITY_TYPES = (
    "EQUATION_PUZZLE",
    "NUMBER_PATTERN",
    "LABEL_DIAGRAM",
    "SCIENTIFIC_CLASSIFICATION",
    "GRAPH_INTERPRETATION",
)
HUMSS_AI_ACTIVITY_TYPES = AI_HUMSS_ACTIVITY_TYPES
LESSON_DOCUMENT_MIN_VIEW_SECONDS = 60
SESSION_ACADEMIC_YEAR_KEY = "selected_academic_year_id"
SESSION_WORKING_STRAND_KEY = "selected_working_strand"


def _is_restricted_faculty_strand_user(user):
    return bool(
        user
        and user.is_authenticated
        and user.is_faculty
        and not user.is_superuser
    )


def _faculty_assigned_strands(user):
    if not user or not user.is_authenticated:
        return []
    assigned_strands = set(
        Section.objects.filter(
            Q(adviser__user=user) | Q(subject_teachers__user=user)
        )
        .values_list("strand", flat=True)
        .distinct()
    )
    return [
        value for value, _label in STRAND_CHOICES if value in assigned_strands
    ]


def get_active_academic_year():
    """Return the school-wide active AcademicYear (creates defaults if needed)."""
    return AcademicYear.get_active()


def get_request_academic_year(request):
    """
    Resolve the Academic Year for this request.

    Faculty/admin may override via session selector; students use the school-wide
    active year so their experience stays consistent.
    """
    AcademicYear.ensure_defaults()
    user = getattr(request, "user", None)
    can_override = bool(
        user
        and user.is_authenticated
        and (getattr(user, "is_faculty", False) or user.is_staff or user.is_superuser)
    )
    if can_override:
        selected_id = request.session.get(SESSION_ACADEMIC_YEAR_KEY)
        if selected_id:
            selected = AcademicYear.objects.filter(id=selected_id).first()
            if selected:
                if not selected.is_active:
                    request.session.pop(SESSION_ACADEMIC_YEAR_KEY, None)
                    return get_active_academic_year()
                return selected
    return get_active_academic_year()


def set_request_academic_year(request, academic_year_id):
    """Persist a faculty/admin Academic Year selection in the session."""
    ay = AcademicYear.objects.filter(id=academic_year_id).first()
    if not ay:
        return None
    if not ay.is_active:
        return None
    request.session[SESSION_ACADEMIC_YEAR_KEY] = ay.id
    return ay


def _academic_year_context(request):
    AcademicYear.ensure_defaults()
    current = get_request_academic_year(request)
    active = get_active_academic_year()
    return {
        "academic_years": AcademicYear.objects.all(),
        "current_academic_year": current,
        "active_academic_year": active,
        "academic_year_label": current.label if current else "",
    }


def _safe_redirect_target(request, fallback_name="index"):
    candidate = (request.POST.get("next") or request.GET.get("next") or "").strip()
    if not candidate:
        referer = request.META.get("HTTP_REFERER", "")
        if referer:
            candidate = referer
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return reverse(fallback_name)


@login_required
@require_POST
def select_academic_year(request):
    """Session-scoped Academic Year switch for faculty and portal admins."""
    user = request.user
    can_switch = getattr(user, "is_faculty", False) or user.is_staff or user.is_superuser
    if not can_switch:
        messages.error(request, "You cannot change the Academic Year.")
        return redirect(_safe_redirect_target(request))

    year_id = request.POST.get("academic_year_id")
    requested = AcademicYear.objects.filter(id=year_id).first()
    if requested is not None and not requested.is_active:
        messages.error(request, "That Academic Year is inactive. Set it as active first.")
    else:
        ay = set_request_academic_year(request, year_id)
        if not ay:
            messages.error(request, "Selected Academic Year was not found.")
        else:
            messages.success(request, f"Working Academic Year set to {ay.label}.")

    fallback = "faculty_dashboard"
    if user.is_staff or user.is_superuser:
        fallback = "admin_portal"
    return redirect(_safe_redirect_target(request, fallback_name=fallback))


def get_request_working_strand(request):
    """Faculty/admin working strand from session; students use their profile strand."""
    user = getattr(request, "user", None)
    if (
        user
        and user.is_authenticated
        and getattr(user, "is_student", False)
        and not (getattr(user, "is_faculty", False) or user.is_staff or user.is_superuser)
    ):
        try:
            strand = user.student_profile.strand
            if strand in {value for value, _label in STRAND_CHOICES}:
                return strand
        except StudentProfile.DoesNotExist:
            pass
        return STRAND_HUMSS

    can_override = bool(
        user
        and user.is_authenticated
        and (getattr(user, "is_faculty", False) or user.is_staff or user.is_superuser)
    )
    if can_override:
        if _is_restricted_faculty_strand_user(user):
            available_strands = _faculty_assigned_strands(user)
            selected = request.session.get(SESSION_WORKING_STRAND_KEY)
            if selected in available_strands:
                return selected
            if available_strands:
                request.session[SESSION_WORKING_STRAND_KEY] = available_strands[0]
                return available_strands[0]
            request.session.pop(SESSION_WORKING_STRAND_KEY, None)
            return ""

        selected = request.session.get(SESSION_WORKING_STRAND_KEY)
        if selected in {value for value, _label in STRAND_CHOICES}:
            return selected
    return STRAND_HUMSS


def set_request_working_strand(request, strand):
    if strand not in {value for value, _label in STRAND_CHOICES}:
        return None
    request.session[SESSION_WORKING_STRAND_KEY] = strand
    return strand


def _working_strand_context(request):
    current = get_request_working_strand(request)
    if _is_restricted_faculty_strand_user(request.user):
        available_strands = _faculty_assigned_strands(request.user)
    else:
        available_strands = [value for value, _label in STRAND_CHOICES]
    return {
        "strand_choices": STRAND_CHOICES,
        "available_working_strands": available_strands,
        "working_strand": current,
        "current_working_strand": current,
    }


@login_required
@require_POST
def select_working_strand(request):
    """Session-scoped working strand switch for faculty and portal admins."""
    user = request.user
    can_switch = getattr(user, "is_faculty", False) or user.is_staff or user.is_superuser
    if not can_switch:
        messages.error(request, "You cannot change the working strand.")
        return redirect(_safe_redirect_target(request))

    strand = (request.POST.get("strand") or "").strip()
    valid_strands = {value for value, _label in STRAND_CHOICES}
    if strand not in valid_strands:
        messages.error(request, "Selected strand was not found.")
    elif (
        _is_restricted_faculty_strand_user(user)
        and strand not in _faculty_assigned_strands(user)
    ):
        messages.error(
            request,
            "No active class assignment is available for that strand.",
        )
    else:
        selected_strand = set_request_working_strand(request, strand)
        if selected_strand:
            messages.success(request, f"Working strand set to {selected_strand}.")

    fallback = "faculty_dashboard"
    if user.is_staff or user.is_superuser:
        fallback = "admin_portal"
    return redirect(_safe_redirect_target(request, fallback_name=fallback))


# XP needed to fill the level bar to 100% / advance one level.
STUDENT_XP_MAX = 10000

# Companion pets awarded as students climb the XP ladder. Each tier requires
# more XP than the last and unlocks a progressively stronger companion.
# `tier` is a stable 1-based identifier persisted on StudentProfile so we know
# which "new companion" celebrations have already been shown.
STUDENT_PET_TIERS = [
    {
        "tier": 1,
        "key": "nova",
        "name": "Nova",
        "species": "Owl",
        "rarity": "Common",
        "xp_required": 10000,
        "ability_name": "Wisdom Boost",
        "tagline": "A wise companion for reaching full XP mastery!",
        "emoji": "\U0001f989",
        "image": "core/img/pets/nova_owl.png",
    },
    {
        "tier": 2,
        "key": "blaze",
        "name": "Blaze",
        "species": "Fox",
        "rarity": "Rare",
        "xp_required": 30000,
        "ability_name": "Ember Rush",
        "tagline": "A fiery fox whose speed pushes you through every quest!",
        "emoji": "\U0001f98a",
        "image": "core/img/pets/blaze_fox.png",
    },
    {
        "tier": 3,
        "key": "titan",
        "name": "Titan",
        "species": "Drake",
        "rarity": "Legendary",
        "xp_required": 60000,
        "ability_name": "Storm Roar",
        "tagline": "A legendary drake, forged from relentless dedication!",
        "emoji": "\U0001f409",
        "image": "core/img/pets/titan_drake.png",
    },
]


def _student_pet_tier_for_xp(xp):
    """Return the highest companion tier dict unlocked at this XP, or None."""
    unlocked = [t for t in STUDENT_PET_TIERS if xp >= t["xp_required"]]
    return unlocked[-1] if unlocked else None


def _student_next_pet_tier_for_xp(xp):
    """Return the next locked companion tier dict after this XP, or None."""
    locked = [t for t in STUDENT_PET_TIERS if xp < t["xp_required"]]
    return locked[0] if locked else None


@require_GET
def realtime_state(request):
    response = JsonResponse(
        {
            "version": get_realtime_version(),
            "authenticated": request.user.is_authenticated,
        }
    )
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


def _is_portal_admin(user):
    return user.is_authenticated and (user.is_staff or user.is_superuser)


def _redirect_after_login(url_name):
    """Redirect after successful login using POST-redirect-GET semantics."""
    return HttpResponseRedirect(reverse(url_name), status=303)


def _send_notification_email(subject, message, recipient):
    """Send an SMTP-backed notification if the recipient has an email address."""
    if not recipient:
        return
    send_mail(
        subject,
        message,
        getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@localhost"),
        [recipient],
        fail_silently=True,
    )


def _student_display_name(user):
    return user.get_full_name().strip() or user.first_name or user.username


def _send_admission_email(profile, decision, reason=""):
    """Send the required SMTP admission notice. Raises if SMTP delivery fails."""
    recipient = (profile.user.email or "").strip()
    if not recipient:
        raise ValueError("The student does not have a registered email address.")
    try:
        validate_email(recipient)
    except ValidationError as exc:
        raise ValueError(
            f"The student's registered email address is invalid: {recipient}"
        ) from exc

    student_name = _student_display_name(profile.user)
    greeting = f"Dear {student_name},"

    if decision == "approve":
        subject = "LDM Learn Path admission approved"
        body = (
            f"{greeting}\n\n"
            "We are pleased to inform you that your LDM Learn Path registration "
            "has been approved. You may now log in using your registered LRN "
            "number and password.\n\n"
            "Welcome to LDM Learn Path.\n\n"
            "Sincerely,\n"
            "LDM Learn Path Administration"
        )
    else:
        subject = "LDM Learn Path admission not approved"
        body = (
            f"{greeting}\n\n"
            "Thank you for submitting your LDM Learn Path registration. After "
            "review, we regret to inform you that your registration/admission was "
            "not approved at this time."
        )
        if reason:
            body += f"\n\nReason: {reason}"
        body += (
            "\n\nFor questions or clarification, please contact the school "
            "administrator.\n\n"
            "Respectfully,\n"
            "LDM Learn Path Administration"
        )

    send_mail(
        subject,
        body,
        getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@localhost"),
        [recipient],
        fail_silently=False,
    )


def _send_new_registration_admin_email(request, user, profile):
    """Notify the admin inbox that a new student registration is pending."""
    recipient = (getattr(settings, "ADMIN_NOTIFICATION_EMAIL", "") or "").strip()
    if not recipient:
        return

    student_name = _student_display_name(user)
    section_label = (
        str(profile.section)
        if getattr(profile, "section_id", None)
        else "Unassigned"
    )
    portal_url = request.build_absolute_uri(reverse("admin_portal"))
    subject = "New LDM Learn Path registration pending review"
    body = (
        "A new student registration has been submitted and is awaiting review.\n\n"
        f"Name: {student_name}\n"
        f"LRN: {user.username}\n"
        f"Email: {user.email or '—'}\n"
        f"Year level: Grade {profile.year_level}\n"
        f"Section: {section_label}\n"
        f"Strand: {profile.strand or 'HUMSS'}\n\n"
        f"Review pending admissions here:\n{portal_url}\n"
    )

    try:
        send_mail(
            subject,
            body,
            getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@localhost"),
            [recipient],
            fail_silently=False,
        )
    except (BadHeaderError, smtplib.SMTPException, OSError):
        logger.exception(
            "Failed to send new-registration admin email for LRN %s",
            user.username,
        )


def _notify_admins_new_registration(student_user, student_profile):
    """Create in-app notifications for all admin (staff/superuser) users."""
    admin_users = User.objects.filter(
        models.Q(is_staff=True) | models.Q(is_superuser=True)
    )
    if not admin_users.exists():
        return

    portal_url = reverse("admin_portal")
    section_label = (
        str(student_profile.section)
        if getattr(student_profile, "section_id", None)
        else "Unassigned"
    )
    student_name = _student_display_name(student_user)
    message = (
        f"{student_name} (LRN: {student_user.username}) applied for "
        f"Grade {student_profile.year_level} - {section_label}"
    )

    for admin in admin_users:
        _create_notification(
            user=admin,
            title="New Student Registration",
            message=message,
            url=portal_url,
            icon="bi-person-plus-fill",
        )


def _redirect_back(request, fallback_name):
    target = request.POST.get("next") or request.META.get("HTTP_REFERER") or ""
    if target and url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        parts = urlsplit(target)
        query = [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key != "open"
        ]
        return redirect(
            urlunsplit(
                (
                    parts.scheme,
                    parts.netloc,
                    parts.path,
                    urlencode(query),
                    parts.fragment,
                )
            )
        )
    return redirect(fallback_name)


def _create_notification(user, title, message="", url="", icon="bi-bell-fill"):
    if not user:
        return None
    return Notification.objects.create(
        user=user,
        title=title[:160],
        message=message[:255],
        url=url[:255],
        icon=icon[:60],
    )


def _notification_context(user):
    if not user.is_authenticated:
        return {"notifications": [], "unread_notification_count": 0}
    return {
        "notifications": user.notifications.all()[:6],
        "unread_notification_count": user.notifications.filter(is_read=False).count(),
    }


def _students_for_content(item):
    year_level = getattr(item, "target_year_level", "ALL")
    sections = item.sections.all()
    students = StudentProfile.objects.filter(section__in=sections).select_related(
        "user"
    )
    if year_level in ("11", "12"):
        students = students.filter(year_level=year_level)
    return students.distinct()


def _notify_students_for_content(item, title, message, url, icon):
    for profile in _students_for_content(item):
        _create_notification(profile.user, title, message, url, icon)


def _notify_faculty_for_student_work(faculty_profile, title, message, url, icon):
    if faculty_profile:
        _create_notification(faculty_profile.user, title, message, url, icon)


def _student_subject_url(view_name, subject):
    if not subject:
        return reverse(view_name)
    return (
        f"{reverse(view_name)}?grade={subject.year_level}"
        f"&quarter={subject.quarter}&subject={subject.id}"
    )


def _content_available_message(item, subject=None):
    """Student-facing message that includes the curriculum subject when known."""
    subject = subject or getattr(item, "subject", None)
    title = getattr(item, "title", "") or "Content"
    if subject and getattr(subject, "name", None):
        return f"{title} is now available in {subject.name}."
    return f"{title} is now available."


def _faculty_subject_url(view_name, subject):
    if not subject:
        return reverse(view_name)
    return (
        f"{reverse(view_name)}?grade={subject.year_level}"
        f"&quarter={subject.quarter}&subject={subject.id}"
    )


# Diagram uploads: SVG/XML/PDF/images/videos (animated diagrams)
def _diagram_extension_ok(name):
    if not name:
        return False
    lower = name.lower()
    return lower.endswith(
        (
            ".svg",
            ".xml",
            ".pdf",
            ".png",
            ".jpg",
            ".jpeg",
            ".gif",
            ".webp",
            ".mp4",
            ".webm",
            ".ogg",
        )
    )


def _apply_diagram_upload(lesson, uploaded):
    """
    Route diagram upload to uploaded_video (animated video) or file_attachment (SVG/XML/PDF/image).
    Clears the opposite field when one is set. Returns error message string or None.
    """
    if not uploaded:
        return "Please upload a diagram or media file (SVG, XML, PDF, image, or video)."

    max_bytes = MAX_DIAGRAM_FILE_MB * 1024 * 1024
    if uploaded.size > max_bytes:
        return f"File must be under {MAX_DIAGRAM_FILE_MB} MB."

    name = (uploaded.name or "").lower()
    ct = (uploaded.content_type or "").lower()

    is_video = ct in ALLOWED_VIDEO_TYPES or name.endswith((".mp4", ".webm", ".ogg"))
    if is_video:
        if ct not in ALLOWED_VIDEO_TYPES and not name.endswith(
            (".mp4", ".webm", ".ogg")
        ):
            return "For video diagrams, use MP4, WEBM, or OGG."
        lesson.uploaded_video = uploaded
        lesson.file_attachment = None
        return None

    if not _diagram_extension_ok(uploaded.name):
        return "Allowed types: SVG, XML, PDF, PNG, JPEG, GIF, WebP, or video (MP4/WEBM/OGG)."

    lesson.file_attachment = uploaded
    lesson.uploaded_video = None
    return None


# Timed quiz: server grace after ends_at before locking answers to session-only merge
QUIZ_SUBMIT_GRACE_SECONDS = 40
QUIZ_MAX_MISTAKES = 5
QUIZ_META_WRONG_QIDS = "_wrong_qids"
QUIZ_META_MISTAKE_COUNT = "_mistake_count"
QUIZ_META_WRONG_OPTIONS = "_wrong_options"


def _public_quiz_answers(raw_answers):
    """Return only question-id answers, excluding session metadata keys."""
    out = {}
    for k, v in dict(raw_answers or {}).items():
        if str(k).startswith("_"):
            continue
        out[str(k)] = v
    return out


def _quiz_wrong_qids(raw_answers):
    wrong = dict(raw_answers or {}).get(QUIZ_META_WRONG_QIDS, [])
    if not isinstance(wrong, list):
        return []
    return [str(qid) for qid in wrong]


def _quiz_mistake_count(raw_answers):
    """Total wrong attempts (each miss costs health, including retries on same question)."""
    raw = dict(raw_answers or {}).get(QUIZ_META_MISTAKE_COUNT, 0)
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0


def _quiz_wrong_options(raw_answers):
    """Map of question_id -> list of option letters already tried and wrong."""
    raw = dict(raw_answers or {}).get(QUIZ_META_WRONG_OPTIONS, {})
    if not isinstance(raw, dict):
        return {}
    out = {}
    for qid, letters in raw.items():
        if not isinstance(letters, (list, tuple)):
            continue
        cleaned = []
        for letter in letters:
            s = str(letter or "").strip().upper()[:1]
            if s in ("A", "B", "C", "D") and s not in cleaned:
                cleaned.append(s)
        if cleaned:
            out[str(qid)] = cleaned
    return out


def _quiz_session_answer_feedback(session, quiz):
    """Build per-question feedback for answers already locked in the session.

    Only final (correctly locked) answers are included. Wrong retries are not
    stored as final answers, so their correct option is never leaked here.
    """
    answers = _public_quiz_answers(session.answers_json)
    if not answers:
        return {}

    questions_by_id = {str(question.id): question for question in quiz.questions.all()}
    feedback = {}
    for qid, selected in answers.items():
        question = questions_by_id.get(str(qid))
        if not question or selected not in ("A", "B", "C", "D"):
            continue
        is_correct = selected == question.correct_option
        if not is_correct:
            # Stale wrong finals should not reveal the key on resume.
            feedback[str(qid)] = {
                "is_correct": False,
                "selected_answer": selected,
            }
            continue
        feedback[str(qid)] = {
            "is_correct": True,
            "selected_answer": selected,
            "correct_option": question.correct_option,
        }
    return feedback


def _post_answers_from_request(request, questions):
    """Extract q_<id> -> letter from POST."""
    out = {}
    for q in questions:
        key = f"q_{q.id}"
        val = (request.POST.get(key) or "").strip().upper()[:1]
        if val in ("A", "B", "C", "D"):
            out[str(q.id)] = val
    return out


def _merge_quiz_answers(session_answers, post_answers, *, deadline_passed):
    """If deadline passed, ignore POST tampering and use saved session answers only."""
    base = _public_quiz_answers(session_answers)
    if deadline_passed:
        return base
    merged = {**base}
    for k, v in (post_answers or {}).items():
        if v in ("A", "B", "C", "D", ""):
            merged[str(k)] = v
    return merged


def _create_attempt_from_merged_answers(profile, quiz, questions, merged):
    """Create QuizAttempt + QuizAttemptAnswer rows and award XP. Caller must ensure no duplicate attempt."""
    score = 0
    total = len(questions)
    attempt = QuizAttempt.objects.create(
        student=profile,
        quiz=quiz,
        total_questions=total,
    )
    for question in questions:
        chosen = (merged.get(str(question.id)) or "").strip().upper()[:1]
        if chosen not in ("A", "B", "C", "D"):
            chosen = ""
        is_correct = bool(chosen) and (chosen == question.correct_option)
        if is_correct:
            score += 1
        QuizAttemptAnswer.objects.create(
            attempt=attempt,
            question=question,
            chosen_option=chosen,
            is_correct=is_correct,
        )
    xp_earned = int(quiz.xp_reward * (score / max(total, 1)))
    attempt.score = score
    attempt.xp_earned = xp_earned
    attempt.save(update_fields=["score", "xp_earned"])
    profile.xp += xp_earned
    profile.save(update_fields=["xp"])
    _sync_student_progression(profile)
    return attempt


def _finalize_quiz_session(profile, quiz, session, merged_answers):
    """
    Create attempt from merged answers, mark session submitted. Idempotent if session not ACTIVE.
    Returns (attempt, created_bool) or (existing_attempt, False).
    """
    if session.status != QuizSession.STATUS_ACTIVE:
        att = (
            session.attempt
            or QuizAttempt.objects.filter(student=profile, quiz=quiz).first()
        )
        return att, False

    if QuizAttempt.objects.filter(student=profile, quiz=quiz).exists():
        att = QuizAttempt.objects.filter(student=profile, quiz=quiz).first()
        session.status = QuizSession.STATUS_SUBMITTED
        session.attempt = att
        session.submitted_at = timezone.now()
        session.save(update_fields=["status", "attempt", "submitted_at"])
        return att, False

    questions = list(quiz.questions.all())
    attempt = _create_attempt_from_merged_answers(
        profile, quiz, questions, merged_answers
    )
    now = timezone.now()
    session.status = QuizSession.STATUS_SUBMITTED
    session.attempt = attempt
    session.answers_json = merged_answers
    session.submitted_at = now
    session.save(update_fields=["status", "attempt", "answers_json", "submitted_at"])
    _notify_faculty_for_student_work(
        quiz.faculty,
        "Quiz completed",
        f"{profile.user.get_full_name() or profile.user.username} completed {quiz.title}.",
        _faculty_subject_url("faculty_submissions", quiz.subject),
        "bi-patch-check-fill",
    )
    return attempt, True


def _sync_student_progression(profile):
    """Recompute level from XP.

    Every STUDENT_XP_MAX XP earned fills the level bar and advances one level
    (10,000 -> level 2, 20,000 -> level 3, and so on); the bar then resets to
    0% and counts back up toward the next cumulative milestone. Companion pet
    tiers (see STUDENT_PET_TIERS) are derived from XP on the fly elsewhere, so
    they don't need to be persisted here.
    """
    new_level = profile.xp // STUDENT_XP_MAX + 1
    if new_level != profile.level:
        profile.level = new_level
        profile.save(update_fields=["level"])


def get_student_context(request):
    """Shared context for authenticated student views."""
    context = {}
    if request.user.is_authenticated and request.user.is_student:
        user = request.user
        try:
            profile = user.student_profile
            display_name = (
                f"{user.first_name} {user.last_name}".strip()
                or user.first_name
                or user.username
            )
            first_name = display_name.split()[0] if display_name else user.username
            _sync_student_progression(profile)
            xp_in_level = profile.xp % STUDENT_XP_MAX
            current_pet_tier = _student_pet_tier_for_xp(profile.xp)
            next_pet_tier = _student_next_pet_tier_for_xp(profile.xp)
            current_tier_num = current_pet_tier["tier"] if current_pet_tier else 0
            pet_just_unlocked = current_tier_num > profile.pet_highest_tier_seen
            context.update(
                {
                    "student_user": user,
                    "student_full_name": display_name,
                    "student_first_name": first_name,
                    "student_id": user.username,
                    "student_section": profile.section.name if profile.section else "",
                    "student_strand": profile.strand,
                    "student_year_level": profile.year_level,
                    "student_xp": profile.xp,
                    "student_xp_max": STUDENT_XP_MAX,
                    "student_xp_in_level": xp_in_level,
                    "student_level_xp_target": STUDENT_XP_MAX,
                    "student_next_level_xp_total": profile.level * STUDENT_XP_MAX,
                    "student_level": profile.level,
                    "student_profile": profile,
                    "student_pet": current_pet_tier,
                    "student_pet_tiers": STUDENT_PET_TIERS,
                    "student_next_pet_tier": next_pet_tier,
                    "student_pet_unlocked": bool(current_pet_tier),
                    "show_pet_reward_modal": pet_just_unlocked,
                }
            )
            context.update(_notification_context(user))
            if pet_just_unlocked and current_pet_tier:
                messages.success(
                    request,
                    f"New companion unlocked! {current_pet_tier['name']} the "
                    f"{current_pet_tier['species']} has joined you for reaching "
                    f"{current_pet_tier['xp_required']} XP!",
                )
        except StudentProfile.DoesNotExist:
            display_name = (
                f"{user.first_name} {user.last_name}".strip()
                or user.first_name
                or user.username
            )
            context["student_full_name"] = display_name
            context["student_first_name"] = display_name.split()[0]
            context.update(_notification_context(user))
    context.update(_academic_year_context(request))
    context.update(_working_strand_context(request))
    return context


def get_faculty_context(request):
    """Shared context for authenticated faculty views."""
    context = {}
    if request.user.is_authenticated and (request.user.is_faculty):
        user = request.user
        full_name = (
            f"{user.first_name} {user.last_name}".strip()
            or user.first_name
            or user.username
        )
        first_name = full_name.split()[0] if full_name else user.username
        try:
            profile = user.faculty_profile
            context.update(
                {
                    "faculty_user": user,
                    "faculty_profile": profile,
                    "faculty_name": full_name,
                    "faculty_first_name": first_name,
                    "faculty_employee_id": profile.employee_id,
                    "faculty_department": profile.department,
                    "faculty_instructor_badge": profile.instructor_badge,
                    "faculty_sections": profile.assigned_sections,
                }
            )
            context.update(_notification_context(user))
        except FacultyProfile.DoesNotExist:
            context.update(
                {
                    "faculty_name": full_name,
                    "faculty_first_name": first_name,
                }
            )
            context.update(_notification_context(user))
    context.update(_academic_year_context(request))
    context.update(_working_strand_context(request))
    return context


def _validate_video_url(url):
    """Return True if URL is a recognised YouTube or Google Drive video link."""
    yt = re.search(r"(?:youtube\.com/watch\?v=|youtu\.be/)([\w-]+)", url)
    gd = re.search(r"drive\.google\.com/file/d/([\w-]+)", url)
    return bool(yt or gd)


def _get_student_xp_metrics(user):
    """Compute dynamic XP metrics for student-facing pages."""
    metrics = {
        "xp_from_lessons": 0,
        "xp_from_quizzes": 0,
        "xp_from_activities": 0,
        "xp_total_gained": 0,
        "xp_recent_7_days": 0,
    }
    if not (user.is_authenticated and user.is_student):
        return metrics

    try:
        profile = user.student_profile
    except StudentProfile.DoesNotExist:
        return metrics

    lesson_xp = (
        LessonProgress.objects.filter(student=profile).aggregate(
            total=Sum("lesson__xp_reward")
        )["total"]
        or 0
    )
    quiz_xp = (
        QuizAttempt.objects.filter(student=profile).aggregate(total=Sum("xp_earned"))[
            "total"
        ]
        or 0
    )
    activity_xp = (
        ActivitySubmission.objects.filter(student=profile).aggregate(
            total=Sum("xp_awarded")
        )["total"]
        or 0
    )
    since = timezone.now() - timedelta(days=7)
    recent_lesson_xp = (
        LessonProgress.objects.filter(
            student=profile, completed_at__gte=since
        ).aggregate(total=Sum("lesson__xp_reward"))["total"]
        or 0
    )
    recent_quiz_xp = (
        QuizAttempt.objects.filter(student=profile, completed_at__gte=since).aggregate(
            total=Sum("xp_earned")
        )["total"]
        or 0
    )
    recent_activity_xp = (
        ActivitySubmission.objects.filter(
            student=profile, created_at__gte=since
        ).aggregate(total=Sum("xp_awarded"))["total"]
        or 0
    )

    metrics["xp_from_lessons"] = lesson_xp
    metrics["xp_from_quizzes"] = quiz_xp
    metrics["xp_from_activities"] = activity_xp
    metrics["xp_total_gained"] = lesson_xp + quiz_xp + activity_xp
    metrics["xp_recent_7_days"] = (
        recent_lesson_xp + recent_quiz_xp + recent_activity_xp
    )
    return metrics


def _get_student_activity_heatmap(profile, days=30):
    """
    Build a day-by-day activity heatmap for the last N calendar days.

    A day counts as active if the student completed a lesson, finished a quiz,
    or submitted an interactive activity that day.
    """
    today = timezone.localdate()
    start = today - timedelta(days=days - 1)
    counts = {start + timedelta(days=offset): 0 for offset in range(days)}

    if profile is not None:
        start_dt = timezone.make_aware(datetime.combine(start, dt_time.min))

        for completed_at in LessonProgress.objects.filter(
            student=profile, completed_at__gte=start_dt
        ).values_list("completed_at", flat=True):
            day = timezone.localtime(completed_at).date()
            if day in counts:
                counts[day] += 1

        for completed_at in QuizAttempt.objects.filter(
            student=profile, completed_at__gte=start_dt
        ).values_list("completed_at", flat=True):
            day = timezone.localtime(completed_at).date()
            if day in counts:
                counts[day] += 1

        for created_at in ActivitySubmission.objects.filter(
            student=profile, created_at__gte=start_dt
        ).values_list("created_at", flat=True):
            day = timezone.localtime(created_at).date()
            if day in counts:
                counts[day] += 1

    cells = []
    for day in sorted(counts.keys()):
        count = counts[day]
        if count <= 0:
            level = 0
            color = "#ebedf0"
        elif count == 1:
            level = 1
            color = "#9be9a8"
        elif count == 2:
            level = 2
            color = "#40c463"
        else:
            level = 3
            color = "#216e39"
        cells.append(
            {
                "date": day,
                "count": count,
                "level": level,
                "color": color,
                "label": day.strftime("%b %d, %Y"),
            }
        )

    active_days = sum(1 for cell in cells if cell["count"] > 0)
    return {
        "heatmap_days": days,
        "heatmap_cells": cells,
        "heatmap_active_days": active_days,
    }


def _normalize_quiz_status(raw_status):
    """Normalize UI status input to valid Quiz.STATUS_CHOICES values."""
    value = (raw_status or "").strip().upper()
    if value in ("ACTIVE", "DRAFT"):
        return value
    # Checkbox values can come as "on" from some browsers/forms.
    if value == "ON":
        return "ACTIVE"
    return "DRAFT"


def _get_faculty_target_sections(fp, section_ids, year_level, strand=None):
    """Return handled sections selected for a faculty-authored item."""
    selected_ids = [
        section_id for section_id in section_ids if str(section_id).isdigit()
    ]
    if selected_ids:
        sections = Section.objects.filter(
            Q(adviser=fp) | Q(subject_teachers=fp),
            id__in=selected_ids,
        ).distinct()
    else:
        sections = fp.assigned_sections

    if year_level in ("11", "12"):
        sections = sections.filter(year_level=year_level)
    if strand in (STRAND_HUMSS, STRAND_STEM):
        sections = sections.filter(strand=strand)

    return sections


def _get_selected_faculty_target_sections(fp, section_ids, year_level, strand=None):
    """Return explicitly selected handled sections; empty means invalid."""
    selected_ids = [
        section_id for section_id in section_ids if str(section_id).isdigit()
    ]
    if not selected_ids:
        return Section.objects.none()
    sections = Section.objects.filter(
        Q(adviser=fp) | Q(subject_teachers=fp),
        id__in=selected_ids,
    ).distinct()
    if year_level in ("11", "12"):
        sections = sections.filter(year_level=year_level)
    if strand in (STRAND_HUMSS, STRAND_STEM):
        sections = sections.filter(strand=strand)
    return sections


def _curriculum_subjects_for_faculty(fp, academic_year=None, strand=None):
    if not fp or strand not in {value for value, _label in STRAND_CHOICES}:
        return SubjectContainer.objects.none()
    if academic_year is None:
        academic_year = get_active_academic_year()
    qs = (
        SubjectContainer.objects.filter(is_archived=False)
        .filter(Q(assigned_faculty=fp) | Q(assigned_faculty__isnull=True))
        .distinct()
        .order_by("year_level", "quarter", "sort_order", "name")
    )
    if academic_year is not None:
        qs = qs.filter(academic_year=academic_year)
    return qs.filter(strand=strand)


def _curriculum_subjects_for_student(profile, academic_year=None):
    if not profile:
        return SubjectContainer.objects.none()
    if academic_year is None:
        academic_year = get_active_academic_year()
    qs = SubjectContainer.objects.filter(
        is_archived=False,
        year_level=profile.year_level,
        strand=profile.strand or STRAND_HUMSS,
    ).order_by("quarter", "sort_order", "name")
    if academic_year is not None:
        qs = qs.filter(academic_year=academic_year)
    return qs


def _lesson_has_content(lesson):
    if lesson.lesson_type in ("VIDEO_YOUTUBE", "VIDEO_DRIVE"):
        return bool(lesson.video_url)
    if lesson.lesson_type == "VIDEO_UPLOAD":
        return bool(lesson.uploaded_video)
    if lesson.lesson_type in ("PDF", "SLIDES", "DIAGRAM"):
        return bool(lesson.file_attachment or lesson.uploaded_video)
    return False


def _quick_check_data_from_post(request):
    questions = []
    for idx in range(1, 3):
        questions.append(
            {
                "text": (request.POST.get(f"quick_check_{idx}_text") or "").strip(),
                "option_a": (
                    request.POST.get(f"quick_check_{idx}_option_a") or ""
                ).strip(),
                "option_b": (
                    request.POST.get(f"quick_check_{idx}_option_b") or ""
                ).strip(),
                "option_c": (
                    request.POST.get(f"quick_check_{idx}_option_c") or ""
                ).strip(),
                "option_d": (
                    request.POST.get(f"quick_check_{idx}_option_d") or ""
                ).strip(),
                "correct_option": (
                    request.POST.get(f"quick_check_{idx}_correct_option") or ""
                )
                .strip()
                .upper(),
                "order": idx - 1,
            }
        )
    return questions


def _quick_check_error(questions):
    for idx, question in enumerate(questions, start=1):
        required_values = [
            question["text"],
            question["option_a"],
            question["option_b"],
            question["option_c"],
            question["option_d"],
        ]
        if not all(required_values):
            return f"Quick Check {idx} must include a question and four answer options."
        if question["correct_option"] not in {"A", "B", "C", "D"}:
            return f"Please select the correct answer for Quick Check {idx}."
    return ""


def _save_lesson_quick_checks(lesson, questions):
    lesson.quick_check_questions.all().delete()
    LessonQuickCheckQuestion.objects.bulk_create(
        [
            LessonQuickCheckQuestion(
                lesson=lesson,
                text=question["text"],
                option_a=question["option_a"],
                option_b=question["option_b"],
                option_c=question["option_c"],
                option_d=question["option_d"],
                correct_option=question["correct_option"],
                order=question["order"],
            )
            for question in questions
        ]
    )


def _student_passed_lesson_quick_check(profile, lesson):
    if lesson.lesson_type != "PDF":
        return True
    if not lesson.quick_check_questions.exists():
        return True
    return LessonQuickCheckAttempt.objects.filter(
        student=profile,
        lesson=lesson,
        passed=True,
    ).exists()


def _lesson_requires_document_view(lesson):
    return bool(lesson.file_attachment) and lesson.lesson_type == "PDF"


def _student_verified_lesson_document(profile, lesson):
    if not _lesson_requires_document_view(lesson):
        return True
    return LessonDocumentView.objects.filter(
        student=profile,
        lesson=lesson,
        reached_end=True,
        viewed_seconds__gte=LESSON_DOCUMENT_MIN_VIEW_SECONDS,
    ).exists()


def _normalize_match_text(value):
    """Case- and whitespace-insensitive comparison key for matching items."""
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _matching_pairs_from_config(activity):
    """Return the validated matching pairs stored on an activity."""
    config = activity.activity_config if isinstance(activity.activity_config, dict) else {}
    raw_pairs = config.get("pairs") or []
    if not isinstance(raw_pairs, list):
        return []
    pairs = []
    for pair in raw_pairs:
        if not isinstance(pair, dict):
            continue
        left = str(pair.get("left") or "").strip()
        right = str(pair.get("right") or "").strip()
        if not left or not right:
            continue
        pair_id = str(pair.get("id") or "").strip()
        if not pair_id:
            # Keep IDs stable for legacy configs that predate stored pair IDs.
            pair_id = uuid.uuid5(
                uuid.NAMESPACE_URL, f"matching:{left}\x00{right}"
            ).hex
        pairs.append({"id": pair_id, "left": left, "right": right})
    return pairs


def _parse_matching_pairs(post_data):
    """Validate faculty matching-pair inputs. Returns (pairs, error)."""
    lefts = post_data.getlist("matching_left")
    rights = post_data.getlist("matching_right")
    pairs = []
    seen_left = set()
    seen_right = set()

    for index in range(max(len(lefts), len(rights))):
        left = (lefts[index] if index < len(lefts) else "").strip()
        right = (rights[index] if index < len(rights) else "").strip()
        if not left and not right:
            continue
        if not left or not right:
            return None, "Each matching row needs both a left item and a right match."
        if len(left) > MATCHING_LEFT_MAX_LEN:
            return (
                None,
                f"Matching items must be {MATCHING_LEFT_MAX_LEN} characters or fewer.",
            )
        if len(right) > MATCHING_RIGHT_MAX_LEN:
            return (
                None,
                f"Matching answers must be {MATCHING_RIGHT_MAX_LEN} characters or fewer.",
            )

        left_key = _normalize_match_text(left)
        right_key = _normalize_match_text(right)
        if left_key in seen_left:
            return None, f'Duplicate left item: "{left}".'
        if right_key in seen_right:
            return None, f'Duplicate right match: "{right}".'
        seen_left.add(left_key)
        seen_right.add(right_key)
        pairs.append({"id": uuid.uuid4().hex, "left": left, "right": right})

    if len(pairs) < MATCHING_MIN_PAIRS:
        return None, f"Add at least {MATCHING_MIN_PAIRS} matching pairs."
    if len(pairs) > MATCHING_MAX_PAIRS:
        return None, f"Use at most {MATCHING_MAX_PAIRS} matching pairs."
    return pairs, None


def _matching_payload(activity):
    """Build the student-facing matching data without exposing the mapping."""
    pairs = _matching_pairs_from_config(activity)
    left_items = [{"id": pair["id"], "text": pair["left"]} for pair in pairs]
    right_items = [pair["right"] for pair in pairs]
    if len(right_items) > 1:
        rng = random.SystemRandom()
        for _ in range(20):
            rng.shuffle(right_items)
            # Avoid leaving a right answer directly opposite its own term.
            if all(
                right_items[index] != pairs[index]["right"]
                for index in range(len(pairs))
            ):
                break
    return {"pairs": pairs, "left_items": left_items, "right_items": right_items}


def _matching_settings(activity):
    config = activity.activity_config if isinstance(activity.activity_config, dict) else {}
    try:
        time_limit = max(60, int(config.get("time_limit_seconds", MATCHING_DEFAULT_TIME_LIMIT_SECONDS)))
    except (TypeError, ValueError):
        time_limit = MATCHING_DEFAULT_TIME_LIMIT_SECONDS
    try:
        lives = max(1, int(config.get("lives", MATCHING_DEFAULT_LIVES)))
    except (TypeError, ValueError):
        lives = MATCHING_DEFAULT_LIVES
    return time_limit, lives


def _extract_matching_answers(activity, submitted):
    """Normalize submitted matches into {pair_id: right} for answered pairs only.

    Returns (answered, invalid) where invalid flags a non-empty right value
    that is not one of the activity's right items.
    """
    pairs = _matching_pairs_from_config(activity)
    correct_ids = {pair["id"] for pair in pairs}
    valid_rights = {_normalize_match_text(pair["right"]) for pair in pairs}
    items = []
    if isinstance(submitted, dict):
        items = list(submitted.items())
    elif isinstance(submitted, list):
        for item in submitted:
            if isinstance(item, dict):
                items.append((item.get("left_id"), item.get("right")))
    answered = {}
    invalid = False
    for left_id, right in items:
        left_id = str(left_id or "").strip()
        if left_id not in correct_ids:
            continue
        right = str(right or "")
        if not _normalize_match_text(right):
            continue
        if _normalize_match_text(right) not in valid_rights:
            invalid = True
            continue
        answered[left_id] = right
    return answered, invalid


def _grade_matching_answers(activity, answered):
    """Grade (possibly partial) matching answers.

    Returns (score, total, results, matched_rows); matched_rows contains
    answered pairs only, results covers every pair.
    """
    pairs = _matching_pairs_from_config(activity)
    results = {}
    matched_rows = []
    score = 0
    for pair in pairs:
        if pair["id"] not in answered:
            results[pair["id"]] = False
            continue
        chosen = answered.get(pair["id"])
        is_correct = _normalize_match_text(chosen) == _normalize_match_text(pair["right"])
        results[pair["id"]] = is_correct
        if is_correct:
            score += 1
        matched_rows.append(
            {
                "left": pair["left"],
                "right": pair["right"],
                "chosen": chosen or "",
                "correct": is_correct,
            }
        )
    return score, len(pairs), results, matched_rows


def _finalize_matching_session(profile, activity, session, *, timed_out, score, total, results, matched_rows):
    """Record a matching session's graded answers exactly once.

    Pre-existing submissions (practice replays) are never overwritten.
    Returns a dict describing the outcome for the caller.
    """
    now = timezone.now()
    xp_for_score = int(activity.xp_reward * (score / max(total, 1)))
    outcome = {
        "submission": None,
        "created_submission": False,
        "xp_awarded": 0,
        "score": score,
        "total": total,
        "results": results,
        "status": session.status,
        "lives_remaining": session.lives_remaining,
        "already_finalized": False,
    }
    notify = False
    with transaction.atomic():
        locked = MatchingSession.objects.select_for_update().get(pk=session.pk)
        outcome["lives_remaining"] = locked.lives_remaining
        if locked.status != MatchingSession.STATUS_ACTIVE:
            outcome["already_finalized"] = True
            outcome["status"] = locked.status
            outcome["submission"] = locked.submission
            if locked.submission is not None:
                outcome["score"] = locked.submission.score
                outcome["total"] = locked.submission.max_score or total
            session.status = locked.status
            return outcome
        sub, created = ActivitySubmission.objects.select_for_update().get_or_create(
            student=profile,
            activity=activity,
            defaults={"response_text": "", "xp_awarded": 0},
        )
        outcome["submission"] = sub
        if created:
            outcome["created_submission"] = True
            sub.answers_json = {
                "matches": matched_rows,
                "score": score,
                "total": total,
                "timed_out": bool(timed_out),
                "answered_count": len(matched_rows),
            }
            sub.score = score
            sub.max_score = total
            sub.response_text = (
                f"Timed out (timer ended) — Matching: {score}/{total} pairs correct "
                f"({len(matched_rows)} answered)."
                if timed_out
                else f"Submitted Matching: {score}/{total} pairs correct."
            )
            if xp_for_score > 0 and sub.xp_awarded == 0:
                profile.xp = (profile.xp or 0) + xp_for_score
                profile.save(update_fields=["xp"])
                _sync_student_progression(profile)
                sub.xp_awarded = xp_for_score
                outcome["xp_awarded"] = xp_for_score
            sub.save()
            notify = True
        if not MatchingSession.objects.filter(submission=sub).exclude(pk=locked.pk).exists():
            locked.submission = sub
        locked.status = (
            MatchingSession.STATUS_EXPIRED if timed_out else MatchingSession.STATUS_COMPLETED
        )
        locked.completed_at = now
        locked.save(update_fields=["status", "completed_at", "submission"])
        session.status = locked.status
        outcome["status"] = locked.status
    if notify:
        _notify_faculty_for_student_work(
            activity.faculty,
            "Activity submitted" if not timed_out else "Activity timed out",
            (
                f"{profile.user.get_full_name() or profile.user.username} "
                f"{'timed out on' if timed_out else 'submitted'} "
                f"{activity.title} ({score}/{total})."
            ),
            _faculty_subject_url("faculty_submissions", activity.subject),
            "bi-file-earmark-check-fill",
        )
    return outcome


def _expire_matching_session(profile, activity, session):
    """Finalize an ACTIVE matching session whose timer has ended.

    Grades only the answers progressively saved on the session.
    Returns the finalize outcome, or None if the session was not expirable.
    """
    if not session or session.status != MatchingSession.STATUS_ACTIVE:
        return None
    if timezone.now() < session.ends_at:
        return None
    saved = session.answers_json if isinstance(session.answers_json, dict) else {}
    answered, _invalid = _extract_matching_answers(activity, saved.get("matches"))
    score, total, results, matched_rows = _grade_matching_answers(activity, answered)
    if total < 1:
        session.status = MatchingSession.STATUS_EXPIRED
        session.save(update_fields=["status"])
        return None
    return _finalize_matching_session(
        profile, activity, session, timed_out=True,
        score=score, total=total, results=results, matched_rows=matched_rows,
    )


def _phaser_clean_answers(activity, payload):
    """Keep only valid, answered Phaser entries from a client payload.

    The result uses the same shape the Phaser client submits, so it can be
    stored on the session and graded later with allow_partial=True.
    """
    if not isinstance(payload, dict):
        return {}
    config = activity.activity_config if isinstance(activity.activity_config, dict) else {}
    atype = activity.activity_type
    cleaned = {}
    if atype == "WORD_SCRAMBLE":
        words = _word_scramble_entries(config)
        valid_ids = {
            str(word.get("id") or f"word-{index + 1}")
            for index, word in enumerate(words)
        }
        submitted = payload.get("answers")
        answers = {}
        if isinstance(submitted, dict):
            for word_id, answer in submitted.items():
                answer = str(answer or "").strip()
                if str(word_id) in valid_ids and answer:
                    answers[str(word_id)] = answer
        if not answers:
            single = str(payload.get("answer") or "").strip()
            if single and len(words) == 1:
                answers[str(words[0].get("id") or "word-1")] = single
        if answers:
            cleaned["answers"] = answers
    elif atype in ("CATEGORIZATION", "SCIENTIFIC_CLASSIFICATION"):
        items = config.get("items") or []
        valid_ids = {str(item.get("id") or "") for item in items if isinstance(item, dict)}
        categories = {
            _normalize_match_text(category)
            for category in (config.get("categories") or [])
        }
        submitted = payload.get("assignments")
        assignments = {}
        if isinstance(submitted, dict):
            for item_id, chosen in submitted.items():
                chosen = str(chosen or "").strip()
                if (
                    str(item_id) in valid_ids
                    and chosen
                    and _normalize_match_text(chosen) in categories
                ):
                    assignments[str(item_id)] = chosen
        if assignments:
            cleaned["assignments"] = assignments
    elif atype == "SCENARIO_CHALLENGE":
        choice = str(payload.get("choice") or "").strip().upper()
        valid_options = {str(option.get("id") or "").upper() for option in (config.get("options") or []) if isinstance(option, dict)}
        if choice and choice in valid_options:
            cleaned["choice"] = choice
    elif atype == "LABEL_DIAGRAM":
        targets = config.get("targets") or []
        valid_ids = {str(target.get("id") or "") for target in targets if isinstance(target, dict)}
        submitted = payload.get("placements")
        placements = {}
        if isinstance(submitted, dict):
            for target_id, placed in submitted.items():
                placed = str(placed or "").strip()
                if str(target_id) in valid_ids and placed in valid_ids:
                    placements[str(target_id)] = placed
        if placements:
            cleaned["placements"] = placements
    elif atype in ("EQUATION_PUZZLE", "NUMBER_PATTERN", "GRAPH_INTERPRETATION"):
        questions = [q for q in (config.get("questions") or []) if isinstance(q, dict)]
        by_id = {str(q.get("id") or ""): q for q in questions}
        submitted = payload.get("answers")
        answers = {}
        if isinstance(submitted, dict):
            for question_id, answer in submitted.items():
                question = by_id.get(str(question_id))
                if question is None:
                    continue
                answer = str(answer or "").strip()
                choices = [str(choice) for choice in (question.get("choices") or [])]
                if answer and (not choices or answer in choices):
                    answers[str(question_id)] = answer
        if answers:
            cleaned["answers"] = answers
    return cleaned


def _grade_phaser_answers(activity, payload, *, allow_partial):
    """Grade a Phaser payload, optionally allowing unanswered items.

    Returns (score, total, results, submitted_answers, answered_count, error).
    With allow_partial=False the first unanswered/invalid item yields an
    error code matching the historical manual-submit responses.
    """
    if not isinstance(payload, dict):
        payload = {}
    config = activity.activity_config if isinstance(activity.activity_config, dict) else {}
    atype = activity.activity_type
    results = {}
    submitted_answers = {}
    score = 0
    total = 0
    answered_count = 0

    def incomplete(code="incomplete_answers"):
        return (score, total, results, submitted_answers, answered_count, code)

    if atype == "WORD_SCRAMBLE":
        words = _word_scramble_entries(config)
        if not 1 <= len(words) <= WORD_SCRAMBLE_MAX_WORDS:
            return (0, 0, {}, {}, 0, "invalid_game_config")
        submitted = payload.get("answers")
        if not isinstance(submitted, dict):
            submitted = {}
        total = len(words)
        rows = []
        for index, word in enumerate(words):
            word_id = str(word.get("id") or f"word-{index + 1}")
            answer = str(
                submitted.get(word_id)
                or (payload.get("answer") if total == 1 else "")
                or ""
            ).strip()
            if not answer:
                results[word_id] = False
                if not allow_partial:
                    return incomplete()
                continue
            answered_count += 1
            is_correct = _normalize_match_text(answer) == _normalize_match_text(word.get("answer"))
            results[word_id] = is_correct
            score += int(is_correct)
            rows.append({
                "word_number": index + 1,
                "answer": answer,
                "correct": is_correct,
            })
        submitted_answers = rows
    elif atype in ("CATEGORIZATION", "SCIENTIFIC_CLASSIFICATION"):
        submitted = payload.get("assignments")
        if not isinstance(submitted, dict):
            if not allow_partial:
                return (0, 0, {}, {}, 0, "invalid_answers")
            submitted = {}
        items = config.get("items") or []
        categories = {
            _normalize_match_text(category)
            for category in (config.get("categories") or [])
        }
        rows = []
        for item in items:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or "")
            chosen = str(submitted.get(item_id) or "").strip()
            valid_choice = _normalize_match_text(chosen) in categories
            if not chosen or not valid_choice:
                results[item_id] = False
                total += 1
                if not allow_partial:
                    return incomplete()
                continue
            answered_count += 1
            total += 1
            is_correct = _normalize_match_text(chosen) == _normalize_match_text(item.get("category"))
            results[item_id] = is_correct
            score += int(is_correct)
            rows.append({
                "item": item.get("text", ""),
                "chosen": chosen,
                "correct": is_correct,
            })
        submitted_answers = rows
    elif atype == "SCENARIO_CHALLENGE":
        choice = str(payload.get("choice") or "").strip().upper()
        options = config.get("options") or []
        valid_options = {str(option.get("id") or "").upper() for option in options if isinstance(option, dict)}
        total = 1
        if choice not in valid_options:
            results = {"choice": False}
            if not allow_partial:
                return (0, 1, results, {}, 0, "invalid_choice")
            submitted_answers = {}
        else:
            answered_count = 1
            score = int(choice == str(config.get("correct_option") or "").upper())
            results = {"choice": bool(score)}
            submitted_answers = {
                "scenario": str(config.get("scenario") or ""),
                "choice": choice,
            }
    elif atype == "LABEL_DIAGRAM":
        submitted = payload.get("placements")
        if not isinstance(submitted, dict):
            if not allow_partial:
                return (0, 0, {}, {}, 0, "invalid_answers")
            submitted = {}
        targets = config.get("targets") or []
        rows = []
        for target in targets:
            if not isinstance(target, dict):
                continue
            target_id = str(target.get("id") or "")
            placed_label = str(submitted.get(target_id) or "").strip()
            points = max(1, int(target.get("points", 1)))
            total += points
            if not placed_label:
                results[target_id] = False
                if not allow_partial:
                    return incomplete()
                continue
            answered_count += 1
            is_correct = placed_label == target_id
            score += points if is_correct else 0
            results[target_id] = is_correct
            rows.append({"label": target.get("label"), "placed_label": placed_label, "correct": is_correct})
        submitted_answers = rows
    elif atype in ("EQUATION_PUZZLE", "NUMBER_PATTERN", "GRAPH_INTERPRETATION"):
        submitted = payload.get("answers")
        if not isinstance(submitted, dict):
            if not allow_partial:
                return (0, 0, {}, {}, 0, "invalid_answers")
            submitted = {}
        questions = config.get("questions") or []
        rows = []
        for question in questions:
            if not isinstance(question, dict):
                continue
            question_id = str(question.get("id") or "")
            answer = str(submitted.get(question_id) or "").strip()
            choices = [str(choice) for choice in (question.get("choices") or [])]
            points = max(1, int(question.get("points", 1)))
            total += points
            if not answer or (choices and answer not in choices):
                results[question_id] = False
                if not allow_partial:
                    return incomplete()
                continue
            answered_count += 1
            is_correct = _normalize_match_text(answer) == _normalize_match_text(question.get("answer"))
            score += points if is_correct else 0
            results[question_id] = is_correct
            if atype == "EQUATION_PUZZLE":
                rows.append({"question": question.get("prompt"), "answer": answer, "correct": is_correct})
            elif atype == "NUMBER_PATTERN":
                rows.append({
                    "sequence": question.get("sequence"),
                    "answer": answer,
                    "correct": is_correct,
                    "explanation": question.get("explanation") or "",
                })
            else:
                rows.append({
                    "question": question.get("question"),
                    "answer": answer,
                    "correct": is_correct,
                    "explanation": question.get("explanation") or "",
                })
        submitted_answers = rows
    else:
        return (0, 0, {}, {}, 0, "invalid_game_config")
    return (score, total, results, submitted_answers, answered_count, None)


def _finalize_phaser_session(profile, activity, session, *, timed_out, score, total, results, submitted_answers, answered_count):
    """Record a Phaser session's graded answers exactly once."""
    now = timezone.now()
    xp_for_score = int(activity.xp_reward * (score / max(total, 1)))
    outcome = {
        "submission": None,
        "created_submission": False,
        "xp_awarded": 0,
        "score": score,
        "total": total,
        "results": results,
        "status": session.status,
        "lives_remaining": session.lives_remaining,
        "already_finalized": False,
    }
    notify = False
    with transaction.atomic():
        locked = PhaserGameSession.objects.select_for_update().get(pk=session.pk)
        outcome["lives_remaining"] = locked.lives_remaining
        if locked.status != PhaserGameSession.STATUS_ACTIVE:
            outcome["already_finalized"] = True
            outcome["status"] = locked.status
            outcome["submission"] = locked.submission
            if locked.submission is not None:
                outcome["score"] = locked.submission.score
                outcome["total"] = locked.submission.max_score or total
            session.status = locked.status
            return outcome
        submission, created = ActivitySubmission.objects.select_for_update().get_or_create(
            student=profile,
            activity=activity,
            defaults={"response_text": "", "xp_awarded": 0},
        )
        outcome["submission"] = submission
        if created:
            outcome["created_submission"] = True
            submission.answers_json = {
                "game_type": activity.activity_type,
                "answers": submitted_answers,
                "results": results,
                "score": score,
                "total": total,
                "timed_out": bool(timed_out),
                "answered_count": answered_count,
            }
            submission.score = score
            submission.max_score = total
            submission.response_text = (
                f"Timed out (timer ended) — {activity.get_activity_type_display()}: "
                f"{score}/{total} ({answered_count} answered)."
                if timed_out
                else f"Submitted {activity.get_activity_type_display()}: {score}/{total}."
            )
            if xp_for_score > 0 and submission.xp_awarded == 0:
                profile.xp = (profile.xp or 0) + xp_for_score
                profile.save(update_fields=["xp"])
                _sync_student_progression(profile)
                submission.xp_awarded = xp_for_score
                outcome["xp_awarded"] = xp_for_score
            submission.save()
            notify = True
        if not PhaserGameSession.objects.filter(submission=submission).exclude(pk=locked.pk).exists():
            locked.submission = submission
        locked.status = (
            PhaserGameSession.STATUS_EXPIRED if timed_out else PhaserGameSession.STATUS_COMPLETED
        )
        locked.completed_at = now
        locked.save(update_fields=["submission", "status", "completed_at"])
        session.status = locked.status
        outcome["status"] = locked.status
    if notify:
        _notify_faculty_for_student_work(
            activity.faculty,
            "Activity submitted" if not timed_out else "Activity timed out",
            (
                f"{profile.user.get_full_name() or profile.user.username} "
                f"{'timed out on' if timed_out else 'submitted'} "
                f"{activity.title} ({score}/{total})."
            ),
            _faculty_subject_url("faculty_submissions", activity.subject),
            "bi-file-earmark-check-fill",
        )
    return outcome


def _expire_phaser_session(profile, activity, session):
    """Finalize an ACTIVE Phaser session whose timer has ended.

    Grades only the answers progressively saved on the session.
    Returns the finalize outcome, or None if not expirable / invalid config.
    """
    if not session or session.status != PhaserGameSession.STATUS_ACTIVE:
        return None
    if timezone.now() < session.ends_at:
        return None
    saved = session.answers_json if isinstance(session.answers_json, dict) else {}
    score, total, results, submitted_answers, answered_count, error = _grade_phaser_answers(
        activity, saved, allow_partial=True
    )
    if error or total < 1:
        session.status = PhaserGameSession.STATUS_EXPIRED
        session.save(update_fields=["status"])
        return None
    return _finalize_phaser_session(
        profile, activity, session, timed_out=True,
        score=score, total=total, results=results,
        submitted_answers=submitted_answers, answered_count=answered_count,
    )


def _activity_timed_out_submission(profile, activity):
    """Return the student's submission if it was recorded from a timer expiry."""
    submission = ActivitySubmission.objects.filter(student=profile, activity=activity).first()
    if submission and isinstance(submission.answers_json, dict) and submission.answers_json.get("timed_out"):
        return submission
    return None


def _parse_word_scramble_config(post_data):
    if hasattr(post_data, "getlist"):
        answers = post_data.getlist("scramble_answer")
        hints = post_data.getlist("scramble_hint")
    else:
        answers = post_data.get("scramble_answer") or []
        hints = post_data.get("scramble_hint") or []
        answers = answers if isinstance(answers, list) else [answers]
        hints = hints if isinstance(hints, list) else [hints]

    if max(len(answers), len(hints)) > WORD_SCRAMBLE_MAX_WORDS:
        return None, f"Add no more than {WORD_SCRAMBLE_MAX_WORDS} words."

    words = []
    for index in range(max(len(answers), len(hints))):
        answer = (answers[index] if index < len(answers) else "").strip()
        hint = (hints[index] if index < len(hints) else "").strip()
        if not answer and not hint:
            continue
        if not answer.isalpha() or not 2 <= len(answer) <= 30:
            return None, "Each Word Scramble answer must be one word with 2 to 30 letters."
        if len(hint) > 200:
            return None, "Each Word Scramble hint must be 200 characters or fewer."
        words.append({
            "id": uuid.uuid4().hex,
            "answer": answer,
            "hint": hint,
        })

    if not words:
        return None, "Add at least one Word Scramble answer."
    return {"version": 1, "words": words}, None


def _word_scramble_entries(config):
    raw_words = config.get("words")
    if isinstance(raw_words, list) and raw_words:
        return [
            word
            for word in raw_words
            if isinstance(word, dict) and word.get("answer")
        ]
    answer = str(config.get("answer") or "")
    if answer:
        return [{"id": "word-1", "answer": answer, "hint": config.get("hint", "")}]
    return []


def _parse_categorization_config(post_data):
    rows = []
    if hasattr(post_data, "getlist") and "category_item" in post_data:
        item_texts = post_data.getlist("category_item")
        category_texts = post_data.getlist("category_category")
        for index in range(max(len(item_texts), len(category_texts))):
            text = item_texts[index] if index < len(item_texts) else ""
            category = category_texts[index] if index < len(category_texts) else ""
            rows.append((text.strip(), category.strip()))
    else:
        lines = (post_data.get("category_items") or "").splitlines()
        for line in lines:
            if not line.strip():
                continue
            if "|" not in line:
                return None, "Enter each categorization row as Item | Category."
            text, category = (part.strip() for part in line.split("|", 1))
            rows.append((text, category))

    items = []
    categories = []
    category_keys = set()
    item_keys = set()
    for text, category in rows:
        if not text and not category:
            continue
        if not text or not category:
            return None, "Each categorization row needs both an item and category."
        if len(text) > 160 or len(category) > 60:
            return None, "Items must be 160 characters and categories 60 characters or fewer."
        item_key = _normalize_match_text(text)
        if item_key in item_keys:
            return None, f'Duplicate categorization item: "{text}".'
        item_keys.add(item_key)
        category_key = _normalize_match_text(category)
        if category_key not in category_keys:
            categories.append(category)
            category_keys.add(category_key)
        items.append({"id": uuid.uuid4().hex, "text": text, "category": category})

    if not 4 <= len(items) <= 20:
        return None, "Add between 4 and 20 categorization items."
    if not 2 <= len(categories) <= 6:
        return None, "Use between 2 and 6 distinct categories."
    return {"categories": categories, "items": items}, None


def _parse_scenario_config(post_data):
    scenario = (post_data.get("scenario_text") or "").strip()
    question = (post_data.get("scenario_question") or "").strip()
    options = [
        {"id": key, "text": (post_data.get(f"scenario_option_{key.lower()}") or "").strip()}
        for key in ("A", "B", "C", "D")
    ]
    options = [option for option in options if option["text"]]
    correct_option = (post_data.get("scenario_correct_option") or "").strip().upper()
    if not scenario or len(scenario) > 2000:
        return None, "Enter a scenario of up to 2,000 characters."
    if not question or len(question) > 500:
        return None, "Enter a scenario question of up to 500 characters."
    if not 2 <= len(options) <= 4:
        return None, "Provide between 2 and 4 scenario answer choices."
    if any(len(option["text"]) > 300 for option in options):
        return None, "Scenario answer choices must be 300 characters or fewer."
    if correct_option not in {option["id"] for option in options}:
        return None, "Choose one of the provided scenario answers as correct."
    return {
        "scenario": scenario,
        "question": question,
        "options": options,
        "correct_option": correct_option,
    }, None


def _parse_equation_puzzle(post_data):
    prompts = post_data.getlist("equation_prompt") if hasattr(post_data, "getlist") else (post_data.get("equation_prompt") or [])
    answers = post_data.getlist("equation_answer") if hasattr(post_data, "getlist") else (post_data.get("equation_answer") or [])
    choices = post_data.getlist("equation_choices") if hasattr(post_data, "getlist") else (post_data.get("equation_choices") or [])
    points = post_data.getlist("equation_points") if hasattr(post_data, "getlist") else (post_data.get("equation_points") or [])
    if not isinstance(prompts, (list, tuple)):
        prompts = [prompts]
    questions = []
    for index in range(max(len(prompts), len(answers), len(choices), len(points))):
        prompt = str(prompts[index] if index < len(prompts) else "").strip()
        answer = str(answers[index] if index < len(answers) else "").strip()
        raw_choices = str(choices[index] if index < len(choices) else "").strip()
        point = str(points[index] if index < len(points) else "1").strip()
        if not prompt and not answer:
            continue
        if not prompt or not answer:
            return None, "Each Equation Puzzle question needs both a prompt and an answer."
        choice_list = [choice.strip() for choice in raw_choices.split(",") if choice.strip()]
        if len(choice_list) < 2:
            choice_list = [answer]
        if answer not in choice_list:
            choice_list.append(answer)
        try:
            points_value = max(1, int(point))
        except (TypeError, ValueError):
            points_value = 1
        questions.append({
            "id": uuid.uuid4().hex,
            "prompt": prompt,
            "answer": answer,
            "choices": choice_list,
            "points": points_value,
            "hint": "",
        })
    if not questions:
        return None, "Add at least one Equation Puzzle question."
    return {"version": 1, "questions": questions}, None


def _parse_number_pattern(post_data):
    sequences = post_data.getlist("pattern_sequence") if hasattr(post_data, "getlist") else (post_data.get("pattern_sequence") or [])
    missing = post_data.getlist("pattern_missing") if hasattr(post_data, "getlist") else (post_data.get("pattern_missing") or [])
    answers = post_data.getlist("pattern_answer") if hasattr(post_data, "getlist") else (post_data.get("pattern_answer") or [])
    choices = post_data.getlist("pattern_choices") if hasattr(post_data, "getlist") else (post_data.get("pattern_choices") or [])
    explanations = post_data.getlist("pattern_explanation") if hasattr(post_data, "getlist") else (post_data.get("pattern_explanation") or [])
    points = post_data.getlist("pattern_points") if hasattr(post_data, "getlist") else (post_data.get("pattern_points") or [])
    questions = []
    for index in range(max(len(sequences), len(missing), len(answers), len(explanations), len(points))):
        sequence = str(sequences[index] if index < len(sequences) else "").strip()
        missing_value = str(missing[index] if index < len(missing) else "").strip()
        answer = str(answers[index] if index < len(answers) else "").strip()
        choice_text = str(choices[index] if index < len(choices) else "").strip()
        explanation = str(explanations[index] if index < len(explanations) else "").strip()
        if not sequence and not answer:
            continue
        if not sequence or not missing_value or not answer:
            return None, "Each Number Pattern needs a sequence, missing position, and answer."
        choice_list = [choice.strip() for choice in choice_text.split(",") if choice.strip()]
        if choice_list and answer not in choice_list:
            choice_list.append(answer)
        try:
            points_value = max(1, int(points[index] if index < len(points) else "1"))
        except (TypeError, ValueError):
            points_value = 1
        questions.append({
            "id": uuid.uuid4().hex,
            "sequence": sequence,
            "missing_position": missing_value,
            "answer": answer,
            "choices": choice_list,
            "explanation": explanation,
            "points": points_value,
        })
    if not questions:
        return None, "Add at least one Number Pattern question."
    return {"version": 1, "questions": questions}, None


def _parse_label_diagram(post_data):
    labels = post_data.getlist("diagram_label") if hasattr(post_data, "getlist") else (post_data.get("diagram_label") or [])
    xs = post_data.getlist("diagram_x") if hasattr(post_data, "getlist") else (post_data.get("diagram_x") or [])
    ys = post_data.getlist("diagram_y") if hasattr(post_data, "getlist") else (post_data.get("diagram_y") or [])
    points = post_data.getlist("diagram_points") if hasattr(post_data, "getlist") else (post_data.get("diagram_points") or [])
    targets = []
    for index in range(max(len(labels), len(xs), len(ys), len(points))):
        label = str(labels[index] if index < len(labels) else "").strip()
        if not label:
            continue
        try:
            x = float(xs[index] if index < len(xs) else "")
            y = float(ys[index] if index < len(ys) else "")
            point = max(1, int(points[index] if index < len(points) else "1"))
        except (TypeError, ValueError):
            return None, "Diagram labels require numeric X/Y coordinates and points."
        if not (0 <= x <= 1 and 0 <= y <= 1):
            return None, "Diagram target coordinates must be normalized between 0 and 1."
        targets.append({
            "id": uuid.uuid4().hex,
            "label": label,
            "x": round(x, 4),
            "y": round(y, 4),
            "points": point,
        })
    if not targets:
        return None, "Add at least one label and normalized target position."
    return {"version": 1, "targets": targets}, None


def _parse_scientific_classification(post_data):
    category_rows = _parse_categorization_config(post_data)
    if category_rows[1]:
        return None, category_rows[1]
    return {"version": 1, "categories": category_rows[0]["categories"], "items": category_rows[0]["items"]}, None


def _parse_graph_interpretation(post_data):
    graph_type = (post_data.get("graph_type") or "LINE").strip().upper()
    title = (post_data.get("graph_title") or "").strip()
    x_label = (post_data.get("graph_x_label") or "").strip()
    y_label = (post_data.get("graph_y_label") or "").strip()
    if graph_type not in {"LINE", "BAR", "SCATTER"}:
        graph_type = "LINE"

    normalized_dataset = []
    if "graph_x_value" in post_data:
        x_values = post_data.getlist("graph_x_value") if hasattr(post_data, "getlist") else post_data.get("graph_x_value", [])
        y_values = post_data.getlist("graph_y_value") if hasattr(post_data, "getlist") else post_data.get("graph_y_value", [])
        if not isinstance(x_values, (list, tuple)):
            x_values = [x_values]
        if not isinstance(y_values, (list, tuple)):
            y_values = [y_values]
        for index in range(max(len(x_values), len(y_values))):
            x_value = str(x_values[index] if index < len(x_values) else "").strip()
            y_value = str(y_values[index] if index < len(y_values) else "").strip()
            if not x_value and not y_value:
                continue
            if not x_value or not y_value:
                return None, "Each graph data point needs both an X value and a numeric Y value."
            try:
                numeric_y = float(y_value)
            except ValueError:
                return None, "Graph Y values must be numeric."
            if not math.isfinite(numeric_y):
                return None, "Graph Y values must be finite numbers."
            normalized_dataset.append({"x": x_value, "y": y_value})
    else:
        dataset_text = (post_data.get("graph_dataset") or "").strip()
        try:
            dataset = json.loads(dataset_text)
        except json.JSONDecodeError:
            return None, "Graph dataset must be valid JSON."
        if isinstance(dataset, list):
            for point in dataset:
                if isinstance(point, dict) and "x" in point and "y" in point:
                    normalized_dataset.append({"x": str(point["x"]), "y": str(point["y"])})
                elif isinstance(point, list) and len(point) == 2:
                    normalized_dataset.append({"x": str(point[0]), "y": str(point[1])})
                else:
                    return None, "Each dataset point must contain x and y values."
    if not 1 <= len(normalized_dataset) <= 30:
        return None, "Add between 1 and 30 graph data points."

    questions = []
    if "graph_question" in post_data:
        question_values = post_data.getlist("graph_question") if hasattr(post_data, "getlist") else post_data.get("graph_question", [])
        answer_values = post_data.getlist("graph_answer") if hasattr(post_data, "getlist") else post_data.get("graph_answer", [])
        choice_values = post_data.getlist("graph_choices") if hasattr(post_data, "getlist") else post_data.get("graph_choices", [])
        explanation_values = post_data.getlist("graph_explanation") if hasattr(post_data, "getlist") else post_data.get("graph_explanation", [])
        point_values = post_data.getlist("graph_points") if hasattr(post_data, "getlist") else post_data.get("graph_points", [])
        fields = [question_values, answer_values, choice_values, explanation_values, point_values]
        fields = [values if isinstance(values, (list, tuple)) else [values] for values in fields]
        row_count = max(len(values) for values in fields)
        for index in range(row_count):
            question = str(fields[0][index] if index < len(fields[0]) else "").strip()
            answer = str(fields[1][index] if index < len(fields[1]) else "").strip()
            choice_text = str(fields[2][index] if index < len(fields[2]) else "")
            explanation = str(fields[3][index] if index < len(fields[3]) else "").strip()
            point_text = str(fields[4][index] if index < len(fields[4]) else "1").strip()
            if not question and not answer and not choice_text.strip() and not explanation:
                continue
            if not question or not answer:
                return None, "Each graph question needs both a question and a correct answer."
            choices = [choice.strip() for choice in choice_text.splitlines() if choice.strip()]
            if choices and answer not in choices:
                choices.append(answer)
            try:
                points = max(1, int(point_text or "1"))
            except ValueError:
                return None, "Question points must be a whole number greater than zero."
            questions.append({
                "id": uuid.uuid4().hex,
                "question": question,
                "answer": answer,
                "choices": choices,
                "explanation": explanation,
                "points": points,
            })
    else:
        questions_text = (post_data.get("graph_questions") or "").strip()
        try:
            raw_questions = json.loads(questions_text)
        except json.JSONDecodeError:
            return None, "Graph questions must be valid JSON."
        if isinstance(raw_questions, list):
            for item in raw_questions:
                if not isinstance(item, dict):
                    return None, "Each graph question must be a JSON object."
                question = str(item.get("question") or "").strip()
                answer = str(item.get("answer") or "").strip()
                choices = item.get("choices") or []
                if not question or not answer:
                    return None, "Each graph question needs a question and answer."
                if not isinstance(choices, list):
                    choices = []
                choices = [str(choice).strip() for choice in choices if str(choice).strip()]
                if choices and answer not in choices:
                    choices.append(answer)
                try:
                    points = max(1, int(item.get("points", 1)))
                except (TypeError, ValueError):
                    points = 1
                questions.append({
                    "id": uuid.uuid4().hex,
                    "question": question,
                    "answer": answer,
                    "choices": choices,
                    "explanation": str(item.get("explanation") or "").strip(),
                    "points": points,
                })
    if not 1 <= len(questions) <= 30:
        return None, "Add between 1 and 30 Graph Interpretation questions."
    return {
        "version": 1,
        "graph_type": graph_type,
        "title": title,
        "x_label": x_label,
        "y_label": y_label,
        "dataset": normalized_dataset,
        "questions": questions,
    }, None


def _phaser_student_payload(activity):
    config = activity.activity_config if isinstance(activity.activity_config, dict) else {}
    if activity.activity_type == "WORD_SCRAMBLE":
        rng = random.SystemRandom()
        words = []
        for index, word in enumerate(_word_scramble_entries(config)):
            letters = list(str(word.get("answer") or "").upper())
            for _ in range(10):
                rng.shuffle(letters)
                if "".join(letters) != str(word.get("answer") or "").upper():
                    break
            words.append({
                "id": str(word.get("id") or f"word-{index + 1}"),
                "hint": str(word.get("hint") or ""),
                "letters": letters,
            })
        return {
            "type": activity.activity_type,
            "words": words,
        }
    if activity.activity_type == "CATEGORIZATION":
        items = config.get("items") or []
        return {
            "type": activity.activity_type,
            "categories": config.get("categories") or [],
            "items": [
                {"id": item["id"], "text": item["text"]}
                for item in items
                if isinstance(item, dict) and item.get("id") and item.get("text")
            ],
        }
    if activity.activity_type == "SCENARIO_CHALLENGE":
        return {
            "type": activity.activity_type,
            "scenario": str(config.get("scenario") or ""),
            "question": str(config.get("question") or ""),
            "options": [
                {"id": option["id"], "text": option["text"]}
                for option in (config.get("options") or [])
                if isinstance(option, dict) and option.get("id") and option.get("text")
            ],
        }
    if activity.activity_type == "EQUATION_PUZZLE":
        return {
            "type": activity.activity_type,
            "questions": [
                {
                    "id": question["id"],
                    "prompt": question["prompt"],
                    "choices": question.get("choices") or [],
                    "points": question.get("points", 1),
                }
                for question in (config.get("questions") or [])
                if isinstance(question, dict) and question.get("id")
            ],
        }
    if activity.activity_type == "NUMBER_PATTERN":
        return {
            "type": activity.activity_type,
            "questions": [
                {
                    "id": question["id"],
                    "sequence": question["sequence"],
                    "missing_position": question["missing_position"],
                    "choices": question.get("choices") or [],
                    "explanation": question.get("explanation") or "",
                    "points": question.get("points", 1),
                }
                for question in (config.get("questions") or [])
                if isinstance(question, dict) and question.get("id")
            ],
        }
    if activity.activity_type == "LABEL_DIAGRAM":
        return {
            "type": activity.activity_type,
            "image_url": activity.diagram_file.url if activity.diagram_file else "",
            "targets": [
                {
                    "id": target["id"],
                    "x": target["x"],
                    "y": target["y"],
                }
                for target in (config.get("targets") or [])
                if isinstance(target, dict) and target.get("id")
            ],
            "labels": [
                {"id": target["id"], "label": target["label"]}
                for target in (config.get("targets") or [])
                if isinstance(target, dict) and target.get("id") and target.get("label")
            ],
        }
    if activity.activity_type == "SCIENTIFIC_CLASSIFICATION":
        return {
            "type": activity.activity_type,
            "categories": config.get("categories") or [],
            "items": [
                {"id": item["id"], "text": item["text"]}
                for item in (config.get("items") or [])
                if isinstance(item, dict) and item.get("id") and item.get("text")
            ],
        }
    if activity.activity_type == "GRAPH_INTERPRETATION":
        return {
            "type": activity.activity_type,
            "graph_type": config.get("graph_type", "LINE"),
            "title": config.get("title") or "",
            "x_label": config.get("x_label") or "",
            "y_label": config.get("y_label") or "",
            "dataset": config.get("dataset") or [],
            "questions": [
                {
                    "id": question["id"],
                    "question": question["question"],
                    "choices": question.get("choices") or [],
                    "points": question.get("points", 1),
                }
                for question in (config.get("questions") or [])
                if isinstance(question, dict) and question.get("id")
            ],
        }
    return {}


def _activity_has_content(activity):
    if activity.activity_type == "FILE_QUIZ":
        return bool(activity.quiz_file)
    if activity.activity_type == "MATCHING":
        return len(_matching_pairs_from_config(activity)) >= MATCHING_MIN_PAIRS
    config = activity.activity_config if isinstance(activity.activity_config, dict) else {}
    if activity.activity_type == "WORD_SCRAMBLE":
        words = _word_scramble_entries(config)
        return (
            1 <= len(words) <= WORD_SCRAMBLE_MAX_WORDS
            and all(
                str(word.get("answer") or "").isalpha()
                and 2 <= len(str(word.get("answer") or "")) <= 30
                and len(str(word.get("hint") or "")) <= 200
                for word in words
            )
        )
    if activity.activity_type == "CATEGORIZATION":
        categories = config.get("categories") or []
        items = config.get("items") or []
        return 2 <= len(categories) <= 6 and 4 <= len(items) <= 20
    if activity.activity_type == "SCENARIO_CHALLENGE":
        options = config.get("options") or []
        return bool(config.get("scenario")) and bool(config.get("question")) and (
            2 <= len(options) <= 4
        ) and config.get("correct_option") in {
            option.get("id") for option in options if isinstance(option, dict)
        }
    if activity.activity_type == "EQUATION_PUZZLE":
        questions = config.get("questions") or []
        return bool(questions) and all(question.get("answer") for question in questions)
    if activity.activity_type == "NUMBER_PATTERN":
        questions = config.get("questions") or []
        return bool(questions) and all(question.get("answer") for question in questions)
    if activity.activity_type == "LABEL_DIAGRAM":
        return bool(activity.diagram_file) and bool(config.get("targets"))
    if activity.activity_type == "SCIENTIFIC_CLASSIFICATION":
        categories = config.get("categories") or []
        items = config.get("items") or []
        return 2 <= len(categories) <= 6 and 4 <= len(items) <= 20
    if activity.activity_type == "GRAPH_INTERPRETATION":
        return bool(config.get("dataset")) and bool(config.get("questions"))
    return bool((activity.instructions or "").strip())


def _valid_quiz_questions(question_data):
    return [
        q
        for q in question_data
        if (q.get("text") or "").strip()
        and (q.get("option_a") or "").strip()
        and (q.get("option_b") or "").strip()
    ]


def _performance_status(final_average):
    if final_average >= 90:
        return "EXCELLENT", "bg-success"
    if final_average >= 80:
        return "VERY GOOD", "bg-primary"
    if final_average >= 75:
        return "PASSED", "bg-warning text-dark"
    return "NEEDS IMPROVEMENT", "bg-danger"


def _subject_performance_remark(final_average):
    if final_average >= 90:
        return "Excellent"
    if final_average >= 80:
        return "Good"
    if final_average >= 75:
        return "Fair"
    return "Needs Improvement"


def _performance_distribution(leaderboard_rows):
    """Bucket leaderboard final averages into status bands for charts/dashboards."""
    bands = [
        {
            "label": "Excellent",
            "count": sum(1 for row in leaderboard_rows if row["final_average"] >= 90),
            "class": "bg-success",
            "color": "#198754",
        },
        {
            "label": "Very Good",
            "count": sum(
                1 for row in leaderboard_rows if 80 <= row["final_average"] < 90
            ),
            "class": "bg-primary",
            "color": "#1a7c5e",
        },
        {
            "label": "Passed",
            "count": sum(
                1 for row in leaderboard_rows if 75 <= row["final_average"] < 80
            ),
            "class": "bg-warning",
            "color": "#ffc107",
        },
        {
            "label": "Needs Improvement",
            "count": sum(1 for row in leaderboard_rows if row["final_average"] < 75),
            "class": "bg-danger",
            "color": "#dc3545",
        },
    ]
    distribution_total = max(len(leaderboard_rows), 1)
    for item in bands:
        item["percent"] = round((item["count"] / distribution_total) * 100)
    return bands


def _faculty_grade_trend(
    fp, grade_filter="", section_filter="", academic_year=None, strand=None
):
    """Weekly class quiz-average trend from QuizAttempt.completed_at (last 12 weeks)."""
    empty = {"labels": [], "averages": []}
    if not fp or strand not in {value for value, _label in STRAND_CHOICES}:
        return empty

    if academic_year is None:
        academic_year = get_active_academic_year()

    students = StudentProfile.objects.filter(
        admission_status=StudentProfile.ADMISSION_APPROVED
    )
    if _is_restricted_faculty_strand_user(fp.user):
        assigned_sections = fp.assigned_sections.filter(strand=strand)
        students = students.filter(section__in=assigned_sections, strand=strand)
    else:
        students = students.filter(strand=strand)
    if grade_filter in ("11", "12"):
        students = students.filter(year_level=grade_filter)
    if section_filter:
        students = students.filter(section_id=section_filter)

    student_ids = list(students.values_list("id", flat=True))
    if not student_ids:
        return empty

    attempts = QuizAttempt.objects.filter(
        quiz__faculty=fp,
        student_id__in=student_ids,
    ).only("score", "total_questions", "completed_at")
    if academic_year is not None:
        attempts = attempts.filter(
            models.Q(quiz__academic_year=academic_year)
            | models.Q(
                quiz__academic_year__isnull=True,
                quiz__subject__academic_year=academic_year,
            )
        )

    week_scores = defaultdict(list)
    for attempt in attempts:
        completed = attempt.completed_at
        if timezone.is_aware(completed):
            completed = timezone.localtime(completed)
        iso_year, iso_week, _ = completed.isocalendar()
        week_scores[(iso_year, iso_week)].append(attempt.percentage())

    if not week_scores:
        return empty

    sorted_weeks = sorted(week_scores.keys())[-12:]
    return {
        "labels": [f"{year}-W{week:02d}" for year, week in sorted_weeks],
        "averages": [
            round(sum(week_scores[key]) / len(week_scores[key]), 2)
            for key in sorted_weeks
        ],
    }


def _faculty_student_leaderboard(
    fp, grade_filter="", section_filter="", academic_year=None, strand=None
):
    if not fp or strand not in {value for value, _label in STRAND_CHOICES}:
        return {
            "rows": [],
            "class_average": 0,
            "top_student": None,
            "below_80_count": 0,
        }

    if academic_year is None:
        academic_year = get_active_academic_year()
    subjects = list(
        _curriculum_subjects_for_faculty(
            fp, academic_year=academic_year, strand=strand
        )
    )
    subject_ids = [subject.id for subject in subjects]
    quizzes_by_subject = {
        subject.id: list(
            Quiz.objects.filter(faculty=fp, subject=subject).values_list(
                "id", flat=True
            )
        )
        for subject in subjects
    }
    activities_by_subject = {
        subject.id: list(
            InteractiveActivity.objects.filter(faculty=fp, subject=subject).values_list(
                "id", flat=True
            )
        )
        for subject in subjects
    }

    quiz_attempts = QuizAttempt.objects.filter(
        quiz__faculty=fp, quiz__subject_id__in=subject_ids
    ).select_related("student", "student__user", "student__section", "quiz")
    activity_submissions = ActivitySubmission.objects.filter(
        activity__faculty=fp, activity__subject_id__in=subject_ids
    ).select_related("student", "student__user", "student__section", "activity")

    students = StudentProfile.objects.filter(
        admission_status=StudentProfile.ADMISSION_APPROVED
    ).select_related("user", "section")
    if _is_restricted_faculty_strand_user(fp.user):
        assigned_sections = fp.assigned_sections.filter(strand=strand)
        students = students.filter(section__in=assigned_sections, strand=strand)
    else:
        students = students.filter(strand=strand)

    if grade_filter in ("11", "12"):
        students = students.filter(year_level=grade_filter)

    if section_filter:
        students = students.filter(section_id=section_filter)

    attempts_by_student_quiz = {}
    for attempt in quiz_attempts:
        attempts_by_student_quiz.setdefault(
            (attempt.student_id, attempt.quiz_id), []
        ).append(attempt.percentage())

    submissions_by_student_activity = {
        (submission.student_id, submission.activity_id)
        for submission in activity_submissions
    }

    if not any(
        quizzes_by_subject.get(subject.id) or activities_by_subject.get(subject.id)
        for subject in subjects
    ):
        students = StudentProfile.objects.none()

    leaderboard = []
    for student in students:
        quiz_subject_averages = []
        activity_subject_averages = []
        subject_breakdown = []

        for subject in subjects:
            quiz_ids = quizzes_by_subject.get(subject.id, [])
            activity_ids = activities_by_subject.get(subject.id, [])
            if not quiz_ids and not activity_ids:
                continue

            if quiz_ids:
                quiz_scores = []
                for quiz_id in quiz_ids:
                    attempt_scores = attempts_by_student_quiz.get(
                        (student.id, quiz_id), []
                    )
                    quiz_scores.append(
                        round(sum(attempt_scores) / len(attempt_scores), 2)
                        if attempt_scores
                        else 0
                    )
                quiz_avg = round(sum(quiz_scores) / len(quiz_scores), 2)
            else:
                quiz_avg = 100

            if activity_ids:
                activity_scores = [
                    (
                        100
                        if (student.id, activity_id) in submissions_by_student_activity
                        else 0
                    )
                    for activity_id in activity_ids
                ]
                activity_avg = round(sum(activity_scores) / len(activity_scores), 2)
            else:
                activity_avg = 100

            final_subject_average = round((quiz_avg + activity_avg) / 2, 2)
            quiz_subject_averages.append(quiz_avg)
            activity_subject_averages.append(activity_avg)
            subject_breakdown.append(
                {
                    "subject": subject,
                    "quiz_average": quiz_avg,
                    "activity_average": activity_avg,
                    "final_average": final_subject_average,
                    "remark": _subject_performance_remark(final_subject_average),
                }
            )

        if not subject_breakdown:
            continue

        quiz_average = round(sum(quiz_subject_averages) / len(quiz_subject_averages), 2)
        activity_average = round(
            sum(activity_subject_averages) / len(activity_subject_averages), 2
        )
        final_average = round((quiz_average + activity_average) / 2, 2)
        status, status_class = _performance_status(final_average)

        leaderboard.append(
            {
                "student": student,
                "quiz_average": quiz_average,
                "activity_average": activity_average,
                "final_average": final_average,
                "status": status,
                "status_class": status_class,
                "subject_breakdown": subject_breakdown,
            }
        )

    leaderboard.sort(key=lambda row: row["final_average"], reverse=True)
    for rank, row in enumerate(leaderboard, start=1):
        row["rank"] = rank

    class_average = (
        round(sum(row["final_average"] for row in leaderboard) / len(leaderboard), 2)
        if leaderboard
        else 0
    )

    return {
        "rows": leaderboard,
        "class_average": class_average,
        "top_student": leaderboard[0] if leaderboard else None,
        "below_80_count": sum(1 for row in leaderboard if row["final_average"] < 80),
    }


def _faculty_report_students_queryset(
    fp, grade_filter="", section_filter="", strand=None
):
    if not fp or strand not in {value for value, _label in STRAND_CHOICES}:
        return StudentProfile.objects.none()

    students = StudentProfile.objects.filter(
        admission_status=StudentProfile.ADMISSION_APPROVED
    ).select_related("user", "section")
    if _is_restricted_faculty_strand_user(fp.user):
        assigned_sections = fp.assigned_sections.filter(strand=strand)
        students = students.filter(section__in=assigned_sections, strand=strand)
    else:
        students = students.filter(strand=strand)

    if grade_filter in ("11", "12"):
        students = students.filter(year_level=grade_filter)

    if section_filter:
        students = students.filter(section_id=section_filter)

    return students.order_by("user__last_name", "user__first_name", "user__username")


def _performance_recommendation(final_average):
    if final_average >= 90:
        return (
            "The student consistently performs at a high level across subjects "
            "and demonstrates strong academic discipline. Continue providing "
            "enrichment activities to sustain mastery."
        )
    if final_average >= 80:
        return (
            "The student shows solid academic performance with opportunities to "
            "further strengthen weaker areas through focused review and guided practice."
        )
    if final_average >= 75:
        return (
            "The student meets minimum academic expectations but would benefit "
            "from additional support in lower-performing subjects."
        )
    return (
        "The student requires targeted academic intervention and consistent "
        "practice to improve overall performance."
    )


def _subject_performance_sentence(subject_rows, mode):
    if not subject_rows:
        return "No subject performance records are available yet."

    names = ", ".join(
        (
            item["subject"].name
            if hasattr(item["subject"], "name")
            else str(item["subject"])
        )
        for item in subject_rows
    )
    value = f"{subject_rows[0]['final_average']:.2f}%"
    if mode == "best":
        return (
            f"The student demonstrates strong academic performance in {names} "
            f"with an average of {value}, showing consistent mastery of assessments."
        )
    return (
        f"The student may need additional support in {names}, where the average "
        f"performance is {value}. Additional practice and reinforcement are recommended."
    )


def _serialize_report_row(row, generated_by="", academic_period=None):
    student = row["student"]
    user = student.user
    breakdown = row.get("subject_breakdown") or []
    has_performance = row.get("has_performance", True)

    best_subjects = []
    weak_subjects = []
    if breakdown:
        highest = max(item["final_average"] for item in breakdown)
        lowest = min(item["final_average"] for item in breakdown)
        best_subjects = [item for item in breakdown if item["final_average"] == highest]
        weak_subjects = [item for item in breakdown if item["final_average"] == lowest]

    status = row.get("status", "NO DATA")
    if not academic_period:
        academic_period = row.get("academic_period")
    if not academic_period:
        active = get_active_academic_year()
        academic_period = f"AY {active.label}" if active else "—"
    elif not str(academic_period).upper().startswith("AY"):
        academic_period = f"AY {academic_period}"
    return {
        "student_id": student.id,
        "last_name": user.last_name or "",
        "first_name": user.first_name or "",
        "middle_name": student.middle_name or "",
        "full_name": user.get_full_name() or user.username,
        "lrn": user.username,
        "email": user.email or "",
        "grade_level": student.year_level,
        "section": student.section.name if student.section else "Unassigned",
        "strand": student.strand,
        "xp": student.xp,
        "level": student.level,
        "has_performance": has_performance,
        "quiz_average": row.get("quiz_average"),
        "activity_average": row.get("activity_average"),
        "final_average": row.get("final_average"),
        "status": status,
        "status_label": status.title() if status != "NO DATA" else "No Data",
        "date_generated": timezone.localtime().strftime("%B %d, %Y"),
        "academic_period": academic_period,
        "generated_by": generated_by or "Faculty",
        "strengths_excellence": _subject_performance_sentence(best_subjects, "best"),
        "areas_improvement": _subject_performance_sentence(weak_subjects, "weak"),
        "recommendation": (
            _performance_recommendation(row["final_average"])
            if has_performance and row.get("final_average") is not None
            else "Performance data is not yet available for this student."
        ),
        "subject_breakdown": [
            {
                "subject": item["subject"].name,
                "quiz_average": item["quiz_average"],
                "activity_average": item["activity_average"],
                "final_average": item["final_average"],
                "remark": item["remark"],
            }
            for item in breakdown
        ],
    }


def _faculty_generate_report_rows(
    fp,
    grade_filter="",
    section_filter="",
    generated_by="",
    academic_year=None,
    strand=None,
):
    if academic_year is None:
        academic_year = get_active_academic_year()
    period_label = academic_year.label if academic_year else None
    students = _faculty_report_students_queryset(
        fp, grade_filter, section_filter, strand
    )
    if strand in (STRAND_HUMSS, STRAND_STEM):
        students = students.filter(strand=strand)
    performance_by_student = {
        item["student"].id: item
        for item in _faculty_student_leaderboard(
            fp, academic_year=academic_year, strand=strand
        )["rows"]
    }

    report_rows = []
    for student in students:
        performance = performance_by_student.get(student.id)
        if performance:
            row = {
                **performance,
                "has_performance": True,
            }
        else:
            row = {
                "student": student,
                "has_performance": False,
                "quiz_average": None,
                "activity_average": None,
                "final_average": None,
                "status": "NO DATA",
                "status_class": "bg-secondary",
                "subject_breakdown": [],
            }
        row["report_json"] = json.dumps(
            _serialize_report_row(
                row, generated_by=generated_by, academic_period=period_label
            )
        )
        report_rows.append(row)

    return report_rows


def _admin_report_students_queryset(grade_filter="", section_filter=""):
    students = StudentProfile.objects.filter(
        admission_status=StudentProfile.ADMISSION_APPROVED
    ).select_related("user", "section")

    if grade_filter in ("11", "12"):
        students = students.filter(year_level=grade_filter)

    if section_filter:
        students = students.filter(section_id=section_filter)

    return students.order_by(
        "user__last_name",
        "user__first_name",
        "middle_name",
        "user__username",
    )


def _admin_student_performance_map(students, academic_year=None):
    """
    Aggregate quiz/activity performance across all faculty content for the
    given students, keyed by student id.
    """
    student_list = list(students)
    if not student_list:
        return {}

    if academic_year is None:
        academic_year = get_active_academic_year()

    year_levels = {student.year_level for student in student_list if student.year_level}
    subjects_qs = SubjectContainer.objects.filter(
        is_archived=False,
        year_level__in=year_levels,
    )
    if academic_year is not None:
        subjects_qs = subjects_qs.filter(academic_year=academic_year)
    subjects = list(
        subjects_qs.order_by("strand", "year_level", "quarter", "sort_order", "name")
    )
    subjects_by_year_strand = {}
    for subject in subjects:
        subjects_by_year_strand.setdefault(
            (subject.year_level, subject.strand), []
        ).append(subject)

    subject_ids = [subject.id for subject in subjects]
    quizzes = list(
        Quiz.objects.filter(subject_id__in=subject_ids).values("id", "subject_id")
    )
    activities = list(
        InteractiveActivity.objects.filter(subject_id__in=subject_ids).values(
            "id", "subject_id"
        )
    )

    quizzes_by_subject = {}
    for quiz in quizzes:
        quizzes_by_subject.setdefault(quiz["subject_id"], []).append(quiz["id"])

    activities_by_subject = {}
    for activity in activities:
        activities_by_subject.setdefault(activity["subject_id"], []).append(
            activity["id"]
        )

    student_ids = [student.id for student in student_list]
    quiz_ids = [quiz["id"] for quiz in quizzes]
    activity_ids = [activity["id"] for activity in activities]

    attempts_by_student_quiz = {}
    if quiz_ids:
        for attempt in QuizAttempt.objects.filter(
            student_id__in=student_ids, quiz_id__in=quiz_ids
        ).only("student_id", "quiz_id", "score", "total_questions"):
            attempts_by_student_quiz.setdefault(
                (attempt.student_id, attempt.quiz_id), []
            ).append(attempt.percentage())

    submissions_by_student_activity = set()
    if activity_ids:
        submissions_by_student_activity = set(
            ActivitySubmission.objects.filter(
                student_id__in=student_ids, activity_id__in=activity_ids
            ).values_list("student_id", "activity_id")
        )

    performance_map = {}
    for student in student_list:
        year_subjects = subjects_by_year_strand.get(
            (student.year_level, student.strand or STRAND_HUMSS), []
        )
        quiz_subject_averages = []
        activity_subject_averages = []
        subject_breakdown = []

        for subject in year_subjects:
            quiz_ids_for_subject = quizzes_by_subject.get(subject.id, [])
            activity_ids_for_subject = activities_by_subject.get(subject.id, [])
            if not quiz_ids_for_subject and not activity_ids_for_subject:
                continue

            if quiz_ids_for_subject:
                quiz_scores = []
                for quiz_id in quiz_ids_for_subject:
                    attempt_scores = attempts_by_student_quiz.get(
                        (student.id, quiz_id), []
                    )
                    quiz_scores.append(
                        round(sum(attempt_scores) / len(attempt_scores), 2)
                        if attempt_scores
                        else 0
                    )
                quiz_avg = round(sum(quiz_scores) / len(quiz_scores), 2)
            else:
                quiz_avg = 100

            if activity_ids_for_subject:
                activity_scores = [
                    (
                        100
                        if (student.id, activity_id) in submissions_by_student_activity
                        else 0
                    )
                    for activity_id in activity_ids_for_subject
                ]
                activity_avg = round(sum(activity_scores) / len(activity_scores), 2)
            else:
                activity_avg = 100

            final_subject_average = round((quiz_avg + activity_avg) / 2, 2)
            quiz_subject_averages.append(quiz_avg)
            activity_subject_averages.append(activity_avg)
            subject_breakdown.append(
                {
                    "subject": subject,
                    "quiz_average": quiz_avg,
                    "activity_average": activity_avg,
                    "final_average": final_subject_average,
                    "remark": _subject_performance_remark(final_subject_average),
                }
            )

        if not subject_breakdown:
            continue

        quiz_average = round(sum(quiz_subject_averages) / len(quiz_subject_averages), 2)
        activity_average = round(
            sum(activity_subject_averages) / len(activity_subject_averages), 2
        )
        final_average = round((quiz_average + activity_average) / 2, 2)
        status, status_class = _performance_status(final_average)
        performance_map[student.id] = {
            "student": student,
            "quiz_average": quiz_average,
            "activity_average": activity_average,
            "final_average": final_average,
            "status": status,
            "status_class": status_class,
            "subject_breakdown": subject_breakdown,
        }

    return performance_map


def _admin_generate_report_rows(
    grade_filter="",
    section_filter="",
    generated_by="",
    academic_year=None,
):
    if academic_year is None:
        academic_year = get_active_academic_year()
    period_label = academic_year.label if academic_year else None
    students = _admin_report_students_queryset(grade_filter, section_filter)
    performance_by_student = _admin_student_performance_map(
        students, academic_year=academic_year
    )

    report_rows = []
    for student in students:
        performance = performance_by_student.get(student.id)
        if performance:
            row = {
                **performance,
                "has_performance": True,
            }
        else:
            row = {
                "student": student,
                "has_performance": False,
                "quiz_average": None,
                "activity_average": None,
                "final_average": None,
                "status": "NO DATA",
                "status_class": "bg-secondary",
                "subject_breakdown": [],
            }
        row["report_json"] = json.dumps(
            _serialize_report_row(
                row,
                generated_by=generated_by or "Admin",
                academic_period=period_label,
            )
        )
        report_rows.append(row)

    return report_rows


PDF_LOGO_PATH = (
    settings.BASE_DIR / "core" / "static" / "core" / "img" / "letran_logo.png"
)


def _pdf_pct(value):
    if value is None:
        return "—"
    return f"{value:.2f}%"


def _pdf_student_display_name(student):
    return student.user.get_full_name() or student.user.username


def _pdf_build_styles():
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet

    styles = getSampleStyleSheet()
    styles.add(
        ParagraphStyle(
            name="ReportTitle",
            parent=styles["Title"],
            alignment=TA_CENTER,
            fontSize=15,
            leading=19,
            textColor=colors.HexColor("#17233c"),
            spaceAfter=4,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SchoolName",
            parent=styles["Title"],
            alignment=TA_CENTER,
            fontSize=14,
            leading=18,
            textColor=colors.HexColor("#17233c"),
            spaceAfter=3,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SectionHeading",
            parent=styles["Heading2"],
            fontSize=11,
            leading=14,
            textColor=colors.HexColor("#17233c"),
            spaceBefore=12,
            spaceAfter=7,
        )
    )
    styles.add(
        ParagraphStyle(
            name="StudentHeading",
            parent=styles["Heading3"],
            fontSize=10,
            leading=13,
            textColor=colors.HexColor("#17233c"),
            spaceBefore=8,
            spaceAfter=6,
        )
    )
    styles.add(
        ParagraphStyle(
            name="SmallMuted",
            parent=styles["BodyText"],
            fontSize=8,
            leading=11,
            textColor=colors.HexColor("#5f6b7a"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableLabel",
            parent=styles["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=7.6,
            leading=9.2,
            textColor=colors.HexColor("#5f6b7a"),
            splitLongWords=True,
            wordWrap="CJK",
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableCell",
            parent=styles["BodyText"],
            fontSize=7.8,
            leading=9.5,
            textColor=colors.HexColor("#17233c"),
            splitLongWords=True,
            wordWrap="CJK",
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableCellBold",
            parent=styles["TableCell"],
            fontName="Helvetica-Bold",
        )
    )
    styles.add(
        ParagraphStyle(
            name="TableHeader",
            parent=styles["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=7.2,
            leading=8.8,
            alignment=TA_CENTER,
            textColor=colors.white,
            splitLongWords=True,
            wordWrap="CJK",
        )
    )
    styles.add(
        ParagraphStyle(
            name="BulkTableHeader",
            parent=styles["TableHeader"],
            fontSize=7.5,
            leading=9,
            splitLongWords=True,
            wordWrap="CJK",
        )
    )
    styles.add(
        ParagraphStyle(
            name="BulkTableCell",
            parent=styles["TableCell"],
            fontSize=7.5,
            leading=9,
            splitLongWords=True,
            wordWrap="CJK",
        )
    )
    styles.add(
        ParagraphStyle(
            name="BulkTableCellBold",
            parent=styles["BulkTableCell"],
            fontName="Helvetica-Bold",
        )
    )
    return styles, colors


def _pdf_table_text(styles, value, style_name="TableCell"):
    from reportlab.platypus import Paragraph

    return Paragraph(escape(str(value)), styles[style_name])


def _pdf_logo_flowable(styles, size_inch=0.72):
    from reportlab.lib.units import inch
    from reportlab.platypus import Image, Paragraph

    if PDF_LOGO_PATH.exists():
        return Image(
            str(PDF_LOGO_PATH),
            width=size_inch * inch,
            height=size_inch * inch,
        )
    return Paragraph("", styles["SmallMuted"])


def _pdf_report_header_flowables(styles, colors, report_title, date_generated=None):
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

    if date_generated is None:
        date_generated = timezone.localtime().strftime("%B %d, %Y")

    logo = _pdf_logo_flowable(styles)
    header_text = [
        Paragraph("Letran de davao of Maco", styles["SchoolName"]),
        Paragraph(report_title, styles["ReportTitle"]),
        Paragraph(
            f"Date Generated: {date_generated}",
            ParagraphStyle(
                name="PdfHeaderMeta",
                parent=styles["SmallMuted"],
                alignment=TA_CENTER,
            ),
        ),
    ]
    header = Table(
        [[logo, header_text, ""]],
        colWidths=[0.9 * inch, 4.95 * inch, 0.9 * inch],
    )
    header.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ALIGN", (0, 0), (0, 0), "CENTER"),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
                ("LINEBELOW", (0, 0), (-1, -1), 1.1, colors.HexColor("#17233c")),
            ]
        )
    )
    return [Spacer(1, 2), header, Spacer(1, 10)]


def _pdf_student_info_flowables(
    styles, colors, student, generated_by, academic_period=None
):
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, Table, TableStyle

    if not academic_period:
        active = get_active_academic_year()
        academic_period = f"AY {active.label}" if active else "—"
    elif not str(academic_period).upper().startswith("AY"):
        academic_period = f"AY {academic_period}"

    info_data = [
        [
            _pdf_table_text(styles, "Student Name", "TableLabel"),
            _pdf_table_text(styles, _pdf_student_display_name(student)),
            _pdf_table_text(styles, "Student ID", "TableLabel"),
            _pdf_table_text(styles, student.user.username),
        ],
        [
            _pdf_table_text(styles, "Grade/Year Level", "TableLabel"),
            _pdf_table_text(styles, f"Grade {student.year_level}"),
            _pdf_table_text(styles, "Section", "TableLabel"),
            _pdf_table_text(
                styles,
                str(student.section) if student.section else "Not assigned",
            ),
        ],
        [
            _pdf_table_text(styles, "Academic Period", "TableLabel"),
            _pdf_table_text(styles, academic_period),
            _pdf_table_text(styles, "Strand", "TableLabel"),
            _pdf_table_text(styles, student.strand or "—"),
        ],
        [
            _pdf_table_text(styles, "Generated By", "TableLabel"),
            _pdf_table_text(styles, generated_by),
            _pdf_table_text(styles, "", "TableLabel"),
            _pdf_table_text(styles, ""),
        ],
    ]
    info_table = Table(
        info_data, colWidths=[1.2 * inch, 2.25 * inch, 1.1 * inch, 2.2 * inch]
    )
    info_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d9e1ea")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return [
        Paragraph("Student Information", styles["SectionHeading"]),
        info_table,
    ]


def _pdf_performance_summary_flowables(styles, colors, row):
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, Table, TableStyle

    has_performance = row.get("has_performance", True)
    status = row.get("status", "NO DATA")
    summary_data = [
        [
            _pdf_table_text(styles, "Average Quiz", "TableHeader"),
            _pdf_table_text(styles, "Average Activity", "TableHeader"),
            _pdf_table_text(styles, "Final Average", "TableHeader"),
            _pdf_table_text(styles, "Status", "TableHeader"),
        ],
        [
            _pdf_table_text(
                styles,
                _pdf_pct(row.get("quiz_average")) if has_performance else "—",
                "TableCellBold",
            ),
            _pdf_table_text(
                styles,
                _pdf_pct(row.get("activity_average")) if has_performance else "—",
                "TableCellBold",
            ),
            _pdf_table_text(
                styles,
                _pdf_pct(row.get("final_average")) if has_performance else "—",
                "TableCellBold",
            ),
            _pdf_table_text(
                styles,
                status.title() if status != "NO DATA" else "No Data",
                "TableCellBold",
            ),
        ],
    ]
    summary_table = Table(summary_data, colWidths=[1.65 * inch] * 4)
    summary_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17233c")),
                ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#fff5f8")),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d9e1ea")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("PADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return [
        Paragraph("Performance Summary", styles["SectionHeading"]),
        summary_table,
    ]


def _pdf_subject_breakdown_flowables(styles, colors, breakdown):
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, Table, TableStyle

    breakdown_data = [
        [
            _pdf_table_text(styles, "Subject", "TableHeader"),
            _pdf_table_text(styles, "Quiz Average", "TableHeader"),
            _pdf_table_text(styles, "Activity Average", "TableHeader"),
            _pdf_table_text(styles, "Final Subject Average", "TableHeader"),
            _pdf_table_text(styles, "Remark", "TableHeader"),
        ]
    ]
    for item in breakdown:
        subject_name = (
            item["subject"].name
            if hasattr(item["subject"], "name")
            else str(item["subject"])
        )
        breakdown_data.append(
            [
                _pdf_table_text(styles, subject_name),
                _pdf_table_text(styles, _pdf_pct(item["quiz_average"])),
                _pdf_table_text(styles, _pdf_pct(item["activity_average"])),
                _pdf_table_text(styles, _pdf_pct(item["final_average"])),
                _pdf_table_text(styles, item["remark"]),
            ]
        )
    breakdown_table = Table(
        breakdown_data,
        colWidths=[2.15 * inch, 1.05 * inch, 1.1 * inch, 1.35 * inch, 1.1 * inch],
        repeatRows=1,
    )
    breakdown_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f04678")),
                ("ALIGN", (1, 1), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, -1),
                    [colors.white, colors.HexColor("#f8fafc")],
                ),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d9e1ea")),
                ("PADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return [
        Paragraph("Subject-by-Subject Performance Breakdown", styles["SectionHeading"]),
        breakdown_table,
    ]


def _pdf_subject_sentence_html(subject_rows, mode):
    if not subject_rows:
        return "No subject performance records are available yet."

    names = escape(
        ", ".join(
            (
                item["subject"].name
                if hasattr(item["subject"], "name")
                else str(item["subject"])
            )
            for item in subject_rows
        )
    )
    value = _pdf_pct(subject_rows[0]["final_average"])
    if mode == "best":
        return (
            f"The student demonstrates strong academic performance in "
            f"<b>{names}</b> with an average of <b>{value}</b>, showing "
            "consistent mastery of assessments."
        )
    return (
        f"The student may need additional support in <b>{names}</b>, where "
        f"the average performance is <b>{value}</b>. Additional practice "
        "and reinforcement are recommended."
    )


def _pdf_analysis_flowables(styles, colors, row):
    from reportlab.platypus import Paragraph, Spacer

    breakdown = row.get("subject_breakdown") or []
    if not breakdown:
        recommendation = "Performance data is not yet available for this student."
        best_subjects = []
        weak_subjects = []
    else:
        highest = max(item["final_average"] for item in breakdown)
        lowest = min(item["final_average"] for item in breakdown)
        best_subjects = [item for item in breakdown if item["final_average"] == highest]
        weak_subjects = [item for item in breakdown if item["final_average"] == lowest]
        final_average = row.get("final_average")
        recommendation = (
            _performance_recommendation(final_average)
            if final_average is not None
            else "Performance data is not yet available for this student."
        )

    return [
        Paragraph("Strengths & Weaknesses Analysis", styles["SectionHeading"]),
        Paragraph("<b>Subject(s) of Excellence</b>", styles["BodyText"]),
        Paragraph(
            _pdf_subject_sentence_html(best_subjects, "best"), styles["BodyText"]
        ),
        Spacer(1, 6),
        Paragraph("<b>Area(s) for Improvement</b>", styles["BodyText"]),
        Paragraph(
            _pdf_subject_sentence_html(weak_subjects, "weak"), styles["BodyText"]
        ),
        Paragraph("Performance Insights & Recommendations", styles["SectionHeading"]),
        Paragraph(recommendation, styles["BodyText"]),
    ]


def _pdf_signature_flowables(styles, colors):
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, Table, TableStyle

    remarks = Table(
        [["Remarks:", ""], ["Signature:", "Date:"]],
        colWidths=[1.0 * inch, 5.7 * inch],
        rowHeights=[0.7 * inch, 0.45 * inch],
    )
    remarks.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d9e1ea")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("PADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return [
        Paragraph("Teacher/Adviser Remarks & Signature", styles["SectionHeading"]),
        remarks,
    ]


def _pdf_full_student_report_flowables(
    styles, colors, row, generated_by, academic_period=None
):
    if not academic_period:
        academic_period = row.get("academic_period")
    flowables = _pdf_student_info_flowables(
        styles, colors, row["student"], generated_by, academic_period=academic_period
    )
    flowables.extend(_pdf_performance_summary_flowables(styles, colors, row))
    breakdown = row.get("subject_breakdown") or []
    if breakdown:
        flowables.extend(_pdf_subject_breakdown_flowables(styles, colors, breakdown))
    flowables.extend(_pdf_analysis_flowables(styles, colors, row))
    flowables.extend(_pdf_signature_flowables(styles, colors))
    return flowables


def _section_report_subject_names(group_rows):
    subject_names = []
    seen = set()
    for row in group_rows:
        for item in row.get("subject_breakdown") or []:
            name = (
                item["subject"].name
                if hasattr(item["subject"], "name")
                else str(item["subject"])
            )
            if name not in seen:
                seen.add(name)
                subject_names.append(name)
    return subject_names


def _row_subject_grade_map(row):
    grade_map = {}
    for item in row.get("subject_breakdown") or []:
        name = (
            item["subject"].name
            if hasattr(item["subject"], "name")
            else str(item["subject"])
        )
        grade_map[name] = item["final_average"]
    return grade_map


def _student_grade_section_label(student):
    if student.section:
        return f"Grade {student.year_level} - {student.section.name}"
    return f"Grade {student.year_level} - Unassigned"


def _pdf_name_field(value):
    text = (value or "").strip()
    return text if text else "—"


def _pdf_bulk_plain_cell(value):
    text = str(value).strip() if value is not None else "—"
    return text if text else "—"


def _pdf_bulk_wrap_cell(styles, value, style_name="BulkTableCell"):
    return _pdf_table_text(styles, value, style_name)


def _pdf_section_students_table_flowables(styles, colors, group, page_width):
    from reportlab.lib.units import inch
    from reportlab.platypus import Spacer, Table, TableStyle

    rows = group["rows"]
    subject_names = _section_report_subject_names(rows)

    header_row = [
        "Student ID",
        "Last Name",
        "First Name",
        "Middle Name",
        _pdf_bulk_wrap_cell(styles, "Grade Level - Section", "BulkTableHeader"),
    ]
    for subject_name in subject_names:
        header_row.append(_pdf_bulk_wrap_cell(styles, subject_name, "BulkTableHeader"))
    header_row.append(_pdf_bulk_wrap_cell(styles, "Final Grade", "BulkTableHeader"))

    table_data = [header_row]
    for row in rows:
        student = row["student"]
        user = student.user
        has_performance = row.get("has_performance", False)
        grade_map = _row_subject_grade_map(row)
        data_row = [
            _pdf_bulk_plain_cell(user.username),
            _pdf_bulk_plain_cell(_pdf_name_field(user.last_name)),
            _pdf_bulk_plain_cell(_pdf_name_field(user.first_name)),
            _pdf_bulk_plain_cell(_pdf_name_field(student.middle_name)),
            _pdf_bulk_wrap_cell(
                styles, _student_grade_section_label(student), "BulkTableCell"
            ),
        ]
        for subject_name in subject_names:
            if subject_name in grade_map:
                data_row.append(
                    _pdf_bulk_wrap_cell(
                        styles, _pdf_pct(grade_map[subject_name]), "BulkTableCell"
                    )
                )
            else:
                data_row.append(_pdf_bulk_wrap_cell(styles, "—", "BulkTableCell"))
        data_row.append(
            _pdf_bulk_wrap_cell(
                styles,
                _pdf_pct(row.get("final_average")) if has_performance else "—",
                "BulkTableCellBold",
            )
        )
        table_data.append(data_row)

    id_width = 0.95 * inch
    last_name_width = 1.0 * inch
    first_name_width = 1.0 * inch
    middle_name_width = 0.85 * inch
    grade_section_width = 0.82 * inch
    final_width = 0.68 * inch
    fixed_width = (
        id_width
        + last_name_width
        + first_name_width
        + middle_name_width
        + grade_section_width
        + final_width
    )
    subject_count = len(subject_names)
    subject_width = (
        max((page_width - fixed_width) / subject_count, 0.5 * inch)
        if subject_count
        else 0.5 * inch
    )

    col_widths = [
        id_width,
        last_name_width,
        first_name_width,
        middle_name_width,
        grade_section_width,
    ]
    col_widths.extend([subject_width] * subject_count)
    col_widths.append(final_width)

    table = Table(table_data, colWidths=col_widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17233c")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("BACKGROUND", (-1, 1), (-1, -1), colors.HexColor("#fff5f8")),
                ("FONTNAME", (0, 0), (3, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (3, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (3, -1), 7.5),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("ALIGN", (1, 1), (3, -1), "LEFT"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-2, -1),
                    [colors.white, colors.HexColor("#f8fafc")],
                ),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d9e1ea")),
                ("PADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return [table, Spacer(1, 12)]


def _group_report_rows_by_section(report_rows):
    from collections import defaultdict

    grouped = defaultdict(list)
    section_map = {}
    for row in report_rows:
        student = row["student"]
        section = student.section
        key = section.id if section else 0
        if section:
            section_map[key] = section
        grouped[key].append(row)

    def sort_key(section_key):
        if section_key == 0:
            return ("99", "Unassigned")
        section = section_map[section_key]
        return (section.year_level, section.name)

    result = []
    for key in sorted(grouped.keys(), key=sort_key):
        section = section_map.get(key)
        result.append(
            {
                "section": section,
                "label": str(section) if section else "Unassigned",
                "rows": grouped[key],
            }
        )
    return result


def _get_subject_for_faculty_post(request, fp):
    subject_id = request.POST.get("subject_id")
    if not subject_id:
        return None
    return get_object_or_404(
        _curriculum_subjects_for_faculty(
            fp,
            academic_year=get_request_academic_year(request),
            strand=get_request_working_strand(request),
        ),
        id=subject_id,
    )


def _resolve_content_academic_year(subject, request=None):
    """Prefer the subject's academic year; otherwise use the request/active year."""
    if subject is not None and getattr(subject, "academic_year_id", None):
        return subject.academic_year
    if request is not None:
        return get_request_academic_year(request)
    return get_active_academic_year()


def _subject_workspace_groups(subjects, lessons=None, quizzes=None, activities=None):
    lessons_by_subject = {}
    for lesson in lessons or []:
        lessons_by_subject.setdefault(lesson.subject_id, []).append(lesson)

    quizzes_by_subject = {}
    for quiz in quizzes or []:
        quizzes_by_subject.setdefault(quiz.subject_id, []).append(quiz)

    activities_by_subject = {}
    for activity in activities or []:
        activities_by_subject.setdefault(activity.subject_id, []).append(activity)

    groups = []
    for subject in subjects:
        subject_lessons = lessons_by_subject.get(subject.id, [])
        subject_quizzes = quizzes_by_subject.get(subject.id, [])
        subject_activities = activities_by_subject.get(subject.id, [])
        groups.append(
            {
                "subject": subject,
                "lessons": subject_lessons,
                "quizzes": subject_quizzes,
                "activities": subject_activities,
                "lesson_count": len(subject_lessons),
                "quiz_count": len(subject_quizzes),
                "activity_count": len(subject_activities),
            }
        )
    return groups


def _add_curriculum_context(
    ctx, subjects, *, lessons=None, quizzes=None, activities=None
):
    ctx["curriculum_subjects"] = subjects
    ctx["subject_workspace_groups"] = _subject_workspace_groups(
        subjects,
        lessons=lessons,
        quizzes=quizzes,
        activities=activities,
    )


def _add_faculty_subject_picker_context(request, ctx, subjects):
    selected_grade = request.GET.get("grade")
    if selected_grade not in ("11", "12"):
        selected_grade = ""

    selected_quarter = request.GET.get("quarter")
    if selected_quarter not in ("FIRST", "SECOND", "THIRD", "FOURTH"):
        selected_quarter = ""

    visible_subjects = subjects
    if selected_grade:
        visible_subjects = subjects.filter(year_level=selected_grade)
    else:
        visible_subjects = SubjectContainer.objects.none()

    quarter_subjects = visible_subjects
    if selected_quarter:
        quarter_subjects = visible_subjects.filter(quarter=selected_quarter)
    else:
        quarter_subjects = SubjectContainer.objects.none()

    selected_subject = None
    subject_id = request.GET.get("subject")
    if subject_id and selected_grade and selected_quarter:
        selected_subject = quarter_subjects.filter(id=subject_id).first()

    ctx["selected_grade"] = selected_grade
    ctx["selected_quarter"] = selected_quarter
    ctx["visible_subjects"] = visible_subjects
    ctx["quarter_subjects"] = quarter_subjects
    ctx["semester_subjects"] = quarter_subjects  # Backward compatibility
    ctx["selected_subject"] = selected_subject
    ctx["auto_open_create_modal"] = (
        selected_subject and request.GET.get("open") == "create"
    )
    return selected_subject


def _add_student_subject_picker_context(request, ctx, profile, subjects):
    enrolled_grade = (profile.year_level or "").strip() if profile else ""
    if enrolled_grade not in ("11", "12") and profile and profile.section:
        enrolled_grade = (profile.section.year_level or "").strip()
    if enrolled_grade not in ("11", "12"):
        enrolled_grade = ""
    selected_grade = request.GET.get("grade")
    if selected_grade != enrolled_grade:
        selected_grade = enrolled_grade

    selected_quarter = request.GET.get("quarter")
    if selected_quarter not in ("FIRST", "SECOND", "THIRD", "FOURTH"):
        selected_quarter = ""

    visible_subjects = (
        subjects.filter(year_level=selected_grade)
        if selected_grade
        else SubjectContainer.objects.none()
    )
    quarter_subjects = (
        visible_subjects.filter(quarter=selected_quarter)
        if selected_quarter
        else SubjectContainer.objects.none()
    )

    selected_subject = None
    subject_id = request.GET.get("subject")
    if subject_id and selected_grade and selected_quarter:
        selected_subject = quarter_subjects.filter(id=subject_id).first()

    ctx["student_enrolled_grade"] = enrolled_grade
    ctx["selected_grade"] = selected_grade
    ctx["selected_quarter"] = selected_quarter
    ctx["visible_subjects"] = visible_subjects
    ctx["quarter_subjects"] = quarter_subjects
    ctx["semester_subjects"] = quarter_subjects  # Backward compatibility
    ctx["selected_subject"] = selected_subject
    return selected_subject


def _subject_performance_summary(subjects, quizzes=None, activities=None, profile=None):
    subject_map = {subject.id: subject for subject in subjects}
    quizzes_by_subject = {}
    for quiz in quizzes or []:
        if quiz.subject_id in subject_map:
            quizzes_by_subject.setdefault(quiz.subject_id, []).append(quiz)

    activities_by_subject = {}
    for activity in activities or []:
        if activity.subject_id in subject_map:
            activities_by_subject.setdefault(activity.subject_id, []).append(activity)

    summary = {
        subject.id: {
            "subject": subject,
            "quiz_count": 0,
            "activity_count": 0,
            "quiz_scores": [],
            "activity_scores": [],
            "has_content": False,
            "has_performance": False,
            "quiz_average": None,
            "activity_average": None,
            "average": None,
        }
        for subject in subjects
    }

    submitted_activity_ids = set()
    if profile and activities is not None:
        activity_ids = [activity.id for activity in activities]
        if activity_ids:
            submitted_activity_ids = set(
                ActivitySubmission.objects.filter(
                    student=profile,
                    activity_id__in=activity_ids,
                ).values_list("activity_id", flat=True)
            )

    for subject_id, row in summary.items():
        subject_quizzes = quizzes_by_subject.get(subject_id, [])
        subject_activities = activities_by_subject.get(subject_id, [])
        row["quiz_count"] = len(subject_quizzes)
        row["activity_count"] = len(subject_activities)
        row["has_content"] = bool(subject_quizzes or subject_activities)
        if not row["has_content"]:
            subject = subject_map.get(subject_id)
            if subject:
                subject.performance_summary = row
            continue

        for quiz in subject_quizzes:
            attempt = getattr(quiz, "student_attempt", None)
            row["quiz_scores"].append(attempt.percentage() if attempt else 0)

        for activity in subject_activities:
            submitted = (
                getattr(activity, "student_submission", None)
                or activity.id in submitted_activity_ids
            )
            row["activity_scores"].append(100 if submitted else 0)

        quiz_average = (
            round(sum(row["quiz_scores"]) / len(row["quiz_scores"]), 2)
            if row["quiz_count"]
            else 100
        )
        activity_average = (
            round(sum(row["activity_scores"]) / len(row["activity_scores"]), 2)
            if row["activity_count"]
            else 100
        )
        row["quiz_average"] = quiz_average
        row["activity_average"] = activity_average
        row["has_performance"] = True
        row["average"] = round((quiz_average + activity_average) / 2, 2)
        subject = subject_map.get(subject_id)
        if subject:
            subject.performance_summary = row

    return summary


def _empty_subject_performance(subject):
    return {
        "subject": subject,
        "quiz_count": 0,
        "activity_count": 0,
        "quiz_scores": [],
        "activity_scores": [],
        "has_content": False,
        "has_performance": False,
        "quiz_average": None,
        "activity_average": None,
        "average": None,
    }


def _attach_subject_performance(subjects, summary):
    rendered_subjects = list(subjects)
    for subject in rendered_subjects:
        subject.performance_summary = summary.get(
            subject.id, _empty_subject_performance(subject)
        )
    return rendered_subjects


def _validate_activity_image_upload(uploaded):
    """Return error message or None if acceptable for drawing submissions."""
    if not uploaded:
        return None
    max_bytes = MAX_ACTIVITY_FILE_MB * 1024 * 1024
    if uploaded.size > max_bytes:
        return f"Image must be under {MAX_ACTIVITY_FILE_MB} MB."
    ct = (uploaded.content_type or "").lower()
    if not ct.startswith("image/"):
        return "Please upload an image file (JPEG, PNG, GIF, or WebP)."
    return None


def _validate_activity_quiz_file_upload(uploaded):
    """Return error message or None if acceptable for a faculty-uploaded PDF quiz."""
    if not uploaded:
        return "Please upload the PDF quiz file."
    max_bytes = MAX_DIAGRAM_FILE_MB * 1024 * 1024
    if uploaded.size > max_bytes:
        return f"PDF quiz file must be under {MAX_DIAGRAM_FILE_MB} MB."
    name = (uploaded.name or "").lower()
    ct = (uploaded.content_type or "").lower()
    if ct != "application/pdf" and not name.endswith(".pdf"):
        return "Please upload a PDF file for the file quiz."
    return None


def _validate_activity_answer_file_upload(uploaded):
    """Return error message or None if acceptable for file quiz answers."""
    if not uploaded:
        return None
    max_bytes = MAX_ACTIVITY_FILE_MB * 1024 * 1024
    if uploaded.size > max_bytes:
        return f"Answer file must be under {MAX_ACTIVITY_FILE_MB} MB."
    name = (uploaded.name or "").lower()
    blocked_extensions = (
        ".bat",
        ".cmd",
        ".com",
        ".exe",
        ".js",
        ".msi",
        ".ps1",
        ".scr",
        ".sh",
        ".vbs",
    )
    if name.endswith(blocked_extensions):
        return "This file type is not allowed for answers."
    return None


def _activity_submission_complete(activity, text, has_file):
    """Whether text/file requirements for the activity type are met."""
    t = (text or "").strip()
    if activity.activity_type == "CREATIVE_WRITING":
        return bool(t)
    if activity.activity_type == "DRAWING":
        return has_file
    if activity.activity_type == "FILE_QUIZ":
        return has_file
    return bool(t) or has_file


def _get_student_quiz_trail(profile, year_level):
    """Return active quizzes annotated with this student's route status."""
    quizzes = list(
        profile.get_accessible_quizzes()
        .select_related("subject")
        .prefetch_related("questions")
        .order_by("-created_at")
    )

    attempts_map = {
        attempt.quiz_id: attempt
        for attempt in QuizAttempt.objects.filter(student=profile).select_related(
            "quiz"
        )
    }
    now = timezone.now()
    qids = [quiz.id for quiz in quizzes]
    active_by_quiz = {}
    if qids:
        active_by_quiz = {
            sess.quiz_id: sess
            for sess in QuizSession.objects.filter(
                student=profile,
                status=QuizSession.STATUS_ACTIVE,
                ends_at__gt=now,
                quiz_id__in=qids,
            )
        }

    for idx, quiz in enumerate(quizzes, start=1):
        quiz.route_index = idx
        quiz.is_badge_goal = idx % 10 == 0
        quiz.badge_goal_level = idx // 10 if quiz.is_badge_goal else 0
        attempt = attempts_map.get(quiz.id)
        sess = active_by_quiz.get(quiz.id)
        quiz.student_attempt = attempt
        quiz.active_quiz_session = sess
        quiz.active_session_remaining = sess.remaining_seconds(now) if sess else None
        quiz.is_locked = profile.xp < quiz.required_xp_to_unlock
        if attempt:
            quiz.trail_status = "completed"
            quiz.mastery_percent = attempt.percentage()
            quiz.mastery_label = (
                "Master"
                if quiz.mastery_percent >= 90
                else (
                    "Elite"
                    if quiz.mastery_percent >= 75
                    else (
                        "Apprentice" if quiz.mastery_percent >= 50 else "Needs Practice"
                    )
                )
            )
        elif quiz.is_locked:
            quiz.trail_status = "locked"
            quiz.mastery_percent = 0
            quiz.mastery_label = f"Needs {quiz.required_xp_to_unlock} XP"
        elif sess:
            quiz.trail_status = "in_progress"
            quiz.mastery_percent = 35
            quiz.mastery_label = "In Progress"
        else:
            quiz.trail_status = "ready"
            quiz.mastery_percent = 0
            quiz.mastery_label = "Ready"

    return quizzes, attempts_map


def _get_student_quiz_badges(profile):
    """Dynamic earned badges: one badge for every 10 completed quiz attempts."""
    completed_count = QuizAttempt.objects.filter(student=profile).count()
    earned = []
    for milestone in range(10, completed_count + 1, 10):
        tier = milestone // 10
        earned.append(
            {
                "title": f"Quiz Trail {tier}",
                "subtitle": f"{milestone} quizzes completed",
                "milestone": milestone,
                "tier": tier,
                "icon": "bi-award-fill" if tier % 2 else "bi-patch-check-fill",
            }
        )

    next_milestone = ((completed_count // 10) + 1) * 10
    return {
        "quiz_badges": earned,
        "quiz_badge_count": len(earned),
        "quiz_completed_count": completed_count,
        "next_quiz_badge_milestone": next_milestone,
        "next_quiz_badge_remaining": max(0, next_milestone - completed_count),
    }


# ---------------------------------------------------------------------------
# Landing Page
# ---------------------------------------------------------------------------


def index(request):
    """Role-selection landing page."""
    return render(request, "core/index.html", {})


def logout_user(request):
    logout(request)
    messages.info(request, "You have been logged out.")
    response = redirect("index")
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    return response


@login_required
def notification_open(request, notification_id):
    notification = get_object_or_404(
        Notification,
        id=notification_id,
        user=request.user,
    )
    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=["is_read"])

    if notification.url:
        return redirect(notification.url)

    if request.user.is_student:
        return redirect("student_dashboard")
    if request.user.is_faculty:
        return redirect("faculty_dashboard")
    return redirect("index")


@never_cache
def admin_portal_login(request):
    if _is_portal_admin(request.user):
        return redirect("admin_portal")

    if request.method == "POST":
        username = request.POST.get("username")
        password = request.POST.get("password")
        user = authenticate(request, username=username, password=password)
        if user is not None and (user.is_staff or user.is_superuser):
            login(request, user)
            messages.success(request, "Welcome to the Admin Portal.")
            return _redirect_after_login("admin_portal")
        messages.error(request, "Invalid admin credentials.")

    return render(request, "core/admin_login.html", {})


@login_required(login_url="admin_portal_login")
@user_passes_test(_is_portal_admin, login_url="admin_portal_login")
def admin_portal(request):
    grade_filter = (request.GET.get("grade") or "").strip()
    section_filter = (request.GET.get("section") or "").strip()
    report_grade_filter = (request.GET.get("report_grade") or "").strip()
    report_section_filter = (request.GET.get("report_section") or "").strip()
    pending_admissions = (
        StudentProfile.objects.filter(admission_status=StudentProfile.ADMISSION_PENDING)
        .select_related("user", "section")
        .order_by("user__first_name", "user__username")
    )
    dashboard_student_queryset = StudentProfile.objects.filter(
        admission_status=StudentProfile.ADMISSION_APPROVED
    )
    approved_students = (
        dashboard_student_queryset
        .select_related("user", "section")
        .order_by(
            "user__last_name",
            "user__first_name",
            "middle_name",
            "user__username",
        )
    )
    if grade_filter in ("11", "12"):
        approved_students = approved_students.filter(year_level=grade_filter)

    Section.ensure_defaults()
    available_sections = Section.objects.order_by("year_level", "name")
    overview_section_options = available_sections
    if grade_filter in ("11", "12"):
        overview_section_options = available_sections.filter(year_level=grade_filter)

    if section_filter:
        section_match = overview_section_options.filter(id=section_filter).first()
        if section_match:
            approved_students = approved_students.filter(section_id=section_match.id)
        else:
            section_filter = ""

    if report_section_filter:
        section_match = available_sections.filter(id=report_section_filter).first()
        if report_grade_filter in ("11", "12") and section_match:
            if section_match.year_level != report_grade_filter:
                section_match = None
        if not section_match:
            report_section_filter = ""

    generated_by = request.user.get_full_name() or request.user.username
    report_rows = _admin_generate_report_rows(
        report_grade_filter,
        report_section_filter,
        generated_by=generated_by,
        academic_year=get_request_academic_year(request),
    )
    report_payload = {
        str(row["student"].id): json.loads(row["report_json"]) for row in report_rows
    }

    student_master_students = dashboard_student_queryset.select_related(
        "user", "section"
    )
    student_master_students = student_master_students.order_by(
        "user__last_name",
        "user__first_name",
        "middle_name",
        "user__username",
    )

    student_master_groups = {"11": {}, "12": {}}
    for section in available_sections:
        student_master_groups.setdefault(section.year_level, {}).setdefault(
            section.name, []
        )
    for profile in student_master_students:
        section = profile.section.name if profile.section else "Unassigned"
        student_master_groups.setdefault(profile.year_level, {}).setdefault(
            section, []
        ).append(profile)

    def _student_master_sort_key(profile):
        return (
            (profile.user.last_name or "").lower(),
            (profile.user.first_name or "").lower(),
            (profile.middle_name or "").lower(),
            profile.user.username,
        )

    for year_level in ("11", "12"):
        grouped_sections = student_master_groups[year_level]
        for section_name in grouped_sections:
            grouped_sections[section_name].sort(key=_student_master_sort_key)
        student_master_groups[year_level] = dict(
            sorted(grouped_sections.items(), key=lambda item: item[0].lower())
        )

        dashboard_grade_counts = {
            row["year_level"]: row["total"]
            for row in dashboard_student_queryset.values("year_level").annotate(
                total=Count("id")
            )
        }
        dashboard_gender_counts = {
            row["gender"]: row["total"]
            for row in dashboard_student_queryset.values("gender").annotate(
                total=Count("id")
            )
        }
        dashboard_section_rows = list(
            dashboard_student_queryset.values(
                "section_id", "section__name", "year_level", "strand"
            )
            .annotate(total=Count("id"))
            .order_by("year_level", "strand", "section__name")
        )
        dashboard_strand_rows = list(
            dashboard_student_queryset.values("strand")
            .annotate(total=Count("id"))
            .order_by("strand")
        )
        dashboard_gender_labels = ["Male", "Female"]
        dashboard_gender_values = [
            dashboard_gender_counts.get("Male", 0),
            dashboard_gender_counts.get("Female", 0),
        ]
        if dashboard_gender_counts.get("", 0):
            dashboard_gender_labels.append("Not provided")
            dashboard_gender_values.append(dashboard_gender_counts[""])

        dashboard_analytics = {
            "total": dashboard_student_queryset.count(),
            "male_students": dashboard_gender_counts.get("Male", 0),
            "female_students": dashboard_gender_counts.get("Female", 0),
            "grade": {
                "labels": ["Grade 11", "Grade 12"],
                "values": [
                    dashboard_grade_counts.get("11", 0),
                    dashboard_grade_counts.get("12", 0),
                ],
            },
            "gender": {
                "labels": dashboard_gender_labels,
                "values": dashboard_gender_values,
            },
            "sections": {
                "labels": [
                    "Grade {} - {} - {}".format(
                        row["year_level"] or "Unknown",
                        row["strand"] or "Unknown strand",
                        row["section__name"] or "Unassigned",
                    )
                    for row in dashboard_section_rows
                ],
                "values": [row["total"] for row in dashboard_section_rows],
            },
            "strands": {
                "labels": [
                    row["strand"] or "Unspecified" for row in dashboard_strand_rows
                ],
                "values": [row["total"] for row in dashboard_strand_rows],
            },
            "assigned_sections": sum(
                1 for row in dashboard_section_rows if row["section_id"] is not None
            ),
        }

    faculty_profiles = FacultyProfile.objects.select_related("user").order_by(
        "user__first_name", "user__username"
    )

    notification_ctx = _notification_context(request.user)
    ay_ctx = _academic_year_context(request)
    strand_ctx = _working_strand_context(request)

    return render(
        request,
        "core/admin_portal.html",
        {
            "pending_admissions": pending_admissions,
            "approved_students": approved_students,
            "dashboard_analytics": dashboard_analytics,
            "student_master_groups": student_master_groups,
            "available_sections": available_sections,
            "overview_section_options": overview_section_options,
            "faculty_profiles": faculty_profiles,
            "grade_filter": grade_filter,
            "section_filter": section_filter,
            "report_grade_filter": report_grade_filter,
            "report_section_filter": report_section_filter,
            "report_rows": report_rows,
            "report_payload": report_payload,
            "notifications": notification_ctx["notifications"],
            "unread_notification_count": notification_ctx["unread_notification_count"],
            **ay_ctx,
            **strand_ctx,
        },
    )


@login_required(login_url="admin_portal_login")
@user_passes_test(_is_portal_admin, login_url="admin_portal_login")
@require_POST
def admin_admission_decision(request, student_id):
    decision = (request.POST.get("decision") or "").strip().lower()
    reason = (request.POST.get("reason") or "").strip()
    corrected_email = (request.POST.get("email") or "").strip()

    if decision not in ("approve", "reject"):
        messages.error(request, "Invalid admission decision.")
        return redirect("admin_portal")

    try:
        with transaction.atomic():
            profile = (
                StudentProfile.objects.select_for_update()
                .select_related("user")
                .get(id=student_id)
            )

            if profile.admission_status != StudentProfile.ADMISSION_PENDING:
                messages.warning(
                    request,
                    "This admission request has already been reviewed.",
                )
                return redirect("admin_portal")

            if corrected_email:
                try:
                    validate_email(corrected_email)
                except ValidationError as exc:
                    raise ValueError(
                        f"The student's registered email address is invalid: {corrected_email}"
                    ) from exc
                if corrected_email != (profile.user.email or "").strip():
                    profile.user.email = corrected_email
                    profile.user.save(update_fields=["email"])

            _send_admission_email(profile, decision, reason)

            profile.admission_reviewed_at = timezone.now()
            user_update_fields = ["is_active"]
            if decision == "approve":
                profile.admission_status = StudentProfile.ADMISSION_APPROVED
                profile.admission_rejection_reason = ""
                profile.user.is_active = True
            else:
                profile.admission_status = StudentProfile.ADMISSION_REJECTED
                profile.admission_rejection_reason = reason
                profile.user.is_active = False

            profile.user.save(update_fields=user_update_fields)
            profile.save(
                update_fields=[
                    "admission_status",
                    "admission_rejection_reason",
                    "admission_reviewed_at",
                ]
            )

            # Mark notifications for this student as read for the admin
            Notification.objects.filter(
                user=request.user,
                title="New Student Registration",
                is_read=False,
            ).update(is_read=True)
    except StudentProfile.DoesNotExist:
        messages.error(request, "Admission request not found.")
        return redirect("admin_portal")
    except (BadHeaderError, ValueError, smtplib.SMTPException, OSError) as exc:
        messages.error(
            request,
            f"Admission decision was not saved because the email could not be sent: {exc}",
        )
        return redirect("admin_portal")

    if decision == "approve":
        messages.success(
            request,
            "Admission confirmed and email sent successfully.",
        )
    else:
        messages.warning(
            request,
            "Rejection email sent successfully.",
        )

    return redirect("admin_portal")


@login_required(login_url="admin_portal_login")
@user_passes_test(_is_portal_admin, login_url="admin_portal_login")
@require_POST
def admin_faculty_create(request):
    employee_id = (request.POST.get("employee_id") or "").strip()
    first_name = (request.POST.get("first_name") or "").strip()
    middle_initial = (request.POST.get("middle_initial") or "").strip()
    last_name = (request.POST.get("last_name") or "").strip()
    email = (request.POST.get("email") or "").strip()
    section_ids = request.POST.getlist("section_ids")
    selected_sections = Section.objects.filter(id__in=section_ids).order_by(
        "year_level", "name"
    )
    selected_years = {section.year_level for section in selected_sections}
    handled_year_level = selected_years.pop() if len(selected_years) == 1 else "ALL"
    handled_sections = ", ".join(str(section) for section in selected_sections)
    password = (request.POST.get("password") or "").strip() or secrets.token_urlsafe(8)

    if not employee_id or not first_name or not last_name:
        messages.error(request, "Employee ID, first name, and last name are required.")
        return redirect("admin_portal")
    if User.objects.filter(username=employee_id).exists():
        messages.error(request, "A user with that employee ID already exists.")
        return redirect("admin_portal")

    full_name = f"{first_name} {middle_initial + ' ' if middle_initial else ''}{last_name}".strip()

    department = "General Education"

    user = User.objects.create_user(
        username=employee_id,
        password=password,
        first_name=first_name,
        last_name=last_name,
        email=email,
        is_faculty=True,
        is_active=True,
    )
    faculty_profile = FacultyProfile.objects.create(
        user=user,
        employee_id=employee_id,
        department=department,
        middle_initial=middle_initial,
        handled_year_level=(
            handled_year_level if handled_year_level in ("11", "12", "ALL") else "ALL"
        ),
        handled_sections=handled_sections,
    )
    adviser_section_ids = request.POST.getlist("adviser_section_ids")
    if selected_sections:
        faculty_profile.teaching_sections.add(*selected_sections)
        for section in selected_sections:
            if str(section.id) in adviser_section_ids:
                section.adviser = faculty_profile
                section.save(update_fields=["adviser"])
    _send_notification_email(
        "LDM Learn Path faculty account created",
        (
            "Your LDM Learn Path faculty account has been created.\n\n"
            f"Employee ID: {employee_id}\n"
            f"Temporary password: {password}\n\n"
            "Please log in and change your password if needed."
        ),
        email,
    )
    messages.success(request, f"Faculty account created for {full_name}.")
    return redirect("admin_portal")


@login_required(login_url="admin_portal_login")
@user_passes_test(_is_portal_admin, login_url="admin_portal_login")
@require_POST
def admin_faculty_update(request, faculty_id):
    profile = get_object_or_404(
        FacultyProfile.objects.select_related("user"), id=faculty_id
    )
    first_name = (request.POST.get("first_name") or "").strip()
    last_name = (request.POST.get("last_name") or "").strip()
    full_name = (request.POST.get("full_name") or "").strip()
    middle_initial = (request.POST.get("middle_initial") or "").strip()
    email = (request.POST.get("email") or "").strip()
    new_password = (request.POST.get("new_password") or "").strip()
    confirm_password = (request.POST.get("confirm_password") or "").strip()

    if full_name and (not first_name or not last_name):
        name_parts = full_name.split()
        if name_parts:
            first_name = name_parts[0]
            last_name = " ".join(name_parts[1:]) if len(name_parts) > 1 else ""

    if not first_name or not last_name:
        messages.error(request, "First name and last name are required.")
        return redirect("admin_portal")

    if new_password or confirm_password:
        if new_password != confirm_password:
            messages.error(request, "New password and confirmation do not match.")
            return redirect("admin_portal")
        if len(new_password) < 6:
            messages.error(request, "Password must be at least 6 characters.")
            return redirect("admin_portal")

    profile.user.first_name = first_name
    profile.user.last_name = last_name
    profile.user.email = email
    user_update_fields = ["first_name", "last_name", "email"]
    password_reset = bool(new_password)
    if password_reset:
        profile.user.set_password(new_password)
        user_update_fields.append("password")
    profile.user.save(update_fields=user_update_fields)

    profile.middle_initial = middle_initial

    section_ids = request.POST.getlist("section_ids")
    sections = Section.objects.filter(id__in=section_ids).order_by("year_level", "name")
    selected_years = {section.year_level for section in sections}
    handled_year_level = selected_years.pop() if len(selected_years) == 1 else "ALL"
    handled_sections = ", ".join(str(section) for section in sections)

    profile.handled_year_level = (
        handled_year_level if handled_year_level in ("11", "12", "ALL") else "ALL"
    )
    profile.handled_sections = handled_sections
    profile.save(
        update_fields=["middle_initial", "handled_year_level", "handled_sections"]
    )

    if sections.exists():
        profile.teaching_sections.set(sections)
    else:
        profile.teaching_sections.clear()

    if password_reset and email:
        try:
            _send_notification_email(
                "LDM Learn Path faculty password reset",
                (
                    "Your LDM Learn Path faculty password was reset by an administrator.\n\n"
                    f"Employee ID: {profile.user.username}\n"
                    f"New temporary password: {new_password}\n\n"
                    "Please log in and change your password if needed."
                ),
                email,
            )
        except (BadHeaderError, ValueError, smtplib.SMTPException, OSError) as exc:
            messages.warning(
                request,
                f"Faculty account updated, but the password reset email could not be sent: {exc}",
            )
            return redirect("admin_portal")

    if password_reset:
        messages.success(
            request,
            f"Faculty account updated for {first_name} {last_name}. Password has been reset.",
        )
    else:
        messages.success(
            request, f"Faculty account updated for {first_name} {last_name}."
        )
    return redirect("admin_portal")


@login_required(login_url="admin_portal_login")
@user_passes_test(_is_portal_admin, login_url="admin_portal_login")
@require_POST
def admin_academic_year_add(request):
    """Create a new Academic Year from a start calendar year (e.g. 2028 → 2028-2029)."""
    raw_start = (request.POST.get("start_year") or "").strip()
    try:
        start_year = int(raw_start)
    except (TypeError, ValueError):
        messages.error(request, "Enter a valid start year (for example, 2028).")
        return redirect(f"{reverse('admin_portal')}#academic-year-pane")

    if start_year < 2000 or start_year > 2100:
        messages.error(request, "Start year must be between 2000 and 2100.")
        return redirect(f"{reverse('admin_portal')}#academic-year-pane")

    end_year = start_year + 1
    label = f"{start_year}-{end_year}"
    existing = AcademicYear.objects.filter(label=label).exists()
    AcademicYear.get_or_create_for_start(start_year)
    if existing:
        messages.info(request, f"Academic Year {label} already exists.")
    else:
        messages.success(request, f"Academic Year {label} was added.")
    return redirect(f"{reverse('admin_portal')}#academic-year-pane")


@login_required(login_url="admin_portal_login")
@user_passes_test(_is_portal_admin, login_url="admin_portal_login")
@require_POST
def admin_academic_year_set_active(request, year_id):
    """Mark one Academic Year as the school-wide active year (used by students)."""
    ay = get_object_or_404(AcademicYear, id=year_id)
    ay.is_active = True
    ay.save()
    set_request_academic_year(request, ay.id)
    messages.success(
        request,
        f"School-wide active Academic Year is now {ay.label}. Students will see this year.",
    )
    return redirect(f"{reverse('admin_portal')}#academic-year-pane")


@login_required(login_url="admin_portal_login")
@user_passes_test(_is_portal_admin, login_url="admin_portal_login")
def admin_generate_report_pdf(request):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import inch
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

    report_grade_filter = (request.GET.get("report_grade") or "").strip()
    report_section_filter = (request.GET.get("report_section") or "").strip()
    generated_by = request.user.get_full_name() or request.user.username

    report_rows = _admin_generate_report_rows(
        report_grade_filter,
        report_section_filter,
        generated_by=generated_by,
        academic_year=get_request_academic_year(request),
    )
    if not report_rows:
        messages.error(
            request,
            "No students match the selected grade level and set filters.",
            fail_silently=True,
        )
        redirect_url = reverse("admin_portal")
        query = urlencode(
            {
                key: value
                for key, value in (
                    ("report_grade", report_grade_filter),
                    ("report_section", report_section_filter),
                )
                if value
            }
        )
        if query:
            redirect_url = f"{redirect_url}?{query}"
        return redirect(redirect_url)

    section_groups = _group_report_rows_by_section(report_rows)
    styles, colors = _pdf_build_styles()
    page_size = landscape(A4)
    horizontal_margin = 0.45 * inch
    page_width = page_size[0] - (horizontal_margin * 2)
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=page_size,
        rightMargin=horizontal_margin,
        leftMargin=horizontal_margin,
        topMargin=0.45 * inch,
        bottomMargin=0.45 * inch,
        title="Student Academic Performance Report",
    )

    story = _pdf_report_header_flowables(
        styles,
        colors,
        "Student Academic Performance Report",
    )
    story.append(
        Paragraph(
            f"Generated By: {escape(generated_by)}",
            styles["SmallMuted"],
        )
    )
    story.append(
        Paragraph(
            f"Total Students: {len(report_rows)}",
            styles["SmallMuted"],
        )
    )
    story.append(Spacer(1, 12))

    for group_index, group in enumerate(section_groups):
        if group_index > 0:
            story.append(PageBreak())

        story.append(Paragraph(group["label"], styles["SectionHeading"]))
        story.append(
            Paragraph(
                f"{len(group['rows'])} student(s) in this set",
                styles["SmallMuted"],
            )
        )
        story.append(Spacer(1, 8))
        story.extend(
            _pdf_section_students_table_flowables(styles, colors, group, page_width)
        )

    doc.build(story)
    buffer.seek(0)
    date_stamp = timezone.localtime().strftime("%Y%m%d")
    filename = f"admin_student_report_{date_stamp}.pdf"
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


# ---------------------------------------------------------------------------
# Student Auth Views
# ---------------------------------------------------------------------------


@never_cache
def student_login(request):
    if request.user.is_authenticated and request.user.is_student:
        return redirect("student_dashboard")

    context = {}
    if request.session.pop("register_success_modal", False):
        context["show_register_success_modal"] = True
        context["register_success_first_name"] = request.session.pop(
            "register_success_first_name", ""
        )
    if request.method == "POST":
        student_id = (request.POST.get("student_id") or "").strip()
        password = request.POST.get("password")
        if not student_id.isdigit() or len(student_id) != 12:
            messages.warning(request, "LRN Number must be exactly 12 digits.")
            return render(request, "core/student_login.html", context)
        user = authenticate(request, username=student_id, password=password)
        if user is not None:
            if user.is_student:
                try:
                    profile = user.student_profile
                    if profile.admission_status != StudentProfile.ADMISSION_APPROVED:
                        messages.error(
                            request,
                            "Your admission is not approved yet. Please wait for admin approval.",
                        )
                        return redirect("student_login")
                except StudentProfile.DoesNotExist:
                    messages.error(request, "Student profile not found.")
                    return redirect("student_login")
                login(request, user)
                first_name = (user.first_name or user.username).split()[0]
                messages.success(request, f"Welcome back, {first_name}!")
                return _redirect_after_login("student_dashboard")
            else:
                messages.error(request, "This account is not registered as a student.")
        else:
            pending_user = User.objects.filter(
                username=student_id, is_student=True
            ).first()
            if pending_user:
                try:
                    profile = pending_user.student_profile
                    if profile.admission_status == StudentProfile.ADMISSION_PENDING:
                        messages.error(
                            request,
                            "Your registration is pending admin approval.",
                        )
                    elif profile.admission_status == StudentProfile.ADMISSION_REJECTED:
                        messages.error(
                            request,
                            "Your registration was rejected. Please contact the school admin.",
                        )
                    else:
                        messages.error(request, "Invalid LRN Number or Password.")
                except StudentProfile.DoesNotExist:
                    messages.error(request, "Invalid LRN Number or Password.")
            else:
                messages.error(request, "Invalid LRN Number or Password.")

    return render(request, "core/student_login.html", context)


def student_register(request):
    context = {"form_data": {}}
    valid_sections = {
        strand: {
            year: set(names) for year, names in by_year.items()
        }
        for strand, by_year in Section.DEFAULT_SECTIONS.items()
    }
    if request.method == "POST":
        def invalid_form(message, level=messages.ERROR):
            messages.add_message(request, level, message)
            context["form_data"] = {
                field: request.POST.get(field, "")
                for field in (
                    "student_id",
                    "first_name",
                    "middle_name",
                    "last_name",
                    "email",
                    "gender",
                    "strand",
                    "year_level",
                    "section",
                    "privacy_agreement",
                )
            }
            return render(request, "core/student_register.html", context)

        student_id = (request.POST.get("student_id") or "").strip()
        first_name = (request.POST.get("first_name") or "").strip()
        middle_name = (request.POST.get("middle_name") or "").strip()
        last_name = (request.POST.get("last_name") or "").strip()
        email = (request.POST.get("email") or "").strip()
        gender = (request.POST.get("gender") or "").strip()
        strand = (request.POST.get("strand") or "").strip().upper()
        year_level = (request.POST.get("year_level") or "").strip()
        section_raw = (request.POST.get("section") or "").strip()
        password = request.POST.get("password") or ""
        confirm_password = request.POST.get("confirm_password") or ""
        privacy_agreement = request.POST.get("privacy_agreement")

        if not first_name or not last_name:
            return invalid_form("First name and last name are required.")

        if any(ch.isdigit() for ch in first_name) or any(
            ch.isdigit() for ch in last_name
        ):
            return invalid_form("First name and last name cannot contain numbers.")

        if middle_name and any(ch.isdigit() for ch in middle_name):
            return invalid_form("Middle name cannot contain numbers.")

        if not email:
            return invalid_form("Email address is required.")

        try:
            validate_email(email)
        except ValidationError:
            return invalid_form(
                "Enter a valid email address (example: name@gmail.com).",
            )

        if not student_id.isdigit() or len(student_id) != 12:
            return invalid_form(
                "LRN Number must be exactly 12 digits.",
                level=messages.WARNING,
            )

        valid_genders = {
            value for value, _label in StudentProfile.GENDER_CHOICES
        }
        if not gender:
            return invalid_form("Please select your gender.")
        if gender not in valid_genders:
            return invalid_form("Please select either Male or Female.")

        if strand not in valid_sections:
            return invalid_form("Please select a valid academic strand.")

        if year_level not in valid_sections[strand]:
            return invalid_form("Please select a valid year level.")

        section_name = next(
            (
                name
                for name in valid_sections[strand][year_level]
                if name.upper() == section_raw.upper()
            ),
            None,
        )
        if not section_name:
            return invalid_form(
                "Please select a valid section for the chosen strand and year level.",
            )

        if not password or not confirm_password:
            return invalid_form("Password and confirm password are required.")

        if password != confirm_password:
            return invalid_form("Passwords do not match.")

        if not privacy_agreement:
            return invalid_form("Please accept the data privacy agreement.")

        if User.objects.filter(username=student_id).exists():
            return invalid_form("That LRN Number is already registered.")

        Section.ensure_defaults()
        section, _created = Section.objects.get_or_create(
            strand=strand,
            year_level=year_level,
            name=section_name,
        )

        user = User.objects.create_user(
            username=student_id,
            password=password,
            is_student=True,
            is_active=False,
            first_name=first_name,
            last_name=last_name,
            email=email,
        )
        profile = StudentProfile.objects.create(
            user=user,
            middle_name=middle_name,
            gender=gender,
            year_level=year_level,
            section=section,
            strand=strand,
            admission_status=StudentProfile.ADMISSION_PENDING,
        )
        _send_new_registration_admin_email(request, user, profile)
        _notify_admins_new_registration(user, profile)
        request.session["register_success_modal"] = True
        request.session["register_success_first_name"] = first_name
        return redirect("student_login")

    return render(request, "core/student_register.html", context)


# ---------------------------------------------------------------------------
# Student Dashboard Views
# ---------------------------------------------------------------------------


@login_required(login_url="student_login")
@require_POST
def mark_pet_reward_seen(request):
    """Dismiss the "new companion" celebration for the currently unlocked tier."""
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False}, status=404)
    current_tier = _student_pet_tier_for_xp(profile.xp)
    current_tier_num = current_tier["tier"] if current_tier else 0
    if current_tier_num > profile.pet_highest_tier_seen:
        profile.pet_highest_tier_seen = current_tier_num
        profile.pet_unlocked_at = timezone.now()
        profile.save(update_fields=["pet_highest_tier_seen", "pet_unlocked_at"])
    return JsonResponse({"ok": True})


@login_required(login_url="student_login")
def student_dashboard(request):
    context = get_student_context(request)
    context.update(_get_student_xp_metrics(request.user))

    next_quiz = None
    next_lesson = None
    try:
        profile = request.user.student_profile
        year_level = context.get("student_year_level", "ALL")
        attempted_quiz_ids = set(
            QuizAttempt.objects.filter(student=profile).values_list(
                "quiz_id", flat=True
            )
        )
        completed_lesson_ids = set(
            LessonProgress.objects.filter(student=profile).values_list(
                "lesson_id", flat=True
            )
        )
        quiz_query = Quiz.objects.filter(status="ACTIVE").filter(
            Q(target_year_level=year_level) | Q(target_year_level="ALL")
        )
        if profile.section:
            quiz_query = quiz_query.filter(
                Q(sections__isnull=True) | Q(sections=profile.section)
            )
        all_quizzes, _attempts_map = _get_student_quiz_trail(profile, year_level)
        all_activities = list(
            profile.get_accessible_activities()
            .select_related("subject")
            .prefetch_related("sections")
            .order_by("-created_at")
        )
        subjects = _curriculum_subjects_for_student(profile)
        subject_performance = _subject_performance_summary(
            subjects, quizzes=all_quizzes, activities=all_activities, profile=profile
        )
        context["strand_mastery_subjects"] = [
            row for row in subject_performance.values() if row["has_performance"]
        ]
        context.update(
            build_career_recommendations(
                subject_performance, all_quizzes, profile=profile
            )
        )
        next_quiz = (
            quiz_query.exclude(id__in=attempted_quiz_ids)
            .order_by("-created_at")
            .first()
        )
        next_lesson = (
            profile.get_accessible_lessons()
            .exclude(id__in=completed_lesson_ids)
            .order_by("-created_at")
            .first()
        )
    except StudentProfile.DoesNotExist:
        pass
    context.setdefault("strand_mastery_subjects", [])
    context.setdefault("career_primary", None)
    context.setdefault("career_has_data", False)
    context["next_quiz"] = next_quiz
    context["next_lesson"] = next_lesson
    return render(request, "core/student_dashboard.html", context)


@login_required(login_url="student_login")
def student_lessons(request):
    """Display lessons relevant to the logged-in student's year level."""
    ctx = get_student_context(request)

    # Which lessons has this student completed?
    completed_ids = set()
    try:
        profile = request.user.student_profile
        subjects = _curriculum_subjects_for_student(profile)
        selected_subject = _add_student_subject_picker_context(
            request, ctx, profile, subjects
        )
        lessons = (
            profile.get_accessible_lessons()
            .select_related("subject")
            .prefetch_related("quick_check_questions")
            .order_by("-created_at")
        )
        if selected_subject:
            lessons = lessons.filter(subject=selected_subject)
        else:
            lessons = Lesson.objects.none()
        completed_ids = set(
            LessonProgress.objects.filter(student=profile).values_list(
                "lesson_id", flat=True
            )
        )
        quick_check_passed_ids = set(
            LessonQuickCheckAttempt.objects.filter(
                student=profile,
                passed=True,
            ).values_list("lesson_id", flat=True)
        )
        document_viewed_ids = set(
            LessonDocumentView.objects.filter(
                student=profile,
                reached_end=True,
                viewed_seconds__gte=LESSON_DOCUMENT_MIN_VIEW_SECONDS,
            ).values_list("lesson_id", flat=True)
        )
    except StudentProfile.DoesNotExist:
        lessons = Lesson.objects.none()
        subjects = SubjectContainer.objects.none()
        ctx["selected_subject"] = None
        quick_check_passed_ids = set()
        document_viewed_ids = set()

    ctx["lessons"] = lessons
    ctx["completed_ids"] = completed_ids
    ctx["quick_check_passed_ids"] = quick_check_passed_ids
    ctx["document_viewed_ids"] = document_viewed_ids
    ctx["quick_check_required_ids"] = {
        lesson.id
        for lesson in lessons
        if lesson.lesson_type == "PDF"
        and len(list(lesson.quick_check_questions.all())) == 2
    }
    ctx["document_view_required_ids"] = {
        lesson.id for lesson in lessons if _lesson_requires_document_view(lesson)
    }
    ctx["document_min_view_seconds"] = LESSON_DOCUMENT_MIN_VIEW_SECONDS
    start_times = request.session.get("lesson_document_view_started_at", {})
    now_ts = int(timezone.now().timestamp())
    for lesson in lessons:
        if _lesson_requires_document_view(lesson) and str(lesson.id) not in start_times:
            start_times[str(lesson.id)] = now_ts
    request.session["lesson_document_view_started_at"] = start_times
    request.session.modified = True
    ctx["featured"] = lessons.first()
    display_subjects = (
        subjects.filter(id=ctx["selected_subject"].id)
        if ctx.get("selected_subject")
        else SubjectContainer.objects.none()
    )
    _add_curriculum_context(ctx, display_subjects, lessons=lessons)
    return render(request, "core/student_lessons.html", ctx)


@login_required(login_url="student_login")
def mark_lesson_complete(request, lesson_id):
    """Mark a lesson as completed and award XP."""
    try:
        profile = request.user.student_profile
        lesson = get_object_or_404(profile.get_accessible_lessons(), id=lesson_id)
        already_completed = LessonProgress.objects.filter(
            student=profile, lesson=lesson
        ).exists()
        watched_uploads = set(request.session.get("watched_uploaded_lessons", []))
        if (
            lesson.lesson_type == "VIDEO_UPLOAD"
            and not already_completed
            and lesson.id not in watched_uploads
        ):
            messages.error(
                request,
                "Please watch the uploaded video completely before earning XP.",
            )
            return _redirect_back(request, "student_lessons")

        if not already_completed and not _student_passed_lesson_quick_check(
            profile, lesson
        ):
            messages.error(
                request,
                "Please pass the 2-question quick check before earning XP.",
            )
            return _redirect_back(request, "student_lessons")

        if not already_completed and not _student_verified_lesson_document(
            profile, lesson
        ):
            messages.error(
                request,
                "Please view the lesson document for the required time and reach the end before earning XP.",
            )
            return _redirect_back(request, "student_lessons")

        _, created = LessonProgress.objects.get_or_create(
            student=profile, lesson=lesson
        )
        if created:
            profile.xp += lesson.xp_reward
            profile.save()
            _sync_student_progression(profile)
            messages.success(
                request, f"+{lesson.xp_reward} XP earned! Lesson marked complete."
            )
        else:
            messages.info(request, "You already completed this lesson.")
    except StudentProfile.DoesNotExist:
        messages.error(request, "Student profile not found.")
    return _redirect_back(request, "student_lessons")


@login_required(login_url="student_login")
@require_POST
def submit_lesson_quick_check(request, lesson_id):
    """Grade the two-question lesson quick check."""
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        messages.error(request, "Student profile not found.")
        return _redirect_back(request, "student_lessons")

    lesson = get_object_or_404(
        profile.get_accessible_lessons().prefetch_related("quick_check_questions"),
        id=lesson_id,
    )
    if lesson.lesson_type != "PDF":
        messages.error(request, "Quick checks are only required for PDF lessons.")
        return _redirect_back(request, "student_lessons")

    questions = list(lesson.quick_check_questions.all())
    if len(questions) != 2:
        messages.error(request, "This lesson does not have a complete quick check yet.")
        return _redirect_back(request, "student_lessons")

    score = 0
    for question in questions:
        answer = (request.POST.get(f"question_{question.id}") or "").strip().upper()
        if answer == question.correct_option:
            score += 1

    passed = score == len(questions)
    LessonQuickCheckAttempt.objects.create(
        student=profile,
        lesson=lesson,
        score=score,
        passed=passed,
    )
    if passed:
        messages.success(
            request, "Quick check passed. You can now complete the lesson."
        )
    else:
        messages.error(request, "Quick check failed. Review the lesson and try again.")
    return _redirect_back(request, "student_lessons")


@login_required(login_url="student_login")
@require_POST
def mark_lesson_document_viewed(request, lesson_id):
    """Record that the student spent enough time in the file viewer and reached the end."""
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False, "error": "student_not_found"}, status=403)

    lesson = get_object_or_404(profile.get_accessible_lessons(), id=lesson_id)
    if not _lesson_requires_document_view(lesson):
        return JsonResponse({"ok": False, "error": "document_not_required"}, status=400)

    start_times = request.session.get("lesson_document_view_started_at", {})
    started_at = int(start_times.get(str(lesson.id)) or timezone.now().timestamp())
    elapsed = max(0, int(timezone.now().timestamp()) - started_at)
    reached_end = request.POST.get("reached_end") == "1"

    if elapsed < LESSON_DOCUMENT_MIN_VIEW_SECONDS or not reached_end:
        return JsonResponse(
            {
                "ok": False,
                "error": "view_requirements_not_met",
                "elapsed": elapsed,
                "required_seconds": LESSON_DOCUMENT_MIN_VIEW_SECONDS,
            },
            status=400,
        )

    LessonDocumentView.objects.update_or_create(
        student=profile,
        lesson=lesson,
        defaults={
            "viewed_seconds": elapsed,
            "reached_end": True,
        },
    )
    return JsonResponse({"ok": True, "elapsed": elapsed})


@login_required(login_url="student_login")
@xframe_options_sameorigin
def student_lesson_file_preview(request, lesson_id):
    """Serve an accessible lesson file for same-origin iframe previews."""
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        messages.error(request, "Student profile not found.")
        return redirect("student_lessons")

    lesson = get_object_or_404(profile.get_accessible_lessons(), id=lesson_id)
    if not lesson.file_attachment:
        messages.error(request, "Lesson file not found.")
        return redirect("student_lessons")

    name = (lesson.file_attachment.name or "").lower()
    content_type = (
        "application/pdf" if name.endswith(".pdf") else "application/octet-stream"
    )
    return FileResponse(
        lesson.file_attachment.open("rb"),
        content_type=content_type,
        filename=lesson.file_attachment.name.rsplit("/", 1)[-1],
    )


@login_required(login_url="student_login")
@require_POST
def mark_lesson_video_watched(request, lesson_id):
    """Record that this student reached the end of an uploaded lesson video."""
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False, "error": "student_not_found"}, status=403)

    lesson = get_object_or_404(profile.get_accessible_lessons(), id=lesson_id)
    if lesson.lesson_type != "VIDEO_UPLOAD" or not lesson.uploaded_video:
        return JsonResponse({"ok": False, "error": "not_uploaded_video"}, status=400)

    watched_uploads = set(request.session.get("watched_uploaded_lessons", []))
    watched_uploads.add(lesson.id)
    request.session["watched_uploaded_lessons"] = list(watched_uploads)
    request.session.modified = True
    return JsonResponse({"ok": True})


@login_required(login_url="student_login")
def student_quizzes(request):
    """Display all active quizzes for the student."""
    ctx = get_student_context(request)
    year_level = ctx.get("student_year_level", "ALL")

    student_xp = 0
    try:
        profile = request.user.student_profile
        student_xp = profile.xp
        all_quizzes, attempts_map = _get_student_quiz_trail(profile, year_level)
        subjects = _curriculum_subjects_for_student(profile)
        selected_subject = _add_student_subject_picker_context(
            request, ctx, profile, subjects
        )
        all_activities = list(
            profile.get_accessible_activities()
            .select_related("subject")
            .prefetch_related("sections")
            .order_by("-created_at")
        )
        submission_by_activity = {
            sub.activity_id: sub
            for sub in ActivitySubmission.objects.filter(
                student=profile, activity__in=all_activities
            ).select_related("activity")
        }
        for act in all_activities:
            act.student_submission = submission_by_activity.get(act.id)
            act.is_locked = student_xp < act.required_xp_to_unlock
            if act.activity_type == "MATCHING":
                matching_payload = _matching_payload(act)
                act.matching_left_items = matching_payload["left_items"]
                act.matching_right_items = matching_payload["right_items"]
                act.matching_pair_count = len(matching_payload["pairs"])
        subject_performance = _subject_performance_summary(
            subjects, quizzes=all_quizzes, activities=all_activities, profile=profile
        )
        ctx["semester_subjects"] = _attach_subject_performance(
            ctx.get("quarter_subjects") or ctx.get("semester_subjects", []),
            subject_performance,
        )
        ctx["quarter_subjects"] = ctx["semester_subjects"]
        if ctx.get("selected_subject"):
            ctx["selected_subject"].performance_summary = subject_performance.get(
                ctx["selected_subject"].id,
                _empty_subject_performance(ctx["selected_subject"]),
            )
        if selected_subject:
            quizzes = [
                quiz for quiz in all_quizzes if quiz.subject_id == selected_subject.id
            ]
        else:
            quizzes = []
        ctx.update(_get_student_quiz_badges(profile))
    except StudentProfile.DoesNotExist:
        quizzes = Quiz.objects.none()
        attempts_map = {}
        subjects = SubjectContainer.objects.none()
        selected_subject = None
        ctx["selected_subject"] = None
        all_activities = []
        subject_performance = {}
        ctx.update(
            {
                "quiz_badges": [],
                "quiz_badge_count": 0,
                "quiz_completed_count": 0,
                "next_quiz_badge_milestone": 10,
                "next_quiz_badge_remaining": 10,
            }
        )

    ctx["quizzes"] = quizzes
    ctx["attempts_map"] = attempts_map

    try:
        profile = request.user.student_profile
        student_xp = profile.xp
        if selected_subject:
            activities = [
                activity
                for activity in all_activities
                if activity.subject_id == selected_subject.id
            ]
        else:
            activities = []
    except StudentProfile.DoesNotExist:
        activities = []

    ctx["interactive_activities"] = activities
    ctx["subject_performance"] = subject_performance
    display_subjects = (
        subjects.filter(id=ctx["selected_subject"].id)
        if ctx.get("selected_subject")
        else SubjectContainer.objects.none()
    )
    _add_curriculum_context(
        ctx,
        display_subjects,
        quizzes=quizzes,
        activities=activities,
    )
    return render(request, "core/student_quizzes.html", ctx)


@login_required(login_url="student_login")
@require_POST
def student_activity_submit(request, activity_id):
    """Submit or update work for an interactive activity (writing, drawing, etc.)."""
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        messages.error(request, "Student profile not found.")
        return _redirect_back(request, "student_quizzes")

    activity = get_object_or_404(profile.get_accessible_activities(), id=activity_id)

    if activity.activity_type == "MATCHING":
        messages.error(request, "Please complete the matching game to submit this activity.")
        return _redirect_back(request, "student_quizzes")

    # Check if activity is locked due to XP requirement
    if profile.xp < activity.required_xp_to_unlock:
        messages.error(
            request,
            f"You need {activity.required_xp_to_unlock} XP to unlock this activity.",
        )
        return _redirect_back(request, "student_quizzes")

    incoming_text = (request.POST.get("response_text") or "").strip()
    incoming_file = request.FILES.get("submission_file")

    if incoming_file and activity.activity_type == "DRAWING":
        err = _validate_activity_image_upload(incoming_file)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "student_quizzes")
    elif incoming_file and activity.activity_type == "FILE_QUIZ":
        err = _validate_activity_answer_file_upload(incoming_file)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "student_quizzes")
    elif incoming_file:
        err = _validate_activity_image_upload(incoming_file)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "student_quizzes")

    existing = ActivitySubmission.objects.filter(
        student=profile, activity=activity
    ).first()

    if activity.activity_type == "CREATIVE_WRITING":
        preview_text = incoming_text
        preview_has_file = False
    elif activity.activity_type == "DRAWING":
        preview_text = incoming_text or (existing.response_text if existing else "")
        preview_has_file = bool(incoming_file) or bool(
            existing and existing.submission_file
        )
    elif activity.activity_type == "FILE_QUIZ":
        preview_text = incoming_text or (existing.response_text if existing else "")
        preview_has_file = bool(incoming_file) or bool(
            existing and existing.submission_file
        )
    else:
        preview_text = incoming_text or (existing.response_text if existing else "")
        preview_has_file = bool(incoming_file) or bool(
            existing and existing.submission_file
        )

    if not _activity_submission_complete(activity, preview_text, preview_has_file):
        messages.error(
            request, "Please complete the required response before submitting."
        )
        return _redirect_back(request, "student_quizzes")

    sub, created_submission = ActivitySubmission.objects.get_or_create(
        student=profile,
        activity=activity,
        defaults={"response_text": "", "xp_awarded": 0},
    )

    if activity.activity_type == "CREATIVE_WRITING":
        sub.response_text = incoming_text
    elif activity.activity_type == "DRAWING":
        if incoming_file:
            sub.submission_file = incoming_file
        if incoming_text:
            sub.response_text = incoming_text
    elif activity.activity_type == "FILE_QUIZ":
        sub.response_text = incoming_text
        if incoming_file:
            sub.submission_file = incoming_file
    else:
        sub.response_text = incoming_text
        if incoming_file:
            sub.submission_file = incoming_file

    sub.save()
    _notify_faculty_for_student_work(
        activity.faculty,
        "Activity submitted" if created_submission else "Activity submission updated",
        f"{profile.user.get_full_name() or profile.user.username} submitted {activity.title}.",
        _faculty_subject_url("faculty_submissions", activity.subject),
        "bi-file-earmark-check-fill",
    )

    if sub.xp_awarded == 0 and activity.xp_reward > 0:
        profile.xp = (profile.xp or 0) + activity.xp_reward
        profile.save(update_fields=["xp"])
        _sync_student_progression(profile)
        sub.xp_awarded = activity.xp_reward
        sub.save(update_fields=["xp_awarded"])
        messages.success(
            request,
            f"Submitted! You earned {activity.xp_reward} XP for this activity.",
        )
    else:
        messages.success(request, "Your submission was updated.")

    return _redirect_back(request, "student_quizzes")


@login_required(login_url="student_login")
@require_POST
def student_matching_session_start(request, activity_id):
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False, "error": "student_not_found"}, status=403)

    activity = profile.get_accessible_activities().filter(id=activity_id).first()
    if not activity:
        return JsonResponse({"ok": False, "error": "not_found"}, status=404)
    if activity.activity_type != "MATCHING":
        return JsonResponse({"ok": False, "error": "not_matching"}, status=400)
    if profile.xp < activity.required_xp_to_unlock:
        return JsonResponse({"ok": False, "error": "locked", "required_xp": activity.required_xp_to_unlock}, status=403)

    now = timezone.now()
    with transaction.atomic():
        session = (
            MatchingSession.objects.select_for_update()
            .filter(student=profile, activity=activity, status=MatchingSession.STATUS_ACTIVE)
            .first()
        )
        if session:
            if session.ends_at <= now:
                outcome = _expire_matching_session(profile, activity, session)
                session = None
                if outcome and outcome["created_submission"]:
                    return JsonResponse({
                        "ok": False,
                        "error": "already_submitted",
                        "status": MatchingSession.STATUS_EXPIRED,
                        "score": outcome["score"],
                        "total": outcome["total"],
                        "timed_out": True,
                    }, status=409)
            else:
                return JsonResponse({
                    "ok": True,
                    "session_id": session.id,
                    "remaining_seconds": session.remaining_seconds(now),
                    "lives_remaining": session.lives_remaining,
                    "reset_used": session.reset_used,
                    "status": session.status,
                    "resume": True,
                })

        if _activity_timed_out_submission(profile, activity):
            return JsonResponse({
                "ok": False,
                "error": "already_submitted",
                "status": MatchingSession.STATUS_EXPIRED,
                "timed_out": True,
            }, status=409)

        time_limit, lives = _matching_settings(activity)
        attempt_number = MatchingSession.objects.filter(student=profile, activity=activity).count() + 1
        session = MatchingSession.objects.create(
            student=profile,
            activity=activity,
            ends_at=now + timedelta(seconds=time_limit),
            lives_remaining=lives,
            attempt_number=attempt_number,
        )
    return JsonResponse({
        "ok": True,
        "session_id": session.id,
        "remaining_seconds": session.remaining_seconds(now),
        "lives_remaining": session.lives_remaining,
        "reset_used": session.reset_used,
        "status": session.status,
        "resume": False,
    })


@login_required(login_url="student_login")
@require_POST
def student_matching_session_reset(request, activity_id):
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False, "error": "student_not_found"}, status=403)

    activity = profile.get_accessible_activities().filter(id=activity_id).first()
    if not activity or activity.activity_type != "MATCHING":
        return JsonResponse({"ok": False, "error": "not_found"}, status=404)
    if profile.xp < activity.required_xp_to_unlock:
        return JsonResponse({"ok": False, "error": "locked"}, status=403)

    now = timezone.now()
    with transaction.atomic():
        session = (
            MatchingSession.objects.select_for_update()
            .filter(
                student=profile,
                activity=activity,
                status=MatchingSession.STATUS_ACTIVE,
            )
            .order_by("-started_at")
            .first()
        )
        if not session:
            return JsonResponse({"ok": False, "error": "session_not_active"}, status=409)
        if session.ends_at <= now:
            outcome = _expire_matching_session(profile, activity, session)
            return JsonResponse({
                "ok": False,
                "error": "expired",
                "timed_out": True,
                "score": outcome["score"] if outcome else 0,
                "total": outcome["total"] if outcome else 0,
            }, status=410)
        if session.reset_used:
            return JsonResponse(
                {"ok": False, "error": "reset_already_used", "reset_used": True},
                status=409,
            )

        session.reset_used = True
        session.save(update_fields=["reset_used"])
    return JsonResponse({"ok": True, "reset_used": True})


@login_required(login_url="student_login")
@require_POST
def student_matching_session_save(request, activity_id):
    """Persist matching answers progressively during an active session."""
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False, "error": "student_not_found"}, status=403)

    activity = profile.get_accessible_activities().filter(id=activity_id).first()
    if not activity or activity.activity_type != "MATCHING":
        return JsonResponse({"ok": False, "error": "not_found"}, status=404)
    if profile.xp < activity.required_xp_to_unlock:
        return JsonResponse({"ok": False, "error": "locked"}, status=403)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"ok": False, "error": "invalid_matches"}, status=400)

    answered, _invalid = _extract_matching_answers(activity, payload.get("matches"))
    now = timezone.now()
    grace = timedelta(seconds=QUIZ_SUBMIT_GRACE_SECONDS)
    with transaction.atomic():
        session = (
            MatchingSession.objects.select_for_update()
            .filter(student=profile, activity=activity, status=MatchingSession.STATUS_ACTIVE)
            .order_by("-started_at")
            .first()
        )
        if not session:
            return JsonResponse({"ok": False, "error": "session_not_active"}, status=409)
        if now > session.ends_at + grace:
            outcome = _expire_matching_session(profile, activity, session)
            return JsonResponse({
                "ok": False,
                "error": "expired",
                "timed_out": True,
                "score": outcome["score"] if outcome else 0,
                "total": outcome["total"] if outcome else 0,
                "remaining_seconds": 0,
            }, status=410)
        session.answers_json = {"matches": answered}
        session.save(update_fields=["answers_json"])
    return JsonResponse({
        "ok": True,
        "remaining_seconds": session.remaining_seconds(now),
        "lives_remaining": session.lives_remaining,
    })


@login_required(login_url="student_login")
def student_activity_play(request, activity_id):
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return redirect("student_login")

    activity = profile.get_accessible_activities().filter(id=activity_id).first()
    if not activity:
        messages.error(request, "This matching activity is unavailable.")
        return redirect("student_quizzes")
    if activity.activity_type != "MATCHING":
        messages.error(request, "This activity is not a matching mission.")
        return redirect("student_quizzes")
    if profile.xp < activity.required_xp_to_unlock:
        messages.error(request, "This matching activity is locked.")
        return redirect("student_quizzes")

    now = timezone.now()
    session = MatchingSession.objects.filter(
        student=profile,
        activity=activity,
        status=MatchingSession.STATUS_ACTIVE,
    ).first()
    if session and session.ends_at <= now:
        _expire_matching_session(profile, activity, session)
        session = None

    payload = _matching_payload(activity)
    submission = ActivitySubmission.objects.filter(student=profile, activity=activity).first()
    time_limit, lives = _matching_settings(activity)
    referrer = request.META.get("HTTP_REFERER", "")
    back_url = (
        referrer
        if url_has_allowed_host_and_scheme(
            referrer,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        )
        else reverse("student_quizzes")
    )
    ctx = get_student_context(request)
    ctx.update({
        "activity": activity,
        "matching_left_items": payload["left_items"],
        "matching_right_items": payload["right_items"],
        "matching_pair_count": len(payload["pairs"]),
        "matching_submission": submission,
        "matching_session": session,
        "matching_reset_used": session.reset_used if session else False,
        "matching_remaining_seconds": session.remaining_seconds(now) if session else time_limit,
        "matching_lives": session.lives_remaining if session else lives,
        "matching_time_limit": time_limit,
        "matching_back_url": back_url,
        "matching_start_url": reverse("student_matching_session_start", args=[activity.id]),
        "matching_reset_url": reverse("student_matching_session_reset", args=[activity.id]),
        "matching_save_url": reverse("student_matching_session_save", args=[activity.id]),
        "matching_timed_out": bool(
            submission
            and isinstance(submission.answers_json, dict)
            and submission.answers_json.get("timed_out")
        ),
        "matching_submit_url": reverse("student_activity_match", args=[activity.id]),
    })
    return render(request, "core/student_activity_matching.html", ctx)


@login_required(login_url="student_login")
def student_phaser_game_play(request, activity_id):
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return redirect("student_login")

    activity = profile.get_accessible_activities().filter(id=activity_id).first()
    if not activity or activity.activity_type not in PHASER_ACTIVITY_TYPES:
        messages.error(request, "This Phaser activity is unavailable.")
        return redirect("student_quizzes")
    if profile.xp < activity.required_xp_to_unlock:
        messages.error(request, "This activity is locked.")
        return redirect("student_quizzes")

    submission = ActivitySubmission.objects.filter(
        student=profile, activity=activity
    ).first()
    if submission:
        messages.info(request, "This activity has already been submitted.")
        return redirect("student_quizzes")

    now = timezone.now()
    session = PhaserGameSession.objects.filter(
        student=profile,
        activity=activity,
        status=PhaserGameSession.STATUS_ACTIVE,
    ).first()
    if session and session.ends_at <= now:
        outcome = _expire_phaser_session(profile, activity, session)
        session = None
        if outcome and outcome["created_submission"]:
            messages.warning(
                request,
                "Time's up! Your activity was auto-submitted with your saved answers "
                f"({outcome['score']}/{outcome['total']}).",
            )
            return redirect("student_quizzes")

    time_limit, lives = _matching_settings(activity)
    referrer = request.META.get("HTTP_REFERER", "")
    back_url = (
        referrer
        if url_has_allowed_host_and_scheme(
            referrer,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        )
        else reverse("student_quizzes")
    )
    ctx = get_student_context(request)
    ctx.update({
        "activity": activity,
        "game_config": _phaser_student_payload(activity),
        "game_submission": submission,
        "game_session": session,
        "game_remaining_seconds": session.remaining_seconds(now) if session else time_limit,
        "game_lives": session.lives_remaining if session else lives,
        "game_reset_used": session.reset_used if session else False,
        "game_start_url": reverse("student_phaser_game_session_start", args=[activity.id]),
        "game_reset_url": reverse("student_phaser_game_session_reset", args=[activity.id]),
        "game_save_url": reverse("student_phaser_game_session_save", args=[activity.id]),
        "game_submit_url": reverse("student_phaser_game_submit", args=[activity.id]),
        "game_back_url": back_url,
    })
    return render(request, "core/student_activity_phaser_game.html", ctx)


@login_required(login_url="student_login")
@require_POST
def student_phaser_game_session_start(request, activity_id):
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False, "error": "student_not_found"}, status=403)
    activity = profile.get_accessible_activities().filter(id=activity_id).first()
    if not activity or activity.activity_type not in PHASER_ACTIVITY_TYPES:
        return JsonResponse({"ok": False, "error": "not_available"}, status=404)
    if profile.xp < activity.required_xp_to_unlock:
        return JsonResponse({"ok": False, "error": "locked"}, status=403)

    now = timezone.now()
    with transaction.atomic():
        if ActivitySubmission.objects.select_for_update().filter(
            student=profile, activity=activity
        ).exists():
            return JsonResponse(
                {"ok": False, "error": "already_submitted"},
                status=409,
            )
        session = (
            PhaserGameSession.objects.select_for_update()
            .filter(
                student=profile,
                activity=activity,
                status=PhaserGameSession.STATUS_ACTIVE,
            )
            .first()
        )
        if session and session.ends_at > now:
            return JsonResponse({
                "ok": True,
                "session_id": session.id,
                "remaining_seconds": session.remaining_seconds(now),
                "lives_remaining": session.lives_remaining,
                "reset_used": session.reset_used,
                "status": session.status,
                "resume": True,
            })
        if session:
            outcome = _expire_phaser_session(profile, activity, session)
            if outcome and outcome["created_submission"]:
                return JsonResponse({
                    "ok": False,
                    "error": "already_submitted",
                    "status": PhaserGameSession.STATUS_EXPIRED,
                    "score": outcome["score"],
                    "total": outcome["total"],
                    "timed_out": True,
                }, status=409)
        time_limit, lives = _matching_settings(activity)
        attempt_number = PhaserGameSession.objects.filter(
            student=profile, activity=activity
        ).count() + 1
        session = PhaserGameSession.objects.create(
            student=profile,
            activity=activity,
            ends_at=now + timedelta(seconds=time_limit),
            lives_remaining=lives,
            attempt_number=attempt_number,
        )
    return JsonResponse({
        "ok": True,
        "session_id": session.id,
        "remaining_seconds": session.remaining_seconds(now),
        "lives_remaining": session.lives_remaining,
        "reset_used": session.reset_used,
        "status": session.status,
        "resume": False,
    })


@login_required(login_url="student_login")
@require_POST
def student_phaser_game_session_reset(request, activity_id):
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False, "error": "student_not_found"}, status=403)
    activity = profile.get_accessible_activities().filter(id=activity_id).first()
    if not activity or activity.activity_type not in PHASER_ACTIVITY_TYPES:
        return JsonResponse({"ok": False, "error": "not_available"}, status=404)
    if ActivitySubmission.objects.filter(student=profile, activity=activity).exists():
        return JsonResponse({"ok": False, "error": "already_submitted"}, status=409)

    now = timezone.now()
    with transaction.atomic():
        session = (
            PhaserGameSession.objects.select_for_update()
            .filter(
                student=profile,
                activity=activity,
                status=PhaserGameSession.STATUS_ACTIVE,
            )
            .order_by("-started_at")
            .first()
        )
        if not session:
            return JsonResponse({"ok": False, "error": "session_not_active"}, status=409)
        if session.ends_at <= now:
            outcome = _expire_phaser_session(profile, activity, session)
            return JsonResponse({
                "ok": False,
                "error": "expired",
                "timed_out": True,
                "score": outcome["score"] if outcome else 0,
                "total": outcome["total"] if outcome else 0,
            }, status=410)
        if session.reset_used:
            return JsonResponse(
                {"ok": False, "error": "reset_already_used", "reset_used": True},
                status=409,
            )
        session.reset_used = True
        session.save(update_fields=["reset_used"])
    return JsonResponse({"ok": True, "reset_used": True})


@login_required(login_url="student_login")
@require_POST
def student_phaser_game_session_save(request, activity_id):
    """Persist Phaser answers progressively during an active session."""
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False, "error": "student_not_found"}, status=403)
    activity = profile.get_accessible_activities().filter(id=activity_id).first()
    if not activity or activity.activity_type not in PHASER_ACTIVITY_TYPES:
        return JsonResponse({"ok": False, "error": "not_available"}, status=404)
    if profile.xp < activity.required_xp_to_unlock:
        return JsonResponse({"ok": False, "error": "locked"}, status=403)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"ok": False, "error": "invalid_answers"}, status=400)

    cleaned = _phaser_clean_answers(activity, payload)
    now = timezone.now()
    grace = timedelta(seconds=QUIZ_SUBMIT_GRACE_SECONDS)
    with transaction.atomic():
        session = (
            PhaserGameSession.objects.select_for_update()
            .filter(student=profile, activity=activity, status=PhaserGameSession.STATUS_ACTIVE)
            .order_by("-started_at")
            .first()
        )
        if not session:
            return JsonResponse({"ok": False, "error": "session_not_active"}, status=409)
        if now > session.ends_at + grace:
            outcome = _expire_phaser_session(profile, activity, session)
            return JsonResponse({
                "ok": False,
                "error": "expired",
                "timed_out": True,
                "score": outcome["score"] if outcome else 0,
                "total": outcome["total"] if outcome else 0,
                "remaining_seconds": 0,
            }, status=410)
        session.answers_json = cleaned
        session.save(update_fields=["answers_json"])
    return JsonResponse({
        "ok": True,
        "remaining_seconds": session.remaining_seconds(now),
        "lives_remaining": session.lives_remaining,
    })


@login_required(login_url="student_login")
@require_POST
def student_phaser_game_submit(request, activity_id):
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False, "error": "student_not_found"}, status=403)
    activity = profile.get_accessible_activities().filter(id=activity_id).first()
    if not activity or activity.activity_type not in PHASER_ACTIVITY_TYPES:
        return JsonResponse({"ok": False, "error": "not_available"}, status=404)
    if profile.xp < activity.required_xp_to_unlock:
        return JsonResponse({"ok": False, "error": "locked"}, status=403)
    if ActivitySubmission.objects.filter(student=profile, activity=activity).exists():
        return JsonResponse({"ok": False, "error": "already_submitted"}, status=409)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"ok": False, "error": "invalid_answers"}, status=400)

    # Timer expiry: record only answered questions and terminate the session.
    _now = timezone.now()
    _session_check = (
        PhaserGameSession.objects.filter(student=profile, activity=activity)
        .order_by("-started_at")
        .first()
    )
    if _session_check and _session_check.status == PhaserGameSession.STATUS_ACTIVE:
        _grace = timedelta(seconds=QUIZ_SUBMIT_GRACE_SECONDS)
        _deadline_passed = _now > _session_check.ends_at + _grace
        _timed_out_request = (
            payload.get("timed_out") is True
            and _now >= _session_check.ends_at - timedelta(seconds=5)
        )
        if _deadline_passed or _timed_out_request:
            _saved = _session_check.answers_json if isinstance(_session_check.answers_json, dict) else {}
            _effective = _phaser_clean_answers(activity, _saved)
            if not _deadline_passed:
                _post = _phaser_clean_answers(activity, payload)
                for _key, _value in _post.items():
                    if isinstance(_value, dict) and isinstance(_effective.get(_key), dict):
                        _effective[_key] = {**_effective[_key], **_value}
                    else:
                        _effective[_key] = _value
            _t_score, _t_total, _t_results, _t_answers, _t_answered, _t_error = _grade_phaser_answers(
                activity, _effective, allow_partial=True
            )
            if _t_error or _t_total < 1:
                _session_check.status = PhaserGameSession.STATUS_EXPIRED
                _session_check.save(update_fields=["status"])
                return JsonResponse({
                    "ok": False,
                    "error": "expired",
                    "timed_out": True,
                    "status": PhaserGameSession.STATUS_EXPIRED,
                    "remaining_seconds": 0,
                    "score": 0,
                    "total": _t_total,
                    "lives_remaining": _session_check.lives_remaining,
                }, status=410)
            _outcome = _finalize_phaser_session(
                profile, activity, _session_check, timed_out=True,
                score=_t_score, total=_t_total, results=_t_results,
                submitted_answers=_t_answers, answered_count=_t_answered,
            )
            return JsonResponse({
                "ok": True,
                "timed_out": True,
                "score": _outcome["score"],
                "total": _outcome["total"],
                "results": _outcome["results"],
                "completed": True,
                "xp_awarded": _outcome["xp_awarded"],
                "message": (
                    "Time's up! Your answered questions were recorded and submitted "
                    f"to your faculty. Score: {_outcome['score']}/{_outcome['total']}."
                    + (f" You earned {_outcome['xp_awarded']} XP." if _outcome["xp_awarded"] else "")
                ),
                "remaining_seconds": 0,
                "lives_remaining": _session_check.lives_remaining,
                "status": PhaserGameSession.STATUS_EXPIRED,
            })

    config = activity.activity_config if isinstance(activity.activity_config, dict) else {}
    if activity.activity_type == "WORD_SCRAMBLE":
        words = _word_scramble_entries(config)
        if not 1 <= len(words) <= WORD_SCRAMBLE_MAX_WORDS:
            return JsonResponse({"ok": False, "error": "invalid_game_config"}, status=400)
        submitted = payload.get("answers")
        if not isinstance(submitted, dict):
            submitted = {}
        results = {}
        submitted_answers = []
        score = 0
        total = len(words)
        for index, word in enumerate(words):
            word_id = str(word.get("id") or f"word-{index + 1}")
            answer = str(
                submitted.get(word_id)
                or (payload.get("answer") if total == 1 else "")
                or ""
            ).strip()
            if not answer:
                return JsonResponse({"ok": False, "error": "incomplete_answers"}, status=400)
            is_correct = _normalize_match_text(answer) == _normalize_match_text(
                word.get("answer")
            )
            results[word_id] = is_correct
            score += int(is_correct)
            submitted_answers.append({
                "word_number": index + 1,
                "answer": answer,
                "correct": is_correct,
            })
    elif activity.activity_type == "CATEGORIZATION":
        submitted = payload.get("assignments")
        if not isinstance(submitted, dict):
            return JsonResponse({"ok": False, "error": "invalid_answers"}, status=400)
        items = config.get("items") or []
        categories = {
            _normalize_match_text(category)
            for category in (config.get("categories") or [])
        }
        results = {}
        submitted_answers = []
        score = 0
        total = len(items)
        for item in items:
            item_id = str(item.get("id") or "")
            chosen = str(submitted.get(item_id) or "").strip()
            valid_choice = _normalize_match_text(chosen) in categories
            if not valid_choice:
                return JsonResponse({"ok": False, "error": "incomplete_answers"}, status=400)
            is_correct = valid_choice and (
                _normalize_match_text(chosen)
                == _normalize_match_text(item.get("category"))
            )
            results[item_id] = is_correct
            score += int(is_correct)
            submitted_answers.append({
                "item": item.get("text", ""),
                "chosen": chosen,
                "correct": is_correct,
            })
    elif activity.activity_type == "SCENARIO_CHALLENGE":
        choice = str(payload.get("choice") or "").strip().upper()
        options = config.get("options") or []
        valid_options = {str(option.get("id") or "").upper() for option in options}
        if choice not in valid_options:
            return JsonResponse({"ok": False, "error": "invalid_choice"}, status=400)
        total = 1
        score = int(choice == str(config.get("correct_option") or "").upper())
        results = {"choice": bool(score)}
        submitted_answers = {
            "scenario": str(config.get("scenario") or ""),
            "choice": choice,
        }
    elif activity.activity_type == "EQUATION_PUZZLE":
        submitted = payload.get("answers")
        if not isinstance(submitted, dict):
            return JsonResponse({"ok": False, "error": "invalid_answers"}, status=400)
        questions = config.get("questions") or []
        results, submitted_answers, score, total = {}, [], 0, 0
        for question in questions:
            if not isinstance(question, dict):
                continue
            question_id = str(question.get("id") or "")
            answer = str(submitted.get(question_id) or "").strip()
            choices = [str(choice) for choice in (question.get("choices") or [])]
            if not answer or answer not in choices:
                return JsonResponse({"ok": False, "error": "incomplete_answers"}, status=400)
            is_correct = _normalize_match_text(answer) == _normalize_match_text(question.get("answer"))
            points = max(1, int(question.get("points", 1)))
            total += points
            score += points if is_correct else 0
            results[question_id] = is_correct
            submitted_answers.append({"question": question.get("prompt"), "answer": answer, "correct": is_correct})
    elif activity.activity_type == "NUMBER_PATTERN":
        submitted = payload.get("answers")
        if not isinstance(submitted, dict):
            return JsonResponse({"ok": False, "error": "invalid_answers"}, status=400)
        questions = config.get("questions") or []
        results, submitted_answers, score, total = {}, [], 0, 0
        for question in questions:
            if not isinstance(question, dict):
                continue
            question_id = str(question.get("id") or "")
            answer = str(submitted.get(question_id) or "").strip()
            choices = [str(choice) for choice in (question.get("choices") or [])]
            if not answer or (choices and answer not in choices):
                return JsonResponse({"ok": False, "error": "incomplete_answers"}, status=400)
            is_correct = _normalize_match_text(answer) == _normalize_match_text(question.get("answer"))
            points = max(1, int(question.get("points", 1)))
            total += points
            score += points if is_correct else 0
            results[question_id] = is_correct
            submitted_answers.append({
                "sequence": question.get("sequence"),
                "answer": answer,
                "correct": is_correct,
                "explanation": question.get("explanation") or "",
            })
    elif activity.activity_type == "LABEL_DIAGRAM":
        submitted = payload.get("placements")
        if not isinstance(submitted, dict):
            return JsonResponse({"ok": False, "error": "invalid_answers"}, status=400)
        targets = config.get("targets") or []
        results, submitted_answers, score, total = {}, [], 0, 0
        for target in targets:
            if not isinstance(target, dict):
                continue
            target_id = str(target.get("id") or "")
            placed_label = str(submitted.get(target_id) or "").strip()
            points = max(1, int(target.get("points", 1)))
            total += points
            is_correct = placed_label == target_id
            score += points if is_correct else 0
            results[target_id] = is_correct
            submitted_answers.append({"label": target.get("label"), "placed_label": placed_label, "correct": is_correct})
    elif activity.activity_type == "SCIENTIFIC_CLASSIFICATION":
        submitted = payload.get("assignments")
        if not isinstance(submitted, dict):
            return JsonResponse({"ok": False, "error": "invalid_answers"}, status=400)
        items = config.get("items") or []
        categories = {
            _normalize_match_text(category)
            for category in (config.get("categories") or [])
        }
        results, submitted_answers, score, total = {}, [], 0, 0
        for item in items:
            item_id = str(item.get("id") or "")
            chosen = str(submitted.get(item_id) or "").strip()
            if not chosen or _normalize_match_text(chosen) not in categories:
                return JsonResponse({"ok": False, "error": "incomplete_answers"}, status=400)
            is_correct = _normalize_match_text(chosen) == _normalize_match_text(item.get("category"))
            total += 1
            score += int(is_correct)
            results[item_id] = is_correct
            submitted_answers.append({"item": item.get("text"), "chosen": chosen, "correct": is_correct})
    elif activity.activity_type == "GRAPH_INTERPRETATION":
        submitted = payload.get("answers")
        if not isinstance(submitted, dict):
            return JsonResponse({"ok": False, "error": "invalid_answers"}, status=400)
        questions = config.get("questions") or []
        results, submitted_answers, score, total = {}, [], 0, 0
        for question in questions:
            question_id = str(question.get("id") or "")
            answer = str(submitted.get(question_id) or "").strip()
            choices = [str(choice) for choice in (question.get("choices") or [])]
            if not answer or (choices and answer not in choices):
                return JsonResponse({"ok": False, "error": "incomplete_answers"}, status=400)
            is_correct = _normalize_match_text(answer) == _normalize_match_text(question.get("answer"))
            points = max(1, int(question.get("points", 1)))
            total += points
            score += points if is_correct else 0
            results[question_id] = is_correct
            submitted_answers.append({
                "question": question.get("question"),
                "answer": answer,
                "correct": is_correct,
                "explanation": question.get("explanation") or "",
            })

    if total < 1:
        return JsonResponse({"ok": False, "error": "invalid_game_config"}, status=400)
    now = timezone.now()
    xp_awarded = 0
    with transaction.atomic():
        session = (
            PhaserGameSession.objects.select_for_update()
            .filter(student=profile, activity=activity)
            .order_by("-started_at")
            .first()
        )
        if not session or session.status != PhaserGameSession.STATUS_ACTIVE:
            return JsonResponse({
                "ok": False,
                "error": "session_not_active",
                "status": session.status if session else "NONE",
            }, status=409)
        if session.ends_at <= now:
            outcome = _expire_phaser_session(profile, activity, session)
            if outcome:
                return JsonResponse({
                    "ok": True,
                    "timed_out": True,
                    "score": outcome["score"],
                    "total": outcome["total"],
                    "results": outcome["results"],
                    "completed": True,
                    "xp_awarded": outcome["xp_awarded"],
                    "message": (
                        "Time's up! Your answered questions were recorded and submitted "
                        f"to your faculty. Score: {outcome['score']}/{outcome['total']}."
                        + (f" You earned {outcome['xp_awarded']} XP." if outcome["xp_awarded"] else "")
                    ),
                    "remaining_seconds": 0,
                    "lives_remaining": session.lives_remaining,
                    "status": PhaserGameSession.STATUS_EXPIRED,
                })
            return JsonResponse({
                "ok": False,
                "error": "expired",
                "status": PhaserGameSession.STATUS_EXPIRED,
                "remaining_seconds": 0,
                "lives_remaining": session.lives_remaining,
            }, status=410)

    answered_count = (
        len(submitted_answers) if isinstance(submitted_answers, list)
        else (1 if submitted_answers else 0)
    )
    outcome = _finalize_phaser_session(
        profile, activity, session, timed_out=False,
        score=score, total=total, results=results,
        submitted_answers=submitted_answers, answered_count=answered_count,
    )
    xp_awarded = outcome["xp_awarded"]

    return JsonResponse({
        "ok": True,
        "score": score,
        "total": total,
        "results": results,
        "completed": True,
        "xp_awarded": xp_awarded,
        "message": (
            f"You're done answering. Your activity has been submitted to your faculty. "
            f"Score: {score}/{total}."
            + (f" You earned {xp_awarded} XP." if xp_awarded else "")
        ),
        "remaining_seconds": session.remaining_seconds(now),
        "lives_remaining": session.lives_remaining,
        "status": session.status,
    })


@login_required(login_url="student_login")
@require_POST
def student_activity_match(request, activity_id):
    """Grade a matching-type activity server-side and award XP on completion."""
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False, "error": "student_not_found"}, status=403)

    activity = profile.get_accessible_activities().filter(id=activity_id).first()
    if not activity:
        return JsonResponse({"ok": False, "error": "not_found"}, status=404)

    if activity.activity_type != "MATCHING":
        return JsonResponse({"ok": False, "error": "not_matching"}, status=400)

    if profile.xp < activity.required_xp_to_unlock:
        return JsonResponse(
            {
                "ok": False,
                "error": "locked",
                "required_xp": activity.required_xp_to_unlock,
            },
            status=403,
        )

    now = timezone.now()
    session = (
        MatchingSession.objects.select_for_update()
        .filter(student=profile, activity=activity)
        .order_by("-started_at")
        .first()
    )
    if not session or session.status != MatchingSession.STATUS_ACTIVE:
        return JsonResponse({"ok": False, "error": "session_not_active", "status": session.status if session else "NONE"}, status=409)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"ok": False, "error": "invalid_matches"}, status=400)

    grace = timedelta(seconds=QUIZ_SUBMIT_GRACE_SECONDS)
    deadline_passed = now > session.ends_at + grace
    timed_out_request = (
        payload.get("timed_out") is True
        and now >= session.ends_at - timedelta(seconds=5)
    )
    if deadline_passed or timed_out_request:
        saved = session.answers_json if isinstance(session.answers_json, dict) else {}
        answered, _inv = _extract_matching_answers(activity, saved.get("matches"))
        if not deadline_passed:
            post_answered, _inv = _extract_matching_answers(activity, payload.get("matches"))
            answered = {**answered, **post_answered}
        score, total, results, matched_rows = _grade_matching_answers(activity, answered)
        xp_awarded = 0
        submitted_to_faculty = False
        if total >= 1:
            outcome = _finalize_matching_session(
                profile, activity, session, timed_out=True,
                score=score, total=total, results=results, matched_rows=matched_rows,
            )
            score = outcome["score"]
            total = outcome["total"]
            results = outcome["results"]
            xp_awarded = outcome["xp_awarded"]
            submitted_to_faculty = outcome["created_submission"]
        else:
            session.status = MatchingSession.STATUS_EXPIRED
            session.save(update_fields=["status"])
        if submitted_to_faculty:
            message = (
                "Time's up! Your answered questions were recorded and submitted "
                f"to your faculty. Score: {score}/{total}."
                + (f" You earned {xp_awarded} XP." if xp_awarded else "")
            )
        else:
            message = (
                "Time's up! This practice session has ended; "
                "your submitted answers remain unchanged."
            )
        return JsonResponse({
            "ok": True,
            "timed_out": True,
            "score": score,
            "total": total,
            "results": results,
            "completed": True,
            "submitted": submitted_to_faculty,
            "xp_awarded": xp_awarded,
            "message": message,
            "remaining_seconds": 0,
            "lives_remaining": session.lives_remaining,
            "status": MatchingSession.STATUS_EXPIRED,
        })

    if session.lives_remaining <= 0:
        session.status = MatchingSession.STATUS_FAILED
        session.save(update_fields=["status"])
        return JsonResponse({"ok": False, "error": "out_of_lives", "status": MatchingSession.STATUS_FAILED}, status=409)

    submitted = payload.get("matches")
    if not isinstance(submitted, (dict, list)):
        return JsonResponse({"ok": False, "error": "invalid_matches"}, status=400)

    pairs = _matching_pairs_from_config(activity)
    if len(pairs) < MATCHING_MIN_PAIRS:
        return JsonResponse({"ok": False, "error": "no_pairs"}, status=400)

    answered, invalid = _extract_matching_answers(activity, submitted)
    if invalid:
        return JsonResponse({"ok": False, "error": "invalid_matches"}, status=400)

    if any(pair["id"] not in answered for pair in pairs):
        return JsonResponse({"ok": False, "error": "incomplete_matches"}, status=400)

    score, total, results, matched_rows = _grade_matching_answers(activity, answered)

    completed = True
    outcome = _finalize_matching_session(
        profile, activity, session, timed_out=False,
        score=score, total=total, results=results, matched_rows=matched_rows,
    )
    xp_awarded = outcome["xp_awarded"]
    submitted_to_faculty = outcome["created_submission"]

    if submitted_to_faculty:
        message = (
            "You're done answering. Your activity has been submitted to your faculty. "
            f"Score: {score}/{total}."
            + (f" You earned {xp_awarded} XP." if xp_awarded else "")
        )
    else:
        message = (
            f"Practice complete: {score}/{total} pairs are correct. "
            "Your submitted answers remain unchanged."
        )

    return JsonResponse(
        {
            "ok": True,
            "score": score,
            "total": total,
            "results": results,
            "completed": completed,
            "submitted": submitted_to_faculty,
            "xp_awarded": xp_awarded,
            "message": message,
            "remaining_seconds": session.remaining_seconds(now),
            "lives_remaining": session.lives_remaining,
            "status": session.status,
        }
    )


@login_required(login_url="student_login")
def quiz_take(request, quiz_id):
    """Start or resume a timed quiz session; show live interface or results."""
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        messages.error(request, "Student profile not found.")
        return redirect("student_quizzes")

    quiz = get_object_or_404(profile.get_accessible_quizzes(), id=quiz_id)

    # Check if quiz is locked due to XP requirement
    if profile.xp < quiz.required_xp_to_unlock:
        messages.error(
            request, f"You need {quiz.required_xp_to_unlock} XP to unlock this quiz."
        )
        return redirect(_student_subject_url("student_quizzes", quiz.subject))

    existing = QuizAttempt.objects.filter(student=profile, quiz=quiz).first()
    if existing:
        ctx = get_student_context(request)
        ctx["quiz"] = quiz
        ctx["attempt"] = existing
        ctx["answers"] = list(existing.answers.select_related("question"))
        ctx["quiz_return_url"] = _student_subject_url("student_quizzes", quiz.subject)
        return render(request, "core/quiz_results.html", ctx)

    now = timezone.now()

    expired = (
        QuizSession.objects.filter(
            student=profile,
            quiz=quiz,
            status=QuizSession.STATUS_ACTIVE,
            ends_at__lte=now,
        )
        .order_by("-started_at")
        .first()
    )
    if expired:
        attempt = None
        with transaction.atomic():
            sess = QuizSession.objects.select_for_update().get(pk=expired.pk)
            if (
                sess.status == QuizSession.STATUS_ACTIVE
                and timezone.now() >= sess.ends_at
            ):
                merged = dict(sess.answers_json or {})
                attempt, _ = _finalize_quiz_session(profile, quiz, sess, merged)
            else:
                attempt = (
                    sess.attempt
                    or QuizAttempt.objects.filter(student=profile, quiz=quiz).first()
                )
        if not attempt:
            messages.error(request, "Could not load quest results.")
            return redirect(_student_subject_url("student_quizzes", quiz.subject))
        ctx = get_student_context(request)
        ctx["quiz"] = quiz
        ctx["attempt"] = attempt
        ctx["answers"] = list(attempt.answers.select_related("question"))
        ctx["quiz_return_url"] = _student_subject_url("student_quizzes", quiz.subject)
        messages.warning(
            request, "Time's up! Your quest was auto-submitted with your saved answers."
        )
        return render(request, "core/quiz_results.html", ctx)

    active = (
        QuizSession.objects.filter(
            student=profile,
            quiz=quiz,
            status=QuizSession.STATUS_ACTIVE,
            ends_at__gt=now,
        )
        .order_by("-started_at")
        .first()
    )
    if active:
        session = active
    else:
        QuizSession.objects.filter(
            student=profile,
            quiz=quiz,
            status=QuizSession.STATUS_ACTIVE,
        ).update(status=QuizSession.STATUS_EXPIRED)
        limit_minutes = max(1, int(quiz.time_limit_minutes or 30))
        session = QuizSession.objects.create(
            student=profile,
            quiz=quiz,
            ends_at=now + timedelta(minutes=limit_minutes),
            answers_json={},
            status=QuizSession.STATUS_ACTIVE,
        )

    questions = quiz.questions.all()
    ctx = get_student_context(request)
    ctx["quiz"] = quiz
    ctx["questions"] = questions
    ctx["quiz_session"] = session
    ctx["saved_answers"] = _public_quiz_answers(session.answers_json)
    wrong_qids = _quiz_wrong_qids(session.answers_json)
    ctx["quiz_wrong_qids"] = wrong_qids
    ctx["quiz_wrong_options"] = _quiz_wrong_options(session.answers_json)
    ctx["quiz_wrong_count"] = _quiz_mistake_count(session.answers_json)
    ctx["quiz_max_mistakes"] = QUIZ_MAX_MISTAKES
    ctx["quiz_time_limit_seconds"] = max(1, int(quiz.time_limit_minutes or 1) * 60)
    ctx["quiz_return_url"] = _student_subject_url("student_quizzes", quiz.subject)
    ctx["quiz_answer_feedback"] = _quiz_session_answer_feedback(session, quiz)
    return render(request, "core/quiz_interface.html", ctx)


@login_required(login_url="student_login")
@require_POST
def quiz_session_sync(request, quiz_id):
    """Server time + remaining seconds + saved answers (anti–client-clock skew)."""
    if not request.user.is_student:
        return JsonResponse({"ok": False}, status=403)
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False}, status=403)

    public_id = (request.GET.get("public_id") or "").strip()
    if not public_id:
        return JsonResponse({"ok": False, "error": "missing_public_id"}, status=400)

    session = get_object_or_404(
        QuizSession.objects.filter(student=profile, quiz_id=quiz_id),
        public_id=public_id,
    )
    now = timezone.now()
    return JsonResponse(
        {
            "ok": True,
            "status": session.status,
            "server_now": now.isoformat(),
            "ends_at": session.ends_at.isoformat(),
            "remaining_seconds": session.remaining_seconds(now),
            "answers": _public_quiz_answers(session.answers_json),
            "wrong_qids": _quiz_wrong_qids(session.answers_json),
            "wrong_options": _quiz_wrong_options(session.answers_json),
            "wrong_count": _quiz_mistake_count(session.answers_json),
            "max_mistakes": QUIZ_MAX_MISTAKES,
            "answer_feedback": _quiz_session_answer_feedback(session, session.quiz),
        }
    )


@login_required(login_url="student_login")
@require_POST
def quiz_session_save(request, quiz_id):
    """Persist answers during an active session (progressive save)."""
    if not request.user.is_student:
        return JsonResponse({"ok": False}, status=403)
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False}, status=403)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)

    public_id = (payload.get("public_id") or "").strip()
    answers = payload.get("answers") or {}
    if not public_id:
        return JsonResponse({"ok": False, "error": "missing_public_id"}, status=400)

    session = get_object_or_404(
        QuizSession.objects.filter(student=profile, quiz_id=quiz_id),
        public_id=public_id,
    )

    if session.status != QuizSession.STATUS_ACTIVE:
        return JsonResponse(
            {"ok": False, "error": "inactive", "status": session.status}, status=400
        )

    now = timezone.now()
    if now >= session.ends_at:
        return JsonResponse(
            {"ok": False, "error": "expired", "remaining_seconds": 0}, status=400
        )

    cleaned = {}
    for k, v in answers.items():
        vs = (str(v) or "").strip().upper()[:1]
        if vs in ("A", "B", "C", "D", ""):
            cleaned[str(k)] = vs

    merged = dict(session.answers_json or {})
    wrong_options = _quiz_wrong_options(merged)
    for qid, letter in cleaned.items():
        # Never persist a previously-wrong option as a final answer via progressive save.
        if letter and letter in wrong_options.get(str(qid), []):
            continue
        if letter == "":
            # Don't clear a locked correct answer via empty progressive save.
            if str(qid) in _public_quiz_answers(merged):
                continue
            merged.pop(str(qid), None)
            continue
        merged[str(qid)] = letter
    session.answers_json = merged
    session.save(update_fields=["answers_json"])

    return JsonResponse(
        {
            "ok": True,
            "remaining_seconds": session.remaining_seconds(),
            "ends_at": session.ends_at.isoformat(),
            "server_now": timezone.now().isoformat(),
            "wrong_count": _quiz_mistake_count(session.answers_json),
            "max_mistakes": QUIZ_MAX_MISTAKES,
            "wrong_options": _quiz_wrong_options(session.answers_json),
        }
    )


@login_required(login_url="student_login")
@require_POST
def quiz_session_check_answer(request, quiz_id):
    """Save an answer, check it server-side, and end the session after 5 mistakes."""
    if not request.user.is_student:
        return JsonResponse({"ok": False}, status=403)
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        return JsonResponse({"ok": False}, status=403)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "invalid_json"}, status=400)

    public_id = (payload.get("public_id") or "").strip()
    qid = str(payload.get("question_id") or "").strip()
    answer = str(payload.get("answer") or "").strip().upper()[:1]
    if not public_id:
        return JsonResponse({"ok": False, "error": "missing_public_id"}, status=400)
    if not qid.isdigit():
        return JsonResponse({"ok": False, "error": "invalid_question"}, status=400)
    if answer not in ("A", "B", "C", "D"):
        return JsonResponse({"ok": False, "error": "invalid_answer"}, status=400)

    with transaction.atomic():
        session = get_object_or_404(
            QuizSession.objects.select_for_update().filter(
                student=profile, quiz_id=quiz_id
            ),
            public_id=public_id,
        )

        if session.status != QuizSession.STATUS_ACTIVE:
            return JsonResponse(
                {"ok": False, "error": "inactive", "status": session.status},
                status=400,
            )

        now = timezone.now()
        if now >= session.ends_at:
            return JsonResponse(
                {"ok": False, "error": "expired", "remaining_seconds": 0},
                status=400,
            )

        question = get_object_or_404(Question, id=qid, quiz_id=quiz_id)
        answers = dict(session.answers_json or {})
        wrong_qids = set(_quiz_wrong_qids(answers))
        wrong_options = _quiz_wrong_options(answers)
        tried = list(wrong_options.get(qid, []))
        mistake_count = _quiz_mistake_count(answers)
        is_correct = answer == question.correct_option

        # Already locked correct — ignore duplicate submits.
        existing = str(answers.get(qid) or "").strip().upper()[:1]
        if existing and existing == question.correct_option:
            return JsonResponse(
                {
                    "ok": True,
                    "is_correct": True,
                    "question_id": qid,
                    "selected_answer": existing,
                    "correct_option": question.correct_option,
                    "wrong_qids": sorted(wrong_qids),
                    "wrong_options": wrong_options,
                    "wrong_count": mistake_count,
                    "max_mistakes": QUIZ_MAX_MISTAKES,
                    "remaining_health": max(0, QUIZ_MAX_MISTAKES - mistake_count),
                    "terminated": False,
                    "status": session.status,
                    "results_url": "",
                }
            )

        if not is_correct:
            # Same wrong option again: no extra health hit, still no reveal.
            if answer not in tried:
                tried.append(answer)
                wrong_options[qid] = tried
                wrong_qids.add(qid)
                mistake_count += 1
            answers.pop(qid, None)
            answers[QUIZ_META_WRONG_QIDS] = sorted(wrong_qids)
            answers[QUIZ_META_WRONG_OPTIONS] = wrong_options
            answers[QUIZ_META_MISTAKE_COUNT] = mistake_count
            session.answers_json = answers

            terminated = mistake_count >= QUIZ_MAX_MISTAKES
            attempt = None
            if terminated:
                merged = _public_quiz_answers(answers)
                attempt, _ = _finalize_quiz_session(
                    profile, session.quiz, session, merged
                )
            else:
                session.save(update_fields=["answers_json"])

            payload = {
                "ok": True,
                "is_correct": False,
                "question_id": qid,
                "selected_answer": answer,
                "wrong_qids": sorted(wrong_qids),
                "wrong_options": wrong_options,
                "wrong_count": mistake_count,
                "max_mistakes": QUIZ_MAX_MISTAKES,
                "remaining_health": max(0, QUIZ_MAX_MISTAKES - mistake_count),
                "terminated": terminated,
                "status": session.status,
                "results_url": (
                    request.build_absolute_uri(reverse("quiz_take", args=[quiz_id]))
                    if attempt
                    else ""
                ),
            }
            return JsonResponse(payload)

        # Correct: lock final answer (may include correct_option for feedback UI).
        answers[qid] = answer
        answers[QUIZ_META_WRONG_QIDS] = sorted(wrong_qids)
        answers[QUIZ_META_WRONG_OPTIONS] = wrong_options
        answers[QUIZ_META_MISTAKE_COUNT] = mistake_count
        session.answers_json = answers
        session.save(update_fields=["answers_json"])

    return JsonResponse(
        {
            "ok": True,
            "is_correct": True,
            "question_id": qid,
            "selected_answer": answer,
            "correct_option": question.correct_option,
            "wrong_qids": sorted(wrong_qids),
            "wrong_options": wrong_options,
            "wrong_count": mistake_count,
            "max_mistakes": QUIZ_MAX_MISTAKES,
            "remaining_health": max(0, QUIZ_MAX_MISTAKES - mistake_count),
            "terminated": False,
            "status": session.status,
            "results_url": "",
        }
    )


@login_required(login_url="student_login")
@require_POST
def quiz_submit(request, quiz_id):
    """Finalize quiz using server session + validated merge (timer enforced)."""
    quiz = get_object_or_404(Quiz, id=quiz_id, status="ACTIVE")
    quiz_return_url = _student_subject_url("student_quizzes", quiz.subject)
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        messages.error(request, "Student profile not found.")
        return redirect("student_quizzes")

    public_id = (request.POST.get("session_public_id") or "").strip()
    if not public_id:
        messages.error(
            request, "Invalid quest session. Please start again from the Quest Log."
        )
        return redirect(quiz_return_url)

    questions = list(quiz.questions.all())
    attempt = None
    created = False

    try:
        with transaction.atomic():
            session = QuizSession.objects.select_for_update().get(
                public_id=public_id,
                quiz=quiz,
                student=profile,
            )

            if session.status != QuizSession.STATUS_ACTIVE:
                attempt = (
                    session.attempt
                    or QuizAttempt.objects.filter(student=profile, quiz=quiz).first()
                )
            elif QuizAttempt.objects.filter(student=profile, quiz=quiz).exists():
                attempt = QuizAttempt.objects.filter(student=profile, quiz=quiz).first()
                session.status = QuizSession.STATUS_SUBMITTED
                session.attempt = attempt
                session.submitted_at = timezone.now()
                session.save(update_fields=["status", "attempt", "submitted_at"])
            else:
                now = timezone.now()
                grace = timedelta(seconds=QUIZ_SUBMIT_GRACE_SECONDS)
                deadline_passed = now > session.ends_at + grace
                post_ans = _post_answers_from_request(request, questions)
                merged = _merge_quiz_answers(
                    session.answers_json, post_ans, deadline_passed=deadline_passed
                )
                attempt, created = _finalize_quiz_session(
                    profile, quiz, session, merged
                )
    except QuizSession.DoesNotExist:
        messages.error(request, "Quest session not found.")
        return redirect(quiz_return_url)

    if not attempt:
        messages.error(request, "Could not complete this quest.")
        return redirect(quiz_return_url)

    ctx = get_student_context(request)
    ctx["quiz"] = quiz
    ctx["attempt"] = attempt
    ctx["answers"] = list(attempt.answers.select_related("question"))
    ctx["quiz_return_url"] = quiz_return_url

    timed_out = request.POST.get("timed_out") == "1"
    if timed_out:
        messages.warning(request, "Time's up! Quest submitted with your saved answers.")
    elif created:
        messages.success(
            request,
            f"Quest complete! You scored {attempt.score}/{attempt.total_questions} and earned {attempt.xp_earned} XP!",
        )
    else:
        messages.info(request, "Quest results loaded.")
    return render(request, "core/quiz_results.html", ctx)


@login_required(login_url="student_login")
def student_progress(request):
    ctx = get_student_context(request)
    ctx.update(_get_student_xp_metrics(request.user))
    year_level = ctx.get("student_year_level", "ALL")
    profile = None
    try:
        profile = request.user.student_profile
        quiz_trail, _ = _get_student_quiz_trail(profile, year_level)
        quiz_trail = list(quiz_trail)
        ctx.update(_get_student_quiz_badges(profile))
    except StudentProfile.DoesNotExist:
        quiz_trail = []
        ctx.update(
            {
                "quiz_badges": [],
                "quiz_badge_count": 0,
                "quiz_completed_count": 0,
                "next_quiz_badge_milestone": 10,
                "next_quiz_badge_remaining": 10,
            }
        )

    completed_nodes = [
        quiz for quiz in quiz_trail if getattr(quiz, "trail_status", "") == "completed"
    ]
    unlocked_nodes = [
        quiz for quiz in quiz_trail if getattr(quiz, "trail_status", "") != "locked"
    ]
    total_nodes = len(quiz_trail)
    mastery_average = (
        round(
            sum(quiz.mastery_percent for quiz in completed_nodes) / len(completed_nodes)
        )
        if completed_nodes
        else 0
    )
    route_progress = (
        round((len(completed_nodes) / total_nodes) * 100) if total_nodes else 0
    )
    next_skill = next(
        (
            quiz
            for quiz in quiz_trail
            if getattr(quiz, "trail_status", "") in ("in_progress", "ready")
        ),
        None,
    )

    subject_performance = {}
    if profile is not None:
        all_activities = list(
            profile.get_accessible_activities()
            .select_related("subject")
            .prefetch_related("sections")
            .order_by("-created_at")
        )
        subjects = _curriculum_subjects_for_student(profile)
        subject_performance = _subject_performance_summary(
            subjects,
            quizzes=quiz_trail,
            activities=all_activities,
            profile=profile,
        )

    career = build_career_recommendations(
        subject_performance, quiz_trail, profile=profile
    )
    academic_vibe = build_academic_vibe(
        career.get("career_primary"),
        career.get("career_has_data", False),
    )
    ctx.update(_get_student_activity_heatmap(profile, days=30))

    ctx.update(
        {
            "skill_tree_quizzes": quiz_trail,
            "skill_tree_completed_count": len(completed_nodes),
            "skill_tree_unlocked_count": len(unlocked_nodes),
            "skill_tree_total_count": total_nodes,
            "skill_tree_mastery_average": mastery_average,
            "skill_tree_route_progress": route_progress,
            "skill_tree_next_skill": next_skill,
            "academic_vibe": academic_vibe,
        }
    )
    return render(request, "core/student_progress.html", ctx)


@login_required(login_url="student_login")
def student_recommendation(request):
    ctx = get_student_context(request)
    profile = ctx.get("student_profile")
    subject_performance = {}
    quiz_trail = []

    if profile is not None:
        all_quizzes = list(
            profile.get_accessible_quizzes()
            .select_related("subject")
            .prefetch_related("questions")
            .order_by("-created_at")
        )
        attempts_map = {
            attempt.quiz_id: attempt
            for attempt in QuizAttempt.objects.filter(student=profile)
        }
        for quiz in all_quizzes:
            quiz.student_attempt = attempts_map.get(quiz.id)

        all_activities = list(
            profile.get_accessible_activities()
            .select_related("subject")
            .prefetch_related("sections")
            .order_by("-created_at")
        )
        subjects = _curriculum_subjects_for_student(profile)
        subject_performance = _subject_performance_summary(
            subjects,
            quizzes=all_quizzes,
            activities=all_activities,
            profile=profile,
        )
        year_level = getattr(profile, "year_level", None) or ""
        quiz_trail, _attempts = _get_student_quiz_trail(profile, year_level)

    career = build_career_recommendations(
        subject_performance, quiz_trail, profile=profile
    )
    ctx.update(career)
    return render(request, "core/student_recommendation.html", ctx)


@login_required(login_url="student_login")
def student_settings(request):
    ctx = get_student_context(request)
    try:
        profile = request.user.student_profile
    except StudentProfile.DoesNotExist:
        messages.error(request, "Student profile not found.")
        return redirect("student_dashboard")

    if request.method == "POST":
        first_name = (request.POST.get("first_name") or "").strip()
        last_name = (request.POST.get("last_name") or "").strip()
        middle_name = (request.POST.get("middle_name") or "").strip()
        email = (request.POST.get("email") or "").strip()
        bio = (request.POST.get("bio") or "").strip()
        new_password = (request.POST.get("new_password") or "").strip()
        confirm_password = (request.POST.get("confirm_password") or "").strip()
        remove_image = request.POST.get("remove_profile_image") == "1"
        uploaded = request.FILES.get("profile_image")

        if not first_name or not last_name:
            messages.error(request, "First name and last name are required.")
            return redirect("student_settings")

        if email:
            try:
                validate_email(email)
            except ValidationError:
                messages.error(
                    request,
                    "Enter a valid email address (example: name@gmail.com).",
                )
                return redirect("student_settings")
        else:
            messages.error(request, "Email address is required.")
            return redirect("student_settings")

        if any(ch.isdigit() for ch in first_name) or any(ch.isdigit() for ch in last_name):
            messages.error(request, "First name and last name cannot contain numbers.")
            return redirect("student_settings")
        if middle_name and any(ch.isdigit() for ch in middle_name):
            messages.error(request, "Middle name cannot contain numbers.")
            return redirect("student_settings")

        request.user.first_name = first_name
        request.user.last_name = last_name
        request.user.email = email
        request.user.save(update_fields=["first_name", "last_name", "email"])

        profile.middle_name = middle_name
        profile.bio = bio
        profile_fields = ["middle_name", "bio"]

        if remove_image and profile.profile_image:
            profile.profile_image.delete(save=False)
            profile.profile_image = None
            profile_fields.append("profile_image")

        if uploaded:
            content_type = (getattr(uploaded, "content_type", "") or "").lower()
            if not content_type.startswith("image/"):
                messages.error(request, "Profile photo must be an image file.")
                return redirect("student_settings")
            if uploaded.size and uploaded.size > 5 * 1024 * 1024:
                messages.error(request, "Profile photo must be 5 MB or smaller.")
                return redirect("student_settings")
            profile.profile_image = uploaded
            if "profile_image" not in profile_fields:
                profile_fields.append("profile_image")

        profile.save(update_fields=profile_fields)

        if new_password or confirm_password:
            if new_password != confirm_password:
                messages.error(request, "Passwords do not match.")
                return redirect("student_settings")
            if len(new_password) < 6:
                messages.error(request, "Password must be at least 6 characters.")
                return redirect("student_settings")
            request.user.set_password(new_password)
            request.user.save(update_fields=["password"])
            messages.success(
                request, "Profile updated. Please log in again with your new password."
            )
            return redirect("student_login")

        messages.success(request, "Profile updated successfully.")
        return redirect("student_settings")
    return render(request, "core/student_settings.html", ctx)


# ---------------------------------------------------------------------------
# Faculty Auth Views
# ---------------------------------------------------------------------------


@never_cache
def faculty_login(request):
    if request.user.is_authenticated and request.user.is_faculty:
        return redirect("faculty_dashboard")

    context = {}
    if request.method == "POST":
        employee_id = (request.POST.get("employee_id") or "").strip()
        password = request.POST.get("password")
        if not employee_id.isdigit() or len(employee_id) != 7:
            messages.warning(request, "Employee ID must be exactly 7 digits.")
            return render(request, "core/faculty_login.html", context)
        user = authenticate(request, username=employee_id, password=password)
        if user is not None:
            if user.is_faculty:
                login(request, user)
                full_name = (
                    f"{user.first_name} {user.last_name}".strip()
                    or user.first_name
                    or user.username
                )
                request.session["faculty_user_id"] = user.id
                request.session["faculty_name"] = full_name
                messages.success(request, f"Welcome, {full_name}!")
                return _redirect_after_login("faculty_dashboard")
            else:
                messages.error(request, "This account does not have faculty access.")
        else:
            messages.error(request, "Invalid Employee ID or Password.")
    return render(request, "core/faculty_login.html", context)


# ---------------------------------------------------------------------------
# Faculty Dashboard Views
# ---------------------------------------------------------------------------


@login_required(login_url="faculty_login")
def faculty_dashboard(request):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    ctx = get_faculty_context(request)
    fp = _get_faculty_profile(request)
    grade_filter = (request.GET.get("grade") or "").strip()
    section_filter = (request.GET.get("section") or "").strip()

    working_strand = get_request_working_strand(request)
    restricted_faculty = _is_restricted_faculty_strand_user(request.user)
    if fp:
        assigned_sections = fp.assigned_sections.filter(strand=working_strand)
        section_options = assigned_sections.order_by("year_level", "name")
        if not restricted_faculty and not section_options.exists():
            section_options = Section.objects.filter(strand=working_strand).order_by(
                "year_level", "name"
            )
    else:
        assigned_sections = Section.objects.none()
        section_options = Section.objects.none()

    if grade_filter in ("11", "12"):
        section_options = section_options.filter(year_level=grade_filter)
    if section_filter and not section_options.filter(id=section_filter).exists():
        section_filter = ""

    students = StudentProfile.objects.filter(
        admission_status=StudentProfile.ADMISSION_APPROVED
    )
    if restricted_faculty:
        students = students.filter(
            section__in=assigned_sections,
            strand=working_strand,
        )
    else:
        if assigned_sections.exists():
            students = students.filter(section__in=assigned_sections)
        students = students.filter(strand=working_strand)
    if grade_filter in ("11", "12"):
        students = students.filter(year_level=grade_filter)
    if section_filter:
        students = students.filter(section_id=section_filter)
    handled_student_ids = list(students.values_list("id", flat=True))

    academic_year = get_request_academic_year(request)
    lessons = Lesson.objects.filter(faculty=fp) if fp else Lesson.objects.none()
    quizzes = Quiz.objects.filter(faculty=fp) if fp else Quiz.objects.none()
    if restricted_faculty and not working_strand:
        lessons = Lesson.objects.none()
        quizzes = Quiz.objects.none()
    elif academic_year is not None:
        lessons = lessons.filter(
            models.Q(academic_year=academic_year)
            | models.Q(
                academic_year__isnull=True, subject__academic_year=academic_year
            )
        )
        quizzes = quizzes.filter(
            models.Q(academic_year=academic_year)
            | models.Q(
                academic_year__isnull=True, subject__academic_year=academic_year
            )
        )
        lessons = lessons.filter(
            models.Q(subject__strand=working_strand)
            | models.Q(subject__isnull=True)
        )
        quizzes = quizzes.filter(
            models.Q(subject__strand=working_strand)
            | models.Q(subject__isnull=True)
        )
    quiz_attempts = (
        QuizAttempt.objects.filter(
            quiz__faculty=fp,
            quiz__in=quizzes,
            student_id__in=handled_student_ids,
        ).select_related("quiz", "student")
        if fp
        else QuizAttempt.objects.none()
    )
    activity_submissions = (
        ActivitySubmission.objects.filter(
            activity__faculty=fp,
            student_id__in=handled_student_ids,
        )
        if fp
        else ActivitySubmission.objects.none()
    )
    if academic_year is not None and fp:
        activity_submissions = activity_submissions.filter(
            models.Q(activity__academic_year=academic_year)
            | models.Q(
                activity__academic_year__isnull=True,
                activity__subject__academic_year=academic_year,
            )
        )

    leaderboard_data = _faculty_student_leaderboard(
        fp,
        grade_filter=grade_filter,
        section_filter=section_filter,
        academic_year=academic_year,
        strand=get_request_working_strand(request),
    )
    leaderboard_rows = leaderboard_data["rows"]
    attempt_count = quiz_attempts.count()
    avg_performance = leaderboard_data["class_average"]
    published_lessons = lessons.filter(is_published=True)
    lesson_count = published_lessons.count()
    lesson_completion_count = LessonProgress.objects.filter(
        lesson__in=published_lessons,
        student_id__in=handled_student_ids,
    ).count()
    lesson_engagement = (
        round(
            (
                lesson_completion_count
                / max(lesson_count * max(len(handled_student_ids), 1), 1)
            )
            * 100
        )
        if lesson_count
        else 0
    )

    performance_distribution = _performance_distribution(leaderboard_rows)

    at_risk_students = []
    for row in leaderboard_rows:
        if row["final_average"] >= 80:
            continue
        weakest = min(
            row["subject_breakdown"],
            key=lambda item: item["final_average"],
            default=None,
        )
        at_risk_students.append(
            {
                "student": row["student"],
                "average": row["final_average"],
                "needs": weakest["subject"].name if weakest else "General support",
            }
        )
    at_risk_students = at_risk_students[:5]

    subject_gap_map = {}
    for row in leaderboard_rows:
        for subject_item in row["subject_breakdown"]:
            subject = subject_item["subject"]
            gap = subject_gap_map.setdefault(
                subject.id,
                {
                    "title": subject.name,
                    "year_level": subject.year_level,
                    "quarter": subject.get_quarter_display(),
                    "scores": [],
                    "quiz_scores": [],
                    "activity_scores": [],
                    "student_count": 0,
                },
            )
            gap["scores"].append(subject_item["final_average"])
            gap["quiz_scores"].append(subject_item["quiz_average"])
            gap["activity_scores"].append(subject_item["activity_average"])
            gap["student_count"] += 1

    learning_gaps = []
    for gap in subject_gap_map.values():
        if not gap["scores"]:
            continue
        mastery = round(sum(gap["scores"]) / len(gap["scores"]), 2)
        learning_gaps.append(
            {
                "title": gap["title"],
                "year_level": gap["year_level"],
                "quarter": gap["quarter"],
                "mastery": mastery,
                "quiz_average": round(
                    sum(gap["quiz_scores"]) / len(gap["quiz_scores"]), 2
                ),
                "activity_average": round(
                    sum(gap["activity_scores"]) / len(gap["activity_scores"]), 2
                ),
                "student_count": gap["student_count"],
            }
        )

    learning_gaps = sorted(
        learning_gaps,
        key=lambda item: (item["mastery"], item["title"].lower()),
    )[:6]

    recent_quizzes = []
    for quiz in quizzes.order_by("-created_at")[:5]:
        quiz_attempt_list = list(quiz_attempts.filter(quiz=quiz))
        quiz.dashboard_attempt_count = len(quiz_attempt_list)
        quiz.dashboard_mastery = (
            round(
                sum(attempt.percentage() for attempt in quiz_attempt_list)
                / len(quiz_attempt_list)
            )
            if quiz_attempt_list
            else 0
        )
        recent_quizzes.append(quiz)

    performance_query = urlencode(
        {
            key: value
            for key, value in (
                ("grade", grade_filter),
                ("section", section_filter),
            )
            if value
        }
    )
    performance_url = reverse("faculty_performance")
    if performance_query:
        performance_url = f"{performance_url}?{performance_query}"

    ctx.update(
        {
            "dashboard_total_students": len(handled_student_ids),
            "dashboard_avg_performance": avg_performance,
            "dashboard_active_quizzes": quizzes.filter(status="ACTIVE").count(),
            "dashboard_lesson_engagement": lesson_engagement,
            "dashboard_lesson_completion_count": lesson_completion_count,
            "dashboard_quiz_attempts": attempt_count,
            "dashboard_activity_submissions": activity_submissions.count(),
            "dashboard_at_risk_students": at_risk_students,
            "dashboard_at_risk_count": leaderboard_data["below_80_count"],
            "dashboard_performance_distribution": performance_distribution,
            "dashboard_learning_gaps": learning_gaps,
            "dashboard_recent_quizzes": recent_quizzes,
            "grade_filter": grade_filter,
            "section_filter": section_filter,
            "section_options": section_options,
            "dashboard_performance_url": performance_url,
        }
    )
    return render(request, "core/faculty_dashboard.html", ctx)


@login_required(login_url="faculty_login")
def faculty_performance(request):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    ctx = get_faculty_context(request)
    fp = _get_faculty_profile(request)
    grade_filter = (request.GET.get("grade") or "").strip()
    section_filter = (request.GET.get("section") or "").strip()

    assigned_sections = fp.assigned_sections if fp else Section.objects.none()
    working_strand = get_request_working_strand(request)
    section_options = assigned_sections.filter(strand=working_strand).order_by(
        "year_level", "name"
    )
    if not section_options.exists():
        section_options = Section.objects.filter(strand=working_strand).order_by(
            "year_level", "name"
        )
    if grade_filter in ("11", "12"):
        section_options = section_options.filter(year_level=grade_filter)
    if section_filter and not section_options.filter(id=section_filter).exists():
        section_filter = ""

    leaderboard_data = _faculty_student_leaderboard(
        fp,
        grade_filter=grade_filter,
        section_filter=section_filter,
        academic_year=get_request_academic_year(request),
        strand=get_request_working_strand(request),
    )
    leaderboard_rows = leaderboard_data["rows"]

    ctx.update(
        {
            "leaderboard_rows": leaderboard_rows,
            "leaderboard_class_average": leaderboard_data["class_average"],
            "leaderboard_top_student": leaderboard_data["top_student"],
            "leaderboard_below_average_count": leaderboard_data["below_80_count"],
            "grade_distribution": _performance_distribution(leaderboard_rows),
            "grade_trend": _faculty_grade_trend(
                fp,
                grade_filter=grade_filter,
                section_filter=section_filter,
                academic_year=get_request_academic_year(request),
                strand=get_request_working_strand(request),
            ),
            "grade_filter": grade_filter,
            "section_filter": section_filter,
            "section_options": section_options,
        }
    )
    return render(request, "core/faculty_performance.html", ctx)


@login_required(login_url="faculty_login")
def faculty_generate_report(request):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")

    ctx = get_faculty_context(request)
    fp = _get_faculty_profile(request)
    grade_filter = (request.GET.get("grade") or "").strip()
    section_filter = (request.GET.get("section") or "").strip()

    assigned_sections = fp.assigned_sections if fp else Section.objects.none()
    working_strand = get_request_working_strand(request)
    section_options = assigned_sections.filter(strand=working_strand).order_by(
        "year_level", "name"
    )
    if not section_options.exists():
        section_options = Section.objects.filter(strand=working_strand).order_by(
            "year_level", "name"
        )

    report_rows = _faculty_generate_report_rows(
        fp,
        grade_filter,
        section_filter,
        generated_by=request.user.get_full_name() or request.user.username,
        academic_year=get_request_academic_year(request),
        strand=get_request_working_strand(request),
    )
    report_payload = {
        str(row["student"].id): json.loads(row["report_json"]) for row in report_rows
    }

    ctx.update(
        {
            "report_rows": report_rows,
            "report_payload": report_payload,
            "grade_filter": grade_filter,
            "section_filter": section_filter,
            "section_options": section_options,
        }
    )
    return render(request, "core/faculty_generate_report.html", ctx)


@login_required(login_url="faculty_login")
def faculty_generate_report_pdf(request):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")

    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import inch
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

    fp = _get_faculty_profile(request)
    grade_filter = (request.GET.get("grade") or "").strip()
    section_filter = (request.GET.get("section") or "").strip()
    generated_by = request.user.get_full_name() or request.user.username
    academic_year = get_request_academic_year(request)

    report_rows = _faculty_generate_report_rows(
        fp,
        grade_filter,
        section_filter,
        generated_by=generated_by,
        academic_year=academic_year,
        strand=get_request_working_strand(request),
    )
    if not report_rows:
        messages.error(
            request,
            "No students match the selected filters.",
            fail_silently=True,
        )
        return redirect("faculty_generate_report")

    section_groups = _group_report_rows_by_section(report_rows)
    styles, colors = _pdf_build_styles()
    page_size = landscape(A4)
    horizontal_margin = 0.45 * inch
    page_width = page_size[0] - (horizontal_margin * 2)
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=page_size,
        rightMargin=horizontal_margin,
        leftMargin=horizontal_margin,
        topMargin=0.45 * inch,
        bottomMargin=0.45 * inch,
        title="Section Academic Performance Report",
    )

    story = _pdf_report_header_flowables(
        styles,
        colors,
        "Section Academic Performance Report",
    )
    story.append(
        Paragraph(
            f"Generated By: {escape(generated_by)}",
            styles["SmallMuted"],
        )
    )
    story.append(
        Paragraph(
            f"Total Students: {len(report_rows)}",
            styles["SmallMuted"],
        )
    )
    story.append(Spacer(1, 12))

    for group_index, group in enumerate(section_groups):
        if group_index > 0:
            story.append(PageBreak())

        story.append(Paragraph(group["label"], styles["SectionHeading"]))
        story.append(
            Paragraph(
                f"{len(group['rows'])} student(s) in this section",
                styles["SmallMuted"],
            )
        )
        story.append(Spacer(1, 8))
        story.extend(
            _pdf_section_students_table_flowables(styles, colors, group, page_width)
        )

    doc.build(story)
    buffer.seek(0)
    date_stamp = timezone.localtime().strftime("%Y%m%d")
    filename = f"section_performance_report_{date_stamp}.pdf"
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required(login_url="faculty_login")
def faculty_student_performance_report(request, student_id):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import inch
    from reportlab.platypus import SimpleDocTemplate

    fp = _get_faculty_profile(request)
    academic_year = get_request_academic_year(request)
    leaderboard_data = _faculty_student_leaderboard(
        fp,
        academic_year=academic_year,
        strand=get_request_working_strand(request),
    )
    row = next(
        (item for item in leaderboard_data["rows"] if item["student"].id == student_id),
        None,
    )
    if not row:
        messages.error(
            request,
            "No performance data is available for this student.",
            fail_silently=True,
        )
        return redirect("faculty_performance")

    student = row["student"]
    generated_by = request.user.get_full_name() or request.user.username
    period_label = academic_year.label if academic_year else None
    styles, colors = _pdf_build_styles()
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=0.45 * inch,
        leftMargin=0.45 * inch,
        topMargin=0.45 * inch,
        bottomMargin=0.45 * inch,
        title="Student Academic Performance Report",
    )

    story = _pdf_report_header_flowables(
        styles,
        colors,
        "Student Academic Performance Report",
    )
    story.extend(
        _pdf_full_student_report_flowables(
            styles,
            colors,
            row,
            generated_by,
            academic_period=period_label,
        )
    )

    doc.build(story)
    buffer.seek(0)
    filename_name = re.sub(
        r"[^A-Za-z0-9_-]+", "_", _pdf_student_display_name(student)
    ).strip("_")
    filename = f"{filename_name or 'student'}_performance_report.pdf"
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


# ---------------------------------------------------------------------------
# Faculty Lesson CRUD
# ---------------------------------------------------------------------------


def _get_faculty_profile(request):
    """Return or auto-provision a FacultyProfile for the logged-in faculty."""
    user = request.user
    if not user.is_authenticated or not (user.is_faculty or user.is_superuser):
        return None

    try:
        return user.faculty_profile
    except FacultyProfile.DoesNotExist:
        # Auto-create a profile so faculty actions (e.g., quiz deployment) do not fail.
        base_id = (user.username or f"user{user.id}").strip()[:40] or f"user{user.id}"
        employee_id = base_id
        suffix = 1
        while FacultyProfile.objects.filter(employee_id=employee_id).exists():
            employee_id = f"{base_id[:35]}-{suffix}"
            suffix += 1

        return FacultyProfile.objects.create(
            user=user,
            employee_id=employee_id,
            department="General Education",
        )


def _faculty_subject_picker_redirect(
    request, fallback_name="faculty_lessons", *, year_level=None, quarter=None
):
    """Redirect back to grade/quarter subject list after subject create/archive."""
    grade = (
        year_level
        or (request.POST.get("year_level") or request.GET.get("grade") or "")
    ).strip()
    quarter_value = (
        quarter or (request.POST.get("quarter") or request.GET.get("quarter") or "")
    ).strip()
    next_url = (request.POST.get("next") or "").strip()
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)

    fallback = reverse(fallback_name)
    params = []
    if grade in ("11", "12"):
        params.append(("grade", grade))
    if quarter_value in ("FIRST", "SECOND", "THIRD", "FOURTH"):
        params.append(("quarter", quarter_value))
    if params:
        return redirect(f"{fallback}?{urlencode(params)}")
    return redirect(fallback)


@login_required(login_url="faculty_login")
@require_POST
def faculty_create_subject(request):
    """Create a SubjectContainer for the selected grade + quarter (shared across tabs)."""
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")

    fp = _get_faculty_profile(request)
    if not fp:
        messages.error(request, "Faculty profile not found.")
        return redirect("faculty_dashboard")

    name = (request.POST.get("name") or "").strip()
    year_level = (request.POST.get("year_level") or "").strip()
    quarter = (request.POST.get("quarter") or "").strip()

    if not name:
        messages.error(request, "Subject name is required.")
        return _faculty_subject_picker_redirect(request)
    if year_level not in ("11", "12"):
        messages.error(request, "Select a valid grade level.")
        return _faculty_subject_picker_redirect(request)
    if quarter not in ("FIRST", "SECOND", "THIRD", "FOURTH"):
        messages.error(request, "Select a valid quarter.")
        return _faculty_subject_picker_redirect(request)

    academic_year = get_request_academic_year(request)
    if not academic_year:
        messages.error(request, "No academic year is configured. Ask an admin to add one.")
        return _faculty_subject_picker_redirect(request)

    strand = get_request_working_strand(request)
    if strand not in (STRAND_HUMSS, STRAND_STEM):
        strand = STRAND_HUMSS

    if SubjectContainer.objects.filter(
        academic_year=academic_year,
        strand=strand,
        year_level=year_level,
        quarter=quarter,
        name__iexact=name,
    ).exists():
        messages.error(
            request,
            f'A subject named "{name}" already exists for {strand} Grade {year_level} '
            f"{dict(SubjectContainer.QUARTER_CHOICES).get(quarter, quarter)} "
            f"in AY {academic_year.label}.",
        )
        return _faculty_subject_picker_redirect(request)

    max_order = (
        SubjectContainer.objects.filter(
            academic_year=academic_year,
            strand=strand,
            year_level=year_level,
            quarter=quarter,
        )
        .order_by("-sort_order")
        .values_list("sort_order", flat=True)
        .first()
    )
    SubjectContainer.objects.create(
        academic_year=academic_year,
        strand=strand,
        year_level=year_level,
        quarter=quarter,
        name=name,
        sort_order=(max_order or 0) + 1,
        is_archived=False,
    )
    messages.success(
        request,
        f'{strand} subject "{name}" created. It is now available in Lessons, Quizzes, '
        "Activities, and Submissions.",
    )
    return _faculty_subject_picker_redirect(request)


@login_required(login_url="faculty_login")
@require_POST
def faculty_archive_subject(request, subject_id):
    """Archive a subject so it no longer appears in curriculum pickers."""
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")

    fp = _get_faculty_profile(request)
    if not fp:
        messages.error(request, "Faculty profile not found.")
        return redirect("faculty_dashboard")

    subject = get_object_or_404(SubjectContainer, id=subject_id, is_archived=False)
    subject.is_archived = True
    subject.save(update_fields=["is_archived"])
    messages.success(request, f'Subject "{subject.name}" was archived.')
    return _faculty_subject_picker_redirect(
        request, year_level=subject.year_level, quarter=subject.quarter
    )


@login_required(login_url="faculty_login")
def faculty_lessons(request):
    """List all lessons created by this faculty member."""
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    ctx = get_faculty_context(request)
    fp = _get_faculty_profile(request)
    if fp:
        ctx["faculty_sections"] = fp.assigned_sections.filter(
            strand=get_request_working_strand(request)
        )
        subjects = _curriculum_subjects_for_faculty(fp, academic_year=get_request_academic_year(request), strand=get_request_working_strand(request))
        selected_subject = _add_faculty_subject_picker_context(request, ctx, subjects)
        ctx["lessons"] = (
            Lesson.objects.filter(faculty=fp)
            .select_related("subject")
            .prefetch_related("sections", "quick_check_questions")
            .order_by("-created_at")
        )
        if selected_subject:
            ctx["lessons"] = ctx["lessons"].filter(subject=selected_subject)
        else:
            ctx["lessons"] = Lesson.objects.none()
        for lesson in ctx["lessons"]:
            lesson.section_ids = [section.id for section in lesson.sections.all()]
            lesson.section_labels = [str(section) for section in lesson.sections.all()]
            lesson.quick_check_list = list(lesson.quick_check_questions.all())
            lesson.quick_check_1 = (
                lesson.quick_check_list[0] if len(lesson.quick_check_list) > 0 else None
            )
            lesson.quick_check_2 = (
                lesson.quick_check_list[1] if len(lesson.quick_check_list) > 1 else None
            )
        _add_curriculum_context(ctx, subjects, lessons=ctx["lessons"])
    else:
        ctx["lessons"] = Lesson.objects.none()
        ctx["curriculum_subjects"] = SubjectContainer.objects.none()
        ctx["subject_workspace_groups"] = []
    return render(request, "core/faculty_lessons.html", ctx)


@login_required(login_url="faculty_login")
def faculty_lesson_create(request):
    """Handle lesson creation (POST only)."""
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    if request.method != "POST":
        return redirect("faculty_lessons")

    fp = _get_faculty_profile(request)
    if not fp:
        messages.error(request, "Faculty profile not found.")
        return _redirect_back(request, "faculty_lessons")

    title = request.POST.get("title", "").strip()
    description = request.POST.get("description", "").strip()
    lesson_type = request.POST.get("lesson_type", "VIDEO_YOUTUBE")
    video_url = request.POST.get("video_url", "").strip()
    diagram_media = request.FILES.get("diagram_media")
    subject = _get_subject_for_faculty_post(request, fp)
    if not subject:
        messages.error(request, "Please choose a subject container first.")
        return _redirect_back(request, "faculty_lessons")
    year_level = subject.year_level
    xp_reward = int(request.POST.get("xp_reward") or 100)
    is_published = request.POST.get("is_published") == "on"
    quick_check_questions = _quick_check_data_from_post(request)

    if not title:
        messages.error(request, "Lesson title is required.")
        return _redirect_back(request, "faculty_lessons")

    if lesson_type == "PDF":
        quick_check_message = _quick_check_error(quick_check_questions)
        if quick_check_message:
            messages.error(request, quick_check_message)
            return _redirect_back(request, "faculty_lessons")

    assigned_sections = _get_selected_faculty_target_sections(
        fp,
        request.POST.getlist("section_ids"),
        year_level,
        strand=getattr(subject, "strand", None) or get_request_working_strand(request),
    )
    if not assigned_sections.exists():
        messages.error(request, "Please select at least one target section.")
        return _redirect_back(request, "faculty_lessons")

    lesson = Lesson(
        faculty=fp,
        title=title,
        description=description,
        lesson_type=lesson_type,
        xp_reward=xp_reward,
        target_year_level=year_level,
        subject=subject,
        academic_year=_resolve_content_academic_year(subject, request),
        is_published=is_published,
    )

    # URL-based sources
    if lesson_type in ("VIDEO_YOUTUBE", "VIDEO_DRIVE"):
        if not video_url or not _validate_video_url(video_url):
            messages.error(
                request, "Please provide a valid YouTube or Google Drive URL."
            )
            return _redirect_back(request, "faculty_lessons")
        lesson.video_url = video_url

    # Uploaded video
    elif lesson_type == "VIDEO_UPLOAD":
        video_file = request.FILES.get("uploaded_video")
        if not video_file:
            messages.error(request, "Please upload a video file.")
            return _redirect_back(request, "faculty_lessons")
        if video_file.content_type not in ALLOWED_VIDEO_TYPES:
            messages.error(request, "Only MP4, WEBM, and OGG video files are allowed.")
            return _redirect_back(request, "faculty_lessons")
        if video_file.size > MAX_VIDEO_SIZE_MB * 1024 * 1024:
            messages.error(request, f"Video file must be under {MAX_VIDEO_SIZE_MB} MB.")
            return _redirect_back(request, "faculty_lessons")
        lesson.uploaded_video = video_file

    # File attachment (PDF / Slides) or diagram media (SVG, XML, PDF, images, video)
    elif lesson_type in ("PDF", "SLIDES", "DIAGRAM"):
        if lesson_type == "DIAGRAM":
            err = _apply_diagram_upload(lesson, diagram_media)
            if err:
                messages.error(request, err)
                return _redirect_back(request, "faculty_lessons")
        else:
            attachment = request.FILES.get("file_attachment")
            if not attachment:
                messages.error(request, "Please upload a file for this lesson.")
                return _redirect_back(request, "faculty_lessons")
            lesson.file_attachment = attachment

    if not _lesson_has_content(lesson):
        messages.error(
            request, "Please add a link, video, or file before launching the quest."
        )
        return _redirect_back(request, "faculty_lessons")

    lesson.save()
    if lesson.lesson_type == "PDF":
        _save_lesson_quick_checks(lesson, quick_check_questions)
    lesson.sections.set(assigned_sections)
    if lesson.is_published:
        _notify_students_for_content(
            lesson,
            "New lesson uploaded",
            _content_available_message(lesson, subject),
            _student_subject_url("student_lessons", subject),
            "bi-play-circle-fill",
        )
    messages.success(request, f'Lesson "{title}" added to {subject.name}.')
    return _redirect_back(request, "faculty_lessons")


@login_required(login_url="faculty_login")
def faculty_lesson_edit(request, lesson_id):
    """Edit an existing lesson."""
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    fp = _get_faculty_profile(request)
    lesson = get_object_or_404(Lesson, id=lesson_id, faculty=fp)

    if request.method == "POST":
        was_published = lesson.is_published
        quick_check_questions = _quick_check_data_from_post(request)
        lesson.title = request.POST.get("title", lesson.title).strip()
        lesson.description = request.POST.get("description", lesson.description).strip()
        lesson.lesson_type = request.POST.get("lesson_type", lesson.lesson_type)
        lesson.xp_reward = int(request.POST.get("xp_reward") or lesson.xp_reward)
        subject = _get_subject_for_faculty_post(request, fp)
        if subject:
            lesson.subject = subject
            lesson.target_year_level = subject.year_level
        lesson.is_published = request.POST.get("is_published") == "on"

        quick_check_message = _quick_check_error(quick_check_questions)
        if quick_check_message:
            messages.error(request, quick_check_message)
            return _redirect_back(request, "faculty_lessons")

        video_url = request.POST.get("video_url", "").strip()
        diagram_media = request.FILES.get("diagram_media")
        if video_url:
            if not _validate_video_url(video_url):
                messages.error(request, "Invalid YouTube or Google Drive URL.")
                return _redirect_back(request, "faculty_lessons")
            lesson.video_url = video_url

        new_video = request.FILES.get("uploaded_video")
        if new_video:
            if new_video.content_type not in ALLOWED_VIDEO_TYPES:
                messages.error(request, "Only MP4, WEBM, and OGG files allowed.")
                return _redirect_back(request, "faculty_lessons")
            if new_video.size > MAX_VIDEO_SIZE_MB * 1024 * 1024:
                messages.error(request, f"Video must be under {MAX_VIDEO_SIZE_MB} MB.")
                return _redirect_back(request, "faculty_lessons")
            lesson.uploaded_video = new_video

        new_file = request.FILES.get("file_attachment")
        if lesson.lesson_type == "DIAGRAM" and diagram_media:
            err = _apply_diagram_upload(lesson, diagram_media)
            if err:
                messages.error(request, err)
                return _redirect_back(request, "faculty_lessons")
        elif new_file:
            lesson.file_attachment = new_file

        assigned_sections = _get_selected_faculty_target_sections(
            fp,
            request.POST.getlist("section_ids"),
            lesson.target_year_level,
            strand=(
                getattr(lesson.subject, "strand", None)
                if lesson.subject_id
                else get_request_working_strand(request)
            ),
        )
        if not assigned_sections.exists():
            messages.error(request, "Please select at least one target section.")
            return _redirect_back(request, "faculty_lessons")

        if lesson.is_published and not _lesson_has_content(lesson):
            messages.error(
                request,
                "Please add a link, video, or file before publishing this quest.",
            )
            return _redirect_back(request, "faculty_lessons")

        lesson.save()
        if lesson.lesson_type == "PDF":
            _save_lesson_quick_checks(lesson, quick_check_questions)
        else:
            lesson.quick_check_questions.all().delete()
        lesson.sections.set(assigned_sections)
        if lesson.is_published and not was_published:
            _notify_students_for_content(
                lesson,
                "Lesson published",
                _content_available_message(lesson),
                _student_subject_url("student_lessons", lesson.subject),
                "bi-play-circle-fill",
            )
        messages.success(request, f'Lesson "{lesson.title}" updated.')
    return _redirect_back(request, "faculty_lessons")


@login_required(login_url="faculty_login")
def faculty_lesson_delete(request, lesson_id):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    fp = _get_faculty_profile(request)
    lesson = get_object_or_404(Lesson, id=lesson_id, faculty=fp)
    title = lesson.title
    lesson.delete()
    messages.success(request, f'Lesson "{title}" deleted.')
    return _redirect_back(request, "faculty_lessons")


# ---------------------------------------------------------------------------
# Faculty Quiz / Activity CRUD
# ---------------------------------------------------------------------------


@login_required(login_url="faculty_login")
def faculty_activities(request):
    """List interactive activities (writing, drawing uploads, etc.)."""
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    ctx = get_faculty_context(request)
    fp = _get_faculty_profile(request)
    if fp:
        ctx["faculty_sections"] = fp.assigned_sections.filter(
            strand=get_request_working_strand(request)
        )
        subjects = _curriculum_subjects_for_faculty(fp, academic_year=get_request_academic_year(request), strand=get_request_working_strand(request))
        selected_subject = _add_faculty_subject_picker_context(request, ctx, subjects)
        ctx["activities"] = (
            InteractiveActivity.objects.filter(faculty=fp)
            .select_related("subject")
            .prefetch_related("sections")
            .order_by("-created_at")
        )
        if selected_subject:
            ctx["activities"] = ctx["activities"].filter(subject=selected_subject)
            ctx["ai_pdf_modules"] = (
                Lesson.objects.filter(
                    faculty=fp,
                    subject=selected_subject,
                    lesson_type="PDF",
                    file_attachment__isnull=False,
                )
                .exclude(file_attachment="")
                .order_by("-created_at")
            )
        else:
            ctx["activities"] = InteractiveActivity.objects.none()
            ctx["ai_pdf_modules"] = Lesson.objects.none()
        ctx["ai_activity_configured"] = bool(getattr(settings, "OPENROUTER_API_KEY", ""))
        ctx["ai_humss_subject"] = bool(
            selected_subject and getattr(selected_subject, "strand", None) == STRAND_HUMSS
        )
        for activity in ctx["activities"]:
            activity_config = (
                activity.activity_config
                if isinstance(activity.activity_config, dict)
                else {}
            )
            activity.section_ids = [section.id for section in activity.sections.all()]
            activity.section_labels = [
                str(section) for section in activity.sections.all()
            ]
            scramble_words = _word_scramble_entries(activity_config)
            activity.phaser_scramble_words = scramble_words or [
                {"answer": "", "hint": ""}
            ]
            category_rows = [
                {"text": item.get("text", ""), "category": item.get("category", "")}
                for item in (activity_config.get("items") or [])
                if isinstance(item, dict)
            ]
            while len(category_rows) < 4:
                category_rows.append({"text": "", "category": ""})
            activity.phaser_category_rows = category_rows
            activity.phaser_options = {
                option.get("id"): option.get("text", "")
                for option in (activity_config.get("options") or [])
                if isinstance(option, dict)
            }
        _add_curriculum_context(ctx, subjects, activities=ctx["activities"])
    else:
        ctx["activities"] = InteractiveActivity.objects.none()
        ctx["ai_pdf_modules"] = Lesson.objects.none()
        ctx["ai_activity_configured"] = False
        ctx["ai_humss_subject"] = False
        ctx["curriculum_subjects"] = SubjectContainer.objects.none()
        ctx["subject_workspace_groups"] = []
    return render(request, "core/faculty_activities.html", ctx)


@login_required(login_url="faculty_login")
@require_POST
def faculty_activity_create(request):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    fp = _get_faculty_profile(request)
    if not fp:
        messages.error(request, "Faculty profile not found.")
        return _redirect_back(request, "faculty_activities")

    title = request.POST.get("title", "").strip()
    if not title:
        messages.error(request, "Activity title is required.")
        return _redirect_back(request, "faculty_activities")

    description = (request.POST.get("description") or "").strip()
    instructions = (request.POST.get("instructions") or "").strip()
    activity_type = request.POST.get("activity_type", "CREATIVE_WRITING")
    if activity_type not in dict(InteractiveActivity.TYPE_CHOICES):
        activity_type = "CREATIVE_WRITING"
    quiz_file = request.FILES.get("quiz_file")
    diagram_file = None
    if activity_type == "FILE_QUIZ":
        err = _validate_activity_quiz_file_upload(quiz_file)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    subject = _get_subject_for_faculty_post(request, fp)
    if not subject:
        messages.error(request, "Please choose a subject container first.")
        return _redirect_back(request, "faculty_activities")
    if activity_type in STEM_ACTIVITY_TYPES and getattr(subject, "strand", None) != STRAND_STEM:
        messages.error(request, "This activity type is available for STEM subjects only.")
        return _redirect_back(request, "faculty_activities")

    activity_config = {}
    if activity_type == "MATCHING":
        if getattr(subject, "strand", None) != STRAND_HUMSS:
            messages.error(
                request, "Matching type activities are available for HUMSS subjects only."
            )
            return _redirect_back(request, "faculty_activities")
        matching_pairs, err = _parse_matching_pairs(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
        activity_config = {"version": 1, "pairs": matching_pairs}
    elif activity_type == "WORD_SCRAMBLE":
        activity_config, err = _parse_word_scramble_config(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif activity_type == "CATEGORIZATION":
        activity_config, err = _parse_categorization_config(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif activity_type == "SCENARIO_CHALLENGE":
        activity_config, err = _parse_scenario_config(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif activity_type == "EQUATION_PUZZLE":
        activity_config, err = _parse_equation_puzzle(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif activity_type == "NUMBER_PATTERN":
        activity_config, err = _parse_number_pattern(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif activity_type == "LABEL_DIAGRAM":
        activity_config, err = _parse_label_diagram(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
        diagram_file = request.FILES.get("diagram_file")
        err = _validate_activity_image_upload(diagram_file)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif activity_type == "SCIENTIFIC_CLASSIFICATION":
        activity_config, err = _parse_scientific_classification(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif activity_type == "GRAPH_INTERPRETATION":
        activity_config, err = _parse_graph_interpretation(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")

    year_level = subject.year_level
    xp_reward = int(request.POST.get("xp_reward") or 100)
    required_xp_to_unlock = int(request.POST.get("required_xp_to_unlock") or 0)
    status = _normalize_quiz_status(request.POST.get("status", "DRAFT"))

    assigned_sections = _get_selected_faculty_target_sections(
        fp,
        request.POST.getlist("section_ids"),
        year_level,
        strand=getattr(subject, "strand", None) or get_request_working_strand(request),
    )
    if not assigned_sections.exists():
        messages.error(request, "Please select at least one target section.")
        return _redirect_back(request, "faculty_activities")

    if activity_type not in ("FILE_QUIZ", "MATCHING", *PHASER_ACTIVITY_TYPES) and not instructions:
        messages.error(
            request, "Please add activity instructions before creating the activity."
        )
        return _redirect_back(request, "faculty_activities")

    activity = InteractiveActivity.objects.create(
        faculty=fp,
        title=title,
        description=description,
        instructions=instructions,
        activity_type=activity_type,
        quiz_file=quiz_file if activity_type == "FILE_QUIZ" else None,
        diagram_file=diagram_file if activity_type == "LABEL_DIAGRAM" else None,
        activity_config=activity_config,
        target_year_level=year_level,
        subject=subject,
        academic_year=_resolve_content_academic_year(subject, request),
        xp_reward=max(0, xp_reward),
        required_xp_to_unlock=required_xp_to_unlock,
        status=status,
    )

    activity.sections.set(assigned_sections)
    if activity.status == "ACTIVE":
        _notify_students_for_content(
            activity,
            "New activity posted",
            _content_available_message(activity, subject),
            _student_subject_url("student_quizzes", subject),
            "bi-brush-fill",
        )
    messages.success(request, f'Activity "{title}" added to {subject.name}.')
    return _redirect_back(request, "faculty_activities")


@login_required(login_url="faculty_login")
@require_POST
def faculty_activity_edit(request, activity_id):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    fp = _get_faculty_profile(request)
    if not fp:
        messages.error(request, "Faculty profile not found.")
        return _redirect_back(request, "faculty_activities")

    act = get_object_or_404(InteractiveActivity, id=activity_id, faculty=fp)
    was_active = act.status == "ACTIVE"
    title = request.POST.get("title", "").strip()
    if not title:
        messages.error(request, "Activity title is required.")
        return _redirect_back(request, "faculty_activities")

    act.title = title
    act.description = (request.POST.get("description") or "").strip()
    act.instructions = (request.POST.get("instructions") or "").strip()
    atype = request.POST.get("activity_type", act.activity_type)
    if atype in dict(InteractiveActivity.TYPE_CHOICES):
        act.activity_type = atype
    quiz_file = request.FILES.get("quiz_file")
    if act.activity_type == "FILE_QUIZ":
        if quiz_file:
            err = _validate_activity_quiz_file_upload(quiz_file)
            if err:
                messages.error(request, err)
                return _redirect_back(request, "faculty_activities")
            act.quiz_file = quiz_file
        elif not act.quiz_file:
            messages.error(request, "Please upload the PDF quiz file.")
            return _redirect_back(request, "faculty_activities")
    subject = _get_subject_for_faculty_post(request, fp)
    if subject:
        act.subject = subject
        act.target_year_level = subject.year_level
    if act.activity_type in STEM_ACTIVITY_TYPES:
        strand = getattr(act.subject, "strand", None) if act.subject_id else get_request_working_strand(request)
        if strand != STRAND_STEM:
            messages.error(request, "This activity type is available for STEM subjects only.")
            return _redirect_back(request, "faculty_activities")

    matching_pairs = None
    if act.activity_type == "MATCHING":
        strand = (
            getattr(act.subject, "strand", None)
            if act.subject_id
            else get_request_working_strand(request)
        )
        if strand != STRAND_HUMSS:
            messages.error(
                request, "Matching type activities are available for HUMSS subjects only."
            )
            return _redirect_back(request, "faculty_activities")
        matching_pairs, err = _parse_matching_pairs(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
        act.activity_config = {"version": 1, "pairs": matching_pairs}
    elif act.activity_type == "WORD_SCRAMBLE":
        act.activity_config, err = _parse_word_scramble_config(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif act.activity_type == "CATEGORIZATION":
        act.activity_config, err = _parse_categorization_config(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif act.activity_type == "SCENARIO_CHALLENGE":
        act.activity_config, err = _parse_scenario_config(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif act.activity_type == "EQUATION_PUZZLE":
        act.activity_config, err = _parse_equation_puzzle(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif act.activity_type == "NUMBER_PATTERN":
        act.activity_config, err = _parse_number_pattern(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif act.activity_type == "LABEL_DIAGRAM":
        act.activity_config, err = _parse_label_diagram(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
        incoming_diagram = request.FILES.get("diagram_file")
        if incoming_diagram:
            err = _validate_activity_image_upload(incoming_diagram)
            if err:
                messages.error(request, err)
                return _redirect_back(request, "faculty_activities")
            act.diagram_file = incoming_diagram
        elif not act.diagram_file:
            messages.error(request, "Please upload a diagram image.")
            return _redirect_back(request, "faculty_activities")
    elif act.activity_type == "SCIENTIFIC_CLASSIFICATION":
        act.activity_config, err = _parse_scientific_classification(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    elif act.activity_type == "GRAPH_INTERPRETATION":
        act.activity_config, err = _parse_graph_interpretation(request.POST)
        if err:
            messages.error(request, err)
            return _redirect_back(request, "faculty_activities")
    else:
        act.activity_config = {}

    act.xp_reward = max(0, int(request.POST.get("xp_reward") or act.xp_reward))
    act.required_xp_to_unlock = int(
        request.POST.get("required_xp_to_unlock") or act.required_xp_to_unlock
    )
    act.status = _normalize_quiz_status(request.POST.get("status", act.status))

    assigned_sections = _get_selected_faculty_target_sections(
        fp,
        request.POST.getlist("section_ids"),
        act.target_year_level,
        strand=(
            getattr(act.subject, "strand", None)
            if act.subject_id
            else get_request_working_strand(request)
        ),
    )
    if not assigned_sections.exists():
        messages.error(request, "Please select at least one target section.")
        return _redirect_back(request, "faculty_activities")

    if act.status == "ACTIVE" and not _activity_has_content(act):
        messages.error(
            request,
            "Please add activity instructions, matching pairs, or upload the required file before publishing.",
        )
        return _redirect_back(request, "faculty_activities")

    act.save()
    act.sections.set(assigned_sections)
    if act.status == "ACTIVE" and not was_active:
        _notify_students_for_content(
            act,
            "Activity published",
            _content_available_message(act),
            _student_subject_url("student_quizzes", act.subject),
            "bi-brush-fill",
        )
    messages.success(request, f'Activity "{act.title}" updated.')
    return _redirect_back(request, "faculty_activities")


@login_required(login_url="faculty_login")
@require_POST
def faculty_activity_delete(request, activity_id):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    fp = _get_faculty_profile(request)
    act = get_object_or_404(InteractiveActivity, id=activity_id, faculty=fp)
    title = act.title
    act.delete()
    messages.success(request, f'Activity "{title}" deleted.')
    return _redirect_back(request, "faculty_activities")


@login_required(login_url="faculty_login")
@require_POST
def faculty_activity_toggle(request, activity_id):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    fp = _get_faculty_profile(request)
    act = get_object_or_404(InteractiveActivity, id=activity_id, faculty=fp)
    if act.status == "DRAFT":
        if not act.sections.exists():
            messages.error(
                request, "Please select at least one target section before publishing."
            )
            return _redirect_back(request, "faculty_activities")
        if not _activity_has_content(act):
            messages.error(
                request,
                "Please add activity instructions, matching pairs, or upload the required file before publishing.",
            )
            return _redirect_back(request, "faculty_activities")
    act.status = "ACTIVE" if act.status == "DRAFT" else "DRAFT"
    act.save()
    label = "published" if act.status == "ACTIVE" else "set to draft"
    if act.status == "ACTIVE":
        _notify_students_for_content(
            act,
            "Activity published",
            _content_available_message(act),
            _student_subject_url("student_quizzes", act.subject),
            "bi-brush-fill",
        )
    messages.success(request, f'Activity "{act.title}" {label}.')
    return _redirect_back(request, "faculty_activities")


@require_POST
def faculty_ai_activity_generate(request):
    """Generate an editable HUMSS activity preview from a faculty-owned PDF module."""
    if not request.user.is_authenticated:
        return JsonResponse(
            {"ok": False, "error": "Your faculty session expired. Please log in again."},
            status=401,
        )
    if not (request.user.is_faculty or request.user.is_superuser):
        return JsonResponse(
            {"ok": False, "error": "Faculty access is required."},
            status=403,
        )

    fp = _get_faculty_profile(request)
    if not fp:
        return JsonResponse(
            {"ok": False, "error": "Faculty profile not found."},
            status=400,
        )

    lesson_id = request.POST.get("lesson_id")
    subject_id = request.POST.get("subject_id")
    difficulty = normalize_difficulty(request.POST.get("difficulty"))
    topic = request.POST.get("topic") or ""

    subject = _curriculum_subjects_for_faculty(fp, academic_year=get_request_academic_year(request), strand=get_request_working_strand(request)).filter(id=subject_id).first()
    if not subject:
        return JsonResponse(
            {"ok": False, "error": "Please choose a valid subject first."},
            status=400,
        )
    if getattr(subject, "strand", None) != STRAND_HUMSS:
        return JsonResponse(
            {"ok": False, "error": "AI activity generation is available for HUMSS subjects only."},
            status=400,
        )

    try:
        activity_type = normalize_ai_activity_type(request.POST.get("activity_type"))
        item_count = request.POST.get("item_count")
    except AiActivityGenerationError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)

    lesson = Lesson.objects.filter(
        id=lesson_id,
        faculty=fp,
        subject=subject,
        lesson_type="PDF",
    ).first()
    if not lesson:
        return JsonResponse(
            {"ok": False, "error": "Please choose a valid PDF module."},
            status=400,
        )
    if not lesson.file_attachment:
        return JsonResponse(
            {"ok": False, "error": "The selected module does not have a PDF file."},
            status=400,
        )

    try:
        extracted = extract_text_from_pdf(lesson.file_attachment.path)
        generated = generate_activity_from_text(
            lesson.title,
            extracted.text,
            activity_type,
            item_count,
            difficulty,
            subject.year_level,
            category_count=request.POST.get("category_count"),
            topic=topic,
        )
    except (PdfTextExtractionError, AiActivityGenerationError) as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    except Exception:
        import traceback

        traceback.print_exc()
        return JsonResponse(
            {
                "ok": False,
                "error": "AI activity generation failed due to a server error. Check the Django terminal for details.",
            },
            status=500,
        )

    data = {
        "ok": True,
        "title": generated.title,
        "description": generated.description,
        "instructions": generated.instructions,
        "activity_type": generated.activity_type,
        "difficulty": generated.difficulty,
        "year_level": subject.year_level,
        "item_count": generated.item_count,
        "source": {
            "id": lesson.id,
            "title": lesson.title,
            "page_count": extracted.page_count,
            "character_count": extracted.character_count,
        },
    }
    data.update(generated.payload)
    return JsonResponse(data)


@login_required(login_url="faculty_login")
def faculty_submissions(request):
    """Display student submissions inside the selected subject workspace."""
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")

    ctx = get_faculty_context(request)
    fp = _get_faculty_profile(request)
    if not fp:
        ctx["curriculum_subjects"] = SubjectContainer.objects.none()
        ctx["subject_workspace_groups"] = []
        ctx["submission_rows"] = []
        return render(request, "core/faculty_submissions.html", ctx)

    subjects = _curriculum_subjects_for_faculty(fp, academic_year=get_request_academic_year(request), strand=get_request_working_strand(request))
    selected_subject = _add_faculty_subject_picker_context(request, ctx, subjects)
    ctx["submission_rows"] = []
    ctx["total_quiz_attempts"] = 0
    ctx["total_activity_submissions"] = 0

    if selected_subject:
        quiz_attempts = (
            QuizAttempt.objects.filter(
                quiz__faculty=fp,
                quiz__subject=selected_subject,
            )
            .select_related("student", "student__user", "student__section", "quiz")
            .order_by("-completed_at")
        )
        activity_submissions = (
            ActivitySubmission.objects.filter(
                activity__faculty=fp,
                activity__subject=selected_subject,
            )
            .select_related(
                "student",
                "student__user",
                "student__section",
                "activity",
            )
            .order_by("-created_at")
        )

        rows_by_student = {}
        for attempt in quiz_attempts:
            student = attempt.student
            rows_by_student.setdefault(
                student.id,
                {
                    "student": student,
                    "quiz_attempts": [],
                    "activity_submissions": [],
                    "total_quiz_attempts": 0,
                    "total_activity_submissions": 0,
                },
            )
            rows_by_student[student.id]["quiz_attempts"].append(attempt)
            rows_by_student[student.id]["total_quiz_attempts"] += 1

        for submission in activity_submissions:
            student = submission.student
            rows_by_student.setdefault(
                student.id,
                {
                    "student": student,
                    "quiz_attempts": [],
                    "activity_submissions": [],
                    "total_quiz_attempts": 0,
                    "total_activity_submissions": 0,
                },
            )
            rows_by_student[student.id]["activity_submissions"].append(
                {
                    "submission": submission,
                    "filename": (
                        submission.submission_file.name.split("/")[-1]
                        if submission.submission_file
                        else None
                    ),
                }
            )
            rows_by_student[student.id]["total_activity_submissions"] += 1

        ctx["submission_rows"] = sorted(
            rows_by_student.values(),
            key=lambda row: (
                row["student"].section.name if row["student"].section else "",
                row["student"].user.last_name,
                row["student"].user.first_name,
                row["student"].user.username,
            ),
        )
        ctx["total_quiz_attempts"] = quiz_attempts.count()
        ctx["total_activity_submissions"] = activity_submissions.count()

    _add_curriculum_context(ctx, subjects)
    return render(request, "core/faculty_submissions.html", ctx)


@login_required(login_url="faculty_login")
def faculty_quiz_create(request):
    """Create a new quiz with its questions (POST only)."""
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    if request.method != "POST":
        return redirect("faculty_quizzes")

    fp = _get_faculty_profile(request)
    if not fp:
        messages.error(request, "Faculty profile not found.")
        return _redirect_back(request, "faculty_quizzes")

    title = request.POST.get("title", "").strip()
    description = request.POST.get("description", "").strip()
    difficulty = request.POST.get("difficulty", "EASY")
    subject = _get_subject_for_faculty_post(request, fp)
    if not subject:
        messages.error(request, "Please choose a subject container first.")
        return _redirect_back(request, "faculty_quizzes")
    year_level = subject.year_level
    time_limit = int(request.POST.get("time_limit") or 30)
    xp_reward = int(request.POST.get("xp_reward") or 500)
    required_xp_to_unlock = int(request.POST.get("required_xp_to_unlock") or 0)
    status = _normalize_quiz_status(request.POST.get("status", "DRAFT"))

    if not title:
        messages.error(request, "Quiz title is required.")
        return _redirect_back(request, "faculty_quizzes")

    assigned_sections = _get_selected_faculty_target_sections(
        fp,
        request.POST.getlist("section_ids"),
        year_level,
        strand=getattr(subject, "strand", None) or get_request_working_strand(request),
    )
    if not assigned_sections.exists():
        messages.error(request, "Please select at least one target section.")
        return _redirect_back(request, "faculty_quizzes")

    questions_json = request.POST.get("questions_data", "[]")
    try:
        questions_data = json.loads(questions_json)
    except json.JSONDecodeError:
        questions_data = []
    questions_data = _valid_quiz_questions(questions_data)
    if not questions_data:
        messages.error(
            request, "Please add at least one valid question before creating the quiz."
        )
        return _redirect_back(request, "faculty_quizzes")

    quiz = Quiz.objects.create(
        faculty=fp,
        title=title,
        description=description,
        difficulty=difficulty,
        target_year_level=year_level,
        subject=subject,
        academic_year=_resolve_content_academic_year(subject, request),
        time_limit_minutes=time_limit,
        xp_reward=xp_reward,
        required_xp_to_unlock=required_xp_to_unlock,
        status=status,
    )

    quiz.sections.set(assigned_sections)

    for i, q in enumerate(questions_data):
        Question.objects.create(
            quiz=quiz,
            text=q.get("text", ""),
            option_a=q.get("option_a", ""),
            option_b=q.get("option_b", ""),
            option_c=q.get("option_c") or None,
            option_d=q.get("option_d") or None,
            correct_option=q.get("correct_option", "A"),
            order=i,
        )

    messages.success(
        request,
        f'Quiz "{title}" added to {subject.name} with {len(questions_data)} questions!',
    )
    if quiz.status == "ACTIVE":
        _notify_students_for_content(
            quiz,
            "New quiz available",
            _content_available_message(quiz, subject),
            _student_subject_url("student_quizzes", subject),
            "bi-patch-question-fill",
        )
    return _redirect_back(request, "faculty_quizzes")


@require_POST
def faculty_ai_quiz_generate(request):
    """Generate editable quiz questions from a faculty-owned PDF lesson module."""
    if not request.user.is_authenticated:
        return JsonResponse(
            {"ok": False, "error": "Your faculty session expired. Please log in again."},
            status=401,
        )
    if not (request.user.is_faculty or request.user.is_superuser):
        return JsonResponse(
            {"ok": False, "error": "Faculty access is required."},
            status=403,
        )

    fp = _get_faculty_profile(request)
    if not fp:
        return JsonResponse(
            {"ok": False, "error": "Faculty profile not found."},
            status=400,
        )

    lesson_id = request.POST.get("lesson_id")
    subject_id = request.POST.get("subject_id")
    question_count = normalize_question_count(request.POST.get("question_count"))
    difficulty = normalize_difficulty(request.POST.get("difficulty"))

    subject = _curriculum_subjects_for_faculty(fp, academic_year=get_request_academic_year(request), strand=get_request_working_strand(request)).filter(id=subject_id).first()
    if not subject:
        return JsonResponse(
            {"ok": False, "error": "Please choose a valid subject first."},
            status=400,
        )

    lesson = Lesson.objects.filter(
        id=lesson_id,
        faculty=fp,
        subject=subject,
        lesson_type="PDF",
    ).first()
    if not lesson:
        return JsonResponse(
            {"ok": False, "error": "Please choose a valid PDF module."},
            status=400,
        )

    if not lesson.file_attachment:
        return JsonResponse(
            {"ok": False, "error": "The selected module does not have a PDF file."},
            status=400,
        )

    try:
        extracted = extract_text_from_pdf(lesson.file_attachment.path)
        generated = generate_quiz_from_text(
            lesson.title,
            extracted.text,
            question_count,
            difficulty,
            subject.year_level,
        )
    except (PdfTextExtractionError, AiQuizGenerationError) as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    except Exception as exc:
        # Return JSON for any unexpected failure so the front-end can handle it cleanly.
        import traceback

        traceback.print_exc()
        return JsonResponse(
            {
                "ok": False,
                "error": "AI quiz generation failed due to a server error. Check the Django terminal for details.",
            },
            status=500,
        )

    return JsonResponse(
        {
            "ok": True,
            "title": generated.title,
            "description": generated.description,
            "difficulty": difficulty,
            "year_level": subject.year_level,
            "question_count": len(generated.questions),
            "source": {
                "id": lesson.id,
                "title": lesson.title,
                "page_count": extracted.page_count,
                "character_count": extracted.character_count,
            },
            "questions": generated.questions,
        }
    )


@login_required(login_url="faculty_login")
def faculty_quiz_edit(request, quiz_id):
    """Edit quiz metadata and replace its question set."""
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    if request.method != "POST":
        return redirect("faculty_quizzes")

    fp = _get_faculty_profile(request)
    if not fp:
        messages.error(request, "Faculty profile not found.")
        return _redirect_back(request, "faculty_quizzes")

    quiz = get_object_or_404(Quiz, id=quiz_id, faculty=fp)
    was_active = quiz.status == "ACTIVE"
    quiz.title = request.POST.get("title", quiz.title).strip()
    quiz.description = request.POST.get("description", quiz.description or "").strip()
    quiz.difficulty = request.POST.get("difficulty", quiz.difficulty)
    subject = _get_subject_for_faculty_post(request, fp)
    if subject:
        quiz.subject = subject
        quiz.target_year_level = subject.year_level
    quiz.time_limit_minutes = int(
        request.POST.get("time_limit") or quiz.time_limit_minutes
    )
    quiz.xp_reward = int(request.POST.get("xp_reward") or quiz.xp_reward)
    quiz.required_xp_to_unlock = int(
        request.POST.get("required_xp_to_unlock") or quiz.required_xp_to_unlock
    )
    quiz.status = _normalize_quiz_status(request.POST.get("status", quiz.status))

    assigned_sections = _get_selected_faculty_target_sections(
        fp,
        request.POST.getlist("section_ids"),
        quiz.target_year_level,
        strand=(
            getattr(quiz.subject, "strand", None)
            if quiz.subject_id
            else get_request_working_strand(request)
        ),
    )
    if not assigned_sections.exists():
        messages.error(request, "Please select at least one target section.")
        return _redirect_back(request, "faculty_quizzes")

    questions_json = request.POST.get("questions_data", "").strip()
    questions_data = []
    if questions_json:
        try:
            questions_data = json.loads(questions_json)
        except json.JSONDecodeError:
            questions_data = []
        questions_data = _valid_quiz_questions(questions_data)
        if not questions_data:
            messages.error(request, "Please keep at least one valid question.")
            return _redirect_back(request, "faculty_quizzes")

    if quiz.status == "ACTIVE" and not (questions_data or quiz.questions.exists()):
        messages.error(
            request,
            "Please add at least one valid question before publishing the quiz.",
        )
        return _redirect_back(request, "faculty_quizzes")

    quiz.save()
    quiz.sections.set(assigned_sections)

    if questions_json:
        # Replace existing question set with the submitted one.
        quiz.questions.all().delete()
        for i, q in enumerate(questions_data):
            Question.objects.create(
                quiz=quiz,
                text=(q.get("text") or "").strip(),
                option_a=(q.get("option_a") or "").strip(),
                option_b=(q.get("option_b") or "").strip(),
                option_c=(q.get("option_c") or "").strip() or None,
                option_d=(q.get("option_d") or "").strip() or None,
                correct_option=q.get("correct_option", "A"),
                order=i,
            )

    if quiz.status == "ACTIVE" and not was_active:
        _notify_students_for_content(
            quiz,
            "Quiz published",
            _content_available_message(quiz),
            _student_subject_url("student_quizzes", quiz.subject),
            "bi-patch-question-fill",
        )
    messages.success(request, f'Quiz "{quiz.title}" updated successfully.')
    return _redirect_back(request, "faculty_quizzes")


@login_required(login_url="faculty_login")
def faculty_quiz_delete(request, quiz_id):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    fp = _get_faculty_profile(request)
    quiz = get_object_or_404(Quiz, id=quiz_id, faculty=fp)
    title = quiz.title
    quiz.delete()
    messages.success(request, f'Quiz "{title}" deleted.')
    return _redirect_back(request, "faculty_quizzes")


@login_required(login_url="faculty_login")
def faculty_quiz_toggle(request, quiz_id):
    """Toggle quiz between DRAFT and ACTIVE."""
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    fp = _get_faculty_profile(request)
    quiz = get_object_or_404(Quiz, id=quiz_id, faculty=fp)
    if quiz.status == "DRAFT":
        if not quiz.sections.exists():
            messages.error(
                request, "Please select at least one target section before publishing."
            )
            return _redirect_back(request, "faculty_quizzes")
        if not quiz.questions.exists():
            messages.error(
                request, "Please add at least one question before publishing."
            )
            return _redirect_back(request, "faculty_quizzes")
    quiz.status = "ACTIVE" if quiz.status == "DRAFT" else "DRAFT"
    quiz.save()
    label = "published" if quiz.status == "ACTIVE" else "set to draft"
    if quiz.status == "ACTIVE":
        _notify_students_for_content(
            quiz,
            "Quiz published",
            _content_available_message(quiz),
            _student_subject_url("student_quizzes", quiz.subject),
            "bi-patch-question-fill",
        )
    messages.success(request, f'Quiz "{quiz.title}" {label}.')
    return _redirect_back(request, "faculty_quizzes")


@login_required(login_url="faculty_login")
def faculty_quizzes(request):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")
    ctx = get_faculty_context(request)
    fp = _get_faculty_profile(request)
    if fp:
        ctx["faculty_sections"] = fp.assigned_sections.filter(
            strand=get_request_working_strand(request)
        )
        subjects = _curriculum_subjects_for_faculty(fp, academic_year=get_request_academic_year(request), strand=get_request_working_strand(request))
        selected_subject = _add_faculty_subject_picker_context(request, ctx, subjects)
        ctx["quizzes"] = (
            Quiz.objects.filter(faculty=fp)
            .select_related("subject")
            .prefetch_related("questions", "sections")
            .order_by("-created_at")
        )
        if selected_subject:
            ctx["quizzes"] = ctx["quizzes"].filter(subject=selected_subject)
            ctx["ai_pdf_modules"] = (
                Lesson.objects.filter(
                    faculty=fp,
                    subject=selected_subject,
                    lesson_type="PDF",
                    file_attachment__isnull=False,
                )
                .exclude(file_attachment="")
                .order_by("-created_at")
            )
        else:
            ctx["quizzes"] = Quiz.objects.none()
            ctx["ai_pdf_modules"] = Lesson.objects.none()
        for quiz in ctx["quizzes"]:
            quiz.section_ids = [section.id for section in quiz.sections.all()]
            quiz.section_labels = [str(section) for section in quiz.sections.all()]
        ctx["ai_quiz_configured"] = bool(getattr(settings, "OPENROUTER_API_KEY", ""))
        _add_curriculum_context(ctx, subjects, quizzes=ctx["quizzes"])
    else:
        ctx["quizzes"] = Quiz.objects.none()
        ctx["ai_pdf_modules"] = Lesson.objects.none()
        ctx["ai_quiz_configured"] = False
        ctx["curriculum_subjects"] = SubjectContainer.objects.none()
        ctx["subject_workspace_groups"] = []
    return render(request, "core/faculty_quizzes.html", ctx)


@login_required(login_url="faculty_login")
def faculty_settings(request):
    if not (request.user.is_faculty or request.user.is_superuser):
        messages.error(request, "Faculty access is required.")
        return redirect("faculty_login")

    try:
        profile = request.user.faculty_profile
    except FacultyProfile.DoesNotExist:
        messages.error(request, "Faculty profile not found.")
        return redirect("faculty_dashboard")

    if request.method == "POST":
        first_name = (request.POST.get("first_name") or "").strip()
        last_name = (request.POST.get("last_name") or "").strip()
        middle_initial = (request.POST.get("middle_initial") or "").strip().upper()[:5]
        email = (request.POST.get("email") or "").strip()
        bio = (request.POST.get("bio") or "").strip()
        new_username = (request.POST.get("employee_id") or "").strip()
        new_password = (request.POST.get("new_password") or "").strip()
        confirm_password = (request.POST.get("confirm_password") or "").strip()
        remove_image = request.POST.get("remove_profile_image") == "1"
        uploaded = request.FILES.get("profile_image")

        if not first_name or not last_name:
            messages.error(request, "First name and last name are required.")
            return redirect("faculty_settings")

        if any(ch.isdigit() for ch in first_name) or any(ch.isdigit() for ch in last_name):
            messages.error(request, "First name and last name cannot contain numbers.")
            return redirect("faculty_settings")

        if middle_initial and any(ch.isdigit() for ch in middle_initial):
            messages.error(request, "Middle initial cannot contain numbers.")
            return redirect("faculty_settings")

        if not email:
            messages.error(request, "Email address is required.")
            return redirect("faculty_settings")
        try:
            validate_email(email)
        except ValidationError:
            messages.error(
                request,
                "Enter a valid email address (example: name@gmail.com).",
            )
            return redirect("faculty_settings")

        if not new_username:
            messages.error(request, "Employee ID is required.")
            return redirect("faculty_settings")

        if new_username != request.user.username:
            if (
                User.objects.filter(username=new_username)
                .exclude(id=request.user.id)
                .exists()
                or FacultyProfile.objects.filter(employee_id=new_username)
                .exclude(id=profile.id)
                .exists()
            ):
                messages.error(request, "This employee ID is already in use.")
                return redirect("faculty_settings")
            request.user.username = new_username
            profile.employee_id = new_username

        request.user.first_name = first_name
        request.user.last_name = last_name
        request.user.email = email
        request.user.save(update_fields=["username", "first_name", "last_name", "email"])

        profile.middle_initial = middle_initial
        profile.bio = bio
        profile_fields = ["middle_initial", "bio", "employee_id"]

        if remove_image and profile.profile_image:
            profile.profile_image.delete(save=False)
            profile.profile_image = None
            profile_fields.append("profile_image")

        if uploaded:
            content_type = (getattr(uploaded, "content_type", "") or "").lower()
            if not content_type.startswith("image/"):
                messages.error(request, "Profile photo must be an image file.")
                return redirect("faculty_settings")
            if uploaded.size and uploaded.size > 5 * 1024 * 1024:
                messages.error(request, "Profile photo must be 5 MB or smaller.")
                return redirect("faculty_settings")
            profile.profile_image = uploaded
            if "profile_image" not in profile_fields:
                profile_fields.append("profile_image")

        profile.save(update_fields=profile_fields)

        if new_password or confirm_password:
            if new_password != confirm_password:
                messages.error(request, "Passwords do not match.")
                return redirect("faculty_settings")
            if len(new_password) < 6:
                messages.error(request, "Password must be at least 6 characters.")
                return redirect("faculty_settings")
            request.user.set_password(new_password)
            request.user.save(update_fields=["password"])
            messages.success(
                request, "Profile updated. Please log in again with your new password."
            )
            return redirect("faculty_login")

        request.session["faculty_name"] = (
            f"{first_name} {last_name}".strip() or request.user.username
        )
        messages.success(request, "Profile updated successfully.")
        return redirect("faculty_settings")

    ctx = get_faculty_context(request)
    return render(request, "core/faculty_settings.html", ctx)


# ---------------------------------------------------------------------------
# Shared Views
# ---------------------------------------------------------------------------


def quiz_interface(request):
    """Legacy quiz interface redirect."""
    return redirect("student_quizzes")


def student_forgot_password(request):
    """
    Display form for student to request password reset.
    Validates LRN number and sends reset email if account exists.
    """
    if request.user.is_authenticated and request.user.is_student:
        return redirect("student_dashboard")

    context = {}

    if request.method == "POST":
        student_id = (request.POST.get("student_id") or "").strip()

        if not student_id.isdigit() or len(student_id) != 12:
            messages.error(request, "LRN Number must be exactly 12 digits.")
            return render(request, "core/student_forgot_password.html", context)

        # Find user by LRN (username)
        try:
            user = User.objects.get(username=student_id, is_student=True)

            # Verify they have a valid email
            if not user.email:
                messages.error(
                    request,
                    "No email address on file for this account. Please contact the administrator.",
                )
                return render(request, "core/student_forgot_password.html", context)

            try:
                validate_email(user.email)
            except ValidationError:
                messages.error(
                    request,
                    "Invalid email address on file. Please contact the administrator.",
                )
                return render(request, "core/student_forgot_password.html", context)

            # Invalidate any existing unused tokens for this user
            PasswordResetToken.objects.filter(
                user=user, is_used=False, expires_at__gt=timezone.now()
            ).update(is_used=True)

            # Create new reset token (valid for 24 hours)
            reset_token = PasswordResetToken.objects.create(
                user=user,
                token=str(__import__("uuid").uuid4()),
                expires_at=timezone.now() + timedelta(hours=24),
            )

            # Build reset link
            reset_url = request.build_absolute_uri(
                reverse("student_reset_password", kwargs={"token": reset_token.token})
            )

            # Send email
            subject = "LDM Learn Path - Password Reset Request"
            message = (
                f"Hello {user.first_name or user.username},\n\n"
                "You requested a password reset for your LDM Learn Path account.\n"
                "Click the link below to reset your password:\n\n"
                f"{reset_url}\n\n"
                "This link will expire in 24 hours.\n"
                "If you did not request this, please ignore this email.\n\n"
                "Sincerely,\n"
                "LDM Learn Path Administration"
            )

            try:
                send_mail(
                    subject,
                    message,
                    getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@localhost"),
                    [user.email],
                    fail_silently=False,
                )
                messages.success(
                    request,
                    "Password reset link has been sent to your email. Check your inbox.",
                )
                return redirect("student_login")
            except Exception as e:
                # Invalidate token if email failed
                reset_token.mark_as_used()
                messages.error(
                    request,
                    "Failed to send reset email. Please try again or contact the administrator.",
                )
                return render(request, "core/student_forgot_password.html", context)

        except User.DoesNotExist:
            # Don't reveal if account exists (security best practice)
            messages.info(
                request,
                "If an account exists with that LRN, you will receive an email with reset instructions.",
            )
            return render(request, "core/student_forgot_password.html", context)

    return render(request, "core/student_forgot_password.html", context)


# ---------------------------------------------------------------------------
# Password Reset - Validate Token and Reset Password
# ---------------------------------------------------------------------------
def student_reset_password(request, token):
    """
    Validate reset token and allow student to set new password.
    """
    if request.user.is_authenticated and request.user.is_student:
        return redirect("student_dashboard")

    context = {"token": token}

    try:
        reset_token = PasswordResetToken.objects.get(token=token)
    except PasswordResetToken.DoesNotExist:
        messages.error(request, "Invalid or expired reset link.")
        return redirect("student_login")

    # Check if token is valid
    if not reset_token.is_valid():
        messages.error(
            request, "This reset link has expired. Please request a new one."
        )
        return redirect("student_forgot_password")

    if request.method == "POST":
        new_password = request.POST.get("new_password", "").strip()
        confirm_password = request.POST.get("confirm_password", "").strip()

        # Validation
        if not new_password or not confirm_password:
            messages.error(request, "Password fields cannot be empty.")
            return render(request, "core/student_reset_password.html", context)

        if len(new_password) < 8:
            messages.error(request, "Password must be at least 8 characters long.")
            return render(request, "core/student_reset_password.html", context)

        if new_password != confirm_password:
            messages.error(request, "Passwords do not match.")
            return render(request, "core/student_reset_password.html", context)

        # Update password
        user = reset_token.user
        user.set_password(new_password)
        user.save()

        # Mark token as used
        reset_token.mark_as_used()

        messages.success(
            request,
            "Your password has been reset successfully. Please log in with your new password.",
        )
        return redirect("student_login")

    context["user_display_name"] = (
        reset_token.user.first_name or reset_token.user.username
    )
    return render(request, "core/student_reset_password.html", context)
