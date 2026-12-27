import json
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.models import User
from django.db.models import Sum, Count, Avg, Q
from django.db.models.functions import TruncDate
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone

from orders.models import Coupon, Order, OrderItem
from .models import Product, ProductVariant, BackInStockAlert


@staff_member_required
def admin_update_order_status(request, pk):
    """Quick inline status + tracking update from the StyleNest Admin Hub."""
    if request.method != 'POST':
        return redirect('analytics_dashboard')

    order = get_object_or_404(Order, pk=pk)
    new_status = (request.POST.get('status') or '').strip()
    tracking_number = (request.POST.get('tracking_number') or '').strip()
    valid_statuses = {choice[0] for choice in Order.STATUS_CHOICES}

    if new_status not in valid_statuses:
        messages.error(request, f"Invalid status '{new_status}'.")
        return redirect('/analytics/#orders')

    order.status = new_status
    if tracking_number:
        order.tracking_number = tracking_number
    if new_status == 'shipped' and not order.shipped_at:
        order.shipped_at = timezone.now()
    elif new_status == 'delivered' and not order.delivered_at:
        order.delivered_at = timezone.now()
    elif new_status == 'cancelled' and not order.cancelled_at:
        order.cancelled_at = timezone.now()
    order.save()

    messages.success(request, f"Order #{order.pk} updated to {order.get_status_display()}.")
    return redirect('/analytics/#orders')


@staff_member_required
def analytics_dashboard(request):
    """Staff-only Blush & Deep Wine full Admin Hub & Analytics dashboard."""
    now = timezone.now()
    non_cancelled_orders = Order.objects.exclude(status='cancelled')

    total_revenue = non_cancelled_orders.aggregate(t=Sum('total_price'))['t'] or Decimal('0.00')
    total_orders = Order.objects.count()
    active_orders = non_cancelled_orders.count()
    avg_order_value = (total_revenue / active_orders) if active_orders > 0 else Decimal('0.00')
    total_customers = User.objects.filter(is_staff=False).count()
    pending_returns = Order.objects.filter(status='return_requested').count()
    pending_alerts_qs = BackInStockAlert.objects.filter(notified=False).select_related('product', 'variant').order_by('-created_at')
    pending_alerts = pending_alerts_qs.count()

    # Revenue over last 14 days
    start_date = (now - timedelta(days=13)).date()
    daily_qs = (
        non_cancelled_orders.filter(created_at__date__gte=start_date)
        .annotate(day=TruncDate('created_at'))
        .values('day')
        .annotate(revenue=Sum('total_price'), count=Count('id'))
    )
    daily_map = {row['day']: float(row['revenue'] or 0) for row in daily_qs}
    chart_labels = []
    chart_revenue = []
    for offset in range(14):
        d = start_date + timedelta(days=offset)
        chart_labels.append(d.strftime('%b %d'))
        chart_revenue.append(daily_map.get(d, 0.0))

    # Order status breakdown
    status_counts = (
        Order.objects.values('status')
        .annotate(count=Count('id'))
        .order_by('-count')
    )
    status_label_map = dict(Order.STATUS_CHOICES)
    status_labels = [status_label_map.get(r['status'], r['status']) for r in status_counts]
    status_values = [r['count'] for r in status_counts]

    # Top-selling products & sizes
    top_products = (
        OrderItem.objects.exclude(order__status='cancelled')
        .values('product_id', 'product__name', 'product__category__name', 'product__image')
        .annotate(units=Sum('quantity'), revenue=Sum('price'))
        .order_by('-units')[:6]
    )
    top_sizes = (
        OrderItem.objects.exclude(order__status='cancelled')
        .exclude(size__isnull=True)
        .exclude(size='')
        .values('size')
        .annotate(units=Sum('quantity'))
        .order_by('-units')[:6]
    )

    # Inventory & products
    low_variants = list(
        ProductVariant.objects.filter(is_active=True, stock__lte=5)
        .select_related('product')
        .order_by('stock')[:12]
    )
    low_products = list(
        Product.objects.annotate(active_var_count=Count('variants', filter=Q(variants__is_active=True)))
        .filter(active_var_count=0, stock__lte=5)
        .order_by('stock')[:12]
    )
    low_stock_count = len(low_variants) + len(low_products)
    all_products = list(
        Product.objects.select_related('category')
        .annotate(img_count=Count('gallery_images'))
        .order_by('-created_at')[:40]
    )

    # Customers summary
    customers = list(
        User.objects.filter(is_staff=False)
        .annotate(
            order_count=Count('orders', distinct=True),
            total_spend=Sum('orders__total_price', filter=~Q(orders__status='cancelled')),
        )
        .order_by('-date_joined')[:30]
    )

    # Coupons & Recent Orders
    coupons = list(Coupon.objects.all().order_by('-is_active', '-created_at')[:20])
    recent_orders = list(Order.objects.select_related('user', 'coupon').order_by('-created_at')[:25])

    return render(request, 'store/analytics.html', {
        'total_revenue': total_revenue,
        'total_revenue_fmt': f"{int(round(total_revenue)):,}",
        'total_orders': total_orders,
        'active_orders': active_orders,
        'avg_order_value': avg_order_value,
        'avg_order_value_fmt': f"{int(round(avg_order_value)):,}",
        'total_customers': total_customers,
        'pending_returns': pending_returns,
        'pending_alerts': pending_alerts,
        'pending_alerts_list': list(pending_alerts_qs[:15]),
        'low_stock_count': low_stock_count,
        'low_variants': low_variants,
        'low_products': low_products,
        'all_products': all_products,
        'customers': customers,
        'coupons': coupons,
        'top_products': top_products,
        'top_sizes': top_sizes,
        'recent_orders': recent_orders,
        'order_status_choices': Order.STATUS_CHOICES,
        'chart_labels_json': json.dumps(chart_labels),
        'chart_revenue_json': json.dumps(chart_revenue),
        'status_labels_json': json.dumps(status_labels),
        'status_values_json': json.dumps(status_values),
    })


