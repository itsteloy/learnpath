import uuid
from django.db import models
from django.contrib.auth.models import AbstractUser
from django.utils import timezone
from datetime import timedelta

# ---------------------------------------------------------
# Shared SHS strand constants
# ---------------------------------------------------------
STRAND_HUMSS = "HUMSS"
STRAND_STEM = "STEM"
STRAND_CHOICES = [
    (STRAND_HUMSS, "HUMSS"),
    (STRAND_STEM, "STEM"),
]


# ---------------------------------------------------------
# Custom User Model
# ---------------------------------------------------------
class User(AbstractUser):
    is_student = models.BooleanField(default=False)
    is_faculty = models.BooleanField(default=False)

    def __str__(self):
        return (
            f"{self.first_name} {self.last_name}" if self.first_name else self.username
        )


# ---------------------------------------------------------
# Profiles
# ---------------------------------------------------------
class StudentProfile(models.Model):
    ADMISSION_PENDING = "PENDING"
    ADMISSION_APPROVED = "APPROVED"
    ADMISSION_REJECTED = "REJECTED"
    GENDER_CHOICES = [
        ("Male", "Male"),
        ("Female", "Female"),
    ]
    ADMISSION_CHOICES = [
        (ADMISSION_PENDING, "Pending"),
        (ADMISSION_APPROVED, "Approved"),
        (ADMISSION_REJECTED, "Rejected"),
    ]

    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name="student_profile"
    )
    middle_name = models.CharField(max_length=100, blank=True, default="")
    gender = models.CharField(
        max_length=6,
        choices=GENDER_CHOICES,
        blank=True,
        default="",
    )
    year_level = models.CharField(
        max_length=10, choices=[("11", "Grade 11"), ("12", "Grade 12")], default="12"
    )
    section = models.ForeignKey(
        "Section",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="students",
    )
    strand = models.CharField(
        max_length=50,
        choices=STRAND_CHOICES,
        default=STRAND_HUMSS,
    )

    # Gamification
    xp = models.PositiveIntegerField(default=0)
    level = models.PositiveIntegerField(default=1)

    # Companion pet rewards: students unlock progressively stronger companions
    # as they earn more XP (see STUDENT_PET_TIERS in views.py). We only persist
    # the highest tier whose "new companion" celebration has already been
    # shown/dismissed -- the currently unlocked tier itself is derived from XP.
    pet_highest_tier_seen = models.PositiveIntegerField(default=0)
    pet_unlocked_at = models.DateTimeField(blank=True, null=True)

    # Customization
    bio = models.TextField(blank=True, null=True)
    profile_image = models.ImageField(
        upload_to="profiles/students/", blank=True, null=True
    )
    admission_status = models.CharField(
        max_length=12, choices=ADMISSION_CHOICES, default=ADMISSION_APPROVED
    )
    admission_reviewed_at = models.DateTimeField(blank=True, null=True)
    admission_rejection_reason = models.TextField(blank=True, default="")

    def get_accessible_quizzes(self, academic_year=None):
        if not self.section:
            return Quiz.objects.none()
        if academic_year is None:
            academic_year = AcademicYear.get_active()
        qs = (
            Quiz.objects.filter(
                status="ACTIVE",
                sections=self.section,
            )
            .filter(
                models.Q(target_year_level=self.year_level)
                | models.Q(target_year_level="ALL")
            )
            .distinct()
        )
        if academic_year is not None:
            qs = qs.filter(
                models.Q(academic_year=academic_year)
                | models.Q(
                    academic_year__isnull=True, subject__academic_year=academic_year
                )
            )
        strand = self.strand or STRAND_HUMSS
        qs = qs.filter(
            models.Q(subject__strand=strand) | models.Q(subject__isnull=True)
        )
        return qs

    def get_accessible_activities(self, academic_year=None):
        if not self.section:
            return InteractiveActivity.objects.none()
        if academic_year is None:
            academic_year = AcademicYear.get_active()
        qs = InteractiveActivity.objects.filter(
            status="ACTIVE",
            sections=self.section,
        ).filter(
            models.Q(target_year_level=self.year_level)
            | models.Q(target_year_level="ALL")
        ).distinct()
        if academic_year is not None:
            qs = qs.filter(
                models.Q(academic_year=academic_year)
                | models.Q(
                    academic_year__isnull=True, subject__academic_year=academic_year
                )
            )
        strand = self.strand or STRAND_HUMSS
        qs = qs.filter(
            models.Q(subject__strand=strand) | models.Q(subject__isnull=True)
        )
        return qs

    def get_accessible_lessons(self, academic_year=None):
        if not self.section:
            return Lesson.objects.none()
        if academic_year is None:
            academic_year = AcademicYear.get_active()
        qs = Lesson.objects.filter(
            is_published=True,
            sections=self.section,
        ).filter(
            models.Q(target_year_level=self.year_level)
            | models.Q(target_year_level="ALL")
        ).distinct()
        if academic_year is not None:
            qs = qs.filter(
                models.Q(academic_year=academic_year)
                | models.Q(
                    academic_year__isnull=True, subject__academic_year=academic_year
                )
            )
        strand = self.strand or STRAND_HUMSS
        qs = qs.filter(
            models.Q(subject__strand=strand) | models.Q(subject__isnull=True)
        )
        return qs

    def __str__(self):
        return f"Student: {self.user.username}"


