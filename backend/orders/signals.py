from django.db.models.signals import pre_save, post_save
from django.dispatch import receiver
from django.core.mail import send_mail
from django.conf import settings
from .models import Order


@receiver(pre_save, sender=Order)
def _capture_previous_status(sender, instance, **kwargs):
    if instance.pk:
        old = Order.objects.filter(pk=instance.pk).values_list('status', flat=True).first()
        instance._previous_status = old
    else:
        instance._previous_status = None


@receiver(post_save, sender=Order)
def _send_status_change_email(sender, instance, created, **kwargs):
    if created:
        return
    prev = getattr(instance, '_previous_status', None)
    if not prev or prev == instance.status:
        return
    if not instance.user.email:
        return

    status_messages = {
        'shipped': (
            f"Your Order #{instance.pk} Has Shipped! | STYLENEST",
            f"Great news, {instance.user.first_name or instance.user.username}!\n\n"
            f"Your StyleNest order #{instance.pk} is on its way to you."
            + (f"\nTracking #: {instance.tracking_number}" if instance.tracking_number else "")
            + "\n\nStay Poised,\nThe StyleNest Team",
        ),
        'delivered': (
            f"Order #{instance.pk} Delivered | STYLENEST",
            f"Hi {instance.user.first_name or instance.user.username},\n\n"
            f"Your order #{instance.pk} has been delivered! We hope you adore your new pieces.\n"
            f"Share a quick review & fit note to help our community shop with confidence.\n\n"
            f"With warmth,\nThe StyleNest Team",
        ),
        'cancelled': (
            f"Order #{instance.pk} Cancelled | STYLENEST",
            f"Hi {instance.user.first_name or instance.user.username},\n\n"
            f"Your order #{instance.pk} has been cancelled."
            + (f"\nReason: {instance.cancel_reason}" if instance.cancel_reason else "")
            + (f"\nRefund Status: {instance.get_refund_status_display()}" if instance.paid else "")
            + "\n\nIf you have any questions, simply reply to this email.\n\nThe StyleNest Team",
        ),
        'return_requested': (
            f"Return Requested for Order #{instance.pk} | STYLENEST",
            f"Hi {instance.user.first_name or instance.user.username},\n\n"
            f"We received your return request for order #{instance.pk}.\n"
            f"Reason: {instance.return_reason}\n\n"
            f"Our team will follow up with pickup instructions shortly.\n\nThe StyleNest Team",
        ),
    }

    payload = status_messages.get(instance.status)
    if not payload:
        return

    subject, body = payload
    try:
        send_mail(
            subject=subject,
            message=body,
            from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'no-reply@stylenest.local'),
            recipient_list=[instance.user.email],
            fail_silently=True,
        )
    except Exception:
        pass
