import json
import re
import requests

from django.conf import settings
from django.db.models import Q, Avg
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from orders.models import Coupon, Order
from .models import Product


def _serialize_product(p):
    return {
        'id': p.pk,
        'name': p.name,
        'category': p.category.name,
        'price': int(round(p.effective_price)),
        'on_sale': p.on_sale,
        'original_price': int(round(p.price)),
        'image': p.image.url if p.image else '',
        'url': reverse('product_detail', args=[p.pk]),
    }


def _serialize_order(o):
    return {
        'id': o.pk,
        'status': o.get_status_display(),
        'total': int(round(o.total_price)),
        'tracking_number': o.tracking_number,
        'url': reverse('order_confirmation', args=[o.pk]),
    }


def _get_active_coupons():
    now = timezone.now()
    return list(
        Coupon.objects.filter(is_active=True)
        .filter(Q(valid_from__isnull=True) | Q(valid_from__lte=now))
        .filter(Q(valid_until__isnull=True) | Q(valid_until__gte=now))[:5]
    )


def _match_products_local(text, limit=4):
    low = text.lower()
    budget = None
    m = re.search(r'(?:under|below|less than|max|<=|₹|rs\.?)\s*(\d{2,6})', low)
    if m:
        try:
            budget = int(m.group(1))
        except ValueError:
            budget = None

    stop = {
        'the', 'and', 'for', 'with', 'show', 'find', 'give', 'want', 'need',
        'looking', 'under', 'below', 'less', 'than', 'some', 'any', 'have',
        'you', 'your', 'can', 'please', 'something', 'me', 'a', 'an', 'in',
        'of', 'on', 'to', 'is', 'are', 'items', 'item', 'products', 'product',
    }
    raw_tokens = [re.sub(r'[^a-z0-9]', '', t) for t in low.split()]
    tokens = [t for t in raw_tokens if len(t) > 2 and not t.isdigit() and t not in stop]

    # Normalize common plurals
    expanded = []
    for t in tokens:
        expanded.append(t)
        if t.endswith('es') and len(t) > 4:
            expanded.append(t[:-2])
        elif t.endswith('s') and len(t) > 3:
            expanded.append(t[:-1])

    want_sale = any(w in low for w in ('sale', 'discount', 'offer', 'cheap', 'deal'))

    qs = Product.objects.select_related('category').annotate(avg_rating=Avg('reviews__rating'))
    scored = []
    for p in qs:
        if p.total_stock <= 0 or p.is_upcoming_drop:
            continue
        price = float(p.effective_price)
        if budget is not None and price > budget:
            continue
        if want_sale and not p.on_sale:
            continue

        haystack = f"{p.name} {p.description} {p.category.name}".lower()
        score = 0
        for kw in expanded:
            if kw in haystack:
                score += 3 if kw in p.name.lower() else 1
        if expanded and score == 0 and budget is None and not want_sale:
            continue
        if p.is_featured:
            score += 1
        if p.on_sale:
            score += 1
        scored.append((score, p))

    scored.sort(key=lambda row: (row[0], -float(row[1].effective_price)), reverse=True)
    return [p for _, p in scored[:limit]], budget


