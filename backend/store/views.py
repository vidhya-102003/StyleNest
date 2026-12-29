import json
from decimal import Decimal, InvalidOperation

from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.db.models import (
    Count, Avg, Q, F, Case, When, DecimalField, Sum, IntegerField,
)
from django.urls import reverse
from django.templatetags.static import static

from cart.utils import get_cart_count
from orders.models import OrderItem
from .models import Product, Category, Wishlist, Review, ProductVariant, BackInStockAlert

RECENTLY_VIEWED_KEY = 'stylenest_recently_viewed'


def _with_effective_price(queryset):
    return queryset.annotate(
        eff_price=Case(
            When(discount_price__isnull=False, discount_price__lt=F('price'), then=F('discount_price')),
            default=F('price'),
            output_field=DecimalField(max_digits=10, decimal_places=2),
        )
    )


def _get_recently_viewed(request, exclude_pk=None, limit=4):
    ids = request.session.get(RECENTLY_VIEWED_KEY, [])
    if not isinstance(ids, list):
        return []
    filtered_ids = [pid for pid in ids if pid != exclude_pk][:limit]
    if not filtered_ids:
        return []
    products_map = {p.pk: p for p in Product.objects.filter(pk__in=filtered_ids)}
    return [products_map[pid] for pid in filtered_ids if pid in products_map]


def _track_recently_viewed(request, product_pk):
    ids = request.session.get(RECENTLY_VIEWED_KEY, [])
    if not isinstance(ids, list):
        ids = []
    ids = [product_pk] + [pid for pid in ids if pid != product_pk]
    request.session[RECENTLY_VIEWED_KEY] = ids[:8]
    request.session.modified = True


def _get_complete_the_look(product, limit=4):
    """Recommend complementary items from OTHER categories using co-purchases first."""
    co_order_ids = OrderItem.objects.filter(product=product).values_list('order_id', flat=True)
    co_product_ids = list(
        OrderItem.objects.filter(order_id__in=co_order_ids)
        .exclude(product__category=product.category)
        .values('product_id')
        .annotate(freq=Count('id'))
        .order_by('-freq')
        .values_list('product_id', flat=True)[:limit]
    )
    picks = list(Product.objects.filter(pk__in=co_product_ids))
    picked_ids = {p.pk for p in picks}

    if len(picks) < limit:
        filler = (
            Product.objects.exclude(category=product.category)
            .exclude(pk__in=picked_ids)
            .order_by('-is_featured', '-created_at')[: limit - len(picks)]
        )
        picks.extend(filler)
    return picks


CATEGORY_STATIC_COVERS = {
    'accessories': 'accessories-category.jpg',
}


def _build_category_cards(categories, exclude_pk=None):
    cards = []
    for cat in categories:
        if exclude_pk and cat.pk == exclude_pk:
            continue
        static_cover = CATEGORY_STATIC_COVERS.get(cat.name.strip().lower())
        if static_cover:
            image_url = static(static_cover)
        else:
            cover_prod = (
                Product.objects.filter(category=cat)
                .exclude(image='')
                .order_by('-is_featured', '-created_at')
                .first()
            )
            image_url = cover_prod.image.url if cover_prod and cover_prod.image else ''
        cards.append({
            'id': cat.id,
            'name': cat.name,
            'count': Product.objects.filter(category=cat).count(),
            'image_url': image_url,
        })
    return cards