class FacultyProfile(models.Model):
    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name="faculty_profile"
    )
    employee_id = models.CharField(max_length=50, unique=True)
    middle_initial = models.CharField(max_length=5, blank=True, default="")
    department = models.CharField(max_length=100)
    instructor_badge = models.CharField(max_length=100, default="INSTRUCTOR")
    handled_year_level = models.CharField(
        max_length=10,
        choices=[("11", "Grade 11"), ("12", "Grade 12"), ("ALL", "All Levels")],
        default="ALL",
    )
    handled_sections = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Comma-separated sections handled by this faculty member.",
    )
    bio = models.TextField(blank=True, null=True)
    profile_image = models.ImageField(
        upload_to="profiles/faculty/", blank=True, null=True
    )

    @property
    def assigned_sections(self):
        """All sections where this faculty is an adviser or subject teacher."""
        if not self.pk:
            return Section.objects.none()
        return Section.objects.filter(
            models.Q(adviser=self) | models.Q(subject_teachers=self)
        ).distinct()

    def __str__(self):
        return f"Faculty: {self.user.username}"


class AcademicYear(models.Model):
    """School academic year (e.g. 2026-2027). Only one may be marked active."""

    label = models.CharField(
        max_length=20,
        unique=True,
        help_text="Display label such as 2026-2027.",
    )
    start_year = models.PositiveIntegerField(
        help_text="Calendar year when the academic year begins (e.g. 2026)."
    )
    end_year = models.PositiveIntegerField(
        help_text="Calendar year when the academic year ends (e.g. 2027)."
    )
    is_active = models.BooleanField(
        default=False,
        help_text="School-wide active academic year used by students and as default.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start_year", "-end_year"]
        verbose_name = "Academic Year"
        verbose_name_plural = "Academic Years"

    def __str__(self):
        return self.label

    def save(self, *args, **kwargs):
        if not self.label and self.start_year and self.end_year:
            self.label = f"{self.start_year}-{self.end_year}"
        super().save(*args, **kwargs)
        if self.is_active:
            type(self).objects.exclude(pk=self.pk).filter(is_active=True).update(
                is_active=False
            )

    @classmethod
    def ensure_defaults(cls):
        """Seed common years and guarantee one active row exists."""
        defaults = ((2026, 2027), (2027, 2028))
        for start, end in defaults:
            label = f"{start}-{end}"
            cls.objects.get_or_create(
                label=label,
                defaults={
                    "start_year": start,
                    "end_year": end,
                    "is_active": start == 2026,
                },
            )
        if not cls.objects.filter(is_active=True).exists():
            first = cls.objects.order_by("-start_year").first()
            if first:
                first.is_active = True
                first.save(update_fields=["is_active"])

    @classmethod
    def get_active(cls):
        cls.ensure_defaults()
        active = cls.objects.filter(is_active=True).first()
        if active:
            return active
        return cls.objects.order_by("-start_year").first()

    @classmethod
    def get_or_create_for_start(cls, start_year):
        """Create or fetch an AY from its starting calendar year."""
        start_year = int(start_year)
        end_year = start_year + 1
        label = f"{start_year}-{end_year}"
        obj, _ = cls.objects.get_or_create(
            label=label,
            defaults={
                "start_year": start_year,
                "end_year": end_year,
                "is_active": False,
            },
        )
        return obj


