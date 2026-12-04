"""Views for Quirkstore (Django + MongoDB). Business rules live in ``services.py``."""
import logging
import mimetypes
import re
from decimal import Decimal, InvalidOperation
from functools import wraps
from urllib.parse import quote

import gridfs
from django.contrib import messages
from django.contrib.auth.hashers import make_password
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from db import dbb

from . import services
from .context import current_user
from .models import cart_db, orders, products, seller, user, wishlist

logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 5 * 1024 * 1024


# ------------------------------------------------------------------ helpers
def _safe_next(request, fallback):
    target = request.POST.get("next") or request.GET.get("next") or ""
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return target
    return fallback


def _back(request, fallback):
    ref = request.META.get("HTTP_REFERER", "")
    if request.POST.get("next"):
        return _safe_next(request, fallback)
    if ref and url_has_allowed_host_and_scheme(ref, allowed_hosts={request.get_host()}):
        return ref
    return fallback


def user_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        cu = current_user(request)
        if not cu:
            request.session.pop("email", None)
            messages.info(request, "Please log in to continue.")
            target = request.get_full_path() if request.method == "GET" else _back(request, reverse("home"))
            return redirect(f"{reverse('userLogin')}?next={quote(target)}")
        request.shopper = cu
        return view(request, *args, **kwargs)
    return wrapper


def seller_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        email = request.session.get("seller_email")
        s = services.get_seller(email) if email else None
        if not s:
            request.session.pop("seller_email", None)
            messages.info(request, "Please log in to your seller account.")
            return redirect("sellerLogin")
        request.seller_doc = s
        return view(request, *args, **kwargs)
    return wrapper


def _sniff_image(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return "image/avif"
    return None


def _validate_image(upload, required=True):
    if not upload:
        return "Choose a product image." if required else None
    if upload.size > MAX_IMAGE_BYTES:
        return "The image is larger than 5 MB."
    head = upload.read(16)
    upload.seek(0)
    if not _sniff_image(head):
        return "Upload a PNG, JPG, WEBP, GIF or AVIF image."
    return None


def _store_image(upload):
    fs = gridfs.GridFS(dbb)
    head = upload.read(16)
    upload.seek(0)
    return fs.put(upload, filename=upload.name, content_type=_sniff_image(head))


# ------------------------------------------------------------------ images
PLACEHOLDER_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 400">'
    '<rect width="400" height="400" fill="#eaf2ff"/>'
    '<g fill="none" stroke="#2f89fc" stroke-width="10" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M110 150h30l28 98h110l24-72H150"/><circle cx="186" cy="282" r="12"/>'
    '<circle cx="262" cy="282" r="12"/></g></svg>'
)


def product_image(request, productId):
    """Serve a product photo from GridFS (replaces base64 images embedded in every page)."""
    doc = services.get_product_doc(productId)
    if doc and doc.get("image"):
        try:
            f = gridfs.GridFS(dbb).get(doc["image"])
            data = f.read()
            ctype = (_sniff_image(data)
                     or getattr(f, "content_type", None)
                     or mimetypes.guess_type(getattr(f, "filename", "") or "")[0]
                     or "application/octet-stream")
            resp = HttpResponse(data, content_type=ctype)
            resp["Cache-Control"] = "public, max-age=3600"
            return resp
        except Exception as exc:  # noqa: BLE001 - missing/corrupt GridFS file
            logger.warning("Image for %s unavailable: %s", productId, exc)
    resp = HttpResponse(PLACEHOLDER_SVG, content_type="image/svg+xml")
    resp["Cache-Control"] = "no-cache"
    return resp


# ------------------------------------------------------------------ storefront
def home(request):
    latest = services.search_catalogue(sort="new")[:8]
    counts = {c["slug"]: products.count_documents({"categories": {"$in": c["values"]}})
              for c in services.CATEGORIES}
    return render(request, "home.html", {
        "latest": latest,
        "category_tiles": [dict(c, count=counts[c["slug"]]) for c in services.CATEGORIES],
        "product_total": products.count_documents({}),
    })


def homePage(request):
    return redirect("home")


def _decimal_param(raw):
    try:
        value = Decimal((raw or "").strip())
        return value if value >= 0 else None
    except (InvalidOperation, ValueError):
        return None


