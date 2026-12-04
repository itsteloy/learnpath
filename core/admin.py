from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import (
    User,
    StudentProfile,
    FacultyProfile,
    AcademicYear,
    Section,
    SubjectContainer,
    Lesson,
    LessonProgress,
    Quiz,
    Question,
    QuizAttempt,
    InteractiveActivity,
    ActivitySubmission,
    Notification,
)

# Register Custom User
admin.site.register(User, UserAdmin)


@admin.register(AcademicYear)
class AcademicYearAdmin(admin.ModelAdmin):
    list_display = ("label", "start_year", "end_year", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("label",)
    ordering = ("-start_year",)


# Profiles
@admin.register(StudentProfile)
class StudentProfileAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "year_level",
        "section",
        "strand",
        "admission_status",
        "level",
        "xp",
    )
    search_fields = ("user__username", "user__first_name", "user__last_name", "section")
    list_filter = ("year_level", "strand", "admission_status")


@admin.register(FacultyProfile)
class FacultyProfileAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "employee_id",
        "department",
        "instructor_badge",
        "assigned_sections_display",
    )
    search_fields = ("user__username", "employee_id", "department")

    def assigned_sections_display(self, obj):
        return ", ".join(str(section) for section in obj.assigned_sections)

    assigned_sections_display.short_description = "Assigned Sections"


@admin.register(Section)
class SectionAdmin(admin.ModelAdmin):
    list_display = ("strand", "year_level", "name", "adviser", "subject_teacher_list")
    list_filter = ("strand", "year_level")
    search_fields = (
        "name",
        "adviser__user__username",
        "subject_teachers__user__username",
    )
    filter_horizontal = ("subject_teachers",)

    def subject_teacher_list(self, obj):
        return ", ".join(str(teacher.user) for teacher in obj.subject_teachers.all())

    subject_teacher_list.short_description = "Subject Teachers"


@admin.register(SubjectContainer)
class SubjectContainerAdmin(admin.ModelAdmin):
    list_display = (
        "academic_year",
        "strand",
        "year_level",
        "quarter",
        "name",
        "sort_order",
        "is_archived",
        "assigned_faculty_list",
    )
    list_filter = ("academic_year", "strand", "year_level", "quarter", "is_archived")
    search_fields = ("name", "assigned_faculty__user__username")
    filter_horizontal = ("assigned_faculty",)
    ordering = ("academic_year", "strand", "year_level", "quarter", "sort_order", "name")

    def assigned_faculty_list(self, obj):
        assigned = obj.assigned_faculty.all()
        if not assigned:
            return "All faculty"
        return ", ".join(str(faculty.user) for faculty in assigned)

    assigned_faculty_list.short_description = "Visible To"


# Lessons
@admin.register(Lesson)
class LessonAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "faculty",
        "subject",
        "lesson_type",
        "target_year_level",
        "sections_display",
        "xp_reward",
    )
    list_filter = ("lesson_type", "target_year_level", "subject", "sections")
    search_fields = ("title", "description")

    def sections_display(self, obj):
        return ", ".join(str(section) for section in obj.sections.all())

    sections_display.short_description = "Sections"


@admin.register(LessonProgress)
class LessonProgressAdmin(admin.ModelAdmin):
    list_display = ("student", "lesson", "completed_at")
    list_filter = ("lesson",)


# Quizzes
class QuestionInline(admin.TabularInline):
    model = Question
    extra = 1


@admin.register(Quiz)
class QuizAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "faculty",
        "subject",
        "status",
        "time_limit_minutes",
        "target_year_level",
    )
    list_filter = ("status", "target_year_level", "subject")
    search_fields = ("title",)
    inlines = [QuestionInline]


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ("text", "quiz", "order", "correct_option")
    list_filter = ("quiz", "correct_option")


@admin.register(QuizAttempt)
class QuizAttemptAdmin(admin.ModelAdmin):
    list_display = ("student", "quiz", "score", "completed_at")
    list_filter = ("quiz",)


@admin.register(InteractiveActivity)
class InteractiveActivityAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "faculty",
        "subject",
        "activity_type",
        "status",
        "target_year_level",
        "sections_display",
        "xp_reward",
    )
    list_filter = ("activity_type", "status", "target_year_level", "subject", "sections")
    search_fields = ("title", "description")

    def sections_display(self, obj):
        return ", ".join(str(section) for section in obj.sections.all())

    sections_display.short_description = "Sections"


@admin.register(ActivitySubmission)
class ActivitySubmissionAdmin(admin.ModelAdmin):
    list_display = (
        "student",
        "activity",
        "score",
        "max_score",
        "xp_awarded",
        "updated_at",
    )
    list_filter = ("activity",)


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("user", "title", "is_read", "created_at")
    list_filter = ("is_read", "created_at")
    search_fields = ("user__username", "title", "message")