class Section(models.Model):
    YEAR_LEVEL_CHOICES = [
        ("11", "Grade 11"),
        ("12", "Grade 12"),
    ]
    # Canonical school sections per academic strand — always available for
    # faculty assignment / registration, even before any student enrolls.
    DEFAULT_SECTIONS = {
        STRAND_HUMSS: {
            "11": ("ASSH", "STEM (SET)", "BAE"),
            "12": ("SUNRISE", "SUNSET"),
        },
        STRAND_STEM: {
            "11": ("Mater Purissima",),
            "12": ("Mater Amabilis",),
        },
    }

    strand = models.CharField(
        max_length=50,
        choices=STRAND_CHOICES,
        default=STRAND_HUMSS,
        db_index=True,
    )
    year_level = models.CharField(
        max_length=10, choices=YEAR_LEVEL_CHOICES, default="11"
    )
    name = models.CharField(max_length=50)
    adviser = models.ForeignKey(
        FacultyProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="advised_sections",
    )
    subject_teachers = models.ManyToManyField(
        FacultyProfile,
        blank=True,
        related_name="teaching_sections",
    )

    class Meta:
        unique_together = ("strand", "year_level", "name")
        ordering = ["strand", "year_level", "name"]

    def __str__(self):
        return f"G{self.year_level} {self.strand} - {self.name}"

    @classmethod
    def ensure_defaults(cls):
        """Create any missing catalog sections without touching existing rows."""
        created = []
        for strand, by_year in cls.DEFAULT_SECTIONS.items():
            for year_level, names in by_year.items():
                for name in names:
                    obj, was_created = cls.objects.get_or_create(
                        strand=strand,
                        year_level=year_level,
                        name=name,
                    )
                    if was_created:
                        created.append(obj)
        return created


class SubjectContainer(models.Model):
    QUARTER_FIRST = "FIRST"
    QUARTER_SECOND = "SECOND"
    QUARTER_THIRD = "THIRD"
    QUARTER_FOURTH = "FOURTH"
    QUARTER_CHOICES = [
        (QUARTER_FIRST, "1st Quarter"),
        (QUARTER_SECOND, "2nd Quarter"),
        (QUARTER_THIRD, "3rd Quarter"),
        (QUARTER_FOURTH, "4th Quarter"),
    ]

    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        related_name="subjects",
        null=True,
        blank=True,
    )
    strand = models.CharField(
        max_length=50,
        choices=STRAND_CHOICES,
        default=STRAND_HUMSS,
        db_index=True,
    )
    year_level = models.CharField(
        max_length=10, choices=Section.YEAR_LEVEL_CHOICES, default="11"
    )
    quarter = models.CharField(
        max_length=10, choices=QUARTER_CHOICES, default=QUARTER_FIRST
    )
    name = models.CharField(max_length=200)
    sort_order = models.PositiveIntegerField(default=0)
    is_archived = models.BooleanField(default=False)
    assigned_faculty = models.ManyToManyField(
        FacultyProfile,
        blank=True,
        related_name="subject_containers",
        help_text="Leave empty to make this subject visible to all faculty.",
    )

    class Meta:
        unique_together = ("academic_year", "strand", "year_level", "quarter", "name")
        ordering = [
            "academic_year",
            "strand",
            "year_level",
            "quarter",
            "sort_order",
            "name",
        ]

    def __str__(self):
        ay = self.academic_year.label if self.academic_year_id else "No AY"
        return (
            f"{ay} · {self.strand} · Grade {self.year_level} - "
            f"{self.get_quarter_display()} - {self.name}"
        )


