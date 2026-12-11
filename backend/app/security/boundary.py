from secrets import compare_digest

from fastapi import HTTPException, Request


def trusted_proxy(request: Request) -> bool:
    supplied = request.headers.getlist("X-Backend-Proxy-Key")
    expected = request.app.state.settings.proxy_key.encode()
    return len(supplied) == 1 and compare_digest(supplied[0].encode(), expected)


def require_proxy(request: Request):
    if not trusted_proxy(request):
        raise HTTPException(403, "Forbidden")


def require_origin(request: Request):
    if request.headers.getlist("Origin") != [request.app.state.settings.origin]:
        raise HTTPException(403, "Forbidden")


def csrf_matches(request: Request, expected: str) -> bool:
    supplied = request.headers.getlist("X-CSRF-Token")
    return len(supplied) == 1 and compare_digest(supplied[0].encode(), expected.encode())


def require_csrf(request: Request, expected: str):
    if not csrf_matches(request, expected):
        raise HTTPException(403, "Forbidden")
