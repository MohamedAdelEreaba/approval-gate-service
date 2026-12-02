"""Security response headers.

Defence in depth for a console that renders attacker-influenced text: the intake
payload carries PR titles, commit messages and work-item names supplied by
whoever can call the gate. Angular escapes all of it and `safe_url` neutralizes
the one field rendered as a link, so these headers are a second line rather than
the only one.

Deliberately NOT applied to the API docs: Swagger UI loads its bundle from a CDN
and runs an inline initializer, so a strict policy would simply break the page.
"""
from starlette.middleware.base import BaseHTTPMiddleware

from .config import settings

# Paths that serve third-party UI and must keep the relaxed policy.
_EXEMPT_PREFIXES = ("/api/docs", "/api/redoc", "/api/openapi.json")

# Scripts stay locked to 'self' — that is the directive that actually matters,
# and the built index.html contains no inline script.
#
#   style-src needs 'unsafe-inline' because Angular injects component styles as
#   inline <style> elements. Removing it requires the CSP nonce integration; an
#   inline *style* cannot execute script, so the trade is reasonable.
#   Fonts and the icon font come from Google Fonts, so its two origins are
#   allowed for stylesheets and font files (and nothing else).
#   img-src allows data: for the inline SVG favicon.
_GOOGLE_FONTS_CSS = "https://fonts.googleapis.com"
_GOOGLE_FONTS_FILES = "https://fonts.gstatic.com"

_CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    f"style-src 'self' 'unsafe-inline' {_GOOGLE_FONTS_CSS}",
    "img-src 'self' data:",
    f"font-src 'self' {_GOOGLE_FONTS_FILES}",
    "connect-src 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "object-src 'none'",
])


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        path = request.url.path

        # Never let a browser second-guess a declared content type: the API
        # returns user-influenced strings inside JSON.
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), interest-cohort=()")

        if not path.startswith(_EXEMPT_PREFIXES):
            response.headers.setdefault("Content-Security-Policy", _CSP)
            # frame-ancestors covers modern browsers; this covers the rest.
            response.headers.setdefault("X-Frame-Options", "DENY")

        # Only meaningful over TLS, and actively unhelpful on a plain-HTTP dev
        # box, so it follows the same switch as the Secure cookie flag.
        if settings.SESSION_HTTPS_ONLY:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains")

        return response
