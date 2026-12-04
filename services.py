"""Business logic for Quirkstore: accounts, catalogue, cart, wishlist and orders.

Collection names and field names are the same as the original project
(``Product_name``, ``Price``, ``categories``, ``Quantity`` ...), so existing
MongoDB data keeps working. Nothing here deletes or rewrites product records.
"""
import hmac
import re
import secrets
from collections import OrderedDict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from bson import ObjectId
from bson.errors import InvalidId
from django.contrib.auth.hashers import check_password, make_password
from django.urls import reverse

from .models import cart_db, orders, products, seller, user, wishlist

GST_RATE = Decimal("0.18")  # original cart logic: 18% GST on the subtotal
MAX_LINE_QTY = 10
PAGE_SIZE = 12

# slug -> label, stored values in products.categories, image already in static/
CATEGORIES = [
    {"slug": "mobile", "label": "Mobile", "values": ["Mobile"], "image": "cat/mobile.avif"},
    {"slug": "laptop", "label": "Laptop", "values": ["Laptops", "laptop", "Laptop"], "image": "cat/laptop.webp"},
    {"slug": "fashion", "label": "Fashion", "values": ["Fashion"], "image": "cat/fashion.avif"},
    {"slug": "home-appliance", "label": "Home Appliance", "values": ["Home Appliance"], "image": "cat/homeapplicance.avif"},
    {"slug": "grocery", "label": "Grocery", "values": ["Grocery"], "image": "cat/rocery.jpg"},
    {"slug": "electronics", "label": "Electronics", "values": ["Electronics"], "image": "img/gft.jpg"},
    {"slug": "furniture", "label": "Furniture", "values": ["Furniture"], "image": "cat/furniture.jpg"},
    {"slug": "beauty", "label": "Beauty Care", "values": ["Beauty&personalcare"], "image": "cat/beauty.jpg"},
    {"slug": "sports", "label": "Sports", "values": ["Sports"], "image": "cat/sports.jpg"},
    {"slug": "baby-toys", "label": "Baby & Toys", "values": ["Baby & Toys"], "image": "cat/baby.jpg"},
]
CATEGORY_BY_SLUG = {c["slug"]: c for c in CATEGORIES}
# Values the seller form stores (same strings as the original <select>)
SELLER_CATEGORY_CHOICES = [
    ("Mobile", "Mobile"), ("Laptops", "Laptops"), ("Home Appliance", "Home Appliance"),
    ("Electronics", "Electronics"), ("Fashion", "Fashion"), ("Grocery", "Grocery"),
    ("Furniture", "Furniture"), ("Beauty&personalcare", "Beauty & personal care"),
    ("Baby & Toys", "Baby & Toys"), ("Sports", "Sports"),
]

SORTS = {
    "new": "Newest",
    "price_asc": "Price: low to high",
    "price_desc": "Price: high to low",
    "az": "Name: A to Z",
    "za": "Name: Z to A",
}

_HASH_PREFIXES = ("pbkdf2_", "argon2", "bcrypt", "scrypt")


# ---------------------------------------------------------------- helpers
def money(value):
    """Decimal -> int when whole, else float (BSON friendly)."""
    value = Decimal(value)
    return int(value) if value == value.to_integral_value() else float(value)


def to_decimal(value, default=Decimal("0")):
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError, AttributeError):
        return default