# ─────────────────────────────────────────────────────────────
# AI Stylist / Catalog Outfit Assistant
# ─────────────────────────────────────────────────────────────
OCCASION_KEYWORDS = {
    'date_night': ['dress', 'satin', 'slip', 'night', 'silk', 'evening', 'wine', 'blush', 'lace', 'heel'],
    'brunch': ['top', 'floral', 'linen', 'pastel', 'blush', 'mini', 'bag', 'tote', 'chic', 'cute'],
    'work': ['blazer', 'shirt', 'trouser', 'structured', 'tote', 'classic', 'neutral', 'office', 'elegant'],
    'party': ['party', 'sequin', 'bodycon', 'mini', 'bold', 'glam', 'shimmer', 'night', 'corset'],
    'everyday': ['tshirt', 't-shirt', 'tee', 'cotton', 'casual', 'denim', 'basic', 'comfort', 'bag'],
    'vacation': ['breezy', 'resort', 'maxi', 'summer', 'floral', 'straw', 'sandal', 'bright', 'flowy'],
}

VIBE_KEYWORDS = {
    'romantic': ['blush', 'pink', 'rose', 'floral', 'lace', 'satin', 'bow', 'soft', 'sweet', 'draped'],
    'bold': ['wine', 'red', 'black', 'leather', 'edgy', 'statement', 'structured', 'corset', 'dark'],
    'minimal': ['clean', 'neutral', 'white', 'beige', 'classic', 'essential', 'sleek', 'simple', 'ivory'],
    'streetwear': ['oversized', 'graphic', 'cargo', 'crop', 'baggy', 'hoodie', 'tee', 'tshirt', 'cool'],
}

OCCASION_LABELS = {
    'date_night': 'Date Night',
    'brunch': 'Brunch',
    'work': 'Work & Office',
    'party': 'Party & Evening',
    'everyday': 'Everyday Chic',
    'vacation': 'Vacation',
}

VIBE_LABELS = {
    'romantic': 'Romantic',
    'bold': 'Bold & Poised',
    'minimal': 'Minimalist',
    'streetwear': 'Streetwear',
}


def _score_product(product, keywords, budget, avg_rating=0):
    text = f"{product.name} {product.description} {product.category.name}".lower()
    score = 0
    matched_terms = []
    for kw in keywords:
        if kw in text:
            score += 3 if kw in product.name.lower() else 1
            if kw not in matched_terms:
                matched_terms.append(kw)

    price = float(product.effective_price)
    if budget and price <= budget:
        score += 2
    if product.on_sale:
        score += 1
    if product.is_featured:
        score += 1
    if avg_rating >= 4:
        score += 1
    return score, matched_terms


OCCASION_SUBTITLES = {
    'date_night': 'Romantic evening silhouettes',
    'brunch': 'Chic daytime pastels',
    'work': 'Polished office tailoring',
    'party': 'Cocktail & night glamour',
    'everyday': 'Effortless daily staples',
    'vacation': 'Breezy resort & getaway',
}