# ---------------------------------------------------------
# Lessons (Multimedia / Briefings)
# ---------------------------------------------------------
class Lesson(models.Model):
    TYPE_CHOICES = [
        ("VIDEO_YOUTUBE", "YouTube Video"),
        ("VIDEO_DRIVE", "Google Drive Video"),
        ("VIDEO_UPLOAD", "Uploaded Video File"),
        ("PDF", "PDF Document"),
        ("SLIDES", "Slide Deck"),
        ("DIAGRAM", "Diagram / Infographic"),
    ]

    faculty = models.ForeignKey(
        FacultyProfile, on_delete=models.CASCADE, related_name="lessons"
    )
    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        related_name="lessons",
        null=True,
        blank=True,
    )
    subject = models.ForeignKey(
        SubjectContainer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lessons",
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    lesson_type = models.CharField(
        max_length=20, choices=TYPE_CHOICES, default="VIDEO_YOUTUBE"
    )

    # URL-based sources (YouTube / Google Drive)
    video_url = models.URLField(
        blank=True,
        null=True,
        help_text="Paste a YouTube or Google Drive share URL here.",
    )

    # File-based sources
    uploaded_video = models.FileField(
        upload_to="lessons/videos/", blank=True, null=True
    )
    file_attachment = models.FileField(
        upload_to="lessons/files/", blank=True, null=True
    )

    xp_reward = models.PositiveIntegerField(default=100)
    target_year_level = models.CharField(
        max_length=10,
        choices=[("11", "Grade 11"), ("12", "Grade 12"), ("ALL", "All Levels")],
        default="ALL",
    )
    sections = models.ManyToManyField(
        "Section",
        blank=True,
        related_name="lessons",
    )
    is_published = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def get_embed_url(self):
        """Return a safe embed URL for YouTube or Google Drive videos."""
        url = self.video_url or ""
        # YouTube
        yt = self.youtube_video_id()
        if yt:
            return (
                f"https://www.youtube-nocookie.com/embed/{yt}"
                "?rel=0&modestbranding=1&playsinline=1"
            )
        # Google Drive
        import re

        gd = re.search(r"drive\.google\.com/file/d/([\w-]+)", url)
        if gd:
            return f"https://drive.google.com/file/d/{gd.group(1)}/preview"
        return url

    def youtube_video_id(self):
        """Extract a YouTube video id from common watch, share, embed, and Shorts URLs."""
        from urllib.parse import parse_qs, urlparse

        parsed = urlparse(self.video_url or "")
        host = (parsed.netloc or "").lower().replace("www.", "")
        path = (parsed.path or "").strip("/")

        if host == "youtu.be":
            return path.split("/")[0] or ""
        if host.endswith("youtube.com"):
            if path == "watch":
                return parse_qs(parsed.query).get("v", [""])[0]
            if path.startswith(("embed/", "shorts/")):
                parts = path.split("/")
                return parts[1] if len(parts) > 1 else ""
        return ""

    def youtube_watch_url(self):
        video_id = self.youtube_video_id()
        if video_id:
            return f"https://www.youtube.com/watch?v={video_id}"
        return self.video_url or ""

    def source_label(self):
        labels = {
            "VIDEO_YOUTUBE": "YouTube",
            "VIDEO_DRIVE": "Google Drive",
            "VIDEO_UPLOAD": "Uploaded Video",
            "PDF": "Document",
            "SLIDES": "Slides",
            "DIAGRAM": "Diagram",
        }
        return labels.get(self.lesson_type, "Lesson")

    @property
    def diagram_has_media(self):
        """True if a DIAGRAM lesson has a video or file attachment."""
        if self.lesson_type != "DIAGRAM":
            return False
        return bool(self.uploaded_video or self.file_attachment)

    @property
    def diagram_display_kind(self):
        """
        How to render DIAGRAM content in the student UI.
        Returns: 'video', 'svg', 'image', 'pdf', 'xml', 'other', or None.
        """
        if self.lesson_type != "DIAGRAM":
            return None
        if self.uploaded_video:
            return "video"
        if not self.file_attachment:
            return None
        name = (self.file_attachment.name or "").lower()
        if name.endswith(".svg"):
            return "svg"
        if name.endswith(".xml"):
            return "xml"
        if name.endswith(".pdf"):
            return "pdf"
        if any(
            name.endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp")
        ):
            return "image"
        return "other"

    def __str__(self):
        return self.title


class LessonProgress(models.Model):
    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name="lesson_progress"
    )
    lesson = models.ForeignKey(
        Lesson, on_delete=models.CASCADE, related_name="progress"
    )
    completed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("student", "lesson")

    def __str__(self):
        return f"{self.student.user.username} - {self.lesson.title}"


