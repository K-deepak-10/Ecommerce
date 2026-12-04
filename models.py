"""MongoDB collections used by Quirkstore (names unchanged from the original project)."""
from db import dbb

user = dbb["user"]
seller = dbb["seller"]
products = dbb["products"]
cart_db = dbb["cart"]
orders = dbb["orders"]
wishlist = dbb["wishlist"]
