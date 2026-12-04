# Quirkstore — eCommerce website (Django + MongoDB)

Quirkstore is the eCommerce application built during the Python Full-Stack Developer Internship at
T4TEQ Software Solutions. This version keeps the original stack, brand, URLs and MongoDB data model,
and redesigns the whole storefront and seller area.

## Stack (unchanged)
Python · Django 5.1 · MongoDB (pymongo, images in GridFS) · HTML/CSS/JavaScript · Bootstrap 5.
SQLite is still used only for Django sessions/admin (`db.sqlite3`).
Bootstrap, Font Awesome and the two fonts (Bricolage Grotesque, Figtree) are now **bundled in `static/vendor/`**,
so the site works offline and no longer depends on six different CDN versions.

## Features
- **Storefront:** home (hero carousel from your existing banners, category tiles from your existing images, latest products),
  `/shop/` with search, category, colour and price filters, sorting and pagination, product details with quantity selector,
  stock status and related products.
- **Cart & checkout:** quantities, update/remove, 18 % GST (your original rule) calculated on the server from database prices,
  delivery form with validation, buy-now, order confirmation, order history, wishlist.
- **Accounts:** register/login with validation, hashed passwords (old plain-text accounts still log in once and are upgraded automatically), profile.
- **Seller area:** dashboard with real numbers, add/edit/delete own products, sales report from real orders, shop profile.
- **Responsive:** laptop, tablet and phone layouts.

## Prerequisites (Windows)
1. **Python 3.10–3.13** — https://www.python.org/downloads/ (tick “Add python.exe to PATH”).
2. **MongoDB Community Server** running on `localhost:27017` with your existing `Ecom` database — https://www.mongodb.com/try/download/community
3. *(optional)* MongoDB Database Tools (`mongodump`) for backups.
Node.js is **not** required.

## Setup (PowerShell, in the project folder)
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope Process Bypass
pip install -r requirements.txt
Copy-Item .env.example .env          # edit .env if your MongoDB is not on localhost
python manage.py runserver
```
Open **http://127.0.0.1:8000/**.

## Your data
The ZIP you sent did not contain the MongoDB data — it lives in your local MongoDB database `Ecom`
(collections `user`, `seller`, `products`, `cart`, `orders`, `wishlist`, plus GridFS `fs.files`/`fs.chunks`).
The app reads that database as it is; nothing is migrated or deleted. **Back it up first:**
```powershell
.\scripts\backup-mongo.ps1           # needs mongodump; creates backups\Ecom-<timestamp>
.\scripts\restore-mongo.ps1 -BackupFolder .\backups\Ecom-<timestamp>   # only if you need to roll back
```
What the app may change in your data: new accounts are stored with hashed passwords; a legacy plain-text password is replaced by
a hash the first time that user logs in; new orders get extra fields (`order_id`, `qty`, `shipping`…); numeric stock in
`Quantity` is reduced when an order is placed (free-text quantities such as “1 pc” are never touched); cart rows now carry `qty`.
Product records are never deleted or rewritten except by a seller using Edit/Delete.

## Running the tests
```powershell
pip install -r requirements-dev.txt
python manage.py test                      # 48 tests, uses an in-memory fake MongoDB, never your real data
python tests/run_mock_server.py            # optional: look at the UI with synthetic data, no MongoDB needed
python -m playwright install chromium ; python tests/e2e_browser.py   # browser checks (run while the mock server is up)
```
Mock-server logins: `test.shopper@example.com` and `test.seller@example.com`, password `TestPass123`. All its products are synthetic.

## Folder structure
```
app/            views.py (routes), services.py (cart/order/catalogue rules), context.py, middleware.py, templatetags/, tests.py
project/        settings.py (reads .env), urls.py (all original URL names kept)
template/       base.html, partials/, page templates, seller templates
static/         css/quirk.css, js/quirk.js, vendor/ (Bootstrap, Font Awesome, fonts), img/ + cat/ (your images and logo)
db.py           MongoDB connection (MONGO_URI, MONGO_DB_NAME)
scripts/        backup-mongo.ps1, restore-mongo.ps1
tests/          run_mock_server.py, e2e_browser.py
docs/           screenshots/
```

## Troubleshooting
| Symptom | Fix |
|---|---|
| “The database is not reachable” page | Start the MongoDB service (`net start MongoDB`) and check `MONGO_URI` in `.env`. |
| Site loads but has no products | The app is pointing at an empty database. Check `MONGO_DB_NAME` (default `Ecom`). |
| `Activate.ps1 cannot be loaded` | `Set-ExecutionPolicy -Scope Process Bypass`, then activate again. |
| Port 8000 busy | `python manage.py runserver 8080` |
| Product photo shows a grey cart icon | That product has no image in GridFS (or it was deleted); re-upload it from Seller → My products → Edit. |

## Known limits
No payment gateway exists in the original app, so none was added: “Place order” records the order only. Footer pages that never existed
(Terms, Privacy, Returns, Help) were removed rather than left as dead links — add real pages when you have the content.
The first banner image contains the text “2 AT 10% OFF / 3 AT 20% OFF”; it came with the original project, so confirm it matches a real offer or replace it.