def shop(request):
    q = request.GET.get("q", "").strip()[:80]
    category = request.GET.get("category", "")
    if category not in services.CATEGORY_BY_SLUG:
        category = ""
    color = request.GET.get("color", "").strip().lower()
    sort = request.GET.get("sort", "new")
    if sort not in services.SORTS:
        sort = "new"
    min_price = _decimal_param(request.GET.get("min"))
    max_price = _decimal_param(request.GET.get("max"))

    items = services.search_catalogue(q, category, color, min_price, max_price, sort)
    paginator = Paginator(items, services.PAGE_SIZE)
    try:
        page = paginator.page(request.GET.get("page") or 1)
    except (EmptyPage, PageNotAnInteger, ValueError):
        page = paginator.page(1)

    active = [k for k in (q, category, color, request.GET.get("min"), request.GET.get("max")) if k]
    suggestions = [] if items else services.search_catalogue(sort="new")[:4]
    return render(request, "shop.html", {
        "page": page, "total": len(items), "q": q, "category": category,
        "category_obj": services.CATEGORY_BY_SLUG.get(category),
        "color": color, "colors": services.colour_options(), "sort": sort, "sorts": services.SORTS,
        "min": request.GET.get("min", ""), "max": request.GET.get("max", ""),
        "has_filters": bool(active), "suggestions": suggestions,
    })


def search_legacy(request):
    q = (request.POST.get("search") or request.GET.get("search") or request.GET.get("q") or "").strip()
    return redirect(f"{reverse('shop')}?q={quote(q)}" if q else reverse("shop"))


def _legacy_category(slug):
    def view(request):
        return redirect(f"{reverse('shop')}?category={slug}")
    return view


def _legacy_sort(sort):
    def view(request):
        return redirect(f"{reverse('shop')}?sort={sort}")
    return view


def _legacy_color(value):
    def view(request):
        return redirect(f"{reverse('shop')}?color={value}")
    return view


def product_detail(request, productId):
    p = services.get_product(productId)
    if not p:
        raise Http404("Product not found")
    return render(request, "product.html", {
        "p": p, "related": services.related_products(p),
    })


# ------------------------------------------------------------------ accounts
def userLogin(request):
    if current_user(request):
        return redirect("home")
    nxt = request.GET.get("next", "")
    if request.method == "POST":
        email = services.normalise_email(request.POST.get("user_email"))
        password = request.POST.get("user_pass", "")
        doc = services.get_user(email) if email else None
        if doc and services.verify_password(user, doc, "pass", password):
            request.session.cycle_key()
            request.session["email"] = doc["email"]
            user.update_one({"_id": doc["_id"]}, {"$set": {"user_flag": "true"}})
            return redirect(_safe_next(request, reverse("home")))
        return render(request, "userLogin.html", {
            "error": "That email and password do not match. Check them or create an account.",
            "email": email, "next": nxt or request.POST.get("next", ""),
        }, status=200)
    return render(request, "userLogin.html", {"next": nxt})


def userReg(request):
    if current_user(request):
        return redirect("home")
    ctx = {}
    if request.method == "POST":
        name = request.POST.get("user_name", "").strip()
        email = services.normalise_email(request.POST.get("user_email"))
        address = request.POST.get("user_address", "").strip()
        password = request.POST.get("user_password", "")
        confirm = request.POST.get("user_cpassword", "")
        errors = {}
        if len(name) < 2:
            errors["user_name"] = "Enter your name."
        if not services.valid_email(email):
            errors["user_email"] = "Enter a valid email address."
        elif services.get_user(email):
            errors["user_email"] = "An account with this email already exists. Log in instead."
        if len(address) < 5:
            errors["user_address"] = "Enter your delivery address."
        pw_error = services.validate_new_password(password, confirm)
        if pw_error:
            errors["user_password"] = pw_error
        ctx = {"errors": errors, "form": {"user_name": name, "user_email": email, "user_address": address}}
        if not errors:
            user.insert_one({"username": name, "email": email, "address": address,
                             "pass": make_password(password), "user_flag": "false"})
            messages.success(request, "Account created. Log in to start shopping.")
            return redirect("userLogin")
    return render(request, "register.html", ctx)


def log(request):
    email = request.session.get("email")
    if email:
        user.update_one({"email": email}, {"$set": {"user_flag": "false"}})
    request.session.flush()
    return redirect("home")