def _local_concierge_reply(request, user_msg):
    low = user_msg.lower()
    threshold = int(getattr(settings, 'FREE_SHIPPING_THRESHOLD', 999))
    std_fee = int(getattr(settings, 'STANDARD_SHIPPING_FEE', 99))
    quick_replies = [
        'Find a dress under ₹3000',
        'Show me bags',
        'Track my order',
        'Any promo codes?',
    ]

    # 1. Order tracking intent
    if any(w in low for w in ('order', 'track', 'where is', 'delivery status', 'shipment', 'shipped', 'cancel')):
        if not request.user.is_authenticated:
            return {
                'reply': "I’d love to check your order status! Please log in first so I can safely look up your orders.",
                'products': [],
                'orders': [],
                'quick_replies': ['Find a dress under ₹3000', 'Shipping & returns', 'Any promo codes?'],
                'mode': 'smart_fallback',
            }
        id_match = re.search(r'#?\b(\d+)\b', low)
        user_orders = Order.objects.filter(user=request.user).order_by('-created_at')
        if id_match:
            target = user_orders.filter(pk=int(id_match.group(1))).first()
            if target:
                trk = f" (Tracking: {target.tracking_number})" if target.tracking_number else ""
                return {
                    'reply': f"Order #{target.pk} is currently **{target.get_status_display()}**{trk}. Total: ₹{int(target.total_price)}. Tap below to view the full timeline or download your PDF invoice.",
                    'products': [],
                    'orders': [_serialize_order(target)],
                    'quick_replies': quick_replies,
                    'mode': 'smart_fallback',
                }
            return {
                'reply': f"I couldn’t find Order #{id_match.group(1)} on your account. Here are your most recent orders:",
                'products': [],
                'orders': [_serialize_order(o) for o in user_orders[:3]],
                'quick_replies': quick_replies,
                'mode': 'smart_fallback',
            }
        recent = list(user_orders[:3])
        if recent:
            return {
                'reply': "Here are your latest StyleNest orders — tap any order to track it, cancel, request a return, or download the invoice:",
                'products': [],
                'orders': [_serialize_order(o) for o in recent],
                'quick_replies': quick_replies,
                'mode': 'smart_fallback',
            }
        return {
            'reply': "You haven’t placed any orders yet. Want me to help you pick your first StyleNest piece?",
            'products': [],
            'orders': [],
            'quick_replies': ['Find a dress under ₹3000', 'Show me bags', 'Any promo codes?'],
            'mode': 'smart_fallback',
        }

    # 2. Coupon / promo codes intent
    if any(w in low for w in ('coupon', 'promo', 'code', 'discount code', 'voucher')):
        coupons = _get_active_coupons()
        if coupons:
            lines = []
            for c in coupons:
                val = f"{c.discount_value:g}% off" if c.discount_type == 'percent' else f"₹{c.discount_value:g} off"
                min_txt = f" (min ₹{int(c.min_order_amount)})" if c.min_order_amount > 0 else ""
                lines.append(f"• {c.code} — {val}{min_txt}")
            return {
                'reply': "Here are the active promo codes you can apply right inside your Bag:\n" + "\n".join(lines),
                'products': [],
                'orders': [],
                'quick_replies': ['Find a dress under ₹3000', 'Show me bags', 'Shipping & returns'],
                'mode': 'smart_fallback',
            }
        return {
            'reply': "There are no public promo codes right now, but complimentary shipping automatically applies on orders over ₹" + str(threshold) + "!",
            'products': [],
            'orders': [],
            'quick_replies': quick_replies,
            'mode': 'smart_fallback',
        }

    # 3. Shipping / returns / sizing / payment FAQs
    if any(w in low for w in ('shipping', 'deliver', 'return', 'refund', 'exchange', 'cod', 'razorpay', 'payment', 'size')):
        if 'size' in low:
            reply = "Most StyleNest pieces fit true to size (XS–XXL). Every product page includes a **Size Guide** modal plus a **How It Fits** consensus bar from verified buyers. Between sizes? Size up for a relaxed silhouette."
        elif 'return' in low or 'refund' in low:
            reply = "You can cancel **Pending/Processing** orders anytime from your Order Details page (stock restores immediately, and paid Razorpay orders auto-initiate a refund). For **Delivered** orders, tap **Request Return** right on the order page."
        elif 'cod' in low or 'payment' in low or 'razorpay' in low:
            reply = "We accept **Cash on Delivery** and secure online payments via **Razorpay** (UPI, Cards, NetBanking, and Wallets)."
        else:
            reply = f"We offer **complimentary shipping on orders over ₹{threshold}** (otherwise a flat ₹{std_fee} shipping fee). You can also track every order live from **My Space → Orders**."
        return {
            'reply': reply,
            'products': [],
            'orders': [],
            'quick_replies': quick_replies,
            'mode': 'smart_fallback',
        }

    # 4. Greeting
    if low.strip() in ('hi', 'hello', 'hey', 'hii', 'hola', 'good morning', 'good evening', 'help'):
        name = request.user.first_name or request.user.username if request.user.is_authenticated else 'there'
        return {
            'reply': f"Hi {name}! I’m your StyleNest Concierge. Ask me to find outfits by style or budget, track an order, check promo codes, or answer shipping & return questions.",
            'products': [],
            'orders': [],
            'quick_replies': quick_replies,
            'mode': 'smart_fallback',
        }

    # 5. Product search / recommendations
    matches, budget = _match_products_local(user_msg, limit=4)
    if matches:
        budget_note = f" under ₹{budget}" if budget else ""
        return {
            'reply': f"Here are my top in-stock picks{budget_note} for you:",
            'products': [_serialize_product(p) for p in matches],
            'orders': [],
            'quick_replies': ['Any promo codes?', 'Track my order', 'Shipping & returns'],
            'mode': 'smart_fallback',
        }

    return {
        'reply': "I couldn’t find an exact match for that — try asking for a category or budget like *\"dress under ₹3000\"*, *\"bags\"*, *\"track my order\"*, or visit our **Stylist** page for full curated looks!",
        'products': [],
        'orders': [],
        'quick_replies': quick_replies,
        'mode': 'smart_fallback',
    }