def _filter_and_paginate_products(request, products_qs):
    query = (request.GET.get('q') or '').strip()
    if query:
        products_qs = products_qs.filter(
            Q(name__icontains=query)
            | Q(description__icontains=query)
            | Q(category__name__icontains=query)
        )

    min_price = request.GET.get('min_price')
    max_price = request.GET.get('max_price')
    if min_price:
        try:
            products_qs = products_qs.filter(eff_price__gte=Decimal(min_price))
        except InvalidOperation:
            min_price = ''
    if max_price:
        try:
            products_qs = products_qs.filter(eff_price__lte=Decimal(max_price))
        except InvalidOperation:
            max_price = ''

    in_stock = request.GET.get('in_stock')
    if in_stock == 'on':
        products_qs = products_qs.annotate(
            active_var_count=Count('variants', filter=Q(variants__is_active=True)),
            active_var_stock=Sum('variants__stock', filter=Q(variants__is_active=True)),
        ).filter(
            Q(active_var_count__gt=0, active_var_stock__gt=0)
            | Q(active_var_count=0, stock__gt=0)
        )

    sort_by = request.GET.get('sort')
    if sort_by == 'price_low':
        products_qs = products_qs.order_by('eff_price')
    elif sort_by == 'price_high':
        products_qs = products_qs.order_by('-eff_price')
    else:
        products_qs = products_qs.order_by('-created_at')

    tab = request.GET.get('tab')
    if tab == 'new_drops':
        products_qs = products_qs.order_by('-created_at')
    elif tab == 'trending':
        products_qs = products_qs.annotate(
            review_count=Count('reviews'),
            avg_rating=Avg('reviews__rating')
        ).order_by('-avg_rating', '-review_count')

    total_results = products_qs.count()
    paginator = Paginator(products_qs, 12)
    page_obj = paginator.get_page(request.GET.get('page'))
    params_copy = request.GET.copy()
    params_copy.pop('page', None)
    query_params = params_copy.urlencode()

    return {
        'products': page_obj,
        'page_obj': page_obj,
        'total_results': total_results,
        'query_params': query_params,
        'query': query,
        'min_price': min_price,
        'max_price': max_price,
        'in_stock': in_stock,
        'current_tab': tab,
        'current_sort': sort_by,
    }


def home(request):
    if any(request.GET.get(k) for k in ('q', 'min_price', 'max_price', 'in_stock', 'sort')):
        qs = request.GET.urlencode()
        return redirect(f"{reverse('shop')}?{qs}" if qs else reverse('shop'))

    products = _with_effective_price(Product.objects.all())
    categories = Category.objects.all()

    category_id = request.GET.get('category')
    selected_category_obj = None
    if category_id:
        products = products.filter(category__id=category_id)
        selected_category_obj = categories.filter(id=category_id).first()

    filtered = _filter_and_paginate_products(request, products)

    wished_ids = set()
    if request.user.is_authenticated:
        wished_ids = set(Wishlist.objects.filter(user=request.user).values_list('product_id', flat=True))

    featured_products = Product.objects.filter(is_featured=True)[:5]
    if not featured_products.exists():
        featured_products = Product.objects.all().order_by('-created_at')[:3]

    recently_viewed = _get_recently_viewed(request, limit=4)
    category_cards = _build_category_cards(categories)

    all_cover_prod = (
        Product.objects.exclude(image='')
        .order_by('-is_featured', '-created_at')
        .first()
    )
    all_categories_cover = all_cover_prod.image.url if all_cover_prod and all_cover_prod.image else ''

    return render(request, 'store/home.html', {
        **filtered,
        'featured_products': featured_products,
        'recently_viewed': recently_viewed,
        'categories': categories,
        'category_cards': category_cards,
        'all_categories_cover': all_categories_cover,
        'selected_category_obj': selected_category_obj,
        'selected_category': category_id,
        'wished_ids': wished_ids,
    })


def shop_results(request):
    """Dedicated catalog & filtered search results page."""
    products = _with_effective_price(Product.objects.all())
    categories = Category.objects.all()

    category_id = (request.GET.get('category') or '').strip()
    selected_category_obj = None
    if category_id:
        products = products.filter(category__id=category_id)
        selected_category_obj = categories.filter(id=category_id).first()

    filtered = _filter_and_paginate_products(request, products)

    wished_ids = set()
    if request.user.is_authenticated:
        wished_ids = set(Wishlist.objects.filter(user=request.user).values_list('product_id', flat=True))

    has_active_filters = bool(
        filtered['query']
        or selected_category_obj
        or filtered['min_price']
        or filtered['max_price']
        or filtered['in_stock'] == 'on'
        or filtered['current_sort']
    )

    return render(request, 'store/shop.html', {
        **filtered,
        'categories': categories,
        'selected_category': category_id,
        'selected_category_obj': selected_category_obj,
        'has_active_filters': has_active_filters,
        'wished_ids': wished_ids,
    })