@user_required
def user_profile(request):
    doc = request.shopper
    errors = {}
    if request.method == "POST":
        update = {
            "username": request.POST.get("username", "").strip(),
            "address": request.POST.get("address", "").strip(),
            "contact": request.POST.get("contact", "").strip(),
            "gender": request.POST.get("gender", ""),
            "dob": request.POST.get("dob", ""),
        }
        if len(update["username"]) < 2:
            errors["username"] = "Enter your name."
        if update["contact"] and not services.valid_phone(update["contact"]):
            errors["contact"] = "Enter a valid phone number (10 digits)."
        if update["gender"] not in ("", "male", "female", "other"):
            update["gender"] = ""
        if not errors:
            user.update_one({"_id": doc["_id"]}, {"$set": update})
            messages.success(request, "Profile saved.")
            return redirect("user_Profile")
        doc = dict(doc, **update)
    return render(request, "userprofile.html", {"ob": doc, "errors": errors})


# ------------------------------------------------------------------ wishlist
@require_POST
@user_required
def add_whish(request, productId):
    if not services.get_product_doc(productId):
        raise Http404
    email = request.shopper["email"]
    if productId not in services.wishlist_ids(email):
        services.wishlist_toggle(email, productId)
        messages.success(request, "Saved to your wishlist.")
    return redirect(_back(request, reverse("whishlist")))


@require_POST
@user_required
def remove_whish(request, productId):
    wishlist.delete_many({"email": request.shopper["email"], "ProductId": productId})
    messages.info(request, "Removed from your wishlist.")
    return redirect(_back(request, reverse("whishlist")))


@user_required
def wish(request):
    ids = [d.get("ProductId") for d in wishlist.find({"email": request.shopper["email"]})]
    items = [p for p in (services.get_product(i) for i in ids) if p]
    return render(request, "wishlist.html", {"items": items})


# ------------------------------------------------------------------ cart
@require_POST
@user_required
def cart(request, productId):
    p = services.get_product(productId)
    if not p:
        raise Http404
    if not p["in_stock"]:
        messages.error(request, f"“{p['name']}” is out of stock.")
        return redirect(_back(request, reverse("product", args=[productId])))
    qty = services.clamp_qty(request.POST.get("qty", 1), p)
    final, capped = services.cart_add(request.shopper["email"], p, qty)
    if capped:
        messages.warning(request, f"You can order at most {p['max_qty']} of “{p['name']}” at a time; your cart now has {final}.")
    else:
        messages.success(request, f"Added “{p['name']}” to your cart.")
    return redirect(_back(request, reverse("product", args=[productId])))


@user_required
def cartPage(request):
    lines, dropped = services.cart_lines(request.shopper["email"])
    if dropped:
        messages.warning(request, "Some items were removed because they are no longer sold.")
    for l in lines:
        if l.get("adjusted"):
            messages.warning(request, f"Only {l['qty']} of “{l['product']['name']}” are in stock, so we updated your quantity.")
    return render(request, "cart.html", {"lines": lines, "t": services.totals(lines),
                                         "has_unavailable": any(l["unavailable"] for l in lines)})


@require_POST
@user_required
def cart_update(request, productId):
    p = services.get_product(productId)
    email = request.shopper["email"]
    if not p:
        services.cart_remove(email, productId)
        return redirect("cartPage")
    try:
        qty = int(request.POST.get("qty", ""))
    except ValueError:
        messages.error(request, "Enter a whole number for the quantity.")
        return redirect("cartPage")
    if qty <= 0:
        services.cart_remove(email, productId)
        messages.info(request, f"Removed “{p['name']}” from your cart.")
    else:
        if p["max_qty"] and qty > p["max_qty"]:
            messages.warning(request, f"Only {p['max_qty']} can be ordered at once for “{p['name']}”.")
            qty = p["max_qty"]
        services.cart_set(email, p, qty)
    return redirect("cartPage")


@require_POST
@user_required
def remove_cart(request, productId):
    services.cart_remove(request.shopper["email"], productId)
    messages.info(request, "Item removed from your cart.")
    return redirect("cartPage")


# ------------------------------------------------------------------ checkout / orders
def _shipping_defaults(doc):
    return {"full_name": doc.get("username", ""), "phone": doc.get("contact", ""),
            "address": doc.get("address", ""), "city": "", "pincode": ""}