def _call_gemini_concierge(request, user_msg, history):
    api_key = getattr(settings, 'GEMINI_API_KEY', '').strip()
    if not api_key:
        return None

    model = getattr(settings, 'GEMINI_MODEL', 'gemini-2.5-flash')
    threshold = int(getattr(settings, 'FREE_SHIPPING_THRESHOLD', 999))
    std_fee = int(getattr(settings, 'STANDARD_SHIPPING_FEE', 99))

    # Build grounded store context
    catalog_products = list(Product.objects.select_related('category').order_by('-is_featured', '-created_at')[:30])
    products_by_id = {p.pk: p for p in catalog_products}
    catalog_lines = [
        f"ID={p.pk} | {p.name} | Category={p.category.name} | Price=₹{int(p.effective_price)}"
        f"{' (SALE from ₹' + str(int(p.price)) + ')' if p.on_sale else ''} | Stock={p.total_stock}"
        for p in catalog_products
        if not p.is_upcoming_drop
    ]

    coupons = _get_active_coupons()
    coupon_text = ", ".join(
        f"{c.code} ({c.discount_value:g}% off)" if c.discount_type == 'percent' else f"{c.code} (₹{c.discount_value:g} off)"
        for c in coupons
    ) or "None right now"

    if request.user.is_authenticated:
        user_orders = list(Order.objects.filter(user=request.user).order_by('-created_at')[:5])
        orders_by_id = {o.pk: o for o in user_orders}
        order_text = "\n".join(
            f"Order #{o.pk} | Status={o.get_status_display()} | Total=₹{int(o.total_price)} | Tracking={o.tracking_number or 'N/A'}"
            for o in user_orders
        ) or "No orders placed yet."
        user_label = f"Logged in as {request.user.first_name or request.user.username}."
    else:
        orders_by_id = {}
        order_text = "Guest user (not logged in; ask them to log in to view orders)."
        user_label = "Guest shopper (not logged in)."

    system_prompt = (
        "You are the StyleNest Concierge, a warm, chic, helpful women's fashion shopping assistant "
        "for StyleNest (a Blush & Deep Wine boutique). "
        "Answer ONLY using the real store data below. Never invent products, prices, codes, or orders.\n\n"
        f"POLICIES: Complimentary shipping over ₹{threshold} (otherwise ₹{std_fee}). "
        "Payments: Razorpay (UPI/Cards/NetBanking/Wallets) & Cash on Delivery. "
        "Cancel pending/processing orders directly on the order page (auto stock restore); request returns on delivered orders. "
        "PDF invoices are downloadable on every order. Sizes XS–XXL with a Size Guide on product pages.\n"
        f"ACTIVE COUPONS: {coupon_text}\n"
        f"CUSTOMER: {user_label}\n"
        f"CUSTOMER ORDERS:\n{order_text}\n\n"
        f"LIVE CATALOG:\n" + "\n".join(catalog_lines) + "\n\n"
        "Respond strictly as valid JSON with this exact schema:\n"
        '{"reply": "short warm answer (max 3 sentences)", "product_ids": [up to 4 matching integer IDs], "order_ids": [up to 3 matching integer IDs from CUSTOMER ORDERS]}'
    )

    contents = []
    for msg in history[-6:]:
        role = 'model' if msg.get('role') == 'assistant' else 'user'
        text = str(msg.get('text', '')).strip()
        if text:
            contents.append({'role': role, 'parts': [{'text': text}]})
    contents.append({'role': 'user', 'parts': [{'text': user_msg}]})

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        'system_instruction': {'parts': [{'text': system_prompt}]},
        'contents': contents,
        'generationConfig': {
            'temperature': 0.5,
            'maxOutputTokens': 400,
            'responseMimeType': 'application/json',
        },
    }

    try:
        resp = requests.post(url, json=payload, timeout=12)
        if resp.status_code != 200:
            return None
        data = resp.json()
        raw_text = data['candidates'][0]['content']['parts'][0]['text']
        parsed = json.loads(raw_text)
        reply = str(parsed.get('reply', '')).strip()
        if not reply:
            return None

        prod_ids = parsed.get('product_ids') or []
        order_ids = parsed.get('order_ids') or []
        products = [_serialize_product(products_by_id[int(pid)]) for pid in prod_ids[:4] if str(pid).isdigit() and int(pid) in products_by_id]
        orders = [_serialize_order(orders_by_id[int(oid)]) for oid in order_ids[:3] if str(oid).isdigit() and int(oid) in orders_by_id]

        return {
            'reply': reply,
            'products': products,
            'orders': orders,
            'quick_replies': ['Find a dress under ₹3000', 'Show me bags', 'Track my order', 'Any promo codes?'],
            'mode': 'gemini',
        }
    except Exception:
        return None


@require_POST
def concierge_chat(request):
    try:
        body = json.loads(request.body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({'error': 'Invalid JSON.'}, status=400)

    user_msg = (body.get('message') or '').strip()
    history = body.get('history') or []
    if not isinstance(history, list):
        history = []

    if not user_msg:
        return JsonResponse({'error': 'Please enter a message.'}, status=400)

    if len(user_msg) > 500:
        user_msg = user_msg[:500]

    ai_result = _call_gemini_concierge(request, user_msg, history)
    if ai_result is not None:
        return JsonResponse(ai_result)

    return JsonResponse(_local_concierge_reply(request, user_msg))
