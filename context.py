import logging

from pymongo.errors import PyMongoError

from . import services

logger = logging.getLogger(__name__)


def current_user(request):
    """Logged-in shopper document (cached per request) or None."""
    if not hasattr(request, "_quirk_user"):
        email = request.session.get("email")
        request._quirk_user = services.get_user(email) if email else None
    return request._quirk_user


def store(request):
    """Template context shared by every page (nav, counters, categories)."""
    ctx = {
        "nav_categories": services.CATEGORIES,
        "current_user": None,
        "cart_count": 0,
        "wish_ids": set(),
        "is_seller": bool(request.session.get("seller_email")),
    }
    try:
        cu = current_user(request)
        if cu:
            ctx["current_user"] = cu
            ctx["cart_count"] = services.cart_count(cu["email"])
            ctx["wish_ids"] = services.wishlist_ids(cu["email"])
    except PyMongoError as exc:  # keep error pages renderable when MongoDB is down
        logger.error("Context processor could not reach MongoDB: %s", exc)
    return ctx