def _read_shipping(post):
    data = {k: post.get(k, "").strip() for k in ("full_name", "phone", "address", "city", "pincode")}
    errors = {}
    if len(data["full_name"]) < 2:
        errors["full_name"] = "Enter the name of the person receiving the order."
    if not services.valid_phone(data["phone"]):
        errors["phone"] = "Enter a valid phone number (10 digits)."
    if len(data["address"]) < 8:
        errors["address"] = "Enter the full delivery address."
    if len(data["city"]) < 2:
        errors["city"] = "Enter the city."
    if not services.valid_pincode(data["pincode"]):
        errors["pincode"] = "Enter a 6-digit PIN code."
    return data, errors


def _render_checkout(request, lines, post_url, shipping, errors, buy_now=None):
    return render(request, "checkout.html", {
        "lines": lines, "t": services.totals(lines), "post_url": post_url,
        "ship": shipping, "errors": errors, "buy_now": buy_now,
    })


@user_required
def checkout(request):
    email = request.shopper["email"]
    lines, _ = services.cart_lines(email)
    if not lines:
        messages.info(request, "Your cart is empty. Add something first.")
        return redirect("cartPage")
    if any(l["unavailable"] for l in lines):
        messages.warning(request, "Remove out-of-stock items from your cart to continue.")
        return redirect("cartPage")
    if any(l.get("adjusted") for l in lines):
        return redirect("cartPage")  # stock changed: let the shopper review the updated quantities
    post_url = reverse("checkout")
    if request.method == "POST":
        ship, errors = _read_shipping(request.POST)
        if errors:
            return _render_checkout(request, lines, post_url, ship, errors)
        try:
            order_id = services.place_order(email, lines, ship)
        except services.OrderError as exc:
            messages.error(request, str(exc))
            return redirect("cartPage")
        cart_db.delete_many({"email": email})
        return redirect("order_success", order_id=order_id)
    return _render_checkout(request, lines, post_url, _shipping_defaults(request.shopper), {})


@user_required
def buy(request, productId):
    """Buy-now checkout for a single product (cart is left untouched)."""
    email = request.shopper["email"]
    p = services.get_product(productId)
    if not p:
        raise Http404
    if request.method == "POST" and request.POST.get("intent") != "place":
        qty = services.clamp_qty(request.POST.get("qty", 1), p)
        return redirect(f"{reverse('buy', args=[productId])}?qty={qty}")
    qty = services.clamp_qty(request.POST.get("qty") or request.GET.get("qty", 1), p)
    if not p["in_stock"]:
        messages.error(request, f"“{p['name']}” is out of stock.")
        return redirect("product", productId=productId)
    lines = [{"product": p, "qty": qty, "line_total": p["price"] * qty, "unavailable": False}]
    post_url = reverse("buy", args=[productId])
    if request.method == "POST":
        ship, errors = _read_shipping(request.POST)
        if errors:
            return _render_checkout(request, lines, post_url, ship, errors, buy_now=qty)
        try:
            order_id = services.place_order(email, lines, ship)
        except services.OrderError as exc:
            messages.error(request, str(exc))
            return redirect("product", productId=productId)
        return redirect("order_success", order_id=order_id)
    return _render_checkout(request, lines, post_url, _shipping_defaults(request.shopper), {}, buy_now=qty)


def placeorder(request, buyProduct):
    return redirect("buy", productId=buyProduct)


@user_required
def order_success(request, order_id):
    docs = list(orders.find({"email": request.shopper["email"], "order_id": order_id}))
    if not docs:
        raise Http404
    return render(request, "success.html", {"order": services.group_orders(docs)[0]})


@user_required
def myorders(request):
    docs = list(orders.find({"email": request.shopper["email"]}).sort("_id", -1))
    return render(request, "orders.html", {"groups": services.group_orders(docs)})


# ------------------------------------------------------------------ seller
def sellerLogin(request):
    if request.session.get("seller_email") and services.get_seller(request.session["seller_email"]):
        return redirect("dashboard")
    if request.method == "POST":
        email = services.normalise_email(request.POST.get("seller_email"))
        password = request.POST.get("seller_password", "")
        doc = services.get_seller(email) if email else None
        if doc and services.verify_password(seller, doc, "seller_password", password):
            request.session.cycle_key()
            request.session["seller_email"] = doc["seller_email"]
            return redirect("dashboard")
        return render(request, "sellerLogin.html", {
            "error": "That email and password do not match a seller account.", "email": email})
    return render(request, "sellerLogin.html")


