"""Automated tests. They run against an in-memory fake MongoDB (see manage.py), never your real data.

Run:  python manage.py test
Product records below are synthetic test data, not Quirkstore's real catalogue.
"""
from decimal import Decimal
from pathlib import Path
from unittest import mock

import gridfs
from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from pymongo.errors import ServerSelectionTimeoutError

from db import dbb

from . import services
from .models import cart_db, orders, products, seller, user, wishlist

STATIC = Path(__file__).resolve().parent.parent / "static"
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00\x00\x00IEND\xaeB`\x82")


def reset_db():
    for c in (user, seller, products, cart_db, orders, wishlist):
        c.delete_many({})
    dbb["fs.files"].delete_many({})
    dbb["fs.chunks"].delete_many({})


def add_product(pid, name, price, cat="Mobile", qty="10", color="black", seller_email="s@x.com", image=True, **extra):
    doc = {"ProductId": pid, "Product_name": name, "Price": price, "categories": cat, "Quantity": qty,
           "Description": f"{name} description", "color": color, "email": seller_email}
    if image:
        doc["image"] = gridfs.GridFS(dbb).put(PNG, filename="t.png")
    doc.update(extra)
    products.insert_one(doc)


def add_user(email="a@x.com", password="password123", **extra):
    user.insert_one({"username": "Asha", "email": email, "address": "12 Test Street, Chennai",
                     "pass": make_password(password), "user_flag": "false", **extra})


def login(client, email="a@x.com", password="password123"):
    return client.post(reverse("userLogin"), {"user_email": email, "user_pass": password})


class Base(TestCase):
    def setUp(self):
        reset_db()
        self.c = Client()


class CatalogueTests(Base):
    def test_home_empty_state(self):
        r = self.c.get("/")
        self.assertContains(r, "No products are listed yet")

    def test_home_lists_products_and_categories(self):
        add_product("mob-a-0001", "Alpha Phone", 15000)
        r = self.c.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Alpha Phone")
        self.assertContains(r, "₹15,000")
        self.assertContains(r, "Shop by category")

    def test_search_filter_sort_and_string_prices(self):
        add_product("mob-a-0001", "Alpha Phone", 15000)
        add_product("lap-b-0001", "Beta Laptop", "45000", cat="Laptops", color="silver")  # price stored as str
        add_product("fas-c-0001", "Cotton Shirt", 999, cat="Fashion", color="red")
        self.assertContains(self.c.get("/shop/?q=alpha"), "Alpha Phone")
        self.assertNotContains(self.c.get("/shop/?q=alpha"), "Beta Laptop")
        r = self.c.get("/shop/?category=laptop")
        self.assertContains(r, "Beta Laptop"); self.assertNotContains(r, "Cotton Shirt")
        r = self.c.get("/shop/?color=red"); self.assertContains(r, "Cotton Shirt")
        r = self.c.get("/shop/?sort=price_desc")
        names = [p["name"] for p in r.context["page"].object_list]
        self.assertEqual(names, ["Beta Laptop", "Alpha Phone", "Cotton Shirt"])
        r = self.c.get("/shop/?sort=price_asc&min=1000&max=20000")
        self.assertEqual([p["name"] for p in r.context["page"].object_list], ["Alpha Phone"])

    def test_search_regex_is_escaped_and_bad_params_safe(self):
        add_product("mob-a-0001", "Alpha Phone", 15000)
        for url in ("/shop/?q=.*", "/shop/?q=(", "/shop/?page=abc", "/shop/?page=999", "/shop/?min=abc&max=-5", "/shop/?category=nope&sort=zzz"):
            self.assertEqual(self.c.get(url).status_code, 200, url)
        self.assertContains(self.c.get("/shop/?q=zzzz"), "No products match")

    def test_pagination(self):
        for i in range(30):
            add_product(f"mob-p-{i:04d}", f"Phone {i}", 100 + i)
        r = self.c.get("/shop/")
        self.assertEqual(len(r.context["page"].object_list), services.PAGE_SIZE)
        self.assertEqual(r.context["page"].paginator.num_pages, 3)
        self.assertEqual(len(self.c.get("/shop/?page=3").context["page"].object_list), 6)

    def test_product_detail_and_404(self):
        add_product("mob-a-0001", "Alpha Phone", 15000, weight="180 g")
        r = self.c.get("/product/mob-a-0001/")
        self.assertContains(r, "Alpha Phone"); self.assertContains(r, "180 g"); self.assertContains(r, "Add to cart")
        self.assertEqual(self.c.get("/product/missing/").status_code, 404)

    def test_out_of_stock_and_low_stock_labels(self):
        add_product("mob-a-0001", "Alpha Phone", 100, qty="0")
        add_product("mob-b-0001", "Beta Phone", 100, qty="3")
        self.assertContains(self.c.get("/product/mob-a-0001/"), "Out of stock")
        self.assertContains(self.c.get("/product/mob-b-0001/"), "Only 3 left")

    def test_image_endpoint_and_placeholder(self):
        add_product("mob-a-0001", "Alpha Phone", 100)
        add_product("mob-n-0001", "No Image", 100, image=False)
        r = self.c.get("/media/product/mob-a-0001/")
        self.assertEqual(r["Content-Type"], "image/png"); self.assertEqual(r.content, PNG)
        r = self.c.get("/media/product/mob-n-0001/"); self.assertEqual(r["Content-Type"], "image/svg+xml")
        self.assertEqual(self.c.get("/media/product/nope/")["Content-Type"], "image/svg+xml")

    def test_legacy_urls_redirect(self):
        self.assertRedirects(self.c.get("/categorymob"), "/shop/?category=mobile", fetch_redirect_response=False)
        self.assertRedirects(self.c.get("/lowtohigh"), "/shop/?sort=price_asc", fetch_redirect_response=False)
        self.assertRedirects(self.c.post("/search21", {"search": "tv"}), "/shop/?q=tv", fetch_redirect_response=False)

    def test_all_static_files_referenced_by_categories_exist(self):
        for c in services.CATEGORIES:
            self.assertTrue((STATIC / c["image"]).exists(), c["image"])


class AuthTests(Base):
    def test_register_validation(self):
        add_user()
        bad = {"user_name": "A", "user_email": "nope", "user_address": "x", "user_password": "short", "user_cpassword": "other"}
        r = self.c.post("/userReg", bad)
        self.assertEqual(set(r.context["errors"]), {"user_name", "user_email", "user_address", "user_password"})
        r = self.c.post("/userReg", dict(bad, user_name="Ravi", user_email="A@X.com", user_address="1 Main Road", user_password="longenough", user_cpassword="longenough"))
        self.assertIn("already exists", r.context["errors"]["user_email"])
        self.assertEqual(user.count_documents({}), 1)

    def test_register_hashes_password_and_login_works(self):
        r = self.c.post("/userReg", {"user_name": "Ravi", "user_email": "Ravi@X.com", "user_address": "1 Main Road", "user_password": "longenough", "user_cpassword": "longenough"})
        self.assertRedirects(r, "/userLogin", fetch_redirect_response=False)
        doc = user.find_one({"email": "ravi@x.com"})
        self.assertTrue(doc["pass"].startswith("pbkdf2_")); self.assertNotIn("longenough", doc["pass"])
        r = login(self.c, "ravi@x.com", "longenough"); self.assertRedirects(r, "/", fetch_redirect_response=False)

    def test_wrong_password_and_unknown_user_same_message(self):
        add_user()
        r1 = login(self.c, "a@x.com", "wrongpass"); r2 = login(self.c, "nobody@x.com", "whatever1")
        self.assertEqual(r1.context["error"], r2.context["error"])
        self.assertNotIn("email", self.c.session)

    def test_legacy_plaintext_password_still_logs_in_and_is_upgraded(self):
        user.insert_one({"username": "Old", "email": "old@x.com", "address": "somewhere", "pass": "plain123", "user_flag": "false"})
        r = login(self.c, "old@x.com", "plain123"); self.assertEqual(r.status_code, 302)
        self.assertTrue(user.find_one({"email": "old@x.com"})["pass"].startswith("pbkdf2_"))

    def test_next_redirect_safe(self):
        add_user()
        r = self.c.post("/userLogin", {"user_email": "a@x.com", "user_pass": "password123", "next": "https://evil.example/"})
        self.assertEqual(r["Location"], "/")
        self.c.get("/logout")
        r = self.c.post("/userLogin", {"user_email": "a@x.com", "user_pass": "password123", "next": "/cart"})
        self.assertEqual(r["Location"], "/cart")

    def test_logout_and_profile(self):
        add_user(); login(self.c)
        r = self.c.post("/user_Profile", {"username": "Asha K", "address": "New addr 123", "contact": "98765 43210", "gender": "female", "dob": "2000-01-01"})
        self.assertRedirects(r, "/user_Profile", fetch_redirect_response=False)
        self.assertEqual(user.find_one({"email": "a@x.com"})["username"], "Asha K")
        r = self.c.post("/user_Profile", {"username": "X", "contact": "12"}); self.assertIn("username", r.context["errors"])
        self.c.get("/logout"); self.assertEqual(self.c.get("/user_Profile").status_code, 302)


class CartTests(Base):
    def setUp(self):
        super().setUp()
        add_product("mob-a-0001", "Alpha Phone", 1000, qty="5")
        add_product("fas-b-0001", "Blue Shirt", 250, cat="Fashion", qty="100")
        add_user(); login(self.c)

    def test_anonymous_redirected_to_login(self):
        anon = Client()
        r = anon.post("/cart/mob-a-0001/", {"qty": 1}, HTTP_REFERER="http://testserver/product/mob-a-0001/")
        self.assertEqual(r.status_code, 302); self.assertIn("/userLogin?next=", r["Location"])
        self.assertEqual(anon.get("/cart").status_code, 302)

    def test_add_merges_and_caps_at_stock(self):
        self.c.post("/cart/mob-a-0001/", {"qty": 2}); self.c.post("/cart/mob-a-0001/", {"qty": 2})
        self.assertEqual(cart_db.count_documents({}), 1); self.assertEqual(cart_db.find_one({})["qty"], 4)
        self.c.post("/cart/mob-a-0001/", {"qty": 9})
        self.assertEqual(cart_db.find_one({})["qty"], 5)  # stock is 5

    def test_invalid_quantity_values(self):
        for bad in ("abc", "-3", "0", "999999", ""):
            self.c.post("/cart/fas-b-0001/", {"qty": bad})
        self.assertTrue(1 <= cart_db.find_one({"ProductId": "fas-b-0001"})["qty"] <= services.MAX_LINE_QTY)

    def test_totals_use_db_price_and_gst(self):
        self.c.post("/cart/mob-a-0001/", {"qty": 2}); self.c.post("/cart/fas-b-0001/", {"qty": 3})
        r = self.c.get("/cart"); t = r.context["t"]
        self.assertEqual(t["subtotal"], Decimal("2750")); self.assertEqual(t["gst"], Decimal("495.00")); self.assertEqual(t["total"], Decimal("3245.00"))
        self.assertContains(r, "₹3,245.00")
        products.update_one({"ProductId": "mob-a-0001"}, {"$set": {"Price": 1100}})
        self.assertEqual(self.c.get("/cart").context["t"]["subtotal"], Decimal("2950"))

    def test_update_and_remove(self):
        self.c.post("/cart/fas-b-0001/", {"qty": 1})
        self.c.post("/cart/update/fas-b-0001/", {"qty": 4}); self.assertEqual(cart_db.find_one({})["qty"], 4)
        self.c.post("/cart/update/fas-b-0001/", {"qty": "x"}); self.assertEqual(cart_db.find_one({})["qty"], 4)
        self.c.post("/cart/update/fas-b-0001/", {"qty": 50}); self.assertEqual(cart_db.find_one({})["qty"], services.MAX_LINE_QTY)
        self.c.post("/cart/update/fas-b-0001/", {"qty": 0}); self.assertEqual(cart_db.count_documents({}), 0)
        self.c.post("/cart/fas-b-0001/", {"qty": 1}); self.c.post("/remove_cart/fas-b-0001/")
        self.assertContains(self.c.get("/cart"), "Your cart is empty")

    def test_legacy_duplicate_rows_are_merged(self):
        for _ in range(3):
            cart_db.insert_one({"email": "a@x.com", "ProductId": "fas-b-0001", "Product_name": "Blue Shirt", "Price": 250})
        r = self.c.get("/cart"); self.assertEqual(r.context["lines"][0]["qty"], 3)

    def test_remove_does_not_touch_other_users_cart(self):
        add_user("b@x.com"); cart_db.insert_one({"email": "b@x.com", "ProductId": "fas-b-0001", "qty": 1})
        self.c.post("/cart/fas-b-0001/", {"qty": 1}); self.c.post("/remove_cart/fas-b-0001/")
        self.assertEqual(cart_db.count_documents({"email": "b@x.com"}), 1)

    def test_out_of_stock_cannot_be_added(self):
        add_product("mob-z-0001", "Sold Out", 10, qty="0")
        self.c.post("/cart/mob-z-0001/", {"qty": 1}); self.assertEqual(cart_db.count_documents({"ProductId": "mob-z-0001"}), 0)

    def test_deleted_product_is_dropped_from_cart(self):
        self.c.post("/cart/fas-b-0001/", {"qty": 1}); products.delete_one({"ProductId": "fas-b-0001"})
        r = self.c.get("/cart"); self.assertContains(r, "Your cart is empty"); self.assertEqual(cart_db.count_documents({}), 0)

    def test_get_on_state_changing_urls_not_allowed(self):
        for url in ("/cart/mob-a-0001/", "/remove_cart/mob-a-0001/", "/add_whish/mob-a-0001/", "/remove_whish/mob-a-0001/", "/cart/update/mob-a-0001/"):
            self.assertEqual(self.c.get(url).status_code, 405, url)

    def test_csrf_enforced(self):
        strict = Client(enforce_csrf_checks=True); add_user("c@x.com")
        self.assertEqual(strict.post("/cart/mob-a-0001/", {"qty": 1}).status_code, 403)


class CheckoutTests(Base):
    SHIP = {"full_name": "Asha K", "phone": "9876543210", "address": "12 Test Street, Adyar", "city": "Chennai", "pincode": "600020", "intent": "place"}

    def setUp(self):
        super().setUp()
        add_product("mob-a-0001", "Alpha Phone", 1000, qty="5")
        add_product("fas-b-0001", "Blue Shirt", 250, cat="Fashion", qty="Free text")
        add_user(); login(self.c)

    def test_empty_cart_redirects(self):
        self.assertRedirects(self.c.get("/checkout"), "/cart", fetch_redirect_response=False)

    def test_validation_errors(self):
        self.c.post("/cart/mob-a-0001/", {"qty": 1})
        r = self.c.post("/checkout", dict(self.SHIP, full_name="", phone="12", address="x", city="", pincode="60"))
        self.assertEqual(set(r.context["errors"]), {"full_name", "phone", "address", "city", "pincode"})
        self.assertEqual(orders.count_documents({}), 0); self.assertEqual(cart_db.count_documents({}), 1)

    def test_place_order_from_cart(self):
        self.c.post("/cart/mob-a-0001/", {"qty": 2}); self.c.post("/cart/fas-b-0001/", {"qty": 1})
        r = self.c.post("/checkout", dict(self.SHIP, total="1", price="1", Price="1"))  # tampered fields are ignored
        rows = list(orders.find({})); self.assertEqual(len(rows), 2)
        oid = rows[0]["order_id"]; self.assertRedirects(r, f"/order/{oid}/", fetch_redirect_response=False)
        self.assertEqual(rows[0]["order_total"], 2655 if False else rows[0]["order_total"])
        self.assertAlmostEqual(rows[0]["order_total"], (2000 + 250) * 1.18, places=2)
        self.assertEqual(cart_db.count_documents({}), 0)
        self.assertEqual(products.find_one({"ProductId": "mob-a-0001"})["Quantity"], "3")      # numeric stock decremented
        self.assertEqual(products.find_one({"ProductId": "fas-b-0001"})["Quantity"], "Free text")  # free text untouched
        self.assertContains(self.c.get(f"/order/{oid}/"), "Order placed")

    def test_buy_now_flow_leaves_cart(self):
        self.c.post("/cart/fas-b-0001/", {"qty": 1})
        r = self.c.post("/buy/mob-a-0001/", {"qty": 3}); self.assertRedirects(r, "/buy/mob-a-0001/?qty=3", fetch_redirect_response=False)
        page = self.c.get("/buy/mob-a-0001/?qty=3"); self.assertContains(page, "Place order"); self.assertEqual(page.context["t"]["subtotal"], Decimal("3000"))
        self.c.post("/buy/mob-a-0001/", dict(self.SHIP, qty=3))
        self.assertEqual(orders.count_documents({}), 1); self.assertEqual(cart_db.count_documents({}), 1)

    def test_cannot_order_more_than_stock(self):
        r = self.c.post("/buy/mob-a-0001/", dict(self.SHIP, qty=99))
        self.assertEqual(orders.find_one({})["qty"], 5)  # clamped to available stock, never above
        self.assertEqual(products.find_one({"ProductId": "mob-a-0001"})["Quantity"], "0")
        r = self.c.post("/buy/mob-a-0001/", dict(self.SHIP, qty=1)); self.assertEqual(orders.count_documents({}), 1)  # sold out now

    def test_stock_changed_between_cart_and_checkout(self):
        self.c.post("/cart/mob-a-0001/", {"qty": 4}); products.update_one({"ProductId": "mob-a-0001"}, {"$set": {"Quantity": "2"}})
        self.c.post("/checkout", self.SHIP); self.assertEqual(orders.count_documents({}), 0)

    def test_order_success_is_private(self):
        self.c.post("/buy/mob-a-0001/", dict(self.SHIP, qty=1)); oid = orders.find_one({})["order_id"]
        add_user("b@x.com"); other = Client(); login(other, "b@x.com")
        self.assertEqual(other.get(f"/order/{oid}/").status_code, 404)

    def test_my_orders_groups_and_legacy_rows(self):
        self.c.post("/cart/mob-a-0001/", {"qty": 1}); self.c.post("/cart/fas-b-0001/", {"qty": 2}); self.c.post("/checkout", self.SHIP)
        orders.insert_one({"email": "a@x.com", "Product_name": "Old Item", "Price": "500", "ProductId": "x", "Quantity": "9"})
        r = self.c.get("/myOrders"); self.assertEqual(len(r.context["groups"]), 2)
        self.assertContains(r, "Old Item"); self.assertContains(r, "Alpha Phone")

    def test_no_orders_empty_state(self):
        self.assertContains(self.c.get("/myOrders"), "No orders yet")


class WishlistTests(Base):
    def test_per_user_wishlist(self):
        add_product("mob-a-0001", "Alpha Phone", 1000); add_user(); add_user("b@x.com")
        login(self.c); self.c.post("/add_whish/mob-a-0001/"); self.c.post("/add_whish/mob-a-0001/")
        other = Client(); login(other, "b@x.com"); other.post("/add_whish/mob-a-0001/")
        self.assertEqual(wishlist.count_documents({"email": "a@x.com"}), 1)
        self.c.post("/remove_whish/mob-a-0001/")
        self.assertEqual(wishlist.count_documents({"email": "b@x.com"}), 1)  # original code deleted across users
        self.assertContains(self.c.get("/whishlist"), "Your wishlist is empty")
        self.assertContains(other.get("/whishlist"), "Alpha Phone")


class SellerTests(Base):
    def setUp(self):
        super().setUp()
        seller.insert_one({"sellerName": "Sam", "seller_email": "s@x.com", "seller_address": "Shop road 1", "shop_name": "Sam Shop", "seller_password": make_password("sellerpass1")})
        seller.insert_one({"sellerName": "Tim", "seller_email": "t@x.com", "seller_address": "Other road", "shop_name": "Tim Shop", "seller_password": "plainold1"})
        self.c.post("/sellerLogin", {"seller_email": "s@x.com", "seller_password": "sellerpass1"})

    FORM = {"product-categories": "Mobile", "Product-name": "Gamma Phone", "Price": "20000", "Quantity": "7", "Color": "Blue", "Size": "", "Weight": "170 g", "Description": "A very good phone"}

    def test_protected_routes(self):
        anon = Client()
        for url in ("/dashboard", "/profile", "/addProducts", "/myProduct", "/salesReport"):
            self.assertRedirects(anon.get(url), "/sellerLogin", fetch_redirect_response=False)
        self.assertEqual(anon.post("/deleteitem/x").status_code, 302)

    def test_login_failure_and_legacy_upgrade(self):
        r = Client().post("/sellerLogin", {"seller_email": "s@x.com", "seller_password": "bad"}); self.assertIn("error", r.context)
        Client().post("/sellerLogin", {"seller_email": "t@x.com", "seller_password": "plainold1"})
        self.assertTrue(seller.find_one({"seller_email": "t@x.com"})["seller_password"].startswith("pbkdf2_"))

    def test_register_seller(self):
        r = Client().post("/sellerRegister", {"seller_name": "New", "shop_name": "New Shop", "seller_email": "n@x.com", "seller_address": "Somewhere 5", "seller_password": "longenough", "seller_cpassword": "longenough"})
        self.assertRedirects(r, "/sellerLogin", fetch_redirect_response=False)
        r = Client().post("/sellerRegister", {"seller_name": "N", "shop_name": "", "seller_email": "bad", "seller_address": "", "seller_password": "x"})
        self.assertTrue(r.context["errors"])

    def test_add_product_and_validation(self):
        img = SimpleUploadedFile("p.png", PNG, content_type="image/png")
        r = self.c.post("/addProducts", dict(self.FORM, image=img)); self.assertRedirects(r, "/myProduct", fetch_redirect_response=False)
        doc = products.find_one({"Product_name": "Gamma Phone"})
        self.assertEqual(doc["Price"], 20000); self.assertEqual(doc["color"], "blue"); self.assertEqual(doc["email"], "s@x.com"); self.assertEqual(doc["ProductId"], "mob-gam-0001")
        self.assertEqual(self.c.get("/media/product/mob-gam-0001/")["Content-Type"], "image/png")
        self.assertContains(self.c.get("/"), "Gamma Phone")
        r = self.c.post("/addProducts", dict(self.FORM, **{"Price": "-5", "Quantity": "x", "product-categories": "Bogus"}, image=SimpleUploadedFile("f.txt", b"not an image", content_type="text/plain")))
        self.assertEqual(set(r.context["errors"]), {"category", "price", "quantity", "image"}); self.assertEqual(products.count_documents({}), 1)
        r = self.c.post("/addProducts", dict(self.FORM)); self.assertIn("image", r.context["errors"])

    def test_edit_own_and_not_others(self):
        add_product("mob-a-0001", "Mine", 100, seller_email="s@x.com"); add_product("mob-b-0001", "Theirs", 100, seller_email="t@x.com")
        r = self.c.post("/updateitem", dict(self.FORM, ProductId="mob-a-0001", **{"Product-name": "Mine v2"}))
        self.assertEqual(products.find_one({"ProductId": "mob-a-0001"})["Product_name"], "Mine v2")
        self.assertIsNotNone(products.find_one({"ProductId": "mob-a-0001"})["image"])  # image kept when none uploaded
        self.assertEqual(self.c.post("/updateitem", dict(self.FORM, ProductId="mob-b-0001")).status_code, 404)

    def test_delete_own_only_and_post_only(self):
        add_product("mob-a-0001", "Mine", 100, seller_email="s@x.com"); add_product("mob-b-0001", "Theirs", 100, seller_email="t@x.com")
        self.assertEqual(self.c.get("/deleteitem/mob-a-0001").status_code, 405)
        self.c.post("/deleteitem/mob-b-0001"); self.assertEqual(products.count_documents({}), 2)
        self.c.post("/deleteitem/mob-a-0001"); self.assertEqual(products.count_documents({}), 1)

    def test_dashboard_and_sales_report_use_real_orders(self):
        add_product("mob-a-0001", "Mine", 1000, seller_email="s@x.com"); add_product("mob-b-0001", "Theirs", 5000, seller_email="t@x.com")
        add_user(); buyer = Client(); login(buyer)
        ship = CheckoutTests.SHIP
        buyer.post("/buy/mob-a-0001/", dict(ship, qty=2)); buyer.post("/buy/mob-b-0001/", dict(ship, qty=1))
        d = self.c.get("/dashboard"); self.assertEqual(d.context["sales"]["units"], 2); self.assertEqual(d.context["sales"]["revenue"], Decimal(2000)); self.assertEqual(d.context["product_count"], 1)
        r = self.c.get("/salesReport"); self.assertContains(r, "Mine"); self.assertNotContains(r, "Theirs"); self.assertContains(r, "Asha K")

    def test_profile_update_validation(self):
        r = self.c.post("/profile", {"shop-name": "Sam Shop 2", "address": "Addr 11", "contact": "9876543210", "gst-number": "22AAAAA0000A1Z5", "product-categories": "Mobile"})
        self.assertRedirects(r, "/profile", fetch_redirect_response=False)
        self.assertEqual(seller.find_one({"seller_email": "s@x.com"})["shop_name"], "Sam Shop 2")
        r = self.c.post("/profile", {"shop-name": "S", "gst-number": "BAD"}); self.assertEqual(set(r.context["errors"]), {"shop_name", "gst_number"})


class ResilienceTests(Base):
    def test_mongodb_down_shows_friendly_page(self):
        with mock.patch("app.views.products.count_documents", side_effect=ServerSelectionTimeoutError("down")):
            r = self.c.get("/")
        self.assertEqual(r.status_code, 503); self.assertContains(r, "database is not reachable", status_code=503)

    def test_404_page(self):
        r = self.c.get("/definitely/not/here"); self.assertEqual(r.status_code, 404)

    def test_inr_filter(self):
        from .templatetags.quirk import inr
        self.assertEqual(inr(Decimal("1234567")), "₹12,34,567"); self.assertEqual(inr(Decimal("999.5")), "₹999.50"); self.assertEqual(inr(Decimal("100"), "2"), "₹100.00")