class LessonQuickCheckQuestion(models.Model):
    OPTION_CHOICES = [
        ("A", "A"),
        ("B", "B"),
        ("C", "C"),
        ("D", "D"),
    ]

    lesson = models.ForeignKey(
        Lesson, on_delete=models.CASCADE, related_name="quick_check_questions"
    )
    text = models.TextField()
    option_a = models.CharField(max_length=255)
    option_b = models.CharField(max_length=255)
    option_c = models.CharField(max_length=255)
    option_d = models.CharField(max_length=255)
    correct_option = models.CharField(
        max_length=1, choices=OPTION_CHOICES, default="A"
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("order", "id")

    def __str__(self):
        return f"{self.lesson.title} - Quick Check {self.order + 1}"


class LessonQuickCheckAttempt(models.Model):
    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name="lesson_quick_checks"
    )
    lesson = models.ForeignKey(
        Lesson, on_delete=models.CASCADE, related_name="quick_check_attempts"
    )
    score = models.PositiveIntegerField(default=0)
    passed = models.BooleanField(default=False)
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-submitted_at",)

    def __str__(self):
        status = "passed" if self.passed else "failed"
        return f"{self.student.user.username} - {self.lesson.title} ({status})"


class LessonDocumentView(models.Model):
    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name="lesson_document_views"
    )
    lesson = models.ForeignKey(
        Lesson, on_delete=models.CASCADE, related_name="document_views"
    )
    viewed_seconds = models.PositiveIntegerField(default=0)
    reached_end = models.BooleanField(default=False)
    verified_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("student", "lesson")

    def __str__(self):
        return f"{self.student.user.username} viewed {self.lesson.title}"