def sellerRegister(request):
    ctx = {}
    if request.method == "POST":
        data = {k: request.POST.get(k, "").strip() for k in
                ("seller_name", "seller_email", "seller_address", "shop_name")}
        data["seller_email"] = services.normalise_email(data["seller_email"])
        password = request.POST.get("seller_password", "")
        confirm = request.POST.get("seller_cpassword", password)
        errors = {}
        if len(data["seller_name"]) < 2:
            errors["seller_name"] = "Enter your name."
        if len(data["shop_name"]) < 2:
            errors["shop_name"] = "Enter your shop name."
        if not services.valid_email(data["seller_email"]):
            errors["seller_email"] = "Enter a valid email address."
        elif services.get_seller(data["seller_email"]):
            errors["seller_email"] = "A seller account with this email already exists."
        if len(data["seller_address"]) < 5:
            errors["seller_address"] = "Enter your business address."
        pw_error = services.validate_new_password(password, confirm)
        if pw_error:
            errors["seller_password"] = pw_error
        ctx = {"errors": errors, "form": data}
        if not errors:
            seller.insert_one({"sellerName": data["seller_name"], "seller_email": data["seller_email"],
                               "seller_address": data["seller_address"], "shop_name": data["shop_name"],
                               "seller_password": make_password(password)})
            messages.success(request, "Seller account created. Log in to add products.")
            return redirect("sellerLogin")
    return render(request, "sellerRegister.html", ctx)


def seller_logout(request):
    request.session.pop("seller_email", None)
    return redirect("home")


def _seller_orders(email):
    pids = [d["ProductId"] for d in products.find({"email": email}, {"ProductId": 1}) if d.get("ProductId")]
    return list(orders.find({"ProductId": {"$in": pids}}).sort("_id", -1)) if pids else []


def _sales_summary(rows):
    by_product, revenue, units = {}, Decimal("0"), 0
    for d in rows:
        price = services.to_decimal(d.get("Price"))
        qty = int(d.get("qty") or 1)
        revenue += price * qty
        units += qty
        row = by_product.setdefault(d.get("ProductId"), {
            "pid": d.get("ProductId"), "name": d.get("Product_name"), "units": 0, "revenue": Decimal("0"),
            "orders": set()})
        row["units"] += qty
        row["revenue"] += price * qty
        row["orders"].add(d.get("order_id") or str(d["_id"]))
    table = sorted(by_product.values(), key=lambda r: r["revenue"], reverse=True)
    for r in table:
        r["orders"] = len(r["orders"])
    return {"revenue": revenue, "units": units, "table": table}


@seller_required
def dashboard(request):
    email = request.seller_doc["seller_email"]
    rows = _seller_orders(email)
    s = _sales_summary(rows)
    return render(request, "dashboard.html", {
        "seller": request.seller_doc, "section": "overview",
        "product_count": products.count_documents({"email": email}),
        "sales": s, "order_count": len({r.get("order_id") or str(r["_id"]) for r in rows}),
        "recent": rows[:5],
    })


@seller_required
def sellerProfile(request):
    doc = request.seller_doc
    errors = {}
    if request.method == "POST":
        update = {
            "shop_name": request.POST.get("shop-name", "").strip(),
            "seller_address": request.POST.get("address", "").strip(),
            "seller_contact": request.POST.get("contact", "").strip(),
            "product_categories": request.POST.get("product-categories", ""),
            "gst_number": request.POST.get("gst-number", "").strip().upper(),
        }
        if len(update["shop_name"]) < 2:
            errors["shop_name"] = "Enter your shop name."
        if update["seller_contact"] and not services.valid_phone(update["seller_contact"]):
            errors["contact"] = "Enter a valid phone number."
        if update["gst_number"] and not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]", update["gst_number"]):
            errors["gst_number"] = "A GSTIN has 15 characters, for example 22AAAAA0000A1Z5."
        if not errors:
            seller.update_one({"_id": doc["_id"]}, {"$set": update})
            messages.success(request, "Shop profile saved.")
            return redirect("seller_profile")
        doc = dict(doc, **update)
    return render(request, "profile.html", {"seller": request.seller_doc, "ob": doc, "errors": errors,
                                            "categories": services.SELLER_CATEGORY_CHOICES,
                                            "section": "profile"})


def _generate_product_id(category, name):
    clean = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())[:3] or "xxx"  # noqa: E731
    return services_unique_id(clean(category), clean(name))


