# Changelog

## Redesign + hardening release

### UI / UX
- New design system (`static/css/quirk.css`): Quirkstore blue (#2f89fc kept as the accent; navigation and buttons use a slightly deeper #1f73ec so white text is readable), navy footer, yellow highlight for the cart badge and “Buy now”. Type: Bricolage Grotesque (headings) + Figtree (text), bundled locally.
- One shared layout (`base.html`) replaces 24 separate pages that each carried their own copy of the CSS and a different Bootstrap version.
- Home: hero with your existing five banners, photo category tiles (your existing category images), latest products, footer.
- `/shop/`: search, category, colour, price filters, sorting, pagination, removable filter chips, empty states.
- Product page: large image, price, stock status, quantity stepper, Add to cart / Buy now / wishlist, specs, related products.
- Cart, checkout, order confirmation, order history, wishlist, login/register, profile: all redesigned with inline validation errors and toasts.
- Seller area: the old iframe dashboard is now a normal responsive layout with sidebar.
- Accessibility: skip link, visible focus, labelled controls, reduced-motion support.
- Removed placeholder content that was not real business data: the hard-coded “4.5★” rating and “Color/Size” caption on every product, the fake sample rows in the seller sales report, and footer links that pointed to `#`/generic social sites.

### Functionality
- Cart has real quantities (before, every click added a duplicate row); old duplicate rows are merged automatically.
- Totals (subtotal, 18 % GST, total) are computed on the server from database prices. The old buy page trusted a price sent by the browser.
- Orders: one order id per checkout, delivery details, status, date; stock decreases when numeric; checkout is blocked if stock dropped.
- Search, sort, category and colour now work together; price sorting is numeric (some products had string prices). The 12 separate category views and 9 filter/sort views were replaced by one `/shop/` view; old URLs redirect to it.
- Product images are served from `/media/product/<id>/` instead of being base64-embedded in every page (pages were megabytes); missing images show a placeholder.
- Wishlist and cart removals are per user (before, removing an item deleted it for every user who had it).

### Bug fixes (found in the original code)
- Laptop category used “laptop” for logged-in users and “Laptops” for guests.
- Buying/cart pages crashed with an exception for a missing product, empty cart or logged-out user (`IndexError`, `UnboundLocalError`).
- Editing a product without choosing a new image crashed; edit stored the price as text.
- Profile “email” edit updated a record that did not exist.
- `user_flag` was never reset on logout; a global variable (`global s`) held the seller between requests.
- “Electronics” category image used a broken relative path; “Beaty Care” typo fixed.
- Seller pages were reachable without logging in; sellers could delete other sellers’ products.

### Security
- Passwords are hashed (PBKDF2). Existing plain-text passwords keep working and are upgraded to hashes on that user’s next login.
- State-changing actions (add to cart, wishlist, delete, order) now require POST with CSRF token; they used to be plain links.
- Open-redirect protection on `?next=`; same message for unknown email and wrong password; secret key, DEBUG and hosts come from `.env`.
- Image uploads checked by file signature and size (5 MB). Search input is regex-escaped.

### Backend / config
- `app/views.py` split into `views.py` (routes) and `services.py` (rules); MongoDB code is no longer repeated in every view; import-time database write removed.
- `db.py` reads `MONGO_URI` / `MONGO_DB_NAME`; a stopped MongoDB shows a clear 503 page after ~3 s.
- Files: `requirements.txt` (pinned), `requirements-dev.txt`, `.env.example`, `.gitignore`, `scripts/*.ps1`.

### Database
No schema migration and no deletions. Additive fields only: orders gain `order_id`, `qty`, `line_total`, `order_*`, `status`, `shipping`, `seller_email`, `created_at`; cart rows gain `qty`; products may gain `size`. Details and backup steps are in README.md.

### Files
Replaced: all templates in `template/`, `app/views.py`, `app/models.py`, `project/settings.py`, `project/urls.py`, `db.py`, `requirements.txt`. Removed (unused after redesign): `static/style.css`. Kept untouched: all images in `static/img` and `static/cat`, the logo, `db.sqlite3`, `manage.py` (one test-safety line added).