# ---------------------------------------------------------
# Quizzes & Assessments (Boss Battles)
# ---------------------------------------------------------
class Quiz(models.Model):
    STATUS_CHOICES = [
        ("DRAFT", "Draft"),
        ("ACTIVE", "Active / Live"),
    ]
    DIFFICULTY_CHOICES = [
        ("EASY", "Easy"),
        ("MEDIUM", "Medium"),
        ("HARD", "Hard / Boss Battle"),
    ]

    faculty = models.ForeignKey(
        FacultyProfile, on_delete=models.CASCADE, related_name="quizzes"
    )
    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        related_name="quizzes",
        null=True,
        blank=True,
    )
    subject = models.ForeignKey(
        SubjectContainer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="quizzes",
    )
    sections = models.ManyToManyField(
        "Section",
        through="QuizSectionAssignment",
        blank=True,
        related_name="quizzes",
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, null=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="DRAFT")
    difficulty = models.CharField(
        max_length=10, choices=DIFFICULTY_CHOICES, default="EASY"
    )
    time_limit_minutes = models.PositiveIntegerField(default=30)
    xp_reward = models.PositiveIntegerField(default=500)
    required_xp_to_unlock = models.PositiveIntegerField(default=0)
    target_year_level = models.CharField(
        max_length=10,
        choices=[("11", "Grade 11"), ("12", "Grade 12"), ("ALL", "All Levels")],
        default="ALL",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "Quizzes"

    def __str__(self):
        return self.title


class QuizSectionAssignment(models.Model):
    STATUS_OPEN = "OPEN"
    STATUS_CLOSED = "CLOSED"
    STATUS_CHOICES = [
        (STATUS_OPEN, "Open"),
        (STATUS_CLOSED, "Closed"),
    ]

    quiz = models.ForeignKey(
        Quiz,
        on_delete=models.CASCADE,
        related_name="section_assignments",
    )
    section = models.ForeignKey(
        Section,
        on_delete=models.CASCADE,
        related_name="quiz_assignments",
    )
    status = models.CharField(
        max_length=10, choices=STATUS_CHOICES, default=STATUS_OPEN
    )
    available_from = models.DateTimeField(blank=True, null=True)
    available_until = models.DateTimeField(blank=True, null=True)

    class Meta:
        unique_together = ("quiz", "section")

    def __str__(self):
        return f"{self.quiz.title} - {self.section} ({self.status})"


class Question(models.Model):
    ANSWER_CHOICES = [
        ("A", "Option A"),
        ("B", "Option B"),
        ("C", "Option C"),
        ("D", "Option D"),
    ]

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="questions")
    text = models.TextField()
    option_a = models.CharField(max_length=255)
    option_b = models.CharField(max_length=255)
    option_c = models.CharField(max_length=255, blank=True, null=True)
    option_d = models.CharField(max_length=255, blank=True, null=True)
    correct_option = models.CharField(max_length=1, choices=ANSWER_CHOICES)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return f"Q{self.order}: {self.text[:60]}"


class QuizAttempt(models.Model):
    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name="quiz_attempts"
    )
    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="attempts")
    score = models.PositiveIntegerField(default=0)
    total_questions = models.PositiveIntegerField(default=0)
    xp_earned = models.PositiveIntegerField(default=0)
    completed_at = models.DateTimeField(auto_now_add=True)

    def percentage(self):
        if self.total_questions == 0:
            return 0
        return round((self.score / self.total_questions) * 100)

    def __str__(self):
        return f"{self.student.user.username} - {self.quiz.title} ({self.score}/{self.total_questions})"


class QuizAttemptAnswer(models.Model):
    """Records which option a student chose for each question in an attempt."""

    attempt = models.ForeignKey(
        QuizAttempt, on_delete=models.CASCADE, related_name="answers"
    )
    question = models.ForeignKey(Question, on_delete=models.CASCADE)
    chosen_option = models.CharField(max_length=1, blank=True, default="")
    is_correct = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.attempt} - Q{self.question.id}: {self.chosen_option}"


class QuizSession(models.Model):
    """
    Server-backed timed quiz session. One active session per student+quiz until submitted or expired.
    answers_json maps str(question_id) -> 'A'|'B'|'C'|'D'|''.
    """

    STATUS_ACTIVE = "ACTIVE"
    STATUS_SUBMITTED = "SUBMITTED"
    STATUS_EXPIRED = "EXPIRED"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_SUBMITTED, "Submitted"),
        (STATUS_EXPIRED, "Expired"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name="quiz_sessions"
    )
    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="sessions")
    started_at = models.DateTimeField(auto_now_add=True)
    ends_at = models.DateTimeField()
    answers_json = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=12, choices=STATUS_CHOICES, default=STATUS_ACTIVE
    )
    attempt = models.OneToOneField(
        QuizAttempt,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="session",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["student", "quiz", "status"]),
        ]

    def remaining_seconds(self, now=None):
        from django.utils import timezone

        now = now or timezone.now()
        delta = (self.ends_at - now).total_seconds()
        return max(0, int(delta))

    def __str__(self):
        return f"Session {self.public_id} — {self.student} / {self.quiz.title} ({self.status})"