def _build_local_looks(in_stock_products, keywords, budget, max_looks=3):
    scored = []
    for p in in_stock_products:
        sc, terms = _score_product(p, keywords, budget, avg_rating=p.avg_rating or 0)
        scored.append((sc, p, terms))
    scored.sort(key=lambda row: (row[0], float(-row[1].effective_price)), reverse=True)

    looks = []
    used_anchors = set()
    look_titles = ['Signature Edit', 'Effortless Alternate', 'Elevated Statement']
    for look_idx in range(max_looks):
        anchor_tuple = next(
            (item for item in scored if item[1].pk not in used_anchors and float(item[1].effective_price) <= budget),
            None,
        )
        if not anchor_tuple:
            break
        _, anchor_prod, anchor_terms = anchor_tuple
        used_anchors.add(anchor_prod.pk)
        pieces = [anchor_prod]
        used_cats = {anchor_prod.category_id}
        running_total = float(anchor_prod.effective_price)
        reason_terms = list(anchor_terms[:2])

        for _, cand, terms in scored:
            if len(pieces) >= 3:
                break
            if cand.pk in {x.pk for x in pieces} or cand.category_id in used_cats:
                continue
            cand_price = float(cand.effective_price)
            if running_total + cand_price <= budget:
                pieces.append(cand)
                used_cats.add(cand.category_id)
                running_total += cand_price
                for t in terms:
                    if t not in reason_terms and len(reason_terms) < 3:
                        reason_terms.append(t)

        reason_str = (
            f"Paired around {', '.join(reason_terms)} in blush, neutral & wine tones."
            if reason_terms
            else "Hand-picked complementary silhouettes crafted to pair effortlessly within your budget."
        )
        looks.append({
            'title': look_titles[look_idx],
            'pieces': pieces,
            'total_price': int(round(running_total)),
            'remaining_budget': max(0, int(round(budget - running_total))),
            'reason': reason_str,
            'match_pct': max(88, 97 - look_idx * 3),
            'default_sizes': [
                'OS' if 'bag' in p.category.name.lower() or 'accessor' in p.category.name.lower() else 'M'
                for p in pieces
            ],
        })
    return looks