def category_detail(request, pk):
    """Dedicated editorial page for a single product category."""
    category = get_object_or_404(Category, pk=pk)
    categories = Category.objects.all()
    products = _with_effective_price(Product.objects.filter(category=category))
    filtered = _filter_and_paginate_products(request, products)

    wished_ids = set()
    if request.user.is_authenticated:
        wished_ids = set(Wishlist.objects.filter(user=request.user).values_list('product_id', flat=True))

    other_categories = _build_category_cards(categories, exclude_pk=category.pk)

    return render(request, 'store/category_detail.html', {
        **filtered,
        'category': category,
        'categories': categories,
        'other_categories': other_categories,
        'wished_ids': wished_ids,
    })


def search_suggest(request):
    """Live AJAX autocomplete suggestions for the navbar search bar."""
    q = (request.GET.get('q') or '').strip()
    if len(q) < 2:
        return JsonResponse({'results': []})

    matches = (
        Product.objects.filter(
            Q(name__icontains=q)
            | Q(description__icontains=q)
            | Q(category__name__icontains=q)
        )
        .select_related('category')
        .order_by('-is_featured', '-created_at')[:6]
    )

    results = []
    for p in matches:
        results.append({
            'id': p.pk,
            'name': p.name,
            'category': p.category.name,
            'price': int(round(p.effective_price)),
            'on_sale': p.on_sale,
            'original_price': int(round(p.price)),
            'image': p.image.url if p.image else '',
            'url': reverse('product_detail', args=[p.pk]),
        })
    return JsonResponse({'results': results})


def product_detail(request, pk):
    product = get_object_or_404(Product, pk=pk)
    active_variants = list(product.variants.filter(is_active=True))
    has_variants = len(active_variants) > 0

    if has_variants:
        size_order = ['XS', 'S', 'M', 'L', 'XL', 'XXL', 'OS']
        present_sizes = {v.size for v in active_variants}
        sizes = [s for s in size_order if s in present_sizes]
        colors = sorted({v.color for v in active_variants if v.color})
        variants_data = [
            {
                'id': v.pk,
                'size': v.size,
                'color': v.color,
                'stock': v.stock,
                'sku': v.sku,
            }
            for v in active_variants
        ]
    else:
        sizes = Product.AVAILABLE_SIZES
        colors = []
        variants_data = []

    # Gallery images (main product image first, then additional gallery images)
    gallery_images = []
    if product.image:
        gallery_images.append({
            'url': product.image.url,
            'color': '',
            'alt': product.name,
        })
    for img in product.gallery_images.all():
        gallery_images.append({
            'url': img.image.url,
            'color': img.color,
            'alt': img.alt_text or product.name,
        })

    # Related, Complete the Look & Recently Viewed (track AFTER reading list)
    related_products = Product.objects.filter(category=product.category).exclude(pk=pk)[:4]
    complete_the_look = _get_complete_the_look(product, limit=4)
    recently_viewed = _get_recently_viewed(request, exclude_pk=product.pk, limit=4)
    _track_recently_viewed(request, product.pk)

    # Reviews & fit summary
    reviews = product.reviews.select_related('user').all()
    avg_rating = product.average_rating()
    fit_summary = product.fit_summary()

    is_wished = False
    wished_ids = set()
    user_review = None
    if request.user.is_authenticated:
        is_wished = Wishlist.objects.filter(user=request.user, product=product).exists()
        wished_ids = set(Wishlist.objects.filter(user=request.user).values_list('product_id', flat=True))
        user_review = reviews.filter(user=request.user).first()

    cart_count = get_cart_count(request)

    return render(request, 'store/product_detail.html', {
        'product': product,
        'sizes': sizes,
        'colors': colors,
        'has_variants': has_variants,
        'variants_json': json.dumps(variants_data),
        'gallery_images': gallery_images,
        'total_stock': product.total_stock,
        'is_upcoming_drop': product.is_upcoming_drop,
        'drop_at_iso': product.drop_at.isoformat() if product.drop_at else '',
        'is_wished': is_wished,
        'wished_ids': wished_ids,
        'related_products': related_products,
        'complete_the_look': complete_the_look,
        'recently_viewed': recently_viewed,
        'cart_count': cart_count,
        'reviews': reviews,
        'user_review': user_review,
        'avg_rating': avg_rating,
        'fit_summary': fit_summary,
        'stars': range(1, 6),
    })