# ---------------------------------------------------------
# Interactive activities (creative writing, drawing upload, etc.)
# ---------------------------------------------------------
class InteractiveActivity(models.Model):
    """Faculty-authored open-ended tasks; students submit text and/or files."""

    STATUS_CHOICES = [
        ("DRAFT", "Draft"),
        ("ACTIVE", "Active / Live"),
    ]
    TYPE_CHOICES = [
        ("CREATIVE_WRITING", "Creative writing"),
        ("DRAWING", "Drawing / image upload"),
        ("FILE_QUIZ", "File quiz"),
        ("OTHER", "Open response (text and/or file)"),
        ("MATCHING", "Matching type"),
        ("WORD_SCRAMBLE", "Word Scramble"),
        ("CATEGORIZATION", "Categorization"),
        ("SCENARIO_CHALLENGE", "Scenario Challenge"),
        ("EQUATION_PUZZLE", "Equation Puzzle"),
        ("NUMBER_PATTERN", "Number Pattern"),
        ("LABEL_DIAGRAM", "Label the Diagram"),
        ("SCIENTIFIC_CLASSIFICATION", "Scientific Classification"),
        ("GRAPH_INTERPRETATION", "Graph Interpretation"),
    ]

    faculty = models.ForeignKey(
        FacultyProfile, on_delete=models.CASCADE, related_name="interactive_activities"
    )
    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        related_name="activities",
        null=True,
        blank=True,
    )
    subject = models.ForeignKey(
        SubjectContainer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="activities",
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    instructions = models.TextField(
        blank=True,
        default="",
        help_text="Prompt shown to students (what to write or what to draw).",
    )
    activity_type = models.CharField(
        max_length=30, choices=TYPE_CHOICES, default="CREATIVE_WRITING"
    )
    quiz_file = models.FileField(
        upload_to="activities/quizzes/",
        blank=True,
        null=True,
        help_text="PDF quiz file shown to students for file quiz activities.",
    )
    diagram_file = models.FileField(
        upload_to="activities/diagrams/",
        blank=True,
        null=True,
        help_text="Diagram image used by Label the Diagram activities.",
    )
    activity_config = models.JSONField(
        default=dict,
        blank=True,
        help_text="Type-specific configuration, e.g. matching pairs.",
    )
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="DRAFT")
    xp_reward = models.PositiveIntegerField(default=100)
    required_xp_to_unlock = models.PositiveIntegerField(default=0)
    target_year_level = models.CharField(
        max_length=10,
        choices=[("11", "Grade 11"), ("12", "Grade 12"), ("ALL", "All Levels")],
        default="ALL",
    )
    sections = models.ManyToManyField(
        "Section",
        blank=True,
        related_name="activities",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class ActivitySubmission(models.Model):
    """Student work for an interactive activity."""

    activity = models.ForeignKey(
        InteractiveActivity, on_delete=models.CASCADE, related_name="submissions"
    )
    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name="activity_submissions"
    )
    response_text = models.TextField(blank=True, default="")
    submission_file = models.FileField(
        upload_to="activities/submissions/", blank=True, null=True
    )
    answers_json = models.JSONField(default=dict, blank=True)
    score = models.PositiveIntegerField(default=0)
    max_score = models.PositiveIntegerField(default=0)
    xp_awarded = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("student", "activity")]

    def __str__(self):
        return f"{self.student} → {self.activity.title}"


