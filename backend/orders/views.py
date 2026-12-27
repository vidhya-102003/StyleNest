import razorpay
import json
import hmac
import hashlib

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import transaction
from django.http import JsonResponse, HttpResponseBadRequest, FileResponse
from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from accounts.models import Address
from cart.models import Cart
from cart.utils import get_cart_total
from store.models import Product, ProductVariant
from .models import Coupon, Order, OrderItem
from .pricing import (
    compute_cart_pricing,
    set_applied_coupon_code,
    clear_applied_coupon,
)
from .invoice import generate_order_invoice_pdf


class InsufficientStockError(Exception):
    pass


def _get_razorpay_client():
    return razorpay.Client(
        auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)
    )


def _validate_cart_stock(cart_items):
    """Non-locking pre-check so users get fast feedback before payment."""
    for item in cart_items:
        available = item.max_stock()
        if available <= 0:
            raise InsufficientStockError(
                f"{item.product.name} ({item.size}) is out of stock. Please update your bag."
            )
        if item.quantity > available:
            raise InsufficientStockError(
                f"Only {available} left in stock for {item.product.name} ({item.size}). Please update your bag."
            )


def _deduct_stock_and_build_items(order, cart_items):
    """Atomically lock, validate, deduct stock, create OrderItems, and clear cart.
    Must be called inside transaction.atomic().
    """
    item_list = []
    for item in cart_items:
        if item.variant_id:
            variant = ProductVariant.objects.select_for_update().get(pk=item.variant_id)
            if not variant.is_active or variant.stock < item.quantity:
                raise InsufficientStockError(
                    f"Only {variant.stock if variant.is_active else 0} left in stock for {item.product.name} ({variant.size})."
                )
            variant.stock -= item.quantity
            variant.save(update_fields=['stock'])
            locked_product = item.product
            locked_variant = variant
            color_val = variant.color
        else:
            locked_product = Product.objects.select_for_update().get(pk=item.product_id)
            if locked_product.has_variants():
                variant = locked_product.get_variant(item.size, item.color)
                if not variant:
                    raise InsufficientStockError(
                        f"{locked_product.name} ({item.size}) is no longer available."
                    )
                variant = ProductVariant.objects.select_for_update().get(pk=variant.pk)
                if variant.stock < item.quantity:
                    raise InsufficientStockError(
                        f"Only {variant.stock} left in stock for {locked_product.name} ({variant.size})."
                    )
                variant.stock -= item.quantity
                variant.save(update_fields=['stock'])
                locked_variant = variant
                color_val = variant.color
            else:
                if locked_product.stock < item.quantity:
                    raise InsufficientStockError(
                        f"Only {locked_product.stock} left in stock for {locked_product.name}."
                    )
                locked_product.stock -= item.quantity
                locked_product.save(update_fields=['stock'])
                locked_variant = None
                color_val = item.color or ''

        order_price = locked_product.effective_price
        OrderItem.objects.create(
            order=order,
            product=locked_product,
            variant=locked_variant,
            quantity=item.quantity,
            price=order_price,
            size=item.size,
            color=color_val,
        )
        color_suffix = f" / {color_val}" if color_val else ""
        item_list.append(
            f"{locked_product.name} ({item.size}{color_suffix}) [Qty: {item.quantity}] - ₹{order_price * item.quantity}"
        )

    cart_items.delete()
    return item_list


def _restore_order_stock(order):
    """Atomically return OrderItem quantities back to ProductVariant or Product."""
    for item in order.items.select_related('product', 'variant'):
        if item.variant_id:
            variant = ProductVariant.objects.select_for_update().filter(pk=item.variant_id).first()
            if variant:
                variant.stock += item.quantity
                variant.save(update_fields=['stock'])
                continue
        product = Product.objects.select_for_update().filter(pk=item.product_id).first()
        if product:
            product.stock += item.quantity
            product.save(update_fields=['stock'])


