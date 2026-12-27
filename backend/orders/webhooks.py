import json
import hmac
import hashlib

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse, HttpResponseBadRequest
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from cart.models import Cart
from .models import Order
from .views import (
    InsufficientStockError,
    _deduct_stock_and_build_items,
    _consume_coupon_atomically,
)


@csrf_exempt
def razorpay_webhook(request):
    """Handle signed Razorpay webhook events so orders finalize even if the tab closes."""
    if request.method != "POST":
        return HttpResponseBadRequest("POST required")

    webhook_secret = getattr(settings, "RAZORPAY_WEBHOOK_SECRET", "")
    if not webhook_secret:
        return JsonResponse(
            {"error": "RAZORPAY_WEBHOOK_SECRET is not configured."},
            status=503,
        )

    signature = request.headers.get("X-Razorpay-Signature", "")
    raw_body = request.body
    expected_signature = hmac.new(
        key=webhook_secret.encode(),
        msg=raw_body,
        digestmod=hashlib.sha256,
    ).hexdigest()

    if not signature or not hmac.compare_digest(expected_signature, signature):
        return JsonResponse({"error": "Invalid webhook signature."}, status=400)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"error": "Invalid JSON payload."}, status=400)

    event = payload.get("event", "")
    event_data = payload.get("payload", {})

    if event in ("payment.captured", "order.paid"):
        payment_entity = event_data.get("payment", {}).get("entity", {})
        order_entity = event_data.get("order", {}).get("entity", {})
        rz_order_id = payment_entity.get("order_id") or order_entity.get("id")
        rz_payment_id = payment_entity.get("id", "")

        if not rz_order_id:
            return JsonResponse({"status": "ignored", "reason": "missing_order_id"})

        with transaction.atomic():
            order = (
                Order.objects.select_for_update()
                .filter(razorpay_order_id=rz_order_id)
                .first()
            )
            if not order:
                return JsonResponse({"status": "ignored", "reason": "order_not_found"})

            if order.paid:
                return JsonResponse({"status": "already_processed", "order_pk": order.pk})

            order.paid = True
            if rz_payment_id:
                order.razorpay_payment_id = rz_payment_id

            # Only deduct cart stock if OrderItems haven't been created yet
            if not order.items.exists():
                cart_items = Cart.objects.filter(user=order.user).select_related("product", "variant")
                if cart_items.exists():
                    try:
                        _deduct_stock_and_build_items(order, cart_items)
                        _consume_coupon_atomically(order.coupon)
                        order.status = "processing"
                    except InsufficientStockError as exc:
                        order.status = "cancelled"
                        order.cancelled_at = timezone.now()
                        order.cancel_reason = f"Webhook auto-cancel due to stock shortage: {exc}"
                        order.refund_status = "pending"
                else:
                    order.status = "processing"
            elif order.status == "pending":
                order.status = "processing"

            order.save()

        return JsonResponse({"status": "ok", "event": event, "order_pk": order.pk})

    if event == "refund.processed":
        refund_entity = event_data.get("refund", {}).get("entity", {})
        rz_payment_id = refund_entity.get("payment_id", "")
        rz_refund_id = refund_entity.get("id", "")
        if rz_payment_id:
            order = Order.objects.filter(razorpay_payment_id=rz_payment_id).first()
            if order:
                order.refund_status = "refunded"
                if rz_refund_id:
                    order.razorpay_refund_id = rz_refund_id
                order.save(update_fields=["refund_status", "razorpay_refund_id", "updated_at"])
                return JsonResponse({"status": "ok", "event": event, "order_pk": order.pk})

    return JsonResponse({"status": "ignored", "event": event})