class MatchingSession(models.Model):
    STATUS_ACTIVE = "ACTIVE"
    STATUS_COMPLETED = "COMPLETED"
    STATUS_EXPIRED = "EXPIRED"
    STATUS_FAILED = "FAILED"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_EXPIRED, "Expired"),
        (STATUS_FAILED, "Out of lives"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name="matching_sessions"
    )
    activity = models.ForeignKey(
        InteractiveActivity, on_delete=models.CASCADE, related_name="matching_sessions"
    )
    started_at = models.DateTimeField(auto_now_add=True)
    ends_at = models.DateTimeField()
    lives_remaining = models.PositiveIntegerField(default=5)
    reset_used = models.BooleanField(default=False)
    answers_json = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    attempt_number = models.PositiveIntegerField(default=1)
    completed_at = models.DateTimeField(null=True, blank=True)
    submission = models.OneToOneField(
        ActivitySubmission,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="matching_session",
    )

    class Meta:
        ordering = ["-started_at"]

    def remaining_seconds(self, now=None):
        now = now or timezone.now()
        if self.status != self.STATUS_ACTIVE:
            return 0
        return max(0, int((self.ends_at - now).total_seconds()))


class PhaserGameSession(models.Model):
    STATUS_ACTIVE = "ACTIVE"
    STATUS_COMPLETED = "COMPLETED"
    STATUS_EXPIRED = "EXPIRED"
    STATUS_FAILED = "FAILED"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_EXPIRED, "Expired"),
        (STATUS_FAILED, "Out of lives"),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name="phaser_game_sessions"
    )
    activity = models.ForeignKey(
        InteractiveActivity,
        on_delete=models.CASCADE,
        related_name="phaser_game_sessions",
    )
    started_at = models.DateTimeField(auto_now_add=True)
    ends_at = models.DateTimeField()
    lives_remaining = models.PositiveIntegerField(default=5)
    reset_used = models.BooleanField(default=False)
    answers_json = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    attempt_number = models.PositiveIntegerField(default=1)
    completed_at = models.DateTimeField(null=True, blank=True)
    submission = models.OneToOneField(
        ActivitySubmission,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="phaser_game_session",
    )

    class Meta:
        ordering = ["-started_at"]

    def remaining_seconds(self, now=None):
        now = now or timezone.now()
        if self.status != self.STATUS_ACTIVE:
            return 0
        return max(0, int((self.ends_at - now).total_seconds()))


class Notification(models.Model):
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="notifications"
    )
    title = models.CharField(max_length=160)
    message = models.CharField(max_length=255, blank=True, default="")
    url = models.CharField(max_length=255, blank=True, default="")
    icon = models.CharField(max_length=60, blank=True, default="bi-bell-fill")
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "is_read", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.user}: {self.title}"


# ---------------------------------------------------------
# Chatbot persistent storage
# ---------------------------------------------------------
from django.conf import settings


class ChatSession(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    session_key = models.CharField(max_length=64, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"ChatSession {self.id} ({self.user})"


class ChatMessage(models.Model):
    session = models.ForeignKey(
        ChatSession, related_name="messages", on_delete=models.CASCADE
    )
    role = models.CharField(
        max_length=16,
        choices=[("user", "User"), ("assistant", "Assistant"), ("system", "System")],
    )
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.role}: {self.content[:30]}..."


class PasswordResetToken(models.Model):
    """
    Store password reset tokens with expiration.
    When user requests 'forgot password', generate a unique token and send via email.
    """

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="password_reset_tokens"
    )
    token = models.CharField(max_length=255, unique=True, default=uuid.uuid4)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)
    used_at = models.DateTimeField(null=True, blank=True)

    def is_valid(self):
        """Check if token is still valid (not expired and not used)."""
        return not self.is_used and timezone.now() < self.expires_at

    def mark_as_used(self):
        """Mark token as used."""
        self.is_used = True
        self.used_at = timezone.now()
        self.save()

    def __str__(self):
        return f"Reset token for {self.user.username} (valid: {self.is_valid()})"

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["token", "is_used"]),
            models.Index(fields=["user", "-created_at"]),
        ]
