# 🛍️ StyleNest E-commerce

**StyleNest** is a modern luxury women's fashion e-commerce platform crafted with a **Blush & Deep Wine** editorial aesthetic, featuring curated collections, smart outfit styling, and seamless shopping & order management.

---

## ✨ Features

- **Editorial Aesthetic:** Blush, ivory, and deep wine design system across storefront, frosted-glass auth, and responsive mobile views.
- **Catalog & Filters:** Dedicated category pages, sticky left filters, `/shop/` results page, product galleries, and per-size/One-Size `ProductVariant` stock tracking.
- **Shopping & Checkout:** Guest-to-user bag merging, promo coupon engine (`WELCOME10`, `BLUSH200`), **Razorpay** online payments, Cash on Delivery, and instant PDF invoice downloads.
- **AI & Customer Tools:** AI Stylist look curation (`/stylist/`), visual photo search (`/visual-search/`), wishlist tracking, back-in-stock alerts, and direct WhatsApp order support.
- **Admin & Analytics:** Customized Django Admin (`/admin/`) with bulk AI product upload + interactive Admin Studio (`/analytics/`) with revenue & order charts.

---

## 🚀 Tech Stack & Project Structure

- **Backend (`backend/`):** Django (Python) apps (`StyleNest`, `accounts`, `store`, `cart`, `orders`) + `backend/manage.py`
- **Frontend (`frontend/`):** Consolidated Django templates (`frontend/templates/`) and Blush & Deep Wine static assets (`frontend/static/`)
- **CI Workflows (`.github/workflows/`):** Separate `frontend.yml` (template compilation & static/collectstatic checks) and `backend.yml` (Django checks, migration checks & test suite)
- **Database:** SQLite (`db.sqlite3` at project root)
- **Payment Gateway:** Razorpay
- **Version Control:** Git & GitHub

---

## 🛠️ Installation & Setup

To run this project locally, follow these steps:

1. **Clone the repository:**
   ```bash
   git clone https://github.com/vidhya-102003/crazy-girl-ecommerce.git
   cd crazy-girl-ecommerce
   ```

2. **Create and activate a virtual environment:**
   ```bash
   python -m venv venv
   # On Windows
   venv\Scripts\activate
   ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Set up environment variables:**
   Create a `.env` file in the root directory and add your Razorpay keys and Django Secret Key.

5. **Run migrations:**
   ```bash
   python manage.py migrate
   ```

6. **Start the server:**
   ```bash
   python manage.py runserver
   ```

---

## 📄 License

This project is for educational purposes. Feel free to use and modify it!

---

**Developed with 🖤 by [VIDHYA]**
