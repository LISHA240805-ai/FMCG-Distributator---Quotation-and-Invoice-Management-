from django.shortcuts import redirect

EXEMPT_EXACT = ("/",)
EXEMPT_PREFIXES = (
    "/portal/",
    "/login/",
    "/register/",
    "/distributor/",
    "/password-reset/",
    "/admin/",
    "/static/",
    "/media/",
    "/manifest.json",
    "/sw.js",
    "/offline/",
    "/healthz/",
)


class LoginRequiredMiddleware:
    """Protect all application routes while allowing public Account Portal, auth, PWA, and health routes."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if not request.user.is_authenticated:
            if path not in EXEMPT_EXACT and not path.startswith(EXEMPT_PREFIXES):
                return redirect(f"/login/?next={path}")
        return self.get_response(request)