@login_required
def submit_review(request, pk):
    if request.method == 'POST':
        product = get_object_or_404(Product, pk=pk)
        try:
            rating = int(request.POST.get('rating', 0))
        except (TypeError, ValueError):
            rating = 0

        comment = (request.POST.get('comment') or '').strip()
        fit_feedback = (request.POST.get('fit_feedback') or '').strip()
        allowed_fit = {'', 'runs_small', 'true_to_size', 'runs_large'}
        if fit_feedback not in allowed_fit:
            fit_feedback = ''

        if rating < 1 or rating > 5 or not comment:
            messages.error(request, "Please select a rating (1–5 stars) and write a review comment.")
            return redirect('product_detail', pk=pk)

        is_verified = OrderItem.objects.filter(
            order__user=request.user,
            product=product,
        ).exclude(order__status='cancelled').exists()

        review_image = request.FILES.get('image')

        existing = Review.objects.filter(product=product, user=request.user).first()
        if existing:
            existing.rating = rating
            existing.comment = comment
            existing.fit_feedback = fit_feedback
            existing.is_verified_buyer = is_verified
            if review_image:
                existing.image = review_image
            existing.save()
            messages.success(request, "Your review has been updated!")
        else:
            Review.objects.create(
                product=product,
                user=request.user,
                rating=rating,
                comment=comment,
                fit_feedback=fit_feedback,
                image=review_image,
                is_verified_buyer=is_verified,
            )
            messages.success(request, "Thanks for sharing your review!")

    return redirect('product_detail', pk=pk)


def back_in_stock_alert(request, pk):
    if request.method != 'POST':
        return redirect('product_detail', pk=pk)

    product = get_object_or_404(Product, pk=pk)
    email = (request.POST.get('email') or '').strip().lower()
    variant_id = request.POST.get('variant_id')

    try:
        validate_email(email)
    except ValidationError:
        msg = "Please enter a valid email address."
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'status': 'error', 'message': msg}, status=400)
        messages.error(request, msg)
        return redirect('product_detail', pk=pk)

    variant = None
    if variant_id:
        variant = ProductVariant.objects.filter(pk=variant_id, product=product).first()

    alert, created = BackInStockAlert.objects.get_or_create(
        product=product,
        variant=variant,
        email=email,
        notified=False,
        defaults={'user': request.user if request.user.is_authenticated else None},
    )

    msg = "You're on the list! We'll email you the moment it's back." if created else "You're already subscribed for this alert."
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'status': 'success', 'message': msg})
    messages.success(request, msg)
    return redirect('product_detail', pk=pk)


@login_required
def toggle_wishlist(request, pk):
    product = get_object_or_404(Product, pk=pk)
    wishlist_item, created = Wishlist.objects.get_or_create(user=request.user, product=product)

    action = "added"
    if not created:
        wishlist_item.delete()
        action = "removed"

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == 'true':
        return JsonResponse({'status': 'success', 'action': action})

    next_url = request.POST.get('next', '/')
    return redirect(next_url)


@login_required
def wishlist_view(request):
    items = Wishlist.objects.filter(user=request.user).select_related('product')
    return render(request, 'store/wishlist.html', {'items': items})