def _consume_coupon_atomically(coupon_obj):
    if not coupon_obj:
        return
    locked = Coupon.objects.select_for_update().filter(pk=coupon_obj.pk).first()
    if locked:
        locked.times_used += 1
        locked.save(update_fields=['times_used'])


def _send_confirmation_email(request, order, item_list):
    """Send order confirmation email to the customer."""
    if not request.user.email:
        return
    subject = f"ORDER CONFIRMED - #{order.pk} | STYLENEST"
    items_str = "\n".join(item_list)
    payment_info = (
        f"Payment ID : {order.razorpay_payment_id}"
        if order.paid
        else "Payment    : Cash on Delivery"
    )
    discount_line = f"\nDISCOUNT ({order.coupon.code if order.coupon else 'Promo'}): -₹{order.discount_amount}" if order.discount_amount > 0 else ""
    shipping_line = "FREE" if order.shipping_fee == 0 else f"₹{order.shipping_fee}"
    message = f"""Hi {request.user.first_name or request.user.username},

Your style upgrade is official!

Order #{order.pk} has been placed successfully and we're already getting it ready.

DELIVERY DETAILS:
{order.address}
Phone: {order.phone}

ORDER SUMMARY:
{items_str}

SUBTOTAL: ₹{order.subtotal}{discount_line}
SHIPPING: {shipping_line}
TOTAL: ₹{order.total_price}
{payment_info}

We'll drop you an email as soon as your package hits the road.

With warmth,
The StyleNest Team"""
    try:
        send_mail(
            subject,
            message,
            getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@stylenest.local"),
            [request.user.email],
            fail_silently=True,
        )
    except Exception as e:
        print(f"Failed to send email: {e}")


def _maybe_save_address(user, address_text, phone, save_flag):
    if not save_flag:
        return
    lines = [line.strip() for line in address_text.splitlines() if line.strip()]
    street = ", ".join(lines) if lines else address_text
    Address.objects.create(
        user=user,
        label='Saved',
        full_name=user.get_full_name() or user.username,
        phone=phone,
        street=street[:255],
        city='-',
        state='-',
        pincode='-',
        is_default=not Address.objects.filter(user=user).exists(),
    )


# ─────────────────────────────────────────────────────────────
# Coupon Apply / Remove (supports guest & authenticated users)
# ─────────────────────────────────────────────────────────────
def apply_coupon(request):
    if request.method != "POST":
        return redirect("cart_detail")

    code = (request.POST.get("code") or "").strip().upper()
    next_url = request.POST.get("next") or "cart_detail"
    subtotal = get_cart_total(request)

    if not code:
        messages.error(request, "Please enter a promo code.")
        return redirect(next_url)

    coupon = Coupon.objects.filter(code__iexact=code).first()
    if not coupon:
        messages.error(request, f"Promo code '{code}' is not valid.")
        return redirect(next_url)

    ok, err = coupon.validate_for(subtotal, user=request.user)
    if not ok:
        messages.error(request, err)
        return redirect(next_url)

    set_applied_coupon_code(request, coupon.code)
    discount = coupon.calculate_discount(subtotal)
    messages.success(request, f"Promo code {coupon.code} applied! You saved ₹{int(discount)}.")
    return redirect(next_url)


def remove_coupon(request):
    if request.method == "POST":
        clear_applied_coupon(request)
        messages.success(request, "Promo code removed.")
    next_url = request.POST.get("next") or "cart_detail"
    return redirect(next_url)


