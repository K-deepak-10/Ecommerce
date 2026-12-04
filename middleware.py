import logging

from django.shortcuts import render
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)


class DatabaseErrorMiddleware:
    """Show a helpful page when MongoDB is unreachable instead of a stack trace."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, PyMongoError):
            logger.error("MongoDB error: %s", exception)
            return render(
                request,
                "error.html",
                {
                    "code": 503,
                    "title": "The database is not reachable",
                    "message": "Quirkstore could not connect to MongoDB. Start the MongoDB "
                    "service, check MONGO_URI in your .env file, then reload this page.",
                },
                status=503,
            )
        return None