def parse_stock(value):
    """Return an int when ``Quantity`` is purely numeric, otherwise None (unknown)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return max(value, 0)
    if isinstance(value, str) and re.fullmatch(r"\s*\d+\s*", value):
        return int(value)
    return None


def norm(doc):
    """Normalise a raw product document into a template friendly dict."""
    pid = doc.get("ProductId")
    stock = parse_stock(doc.get("Quantity"))
    created = None
    try:
        created = doc["_id"].generation_time
    except Exception:  # noqa: BLE001
        pass
    return {
        "id": pid,
        "name": doc.get("Product_name") or "Untitled product",
        "price": to_decimal(doc.get("Price")),
        "category": doc.get("categories") or "",
        "description": doc.get("Description") or "",
        "color": (doc.get("color") or "").strip(),
        "weight": doc.get("weight") or "",
        "size": doc.get("size") or "",
        "brand": doc.get("brand") or "",
        "stock": stock,
        "quantity_text": doc.get("Quantity"),
        "in_stock": stock is None or stock > 0,
        "low_stock": stock is not None and 0 < stock <= 5,
        "max_qty": MAX_LINE_QTY if stock is None else max(min(MAX_LINE_QTY, stock), 0),
        "image_url": reverse("product_image", args=[pid]),  # view falls back to a placeholder
        "category_label": (category_for_value(doc.get("categories")) or {}).get("label") or doc.get("categories") or "",
        "seller": doc.get("email"),
        "created": created,
    }


def get_product_doc(pid):
    return products.find_one({"ProductId": pid}) if pid else None


def get_product(pid):
    doc = get_product_doc(pid)
    return norm(doc) if doc else None


def all_products(query=None):
    return [norm(d) for d in products.find(query or {}) if d.get("ProductId")]


def category_for_value(value):
    for c in CATEGORIES:
        if value in c["values"]:
            return c
    return None


def clamp_qty(raw, product):
    try:
        qty = int(raw)
    except (TypeError, ValueError):
        qty = 1
    return max(1, min(qty, product["max_qty"] or 1))


# ---------------------------------------------------------------- accounts
def normalise_email(value):
    return (value or "").strip().lower()


def _find_by_email(collection, field, email):
    doc = collection.find_one({field: email})
    if doc:
        return doc
    return collection.find_one({field: {"$regex": f"^{re.escape(email)}$", "$options": "i"}})


def get_user(email):
    return _find_by_email(user, "email", email) if email else None


def get_seller(email):
    return _find_by_email(seller, "seller_email", email) if email else None


def verify_password(collection, doc, field, raw):
    """Check a password. Legacy plaintext values are accepted once and upgraded to a hash."""
    stored = doc.get(field) or ""
    if stored.startswith(_HASH_PREFIXES):
        return check_password(raw, stored)
    if stored and hmac.compare_digest(stored.encode(), raw.encode()):
        collection.update_one({"_id": doc["_id"]}, {"$set": {field: make_password(raw)}})
        return True
    return False


def validate_new_password(password, confirm=None):
    if len(password) < 8:
        return "Use at least 8 characters for the password."
    if confirm is not None and password != confirm:
        return "The two passwords do not match."
    return None


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def valid_email(value):
    return bool(EMAIL_RE.match(value or ""))


def valid_phone(value):
    digits = re.sub(r"[\s\-+()]", "", value or "")
    return digits.isdigit() and 10 <= len(digits) <= 13


def valid_pincode(value):
    return bool(re.fullmatch(r"\d{6}", (value or "").strip()))


# ---------------------------------------------------------------- cart
def cart_count(email):
    if not email:
        return 0
    total = 0
    for d in cart_db.find({"email": email}):
        total += max(int(d.get("qty") or 1), 1)
    return total


def cart_add(email, product, qty):
    """Add ``qty`` of a product, merging with an existing line. Returns (final_qty, was_capped)."""
    existing = list(cart_db.find({"email": email, "ProductId": product["id"]}))
    current = sum(max(int(d.get("qty") or 1), 1) for d in existing)
    wanted = current + qty
    new_qty = min(wanted, product["max_qty"] or 1)
    cart_set(email, product, new_qty)
    return new_qty, wanted > new_qty


def cart_set(email, product, qty):
    """Replace every cart row for this product with a single row of ``qty``."""
    cart_db.delete_many({"email": email, "ProductId": product["id"]})
    if qty > 0:
        raw = get_product_doc(product["id"]) or {}
        cart_db.insert_one({
            "email": email,
            "ProductId": product["id"],
            "Product_name": raw.get("Product_name"),
            "Price": raw.get("Price"),
            "image": raw.get("image"),
            "qty": qty,
        })


def cart_remove(email, pid):
    cart_db.delete_many({"email": email, "ProductId": pid})


def cart_lines(email):
    """Return (lines, dropped_names). Prices are always read from the products collection."""
    merged = OrderedDict()
    for d in cart_db.find({"email": email}):
        pid = d.get("ProductId")
        if pid:
            merged[pid] = merged.get(pid, 0) + max(int(d.get("qty") or 1), 1)
    lines, dropped = [], []
    for pid, qty in merged.items():
        p = get_product(pid)
        if not p:
            cart_remove(email, pid)  # product was deleted by its seller
            dropped.append(pid)
            continue
        adjusted = False
        if p["in_stock"]:
            clamped = clamp_qty(qty, p)
            if clamped < qty:  # stock dropped (or limit applies): save the lower quantity
                cart_set(email, p, clamped)
                adjusted = True
            qty = clamped
        lines.append({"product": p, "qty": qty, "line_total": p["price"] * qty,
                      "unavailable": not p["in_stock"], "adjusted": adjusted})
    return lines, dropped


def totals(lines):
    subtotal = sum((l["line_total"] for l in lines if not l.get("unavailable")), Decimal("0"))
    gst = (subtotal * GST_RATE).quantize(Decimal("0.01"))
    return {"subtotal": subtotal, "gst": gst, "total": subtotal + gst,
            "items": sum(l["qty"] for l in lines if not l.get("unavailable"))}


# ---------------------------------------------------------------- wishlist
def wishlist_ids(email):
    if not email:
        return set()
    return {d.get("ProductId") for d in wishlist.find({"email": email})}


def wishlist_toggle(email, pid):
    if wishlist.find_one({"email": email, "ProductId": pid}):
        wishlist.delete_many({"email": email, "ProductId": pid})
        return False
    raw = get_product_doc(pid)
    wishlist.insert_one({
        "email": email, "ProductId": pid, "flag": "true",
        "Product_name": raw.get("Product_name") if raw else None,
        "Price": raw.get("Price") if raw else None,
        "image": raw.get("image") if raw else None,
    })
    return True


# ---------------------------------------------------------------- catalogue
def search_catalogue(text="", category="", color="", min_price=None, max_price=None, sort="new"):
    query = {}
    cat = CATEGORY_BY_SLUG.get(category)
    if cat:
        query["categories"] = {"$in": cat["values"]}
    if text:
        rx = {"$regex": re.escape(text), "$options": "i"}
        query["$or"] = [{"Product_name": rx}, {"Description": rx}, {"categories": rx}]
    if color:
        query["color"] = color.lower()
    items = all_products(query)
    # Price lives as int or string in the database, so filter/sort in Python.
    if min_price is not None:
        items = [i for i in items if i["price"] >= min_price]
    if max_price is not None:
        items = [i for i in items if i["price"] <= max_price]
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    if sort == "price_asc":
        items.sort(key=lambda i: i["price"])
    elif sort == "price_desc":
        items.sort(key=lambda i: i["price"], reverse=True)
    elif sort == "az":
        items.sort(key=lambda i: i["name"].lower())
    elif sort == "za":
        items.sort(key=lambda i: i["name"].lower(), reverse=True)
    else:
        items.sort(key=lambda i: i["created"] or epoch, reverse=True)
    return items


def colour_options():
    seen = {}
    for d in products.find({}, {"color": 1}):
        c = (d.get("color") or "").strip().lower()
        if c:
            seen[c] = c.title()
    return sorted(seen.items(), key=lambda kv: kv[1])


def related_products(product, limit=4):
    pool = [p for p in all_products({"categories": product["category"]}) if p["id"] != product["id"]]
    return pool[:limit]


# ---------------------------------------------------------------- orders
def new_order_id():
    return "QS-" + datetime.now().strftime("%y%m%d") + "-" + secrets.token_hex(3).upper()


class OrderError(Exception):
    pass


def place_order(email, lines, shipping):
    """Create one order document per line (same collection/shape as the original) and return the id.

    Totals are recomputed here from database prices; nothing from the browser is trusted.
    """
    lines = [l for l in lines if not l.get("unavailable")]
    if not lines:
        raise OrderError("Your order has no available items.")
    for l in lines:
        stock = l["product"]["stock"]
        if stock is not None and l["qty"] > stock:
            raise OrderError(f"Only {stock} of “{l['product']['name']}” left in stock.")
    t = totals(lines)
    order_id = new_order_id()
    now = datetime.now(timezone.utc)
    docs = []
    for l in lines:
        p = l["product"]
        raw = get_product_doc(p["id"]) or {}
        docs.append({
            "order_id": order_id,
            "email": email,
            "ProductId": p["id"],
            "Product_name": p["name"],
            "Description": p["description"],
            "image": raw.get("image"),
            "Price": money(p["price"]),
            "qty": l["qty"],
            "line_total": money(l["line_total"]),
            "order_subtotal": money(t["subtotal"]),
            "order_gst": money(t["gst"]),
            "order_total": money(t["total"]),
            "seller_email": raw.get("email"),
            "status": "Placed",
            "shipping": shipping,
            "created_at": now,
        })
    orders.insert_many(docs)
    for l in lines:  # decrement purely numeric stock only; free-text quantities stay untouched
        raw = get_product_doc(l["product"]["id"]) or {}
        stock = parse_stock(raw.get("Quantity"))
        if stock is not None:
            left = max(stock - l["qty"], 0)
            products.update_one({"ProductId": l["product"]["id"]},
                                {"$set": {"Quantity": left if isinstance(raw.get("Quantity"), int) else str(left)}})
    return order_id


def group_orders(docs):
    """Group order rows by order_id (legacy rows without one stay separate)."""
    groups = OrderedDict()
    for d in docs:
        key = d.get("order_id") or f"legacy-{d['_id']}"
        g = groups.setdefault(key, {"order_id": d.get("order_id"), "legacy": not d.get("order_id"),
                                    "created_at": d.get("created_at"), "status": d.get("status", "Placed"),
                                    "shipping": d.get("shipping"), "lines": [], "total": None})
        price = to_decimal(d.get("Price"))
        qty = int(d.get("qty") or 1)
        pid = d.get("ProductId")
        g["lines"].append({
            "name": d.get("Product_name"), "price": price, "qty": qty, "line_total": price * qty,
            "pid": pid,
            "image_url": reverse("product_image", args=[pid]) if pid else None,
        })
        if d.get("order_total") is not None:
            g["total"] = to_decimal(d["order_total"])
    for g in groups.values():
        if g["total"] is None:
            sub = sum((l["line_total"] for l in g["lines"]), Decimal("0"))
            g["total"] = sub + (sub * GST_RATE).quantize(Decimal("0.01"))
    return list(groups.values())


def objectid_or_none(value):
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None