# ─────────────────────────────────────────────────────────────
# Checkout page  (GET = show form, POST = handle COD)
# ─────────────────────────────────────────────────────────────
@login_required
def place_order(request):
    cart_items = Cart.objects.filter(user=request.user).select_related('product', 'variant')

    if not cart_items.exists():
        return redirect("cart_detail")

    subtotal = sum(item.total_price() for item in cart_items)
    pricing = compute_cart_pricing(request, subtotal, user=request.user)
    saved_addresses = Address.objects.filter(user=request.user)
    default_address = saved_addresses.filter(is_default=True).first()

    if request.method == "POST":
        address = request.POST.get("address", "").strip()
        phone = request.POST.get("phone", "").strip()
        saved_address_id = request.POST.get("saved_address_id", "").strip()
        save_address = request.POST.get("save_address") == "on"
        payment_method = request.POST.get("payment_method", "Cash on Delivery")

        if saved_address_id and not address:
            saved_obj = saved_addresses.filter(pk=saved_address_id).first()
            if saved_obj:
                address = saved_obj.formatted()
                phone = phone or saved_obj.phone

        if not address or not phone:
            return render(
                request,
                "orders/checkout.html",
                {
                    "cart_items": cart_items,
                    "total": pricing['grand_total'],
                    "pricing": pricing,
                    "saved_addresses": saved_addresses,
                    "default_address": default_address,
                    "error": "Please provide both address and phone number.",
                    "razorpay_key": settings.RAZORPAY_KEY_ID,
                },
            )

        # ── Cash on Delivery ──────────────────────────────────
        if payment_method == "Cash on Delivery":
            try:
                with transaction.atomic():
                    order = Order.objects.create(
                        user=request.user,
                        subtotal=pricing['subtotal'],
                        discount_amount=pricing['discount_amount'],
                        shipping_fee=pricing['shipping_fee'],
                        total_price=pricing['grand_total'],
                        coupon=pricing['coupon'],
                        address=address,
                        phone=phone,
                        payment_method="Cash on Delivery",
                        paid=False,
                    )
                    item_list = _deduct_stock_and_build_items(order, cart_items)
                    _consume_coupon_atomically(pricing['coupon'])
            except InsufficientStockError as exc:
                return render(
                    request,
                    "orders/checkout.html",
                    {
                        "cart_items": Cart.objects.filter(user=request.user).select_related('product', 'variant'),
                        "total": pricing['grand_total'],
                        "pricing": pricing,
                        "saved_addresses": saved_addresses,
                        "default_address": default_address,
                        "error": str(exc),
                        "razorpay_key": settings.RAZORPAY_KEY_ID,
                    },
                )

            clear_applied_coupon(request)
            if not saved_address_id:
                _maybe_save_address(request.user, address, phone, save_address)
            _send_confirmation_email(request, order, item_list)
            return redirect("order_confirmation", pk=order.pk)

    return render(
        request,
        "orders/checkout.html",
        {
            "cart_items": cart_items,
            "total": pricing['grand_total'],
            "pricing": pricing,
            "saved_addresses": saved_addresses,
            "default_address": default_address,
            "razorpay_key": settings.RAZORPAY_KEY_ID,
        },
    )


# ─────────────────────────────────────────────────────────────
# Create Razorpay order (AJAX)
# ─────────────────────────────────────────────────────────────
@login_required
def create_razorpay_order(request):
    if request.method != "POST":
        return HttpResponseBadRequest("POST required")

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    address = data.get("address", "").strip()
    phone = data.get("phone", "").strip()
    saved_address_id = data.get("saved_address_id")
    save_address = bool(data.get("save_address"))

    if saved_address_id and not address:
        saved_obj = Address.objects.filter(pk=saved_address_id, user=request.user).first()
        if saved_obj:
            address = saved_obj.formatted()
            phone = phone or saved_obj.phone

    if not address or not phone:
        return JsonResponse(
            {"error": "Address and phone are required."}, status=400
        )

    cart_items = list(Cart.objects.filter(user=request.user).select_related('product', 'variant'))
    if not cart_items:
        return JsonResponse({"error": "Cart is empty."}, status=400)

    try:
        _validate_cart_stock(cart_items)
    except InsufficientStockError as exc:
        return JsonResponse({"error": str(exc)}, status=409)

    subtotal = sum(item.total_price() for item in cart_items)
    pricing = compute_cart_pricing(request, subtotal, user=request.user)
    amount_paise = int(pricing['grand_total'] * 100)

    client = _get_razorpay_client()
    try:
        rz_order = client.order.create(
            {
                "amount": amount_paise,
                "currency": "INR",
                "payment_capture": 1,
            }
        )
    except Exception as e:
        print(f"Razorpay API error: {e}")
        return JsonResponse(
            {
                "error": (
                    "Could not connect to Razorpay. "
                    "Please check your internet connection or use Cash on Delivery."
                )
            },
            status=503,
        )

    order = Order.objects.create(
        user=request.user,
        subtotal=pricing['subtotal'],
        discount_amount=pricing['discount_amount'],
        shipping_fee=pricing['shipping_fee'],
        total_price=pricing['grand_total'],
        coupon=pricing['coupon'],
        address=address,
        phone=phone,
        payment_method="Razorpay",
        paid=False,
        razorpay_order_id=rz_order["id"],
    )

    if not saved_address_id and save_address:
        _maybe_save_address(request.user, address, phone, True)

    return JsonResponse(
        {
            "razorpay_order_id": rz_order["id"],
            "amount": amount_paise,
            "currency": "INR",
            "order_pk": order.pk,
            "name": request.user.get_full_name() or request.user.username,
            "email": request.user.email,
            "phone": phone,
        }
    )