def services_unique_id(cat3, name3):
    counter = 1
    while True:
        pid = f"{cat3}-{name3}-{counter:04d}"
        if not products.find_one({"ProductId": pid}):
            return pid
        counter += 1


def _read_product_form(post, files, require_image):
    d = {
        "category": post.get("product-categories", ""),
        "name": post.get("Product-name", "").strip(),
        "quantity": post.get("Quantity", "").strip(),
        "price": post.get("Price", "").strip(),
        "description": post.get("Description", "").strip(),
        "color": post.get("Color", "").strip().lower(),
        "size": post.get("Size", "").strip(),
        "weight": post.get("Weight", "").strip(),
    }
    errors = {}
    if d["category"] not in dict(services.SELLER_CATEGORY_CHOICES):
        errors["category"] = "Choose a category."
    if len(d["name"]) < 2:
        errors["name"] = "Enter the product name."
    if not re.fullmatch(r"\d+", d["price"]) or int(d["price"]) <= 0:
        errors["price"] = "Enter the price as a whole number greater than 0."
    if not re.fullmatch(r"\d+", d["quantity"]):
        errors["quantity"] = "Enter the stock quantity as a whole number."
    if len(d["description"]) < 5:
        errors["description"] = "Add a short description."
    img_err = _validate_image(files.get("image"), required=require_image)
    if img_err:
        errors["image"] = img_err
    return d, errors


@seller_required
def addProducts(request):
    ctx = {"seller": request.seller_doc, "categories": services.SELLER_CATEGORY_CHOICES, "section": "add"}
    if request.method == "POST":
        d, errors = _read_product_form(request.POST, request.FILES, require_image=True)
        ctx.update(form=d, errors=errors)
        if not errors:
            products.insert_one({
                "categories": d["category"], "Product_name": d["name"], "Quantity": d["quantity"],
                "Description": d["description"], "ProductId": _generate_product_id(d["category"], d["name"]),
                "Price": int(d["price"]), "color": d["color"], "weight": d["weight"], "size": d["size"],
                "image": _store_image(request.FILES["image"]), "email": request.seller_doc["seller_email"],
            })
            messages.success(request, f"“{d['name']}” is now listed.")
            return redirect("my_product")
    return render(request, "addProducts.html", ctx)


@seller_required
def myProducts(request):
    email = request.seller_doc["seller_email"]
    items = [services.norm(d) for d in products.find({"email": email}) if d.get("ProductId")]
    return render(request, "myProduct.html", {"seller": request.seller_doc, "items": items, "section": "products",
                                              "categories": services.SELLER_CATEGORY_CHOICES})


@require_POST
@seller_required
def updateitem(request):
    pid = request.POST.get("ProductId", "")
    raw = products.find_one({"ProductId": pid, "email": request.seller_doc["seller_email"]})
    if not raw:
        raise Http404
    d, errors = _read_product_form(request.POST, request.FILES, require_image=False)
    if errors:
        messages.error(request, "Could not update the product: " + " ".join(errors.values()))
        return redirect("my_product")
    update = {"categories": d["category"], "Product_name": d["name"], "Quantity": d["quantity"],
              "Description": d["description"], "Price": int(d["price"])}
    if d["color"]:
        update["color"] = d["color"]
    if request.FILES.get("image"):
        update["image"] = _store_image(request.FILES["image"])
    products.update_one({"_id": raw["_id"]}, {"$set": update})
    messages.success(request, "Product updated.")
    return redirect("my_product")


@require_POST
@seller_required
def deleteitem(request, ProductId):
    res = products.delete_one({"ProductId": ProductId, "email": request.seller_doc["seller_email"]})
    if res.deleted_count:
        messages.success(request, "Product removed from the store.")
    return redirect("my_product")


@seller_required
def salesReport(request):
    rows = _seller_orders(request.seller_doc["seller_email"])
    return render(request, "salesReport.html", {"seller": request.seller_doc, "section": "sales",
                                                "sales": _sales_summary(rows), "rows": rows[:25]})


# ------------------------------------------------------------------ errors
def error(request):
    return redirect("home")


def not_found(request, exception=None):
    return render(request, "error.html", {"code": 404, "title": "We could not find that page",
                                          "message": "The link may be old or the product may have been removed."},
                  status=404)


def server_error(request):
    return render(request, "error.html", {"code": 500, "title": "Something went wrong",
                                          "message": "Please try again. If it keeps happening, check the server log."},
                  status=500)
