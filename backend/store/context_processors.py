from django.conf import settings
from cart.utils import get_cart_count
from .models import Category


def cart_context(request):
    raw_wa = getattr(settings, 'WHATSAPP_NUMBER', '') or ''
    whatsapp_number = ''.join(ch for ch in raw_wa if ch.isdigit())
    return {
        'global_cart_count': get_cart_count(request),
        'nav_categories': Category.objects.all(),
        'whatsapp_number': whatsapp_number,
    }
