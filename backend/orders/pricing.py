from decimal import Decimal
from django.conf import settings
from .models import Coupon

SESSION_COUPON_KEY = 'stylenest_coupon'


def get_free_shipping_threshold():
    return Decimal(str(getattr(settings, 'FREE_SHIPPING_THRESHOLD', 999)))


def get_standard_shipping_fee():
    return Decimal(str(getattr(settings, 'STANDARD_SHIPPING_FEE', 99)))


def get_applied_coupon_code(request):
    return (request.session.get(SESSION_COUPON_KEY) or '').strip().upper()


def set_applied_coupon_code(request, code):
    if code:
        request.session[SESSION_COUPON_KEY] = code.strip().upper()
    else:
        request.session.pop(SESSION_COUPON_KEY, None)
    request.session.modified = True


def clear_applied_coupon(request):
    set_applied_coupon_code(request, '')


def compute_cart_pricing(request, subtotal, user=None):
    """Return consistent pricing dict for cart, checkout, COD, and Razorpay."""
    subtotal = Decimal(str(subtotal)).quantize(Decimal('0.01'))
    active_user = user or (request.user if request and request.user.is_authenticated else None)

    coupon = None
    coupon_error = None
    discount_amount = Decimal('0.00')

    code = get_applied_coupon_code(request) if request else ''
    if code and subtotal > 0:
        coupon_obj = Coupon.objects.filter(code__iexact=code).first()
        if not coupon_obj:
            coupon_error = f"Promo code '{code}' was not found."
            clear_applied_coupon(request)
        else:
            ok, err = coupon_obj.validate_for(subtotal, user=active_user)
            if ok:
                coupon = coupon_obj
                discount_amount = coupon_obj.calculate_discount(subtotal)
            else:
                coupon_error = err
                clear_applied_coupon(request)

    after_discount = max(Decimal('0.00'), subtotal - discount_amount)
    threshold = get_free_shipping_threshold()
    std_fee = get_standard_shipping_fee()

    if after_discount <= 0 or after_discount >= threshold:
        shipping_fee = Decimal('0.00')
        amount_to_free_shipping = Decimal('0.00')
        shipping_progress_pct = 100
        unlocked_free_shipping = after_discount > 0
    else:
        shipping_fee = std_fee
        amount_to_free_shipping = (threshold - after_discount).quantize(Decimal('0.01'))
        shipping_progress_pct = int(min(99, (after_discount * 100) / threshold)) if threshold > 0 else 100
        unlocked_free_shipping = False

    grand_total = (after_discount + shipping_fee).quantize(Decimal('0.01'))

    return {
        'subtotal': subtotal,
        'coupon': coupon,
        'coupon_code': coupon.code if coupon else '',
        'coupon_error': coupon_error,
        'discount_amount': discount_amount,
        'after_discount': after_discount,
        'shipping_fee': shipping_fee,
        'grand_total': grand_total,
        'free_shipping_threshold': threshold,
        'amount_to_free_shipping': amount_to_free_shipping,
        'shipping_progress_pct': shipping_progress_pct,
        'unlocked_free_shipping': unlocked_free_shipping,
    }
