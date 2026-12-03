"""
ldm_learnpath URL Configuration
---------------------------------
All page routes live in core/urls.py and are included here.
Media files are served by Django only during development (DEBUG=True).
"""

from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [
    path("admin/", admin.site.urls),
    # Delegate every other URL to the core app
    path("", include("core.urls")),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