# ─────────────────────────────────────────────────────────────
# Verify payment & finalise order
# ─────────────────────────────────────────────────────────────
@login_required
def verify_payment(request):
    if request.method != "POST":
        return HttpResponseBadRequest("POST required")

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    razorpay_order_id = data.get("razorpay_order_id", "")
    razorpay_payment_id = data.get("razorpay_payment_id", "")
    razorpay_signature = data.get("razorpay_signature", "")
    order_pk = data.get("order_pk")

    body = f"{razorpay_order_id}|{razorpay_payment_id}"
    expected_signature = hmac.new(
        key=settings.RAZORPAY_KEY_SECRET.encode(),
        msg=body.encode(),
        digestmod=hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected_signature, razorpay_signature):
        return JsonResponse({"error": "Payment verification failed."}, status=400)

    item_list = []
    stock_conflict = None
    with transaction.atomic():
        order = get_object_or_404(
            Order.objects.select_for_update(),
            pk=order_pk,
            user=request.user,
        )
        if order.paid:
            return JsonResponse({"success": True, "redirect_url": f"/orders/confirmation/{order.pk}/"})

        order.razorpay_payment_id = razorpay_payment_id
        order.razorpay_signature = razorpay_signature
        order.paid = True

        cart_items = Cart.objects.filter(user=request.user).select_related('product', 'variant')
        try:
            item_list = _deduct_stock_and_build_items(order, cart_items)
            _consume_coupon_atomically(order.coupon)
            order.status = "processing"
        except InsufficientStockError as exc:
            order.status = "cancelled"
            order.cancelled_at = timezone.now()
            order.cancel_reason = f"Auto-cancelled due to stock shortage: {exc}"
            order.refund_status = "pending"
            stock_conflict = str(exc)

        order.save()

    clear_applied_coupon(request)

    if stock_conflict:
        return JsonResponse(
            {
                "error": (
                    f"{stock_conflict} Your payment was received and Order #{order.pk} "
                    "has been flagged for a full refund."
                )
            },
            status=409,
        )

    _send_confirmation_email(request, order, item_list)
    return JsonResponse({"success": True, "redirect_url": f"/orders/confirmation/{order.pk}/"})


