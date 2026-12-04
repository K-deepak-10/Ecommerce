"""MongoDB connection for Quirkstore.

The app keeps using the original MongoDB database (default name: ``Ecom``).
Connection details come from environment variables (see ``.env.example``):

    MONGO_URI      default: mongodb://localhost:27017/
    MONGO_DB_NAME  default: Ecom

``QUIRK_DB=mock`` swaps in an in-memory fake (mongomock). It exists only so the
automated tests and ``tests/run_mock_server.py`` can run on a machine without a
MongoDB server. Never set it when you want to use your real data.
"""
import os

MONGO_URI = os.environ.get("MONGO_URI", "mongodb://localhost:27017/")
MONGO_DB_NAME = os.environ.get("MONGO_DB_NAME", "Ecom")

if os.environ.get("QUIRK_DB") == "mock":
    import mongomock
    from mongomock.gridfs import enable_gridfs_integration

    enable_gridfs_integration()
    con = mongomock.MongoClient()
else:
    import pymongo

    # Connect lazily and fail fast so a stopped MongoDB shows a clear error page
    # instead of hanging for 30 seconds.
    con = pymongo.MongoClient(MONGO_URI, serverSelectionTimeoutMS=3000)

dbb = con[MONGO_DB_NAME]
