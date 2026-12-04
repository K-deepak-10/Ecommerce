# Test report

Environment where tests were run: Ubuntu Linux, Python 3.12, Django 5.1.3, pymongo 4.10.1, Chromium (Playwright).
**Not run:** Windows, a real MongoDB server, real iPhone/Android devices (none were available here). See “Limitations”.

## 1. Automated backend tests — `python manage.py test`
**48 tests, 48 passed.** Run on an in-memory fake MongoDB (mongomock) with GridFS support.
Covered: home empty/filled; search, regex-special input, category/colour/price filters, sorting with string prices, pagination, bad query values;
product detail, 404, out-of-stock and low-stock labels; image endpoint and placeholder; legacy URL redirects; every category image file exists;
registration validation, hashing, login, wrong-password message, legacy plain-text upgrade, safe `next` redirect, profile, logout;
cart (login required, merge, stock cap, invalid quantities, GST maths, DB price used, update/remove, legacy duplicates, other users untouched, deleted product, GET rejected, CSRF enforced);
checkout (empty cart, 5 validation errors, order creation, tampered price ignored, stock decrement, free-text stock untouched, buy-now leaves cart, stock changed after adding, order privacy, order history incl. legacy rows);
wishlist per user; seller (guarded routes, login + legacy upgrade, registration, add/validate/edit/delete own products only, dashboard and sales report from real orders, profile + GSTIN validation);
MongoDB-down 503 page, 404 page, rupee formatting.
Bugs these tests found and that were fixed: non-numeric `?page=` crashed the shop; silently reduced quantity at checkout when stock dropped.

## 2. Browser tests — `tests/e2e_browser.py` (Chromium)
**111 checks, 111 passed**, 0 JavaScript console errors, 0 failed requests, 0 HTTP 4xx/5xx and 0 tracebacks in the server log (fresh server).
- Responsive sweep at 1440×900, 1280×720, 820×1180 and 390×844: 8 pages each — no horizontal overflow, no broken images. Seller pages at tablet and phone widths; logged-in cart/checkout/orders/wishlist/profile at phone width with touch emulation.
- Full workflow: browse → search → filter → sort → price range → add to cart while logged out (redirect to login and back) → bad login → login → quantity stepper → cart badge → wishlist → cart totals (₹58,796 + GST ₹10,583.28 = ₹69,379.28) → change quantity (auto-recalculates) → remove → checkout validation (5 errors) → place order → confirmation → order history → cart emptied → out-of-stock button disabled → buy now → profile save → logout.
- Seller workflow: guarded dashboard → login → real sales numbers → add product with image upload → edit price in modal → delete → sales report.
Screenshots: `docs/screenshots/`. Raw results: `docs/e2e_results.json`.

## 3. Other checks
- `manage.py check`: no issues. `makemigrations --check`: no changes. Fresh virtual environment installed from `requirements.txt` and started.
- Real pymongo client with MongoDB stopped: friendly 503 page after ~3.3 s (no stack trace).

## Limitations (please verify on your PC)
1. **Real MongoDB was not available**, and the ZIP held no data. All data-layer tests used mongomock. Please run the app against your `Ecom` database and check: products and images appear, an old user can log in, an old order shows under My orders. Back up first (`scripts\backup-mongo.ps1`).
2. Windows/PowerShell commands were written for Windows but executed on Linux (equivalent steps).
3. Real phones were not used; Chromium emulation at 390 px with touch stands in for iPhone/Android.
4. Stock decrement is not atomic: two shoppers ordering the last unit at the same instant could both succeed. Acceptable for a local/demo store; use MongoDB transactions or conditional updates before real traffic.
5. No payment gateway, email or SMS exists in the original app and none was added.
6. The mock products used in testing are synthetic and are not part of the site.