# ─────────────────────────────────────────────────────────────
# Reorder, Confirmation, Tracking, Cancel, Return, Invoice & History
# ─────────────────────────────────────────────────────────────
@login_required
def reorder(request, pk):
    if request.method != "POST":
        return redirect("order_history")

    order = get_object_or_404(
        Order.objects.prefetch_related('items__product', 'items__variant'),
        pk=pk,
        user=request.user,
    )
    added = 0
    skipped = 0
    for item in order.items.all():
        product = item.product
        variant = item.variant if (item.variant and item.variant.is_active) else None
        if product.is_upcoming_drop:
            skipped += 1
            continue
        max_stock = variant.stock if variant else product.available_stock_for(item.size or 'M', item.color)
        if max_stock <= 0:
            skipped += 1
            continue

        cart_item, created = Cart.objects.get_or_create(
            user=request.user,
            product=product,
            size=item.size or 'M',
            variant=variant,
            color=item.color or '',
            defaults={'quantity': min(item.quantity, max_stock)},
        )
        if not created:
            cart_item.quantity = min(cart_item.quantity + item.quantity, max_stock)
            cart_item.save()
        added += 1

    if added > 0 and skipped == 0:
        messages.success(request, f"Added {added} item(s) from Order #{order.pk} to your bag!")
    elif added > 0:
        messages.success(request, f"Added {added} item(s) to your bag ({skipped} currently unavailable).")
    else:
        messages.error(request, "None of the items from this order are currently available.")
    return redirect("cart_detail")


@login_required
def order_confirmation(request, pk):
    order = get_object_or_404(
        Order.objects.select_related('coupon').prefetch_related('items__product', 'items__variant'),
        pk=pk,
        user=request.user,
    )
    return render(request, "orders/confirmation.html", {"order": order})


@login_required
def order_history(request):
    orders = (
        Order.objects.filter(user=request.user)
        .select_related('coupon')
        .prefetch_related('items__product', 'items__variant')
        .order_by("-created_at")
    )
    return render(request, "orders/history.html", {"orders": orders})


@login_required
def cancel_order(request, pk):
    if request.method != "POST":
        return redirect("order_confirmation", pk=pk)

    reason = request.POST.get("reason", "").strip() or "Cancelled by customer."
    with transaction.atomic():
        order = get_object_or_404(
            Order.objects.select_for_update(),
            pk=pk,
            user=request.user,
        )
        if not order.can_cancel:
            messages.error(request, f"Order #{order.pk} can no longer be cancelled (status: {order.get_status_display()}).")
            return redirect("order_confirmation", pk=order.pk)

        _restore_order_stock(order)
        order.status = "cancelled"
        order.cancelled_at = timezone.now()
        order.cancel_reason = reason

        if order.paid and order.razorpay_payment_id:
            try:
                client = _get_razorpay_client()
                refund = client.payment.refund(order.razorpay_payment_id, int(order.total_price * 100))
                order.razorpay_refund_id = refund.get("id", "")
                order.refund_status = "refunded"
            except Exception as e:
                print(f"Razorpay refund error for Order #{order.pk}: {e}")
                order.refund_status = "pending"

        order.save()

    messages.success(request, f"Order #{order.pk} has been cancelled and stock has been restored.")
    return redirect("order_confirmation", pk=order.pk)


@login_required
def request_return(request, pk):
    if request.method != "POST":
        return redirect("order_confirmation", pk=pk)

    reason = request.POST.get("reason", "").strip()
    if not reason:
        messages.error(request, "Please tell us why you'd like to return this order.")
        return redirect("order_confirmation", pk=pk)

    order = get_object_or_404(Order, pk=pk, user=request.user)
    if not order.can_return:
        messages.error(request, "Return can only be requested for delivered orders.")
        return redirect("order_confirmation", pk=order.pk)

    order.status = "return_requested"
    order.return_reason = reason
    order.save(update_fields=['status', 'return_reason', 'updated_at'])
    messages.success(request, f"Return request submitted for Order #{order.pk}. Our team will review it shortly.")
    return redirect("order_confirmation", pk=order.pk)


@login_required
def download_invoice(request, pk):
    order = get_object_or_404(Order.objects.select_related('coupon'), pk=pk, user=request.user)
    pdf_buffer = generate_order_invoice_pdf(order)
    return FileResponse(
        pdf_buffer,
        as_attachment=True,
        filename=f"StyleNest_Invoice_{order.pk}.pdf",
        content_type="application/pdf",
    )
