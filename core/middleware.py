"""Middleware for auth-related cache and session navigation behavior."""

LOGIN_PATHS = frozenset(
    {
        "/admin-portal/login/",
        "/student/login/",
        "/faculty/login/",
    }
)


class AuthSessionCacheMiddleware:
    """Prevent browsers from caching login pages and authenticated HTML responses."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        content_type = response.get("Content-Type", "")

        if request.path in LOGIN_PATHS or (
            getattr(request, "user", None)
            and request.user.is_authenticated
            and "text/html" in content_type
        ):
            response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response["Pragma"] = "no-cache"
            response["Expires"] = "0"

        return response