def ai_stylist(request):
    """Curate real outfits from the StyleNest catalog by occasion, vibe, budget, or text."""
    occasion = (request.GET.get('occasion') or '').strip()
    vibe = (request.GET.get('vibe') or '').strip()
    prompt = (request.GET.get('prompt') or '').strip()
    budget_raw = (request.GET.get('budget') or '3500').strip()

    try:
        budget = max(300, int(budget_raw))
    except ValueError:
        budget = 3500

    ran_query = bool(occasion or vibe or prompt or 'budget' in request.GET)
    curated_looks = []
    stylist_note = ""

    all_products = list(
        Product.objects.select_related('category')
        .annotate(avg_rating=Avg('reviews__rating'))
    )
    in_stock_products = [p for p in all_products if p.total_stock > 0 and not p.is_upcoming_drop]

    if ran_query:
        keywords = []
        if occasion in OCCASION_KEYWORDS:
            keywords.extend(OCCASION_KEYWORDS[occasion])
        if vibe in VIBE_KEYWORDS:
            keywords.extend(VIBE_KEYWORDS[vibe])
        if prompt:
            stop = {'for', 'and', 'the', 'with', 'under', 'below', 'look', 'outfit', 'need', 'want', 'show', 'some', 'give'}
            tokens = [t.strip('.,!?').lower() for t in prompt.split() if len(t) > 2]
            keywords.extend([t for t in tokens if t not in stop])

        seen = set()
        keywords = [k for k in keywords if not (k in seen or seen.add(k))]

        from .ai_vision import _gemini_generate_json
        by_id = {p.pk: p for p in in_stock_products}
        occ_label = OCCASION_LABELS.get(occasion, 'any occasion')
        vibe_label = VIBE_LABELS.get(vibe, 'curated')
        if in_stock_products:
            catalog_text = "\n".join(
                f"ID={p.pk} | {p.name} | Cat={p.category.name} | Price=₹{int(p.effective_price)} | Desc={p.description[:80]}"
                for p in in_stock_products[:35]
            )
            ai_data = _gemini_generate_json(
                parts=[{
                    'text': (
                        f"Style up to 3 complete outfits from the StyleNest catalog below.\n"
                        f"Occasion: {occ_label} | Vibe: {vibe_label} | Budget per look: ₹{budget} | Customer note: {prompt or 'None'}\n"
                        "Each look should pair 1–3 pieces from different categories without exceeding budget.\n"
                        f"CATALOG:\n{catalog_text}\n\n"
                        'Return JSON strictly: {"stylist_note": "1-2 warm sentences", "looks": [{"title": "2-4 words", "reason": "why these pieces pair well", "product_ids": [ids]}]}'
                    )
                }],
                max_tokens=500,
                temperature=0.6,
            )
            if ai_data and isinstance(ai_data, dict) and ai_data.get('looks'):
                ai_looks = []
                for idx, look_raw in enumerate(ai_data['looks'][:3]):
                    pieces = []
                    total_p = 0.0
                    for pid in look_raw.get('product_ids') or []:
                        if str(pid).isdigit() and int(pid) in by_id:
                            prod = by_id[int(pid)]
                            if prod not in pieces and total_p + float(prod.effective_price) <= budget:
                                pieces.append(prod)
                                total_p += float(prod.effective_price)
                    if pieces:
                        ai_looks.append({
                            'title': str(look_raw.get('title') or 'Curated Look'),
                            'pieces': pieces,
                            'total_price': int(round(total_p)),
                            'remaining_budget': max(0, int(round(budget - total_p))),
                            'reason': str(look_raw.get('reason') or 'Curated by Gemini AI'),
                            'match_pct': max(90, 98 - idx * 2),
                            'default_sizes': [
                                'OS' if 'bag' in p.category.name.lower() or 'accessor' in p.category.name.lower() else 'M'
                                for p in pieces
                            ],
                        })
                if ai_looks:
                    curated_looks = ai_looks
                    stylist_note = str(ai_data.get('stylist_note') or f"Gemini AI curated {len(ai_looks)} look(s) under ₹{budget:,}.")

        if not curated_looks:
            curated_looks = _build_local_looks(in_stock_products, keywords, budget, max_looks=3)
            occ_label_fb = OCCASION_LABELS.get(occasion, 'your outing')
            vibe_label_fb = VIBE_LABELS.get(vibe, 'curated')
            if curated_looks:
                stylist_note = f"I styled {len(curated_looks)} {vibe_label_fb.lower()} look{'s' if len(curated_looks) > 1 else ''} for {occ_label_fb} under ₹{budget:,} using in-stock pieces from StyleNest."
            else:
                stylist_note = f"No in-stock combinations fit under ₹{budget:,} right now. Try increasing your budget slightly!"
    else:
        # Show a real AI Look of the Day on initial page load
        default_looks = _build_local_looks(
            in_stock_products,
            OCCASION_KEYWORDS['brunch'] + VIBE_KEYWORDS['romantic'],
            max(budget, 5000),
            max_looks=1,
        )
        if default_looks:
            default_looks[0]['title'] = 'AI Look of the Day'
            default_looks[0]['match_pct'] = 96
            curated_looks = default_looks

    # Build occasion showcase cards with real product thumbnails
    fallback_imgs = [p.image.url for p in all_products if p.image][:6]
    occasion_cards = []
    for key, label in OCCASION_LABELS.items():
        kws = OCCASION_KEYWORDS.get(key, [])
        scored_occ = sorted(
            [p for p in all_products if p.image],
            key=lambda p: _score_product(p, kws, 0, avg_rating=p.avg_rating or 0)[0],
            reverse=True,
        )
        thumbs = [p.image.url for p in scored_occ[:3]]
        while len(thumbs) < 3 and fallback_imgs:
            thumbs.append(fallback_imgs[len(thumbs) % len(fallback_imgs)])
        occasion_cards.append({
            'key': key,
            'label': label,
            'subtitle': OCCASION_SUBTITLES.get(key, 'Curated edit'),
            'thumbs': thumbs,
        })

    user_prompt_display = prompt
    if not user_prompt_display and ran_query:
        parts = []
        if occasion in OCCASION_LABELS:
            parts.append(OCCASION_LABELS[occasion])
        if vibe in VIBE_LABELS:
            parts.append(VIBE_LABELS[vibe])
        parts.append(f"Under ₹{budget:,}")
        user_prompt_display = " • ".join(parts)

    return render(request, 'store/stylist.html', {
        'occasions': OCCASION_LABELS.items(),
        'vibes': VIBE_LABELS.items(),
        'occasion_cards': occasion_cards,
        'selected_occasion': occasion,
        'selected_vibe': vibe,
        'budget': budget,
        'prompt': prompt,
        'user_prompt_display': user_prompt_display,
        'ran_query': ran_query,
        'curated_looks': curated_looks,
        'stylist_note': stylist_note,
    })
