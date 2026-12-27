from dataclasses import dataclass
from typing import Optional
from django.db.models import Sum
from store.models import Product, ProductVariant
from .models import Cart

SESSION_CART_KEY = 'stylenest_cart'


def _make_item_key(product_id, size, variant_id=None, color=''):
    vid = variant_id or 0
    color_norm = (color or '').strip().lower()
    return f"{product_id}:{size}:{vid}:{color_norm}"


@dataclass
class SessionCartItem:
    item_key: str
    product: Product
    size: str
    quantity: int
    variant: Optional[ProductVariant] = None
    color: str = ''

    @property
    def pk(self):
        return self.item_key

    def unit_price(self):
        return self.product.effective_price

    def total_price(self):
        return self.unit_price() * self.quantity

    def max_stock(self):
        if self.variant is not None:
            return self.variant.stock if self.variant.is_active else 0
        return self.product.available_stock_for(self.size, self.color)


def _get_session_dict(request):
    cart = request.session.get(SESSION_CART_KEY, {})
    if not isinstance(cart, dict):
        cart = {}
    return cart


def _save_session_dict(request, cart_dict):
    request.session[SESSION_CART_KEY] = cart_dict
    request.session.modified = True


def get_cart_items(request):
    """Return unified list of cart items for both authenticated and guest users."""
    if request.user.is_authenticated:
        return list(
            Cart.objects.filter(user=request.user).select_related('product', 'variant')
        )

    cart_dict = _get_session_dict(request)
    if not cart_dict:
        return []

    product_ids = {entry['product_id'] for entry in cart_dict.values()}
    variant_ids = {entry['variant_id'] for entry in cart_dict.values() if entry.get('variant_id')}

    products = {p.pk: p for p in Product.objects.filter(pk__in=product_ids)}
    variants = {v.pk: v for v in ProductVariant.objects.filter(pk__in=variant_ids)}

    items = []
    stale_keys = []
    for key, entry in cart_dict.items():
        product = products.get(entry['product_id'])
        if not product:
            stale_keys.append(key)
            continue
        variant = variants.get(entry.get('variant_id')) if entry.get('variant_id') else None
        items.append(
            SessionCartItem(
                item_key=key,
                product=product,
                size=entry.get('size', 'M'),
                quantity=int(entry.get('quantity', 1)),
                variant=variant,
                color=entry.get('color', ''),
            )
        )

    if stale_keys:
        for key in stale_keys:
            cart_dict.pop(key, None)
        _save_session_dict(request, cart_dict)

    return items


def get_cart_count(request):
    """Return total number of units in the user's cart (or guest session)."""
    if request.user.is_authenticated:
        result = Cart.objects.filter(user=request.user).aggregate(total=Sum('quantity'))
        return result['total'] or 0
    cart_dict = _get_session_dict(request)
    return sum(int(entry.get('quantity', 0)) for entry in cart_dict.values())


def get_cart_total(request):
    return sum(item.total_price() for item in get_cart_items(request))


def add_to_session_cart(request, product, size, qty, variant=None, color=''):
    """Add item to session cart while validating available stock. Returns (ok, error_msg)."""
    cart_dict = _get_session_dict(request)
    color_val = variant.color if variant else (color or '')
    key = _make_item_key(product.pk, size, variant.pk if variant else None, color_val)

    max_stock = variant.stock if variant else product.available_stock_for(size, color_val)
    if max_stock <= 0:
        return False, f"{product.name} ({size}) is currently out of stock."

    current_qty = int(cart_dict.get(key, {}).get('quantity', 0))
    new_qty = current_qty + qty
    if new_qty > max_stock:
        return False, f"Only {max_stock} left in stock for {product.name} ({size})."

    cart_dict[key] = {
        'product_id': product.pk,
        'size': size,
        'variant_id': variant.pk if variant else None,
        'color': color_val,
        'quantity': new_qty,
    }
    _save_session_dict(request, cart_dict)
    return True, None


def update_session_cart(request, item_key, new_qty):
    """Update quantity of a guest cart item. Returns (ok, error_msg, item_total)."""
    cart_dict = _get_session_dict(request)
    entry = cart_dict.get(item_key)
    if not entry:
        return False, "Item not found in bag.", 0

    if new_qty <= 0:
        cart_dict.pop(item_key, None)
        _save_session_dict(request, cart_dict)
        return True, None, 0

    product = Product.objects.filter(pk=entry['product_id']).first()
    if not product:
        cart_dict.pop(item_key, None)
        _save_session_dict(request, cart_dict)
        return False, "Product no longer exists.", 0

    variant = ProductVariant.objects.filter(pk=entry.get('variant_id')).first() if entry.get('variant_id') else None
    max_stock = variant.stock if (variant and variant.is_active) else product.available_stock_for(entry.get('size', 'M'), entry.get('color', ''))
    if new_qty > max_stock:
        return False, f"Only {max_stock} left in stock.", 0

    entry['quantity'] = new_qty
    cart_dict[item_key] = entry
    _save_session_dict(request, cart_dict)
    return True, None, float(product.effective_price * new_qty)


def remove_from_session_cart(request, item_key):
    cart_dict = _get_session_dict(request)
    if item_key in cart_dict:
        cart_dict.pop(item_key, None)
        _save_session_dict(request, cart_dict)


def merge_session_cart_to_user(request, user):
    """Merge guest session cart items into the authenticated user's DB cart."""
    cart_dict = _get_session_dict(request)
    if not cart_dict:
        return

    for entry in cart_dict.values():
        product = Product.objects.filter(pk=entry.get('product_id')).first()
        if not product:
            continue

        variant = None
        if entry.get('variant_id'):
            variant = ProductVariant.objects.filter(pk=entry['variant_id'], product=product, is_active=True).first()
        size = entry.get('size', 'M')
        color = variant.color if variant else entry.get('color', '')
        qty = max(1, int(entry.get('quantity', 1)))

        max_stock = variant.stock if variant else product.available_stock_for(size, color)
        if max_stock <= 0:
            continue

        cart_item, created = Cart.objects.get_or_create(
            user=user,
            product=product,
            size=size,
            variant=variant,
            color=color,
            defaults={'quantity': min(qty, max_stock)},
        )
        if not created:
            cart_item.quantity = min(cart_item.quantity + qty, max_stock)
            cart_item.save()

    request.session.pop(SESSION_CART_KEY, None)
    request.session.modified = True
