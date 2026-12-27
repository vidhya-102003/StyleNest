from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.contrib import messages

from store.models import Product, ProductVariant
from orders.pricing import compute_cart_pricing
from .models import Cart
from .utils import (
    get_cart_items,
    get_cart_count,
    get_cart_total,
    add_to_session_cart,
    update_session_cart,
    remove_from_session_cart,
)


def _is_ajax(request):
    return (
        request.headers.get('x-requested-with') == 'XMLHttpRequest'
        or request.POST.get('ajax') == 'true'
    )


def add_to_cart(request, pk):
    if request.method != 'POST':
        return redirect('product_detail', pk=pk)

    product = get_object_or_404(Product, pk=pk)
    if product.is_upcoming_drop:
        msg = f"{product.name} hasn't dropped yet! Check back when the countdown ends."
        if _is_ajax(request):
            return JsonResponse({'status': 'error', 'message': msg}, status=400)
        messages.error(request, msg)
        return redirect('product_detail', pk=pk)

    size = (request.POST.get('size') or 'M').strip()
    color = (request.POST.get('color') or '').strip()
    variant_id = request.POST.get('variant_id')

    try:
        qty = max(1, int(request.POST.get('quantity', 1)))
    except (TypeError, ValueError):
        qty = 1

    variant = None
    if variant_id:
        variant = ProductVariant.objects.filter(pk=variant_id, product=product, is_active=True).first()
    elif product.has_variants():
        variant = product.get_variant(size, color)

    if product.has_variants() and not variant:
        msg = f"Selected option ({size}{' / ' + color if color else ''}) is not available."
        if _is_ajax(request):
            return JsonResponse({'status': 'error', 'message': msg}, status=400)
        messages.error(request, msg)
        return redirect('product_detail', pk=pk)

    if variant:
        size = variant.size
        color = variant.color
        max_stock = variant.stock
    else:
        max_stock = product.stock

    if max_stock <= 0:
        msg = f"{product.name} ({size}) is currently out of stock."
        if _is_ajax(request):
            return JsonResponse({'status': 'error', 'message': msg}, status=400)
        messages.error(request, msg)
        return redirect('product_detail', pk=pk)

    if request.user.is_authenticated:
        cart_item, created = Cart.objects.get_or_create(
            user=request.user,
            product=product,
            size=size,
            variant=variant,
            color=color,
            defaults={'quantity': 0},
        )
        new_qty = cart_item.quantity + qty
        if new_qty > max_stock:
            if created:
                cart_item.delete()
            msg = f"Only {max_stock} left in stock for {product.name} ({size})."
            if _is_ajax(request):
                return JsonResponse({'status': 'error', 'message': msg}, status=400)
            messages.error(request, msg)
            return redirect('product_detail', pk=pk)
        cart_item.quantity = new_qty
        cart_item.save()
    else:
        ok, err = add_to_session_cart(request, product, size, qty, variant=variant, color=color)
        if not ok:
            if _is_ajax(request):
                return JsonResponse({'status': 'error', 'message': err}, status=400)
            messages.error(request, err)
            return redirect('product_detail', pk=pk)

    if _is_ajax(request):
        return JsonResponse({'status': 'success', 'cart_count': get_cart_count(request)})

    return redirect('cart_detail')


def cart_detail(request):
    cart_items = get_cart_items(request)
    subtotal = sum(item.total_price() for item in cart_items)
    pricing = compute_cart_pricing(request, subtotal)
    has_stock_issue = any(item.quantity > item.max_stock() or item.max_stock() <= 0 for item in cart_items)
    return render(request, 'cart/cart.html', {
        'cart_items': cart_items,
        'total': pricing['grand_total'],
        'pricing': pricing,
        'has_stock_issue': has_stock_issue,
        'is_guest': not request.user.is_authenticated,
    })


def update_cart_qty(request, item_key):
    if request.method != 'POST':
        return redirect('cart_detail')

    try:
        new_qty = int(request.POST.get('quantity', 1))
    except (TypeError, ValueError):
        new_qty = 1

    if request.user.is_authenticated:
        cart_item = get_object_or_404(Cart, pk=item_key, user=request.user)
        if new_qty <= 0:
            cart_item.delete()
            item_total = 0
        else:
            max_stock = cart_item.max_stock()
            if new_qty > max_stock:
                msg = f"Only {max_stock} left in stock for {cart_item.product.name} ({cart_item.size})."
                if _is_ajax(request):
                    return JsonResponse({'status': 'error', 'message': msg}, status=400)
                messages.error(request, msg)
                return redirect('cart_detail')
            cart_item.quantity = new_qty
            cart_item.save()
            item_total = float(cart_item.total_price())
    else:
        ok, err, item_total = update_session_cart(request, item_key, new_qty)
        if not ok:
            if _is_ajax(request):
                return JsonResponse({'status': 'error', 'message': err}, status=400)
            messages.error(request, err)
            return redirect('cart_detail')

    if _is_ajax(request):
        return JsonResponse({
            'status': 'success',
            'item_total': item_total,
            'cart_total': float(get_cart_total(request)),
            'cart_count': get_cart_count(request),
        })
    return redirect('cart_detail')


def remove_from_cart(request, item_key):
    if request.user.is_authenticated:
        cart_item = get_object_or_404(Cart, pk=item_key, user=request.user)
        cart_item.delete()
    else:
        remove_from_session_cart(request, item_key)
    return redirect('cart_detail')
